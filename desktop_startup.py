"""Desktop startup I/O and parsing. This module must not import Qt or create UI."""

from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor, as_completed
import importlib.util
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import re
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
import time

import pandas as pd
import requests
import build_v3
from git_data_updates import canonical_data_filename, fetch_github_blobs, git_blob_sha, read_pending, write_pending
from skill_buffs import SKILL_TRIGGER_FILENAME

from rune_data import RUNE_FILES, merge_rune_items

from ro_core import (
    ATTACK_TRIGGER_FILENAME,
    _runtime_merge_equipment_text,
    parse_lub_file,
    resolve_name_conflicts,
    stage17_normalize_formula_variables,
)


DATA_FILES = (
    "equipment_slot_rules.json",
    build_v3.CATALOG_FILE,
    *RUNE_FILES,
    "iteminfo_new.lua", "USER_iteminfo_new.lua",
    "EquipmentProperties.lua", "USER_EquipmentProperties.lua",
    ATTACK_TRIGGER_FILENAME, SKILL_TRIGGER_FILENAME,
    "EnchantList.lua", "ItemDBNameTbl.lua", "ItemReformSystem.lua",
    "skilltreeview.lub", "SkillInfoList.lub", "SkillDescript.lub", "skillneme.csv",
    "skillbuff.lua", "skilldelaylist.lua", "all_skill_entries.py", "job_dict.py",
    "EnchantName.lua", "EFSTIDs.lua", "stateiconinfo.lua",
    "lapine_random_options.json", "lapineupgradebox.lub",
    "enumvar.lua", "AddRandomOptionNameTable.lua",
)
KRO_FILES = ("KRO_itemInfo_true.lua", "KRO_equipmentproperties.lua")
NAVIGATION_FILES = ("navi_map_tw.lub", "navi_mob_tw.lub")
DOWNLOAD_BASES = (
    "https://z2911902.github.io/ROItemSearchApp/data/",
    "https://raw.githubusercontent.com/z2911902/ROItemSearchApp/main/data/",
    "https://trwts.dsmynas.com/ROItemSearchApp/data/",
)
DOWNLOAD_SOURCES = tuple(zip(("Page", "GitHub raw", "NAS"), DOWNLOAD_BASES))


class DownloadSourceSelection:
    """Share source changes between the GUI and downloader without Qt dependencies."""
    def __init__(self):
        self._lock = Lock()
        self._base = None
        self._revision = 0

    def select(self, base):
        if base is not None and base not in DOWNLOAD_BASES:
            raise ValueError(f"未知下載來源：{base}")
        with self._lock:
            if base != self._base:
                self._base = base
                self._revision += 1

    def snapshot(self):
        with self._lock:
            return self._base, self._revision


class DownloadSourceChanged(Exception):
    pass


def stream_download(url, check_current):
    """Poll source/cancel changes even while requests is waiting for network I/O.

    Only the caller writes files. An abandoned reader can finish its current
    socket read in the background, but cannot publish stale chunks or files.
    The bounded queue also keeps large downloads from accumulating in memory.
    """
    messages = Queue(maxsize=2)
    stopped = Event()

    def send(kind, value=None):
        while not stopped.is_set():
            try:
                messages.put((kind, value), timeout=0.1)
                return True
            except Full:
                pass
        return False

    def read():
        try:
            with requests.get(url, stream=True, timeout=(4, 8),
                              headers={"User-Agent": "ROItemSearchApp-Updater/1.2"}) as response:
                response.raise_for_status()
                if not send("total", response.headers.get("Content-Length", "?")):
                    return
                for chunk in response.iter_content(chunk_size=8 * 1024):
                    if stopped.is_set() or (chunk and not send("chunk", chunk)):
                        return
            send("done")
        except Exception as exc:
            send("error", exc)

    check_current()
    Thread(target=read, name="data-download", daemon=True).start()
    try:
        while True:
            check_current()
            try:
                kind, value = messages.get(timeout=0.1)
            except Empty:
                continue
            check_current()
            if kind == "error":
                raise value
            if kind == "done":
                return
            yield kind, value
    finally:
        stopped.set()


class StartupCancelled(Exception):
    pass


def read_registry_sources(sources, base_dir, *, strict=True, log=print):
    """Read each Python source once; return a complete snapshot before publishing."""
    modules = {}
    snapshot = {}
    for key, info in sources.items():
        path = Path(base_dir, info["path"]).resolve()
        try:
            if path not in modules:
                spec = importlib.util.spec_from_file_location(
                    f"desktop_data_{path.stem}", path
                )
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                modules[path] = module
            value = getattr(modules[path], info["var_name"])
            if not isinstance(value, dict) or (strict and not value):
                raise ValueError(f"{info['var_name']} 必須是非空的 dictionary")
            snapshot[key] = value
            log(f"✓ 載入 {key} 成功")
        except Exception as exc:
            if strict:
                raise RuntimeError(f"無法載入 {path.name} / {key}：{exc}") from exc
            log(f"⚠ 載入 {key} 失敗，使用預設值：{exc}")
            snapshot[key] = dict(info["default"])
    return snapshot


def read_skill_table(path):
    frame = pd.read_csv(path)
    required = {"ID", "Code", "Name"}
    if frame.empty or not required.issubset(frame.columns):
        raise ValueError(f"技能清單缺少資料或必要欄位：{path}")
    for column in (name for name in frame.columns if "Calculation" in name):
        frame[column] = frame[column].map(
            lambda value: stage17_normalize_formula_variables(value)
            if isinstance(value, str) else value
        )
    return frame


def build_item_search_index(parsed_items, equipment_data):
    rows = []
    for item_id in sorted(parsed_items):
        item = parsed_items[item_id]
        if item_id not in equipment_data and not item.get("is_rune_monument"):
            continue
        name = str(item.get("name", ""))
        description = item.get("description", [])
        text = " ".join(str(value) for value in description) if isinstance(
            description, (list, tuple)
        ) else str(description or "")
        rows.append((item_id, item, f"{item_id} {name} {text}".casefold(),
                     f"{item_id} - {name}"))
    return rows


@dataclass
class DesktopStartupData:
    parsed_items: dict
    equipment_data: dict
    registry: dict
    skill_frame: pd.DataFrame
    lua_text: str
    search_index: list


class DesktopDataLoader:
    def __init__(self, base_dir, config, registry_sources, *, log=print,
                 cancelled=lambda: False, download_source=None,
                 downloading=lambda active: None,
                 file_progress=lambda filename, downloaded, total, status: None):
        self.base_dir = Path(base_dir).resolve()
        self.data_dir = self.base_dir / "data"
        self.config = dict(config)
        self.registry_sources = registry_sources
        self.log = log
        self.cancelled = cancelled
        self.download_source = download_source or DownloadSourceSelection()
        self.downloading = downloading
        self._github_blobs = None
        self._pending = {}
        self.file_progress = file_progress
        self._batch_expected = {}

    def expected_blob(self, filename):
        if filename in self._batch_expected:
            return self._batch_expected[filename]
        for name, sha in self._pending.items():
            if name.casefold() == filename.casefold():
                return sha
        if self._github_blobs is None:
            self.log("🔎 從 GitHub 取得資料檔 Blob SHA...")
            self._github_blobs = fetch_github_blobs()
        path = f"data/{filename}".casefold()
        sha = next((value for key, value in self._github_blobs.items() if key.casefold() == path), None)
        if sha is None:
            raise RuntimeError(f"GitHub 缺少檔案雜湊：{filename}")
        return sha

    def check_cancelled(self):
        if self.cancelled():
            raise StartupCancelled()

    def required_files(self):
        include_kro = self.config.get("load_kro_equipment_data", False)
        if isinstance(include_kro, str):
            include_kro = include_kro.strip().lower() in ("1", "true", "yes", "on")
        files = DATA_FILES + KRO_FILES if include_kro else DATA_FILES
        # A packaged app can start offline before its first external catalog update.
        if build_v3.bundled_catalog().is_file():
            files = tuple(name for name in files if name != build_v3.CATALOG_FILE)
        # Older offline installs cannot rebuild custom trigger data from the game.
        if self.config.get("update_mode") == "local_only":
            files = tuple(name for name in files
                          if name not in (ATTACK_TRIGGER_FILENAME, SKILL_TRIGGER_FILENAME))
        return files + NAVIGATION_FILES

    @staticmethod
    def validate_download(path, filename):
        if filename in NAVIGATION_FILES:
            raw = path.read_bytes()
            if raw.startswith(b"\x1bLua"):
                raise ValueError("導航資料仍為 Lua 編譯檔，來源需提供解編譯後的文字檔")
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("cp950")
        else:
            text = path.read_text(encoding="utf-8-sig")
        head = text[:4096].lower()
        if not text.strip() or "<html" in head or "<!doctype html" in head:
            raise ValueError("下載內容為空白或 HTML 錯誤頁")
        if filename in ("SkillInfoList.lub", "SkillDescript.lub"):
            from skill_client_data import parse_skill_info, parse_skill_descriptions
            parser = parse_skill_info if filename == "SkillInfoList.lub" else parse_skill_descriptions
            parser(text)
        if filename == "skilltreeview.lub":
            from ro_core import stage19_parse_skill_treeview_text
            if not stage19_parse_skill_treeview_text(text):
                raise ValueError("skilltreeview.lub 沒有有效的職業技能排列資料")
        suffix = Path(filename).suffix.lower()
        if suffix == ".py":
            compile(text, filename, "exec")
        elif suffix == ".json":
            if filename.casefold() == build_v3.CATALOG_FILE:
                build_v3.read_catalog(path)
                return
            if filename.casefold() == "equipment_slot_rules.json":
                from equipment_slot_rules import load_equipment_slot_rules
                load_equipment_slot_rules(path)
                return
            data = json.loads(text)
            if filename.casefold() == "lapine_random_options.json" and (
                    not isinstance(data, dict) or not isinstance(data.get("tables"), dict)):
                raise ValueError("隨機附魔機率資料格式錯誤")
        elif suffix in (".lua", ".lub"):
            if not any(token in head for token in ("return", "=", "{")):
                raise ValueError("Lua 資料格式錯誤")
        elif suffix == ".csv":
            read_skill_table(path)
        elif suffix == ".yml":
            import yaml
            if not isinstance(yaml.safe_load(text), (dict, list)):
                raise ValueError("技能樹資料格式錯誤")

    def download(self, filename):
        filename = canonical_data_filename(filename)
        expected_sha = self.expected_blob(filename)
        self.check_cancelled()
        while True:
            selection = self.download_source.snapshot()
            try:
                return self._download_from_selection(filename, selection, expected_sha)
            except DownloadSourceChanged:
                self.file_progress(filename, 0, 0, "切換來源，重新下載")
                self.log(f"🔄 已切換來源，重新下載 {filename}")

    def _download_from_selection(self, filename, selection, expected_sha):
        def check_current():
            self.check_cancelled()
            if self.download_source.snapshot() != selection:
                raise DownloadSourceChanged()

        destination = self.data_dir / filename
        temporary = destination.with_name(filename + ".tmp")
        selected_base, _revision = selection
        last_error = ""
        for base in (selected_base,) if selected_base else DOWNLOAD_BASES:
            try:
                check_current()
                self.log(f"📥 下載 {filename}：{base}")
                source_name = next((name for name, url in DOWNLOAD_SOURCES if url == base), base)
                self.file_progress(filename, 0, 0, f"連線中（{source_name}）")
                check_current()
                total = "?"
                downloaded = 0
                last_progress = time.monotonic()
                chunks = stream_download(base + filename, check_current)
                try:
                    with temporary.open("wb") as stream:
                        for kind, value in chunks:
                            if kind == "total":
                                total = value
                                continue
                            stream.write(value)
                            downloaded += len(value)
                            if time.monotonic() - last_progress >= 0.15:
                                self.log(f"{filename}：{downloaded:,} / {total} bytes", end="\r")
                                self.file_progress(filename, downloaded,
                                                   int(total) if str(total).isdigit() else 0,
                                                   f"下載中（{source_name}）")
                                last_progress = time.monotonic()
                finally:
                    chunks.close()
                check_current()
                self.file_progress(filename, downloaded,
                                   int(total) if str(total).isdigit() else 0, "驗證中")
                self.validate_download(temporary, filename)
                if git_blob_sha(temporary) != expected_sha:
                    raise ValueError("下載內容與 GitHub Blob SHA 不符，來源可能尚未同步；原檔已保留。")
                check_current()
                os.replace(temporary, destination)
                if filename.casefold() in (build_v3.CATALOG_FILE, "skillneme.csv"):
                    build_v3.catalog.cache_clear()
                self.file_progress(filename, downloaded, downloaded, "完成")
                return
            except (StartupCancelled, DownloadSourceChanged):
                raise
            except Exception as exc:
                check_current()
                last_error = str(exc)
                self.file_progress(filename, 0, 0, f"來源失敗：{exc}")
                self.log(f"⚠ {filename} 來源失敗：{exc}")
            finally:
                temporary.unlink(missing_ok=True)
        check_current()
        source = "所選下載來源失敗" if selected_base else "所有下載來源均失敗"
        raise RuntimeError(f"{source}：{filename}；{last_error}；請確認網路或切換來源後重試。")

    def download_many(self, filenames):
        # Freeze expected identities before starting threads. Only this
        # coordinator updates the pending journal; download threads never do.
        filenames = list(dict.fromkeys(canonical_data_filename(name) for name in filenames))
        if not filenames:
            return
        self.check_cancelled()
        for name in filenames:
            self.file_progress(name, 0, 0, "等待下載")
        try:
            expected = {}
            for name in filenames:
                self.check_cancelled()
                expected[name] = self.expected_blob(name)
            self._batch_expected = expected
        except StartupCancelled:
            for name in filenames:
                self.file_progress(name, 0, 0, "已取消")
            raise
        except Exception as exc:
            for name in filenames:
                self.file_progress(name, 0, 0, f"失敗：無法取得雜湊資訊：{exc}")
            raise
        failures = []
        cancelled = False
        try:
            with ThreadPoolExecutor(max_workers=min(4, len(filenames)),
                                    thread_name_prefix="data-update") as pool:
                futures = {pool.submit(self.download, name): name for name in filenames}
                for future in as_completed(futures):
                    name = futures[future]
                    try:
                        future.result()
                    except StartupCancelled:
                        cancelled = True
                        self.file_progress(name, 0, 0, "已取消")
                    except Exception as exc:
                        failures.append(f"{name}：{exc}")
                        self.file_progress(name, 0, 0, f"失敗：{exc}")
                    else:
                        self._pending = {key: sha for key, sha in self._pending.items()
                                         if key.casefold() != name.casefold()}
                        write_pending(self.data_dir, self._pending)
            if cancelled:
                raise StartupCancelled()
            if failures:
                raise RuntimeError("資料下載失敗：\n" + "\n".join(failures))
        finally:
            self._batch_expected = {}

    def run_grfcl(self, arguments):
        self.check_cancelled()
        executable = self.base_dir / "APP" / "GrfCL.exe"
        if not executable.is_file():
            raise FileNotFoundError(f"找不到 GrfCL.exe：{executable}")
        # GrfCL uses Console.WindowWidth/cursor APIs. Redirecting its normal
        # stdout or using CREATE_NO_WINDOW can itself cause invalid-handle errors.
        options = {}
        if os.name == "nt":
            info = subprocess.STARTUPINFO()
            info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            info.wShowWindow = subprocess.SW_HIDE
            options.update(creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=info)
        command = [str(executable), *map(str, arguments)]
        try:
            result = subprocess.run(command, cwd=self.base_dir, timeout=180, **options)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("GrfCL 執行逾時（180 秒）") from exc
        self.check_cancelled()
        expected = None
        if "-lubDecompile" in arguments:
            expected = Path(arguments[-1])
        elif "-extractFolder" in arguments:
            index = arguments.index("-extractFolder")
            expected = Path(arguments[index + 1]) / arguments[index + 2]
        missing_output = expected is not None and (
            not expected.is_file() or expected.stat().st_size == 0
        )
        if result.returncode or missing_output:
            reason = (f"GrfCL 執行失敗，exit code：{result.returncode}" if result.returncode
                      else f"GrfCL 未產生有效檔案（exit code：0）：{expected.name}")
            if missing_output:
                self.log(f"⚠ GrfCL 產出檢查失敗：{expected}")
            detail = self._grfcl_failure_detail(executable, arguments)
            if detail:
                self.log("GrfCL 診斷：\n" + detail)
                exception = re.search(r"^#Exception\s*:\s*(.+)$", detail, re.M | re.I)
                reason += "\n原因：" + (exception.group(1) if exception else detail)
            raise RuntimeError(reason)

    def _grfcl_failure_detail(self, executable, arguments):
        # Decompile diagnostics write only to our temporary directory.
        if "-extractFolder" in arguments:
            # Opening the archive without the original encoding can fail even
            # when the archive is valid. Do not report that probe as its cause.
            self.log("GrfCL 擷取指令：" + subprocess.list2cmdline(
                [str(executable), *map(str, arguments)]))
            return ""
        else:
            diagnostic = list(arguments)
            if "-encoding" in diagnostic:
                index = diagnostic.index("-encoding")
                del diagnostic[index:index + 2]
        try:
            result = subprocess.run(
                [str(executable), *map(str, diagnostic)], cwd=self.base_dir,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10,
            )
            raw = result.stdout or b""
            for encoding in ("utf-8-sig", "cp950", "cp949"):
                try:
                    output = raw.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                output = raw.decode("utf-8", errors="replace")
            lines = [line.strip() for line in output.splitlines() if line.strip()]
            if any(re.match(r"#(?:Error|Exception|Warning)\s*:", line, re.I) for line in lines):
                return "\n".join(lines)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return f"無法取得額外診斷：{exc}"
        return ""

    def fill_local_files(self, missing):
        game_dir = Path(r"C:\Program Files (x86)\Gravity\RagnarokOnline")
        grf_files = {
            "skilltreeview.lub": r"data\luafiles514\lua files\skillinfoz\skilltreeview.lub",
            "SkillInfoList.lub": r"data\LuaFiles514\Lua Files\skillInfoz\SkillInfoList.lub",
            "SkillDescript.lub": r"data\LuaFiles514\Lua Files\skillInfoz\SkillDescript.lub",
            "EquipmentProperties.lua": r"data\LuaFiles514\Lua Files\EquipmentProperties\EquipmentProperties.lub",
            "EnchantList.lua": r"data\LuaFiles514\Lua Files\Enchant\EnchantList.lub",
            "ItemReformSystem.lua": r"data\LuaFiles514\Lua Files\ItemReform\ItemReformSystem.lub",
            "ItemDBNameTbl.lua": r"data\LuaFiles514\Lua Files\ItemDBNameTbl.lub",
            "stateiconinfo.lua": r"data\LuaFiles514\Lua Files\stateicon\stateiconinfo.lub",
            "EFSTIDs.lua": r"data\LuaFiles514\Lua Files\stateicon\EFSTIDs.lub",
            "lapineupgradebox.lub": r"data\LuaFiles514\Lua Files\Datainfo\LapineUpgradeBox.lub",
            "navi_map_tw.lub": r"data\LuaFiles514\Lua Files\navigation\navi_map_tw.lub",
            "navi_mob_tw.lub": r"data\LuaFiles514\Lua Files\navigation\navi_mob_tw.lub",
        }
        failures = []
        for filename in missing:
            self.check_cancelled()
            if filename != "iteminfo_new.lua" and filename not in grf_files and filename not in RUNE_FILES:
                self.log(f"⚠ {filename}：本機模式無法重建，需另行提供此資料檔。")
                continue
            destination = self.data_dir / filename
            stage = "檢查來源"
            try:
                with TemporaryDirectory(prefix="grf-rebuild-", dir=self.data_dir) as temporary:
                    work_dir = Path(temporary)
                    output = work_dir / filename
                    if filename in RUNE_FILES:
                        source = game_dir / "System" / "Rune" / Path(filename).with_suffix(".lub").name
                        if not source.is_file():
                            raise FileNotFoundError(f"找不到本機資料：{source}")
                        encoding = None
                    elif filename == "iteminfo_new.lua":
                        source = game_dir / "System" / "iteminfo_new.lub"
                        if not source.is_file():
                            raise FileNotFoundError(f"找不到本機資料：{source}")
                        encoding = "65001"
                    else:
                        relative = grf_files[filename]
                        encoding = "949"
                        stage = "GRF 擷取"
                        self.log(f"📦 {filename}｜{stage}：{relative}")
                        # A trailing separator also works around GrfCL treating
                        # dotted directory paths as output filenames.
                        self.run_grfcl(["-encoding", encoding, "-open", game_dir / "data.grf",
                                        "-extractFolder", str(work_dir) + os.sep, relative, "-exit"])
                        source = work_dir / relative
                        if not source.is_file() or source.stat().st_size == 0:
                            raise RuntimeError(f"未擷取出有效檔案：{relative}")
                    stage = "LUB 解編譯"
                    self.log(f"⚙ {filename}｜{stage}...")
                    decompile_args = ["-lubDecompile", source, output]
                    if filename in NAVIGATION_FILES:
                        encoding = "950"
                    if filename == "iteminfo_new.lua" or filename in NAVIGATION_FILES:
                        decompile_args = ["-encoding", encoding, *decompile_args]
                    self.run_grfcl(decompile_args)
                    stage = "驗證解編譯結果"
                    if not output.is_file() or output.stat().st_size == 0:
                        raise RuntimeError("GrfCL 未產生有效的 Lua 文字檔案")
                    with output.open("rb") as stream:
                        if stream.read(4) == b"\x1bLua":
                            raise RuntimeError("產出仍為 Lua 編譯檔，尚未成功解編譯成文字")
                    if filename in ("SkillInfoList.lub", "SkillDescript.lub", "skilltreeview.lub"):
                        self.validate_download(output, filename)
                    if filename == "EquipmentProperties.lua":
                        self.clean_equipment_lua(output)
                    self.check_cancelled()
                    os.replace(output, destination)
                self.log(f"✅ {filename}：本機資料重建完成")
            except StartupCancelled:
                raise
            except Exception as exc:
                failure = f"{filename}｜{stage}失敗：{exc}"
                failures.append(failure)
                self.log(f"❌ {failure}")
        if failures:
            raise RuntimeError("本機資料重建失敗：\n" + "\n\n".join(failures))

    @staticmethod
    def clean_equipment_lua(path):
        """Preserve the desktop's GRF decompilation normalization."""
        text = path.read_text(encoding="utf-8")

        def split_variables(match):
            indent, names, values = match.groups()
            values = [value.strip() for value in values.split(",")]
            return "\n".join(
                f"{indent}local {name.strip()} = {values[index] if index < len(values) else 'nil'}"
                for index, name in enumerate(names.split(","))
            )

        text = re.sub(r"^(\s*)local\s+([\w\s,]+?)\s*=\s*([^\n]+)$",
                      split_variables, text, flags=re.MULTILINE)
        text = re.sub(
            r"^(\s*)(\w+)\s*=\s*\{\s*\n((?:\s*\d+\s*,?\n)+)(\s*)\}",
            lambda match: f"{match[1]}{match[2]} = {{ " + ", ".join(
                line.strip().strip(",") for line in match[3].splitlines() if line.strip()
            ) + " }", text, flags=re.MULTILINE,
        )
        for name in ("SkillGroup", "RefiningBonus", "GradeBonus"):
            text = re.sub(rf"{name}\s*=\s*\{{.*?\n\}}", "", text, flags=re.DOTALL)
        path.write_text(text, encoding="utf-8")

    def ensure_files(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        missing = [name for name in self.required_files()
                   if not (self.data_dir / name).is_file()
                   or (self.data_dir / name).stat().st_size == 0]
        if self.config.get("update_mode", "online_only") == "local_only":
            self.log("📖 本機模式：檢查必要資料")
            self.fill_local_files(missing)
        else:
            self.log("☁ 線上模式：只補齊缺少的資料")
            self._pending = read_pending(self.data_dir)
            # On first install, fetch a newer table with the skill data using the
            # same GitHub snapshot. A complete offline install needs no request.
            catalog_path = self.data_dir / build_v3.CATALOG_FILE
            if ("skillneme.csv" in missing and not catalog_path.is_file()
                    and build_v3.CATALOG_FILE not in missing and build_v3.CATALOG_FILE not in self._pending):
                self.expected_blob("skillneme.csv")
                remote = (self._github_blobs or {}).get(f"data/{build_v3.CATALOG_FILE}")
                if remote and remote != git_blob_sha(build_v3.bundled_catalog()):
                    missing.append(build_v3.CATALOG_FILE)
            needed = {name.casefold() for name in missing}
            for name in self._pending:
                if name.casefold() not in needed:
                    missing.append(name)
                    needed.add(name.casefold())
            if missing:
                self.downloading(True)
                try:
                    self.download_many(missing)
                finally:
                    self.downloading(False)
        remaining = [name for name in self.required_files()
                     if not (self.data_dir / name).is_file()
                     or (self.data_dir / name).stat().st_size == 0]
        if remaining:
            raise FileNotFoundError("缺少必要資料檔：" + "、".join(remaining))

    def load(self):
        started = time.monotonic()
        self.ensure_files()
        self.check_cancelled()
        self.log("📖 載入職業與技能效果資料...")
        registry = read_registry_sources(self.registry_sources, self.base_dir, log=self.log)
        parsed = {}
        equipment = {}
        layers = [("TWRO", "iteminfo_new.lua", "EquipmentProperties.lua", True),
                  ("自訂", "USER_iteminfo_new.lua", "USER_EquipmentProperties.lua", True)]
        if "KRO_itemInfo_true.lua" in self.required_files():
            layers.append(("KRO", *KRO_FILES, False))
        for label, items_name, effects_name, overwrite in layers:
            self.check_cancelled()
            self.log(f"📖 載入 {label} 物品與效果...")
            def item_progress(done, total):
                self.check_cancelled()
                percent = done / total * 100 if total else 100.0
                # Keep counts in the log too: fast parsing can finish before
                # Qt paints an intermediate progress label.
                self.log(f"{label} 物品載入：{done:,} / {total:,} 筆（{percent:.1f}%）")

            parsed = parse_lub_file(self.data_dir / items_name, existing_items=parsed,
                                    duplicate_mode="overwrite" if overwrite else "skip",
                                    verbose=False, progress_callback=item_progress)
            self.log(f"✓ {label} 物品列表載入完成")
            _runtime_merge_equipment_text(
                equipment, (self.data_dir / effects_name).read_text(encoding="utf-8-sig"),
                overwrite=overwrite, combiitem_id_prefix=1 if label == "KRO" else None,
            )
        if not parsed or not equipment:
            raise ValueError("物品或裝備效果資料為空，請檢查資料檔案。")
        from ro_core import register_attack_trigger_cards
        trigger_file = self.data_dir / ATTACK_TRIGGER_FILENAME
        if trigger_file.is_file():
            try:
                register_attack_trigger_cards(trigger_file.read_text(encoding="utf-8"), parsed, equipment)
            except (OSError, UnicodeError) as exc:
                self.log(f"略過攻擊觸發資料：{exc}")
        parsed = merge_rune_items(parsed, self.data_dir)
        parsed = resolve_name_conflicts(parsed, equipment)
        self.check_cancelled()
        self.log("📖 載入技能清單與延遲資料...")
        frame = read_skill_table(self.data_dir / "skillneme.csv")
        lua_text = (self.data_dir / "skilldelaylist.lua").read_text(encoding="utf-8-sig")
        if not lua_text.strip():
            raise ValueError("技能延遲資料為空。")
        self.log("🔎 建立物品搜尋索引...")
        index = build_item_search_index(parsed, equipment)
        self.check_cancelled()
        self.log(f"✓ 資料載入完成（{time.monotonic() - started:.2f} 秒）")
        return DesktopStartupData(parsed, equipment, registry, frame, lua_text, index)
