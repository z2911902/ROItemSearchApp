"""Standalone updater. Build this file separately with PyInstaller --onefile.

Do not import application modules: the installed application and updater may
both be replaced while this temporary copy is running.
"""
import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
from queue import Empty, Full, Queue
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from threading import Condition, Event, Thread
import time
from urllib.parse import urlsplit
import zipfile

import psutil
import requests
from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QComboBox, QLabel, QProgressBar, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget,
)


class SourceChanged(Exception):
    pass


class Cancelled(Exception):
    pass


def network_events(url, check):
    """Network waits never block source selection; readers never write files."""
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
            with requests.get(url, stream=True, timeout=(5, 10),
                              headers={"User-Agent": "ROItemSearchApp-Updater"}) as response:
                response.raise_for_status()
                if not send("size", response.headers.get("Content-Length", "0")):
                    return
                for chunk in response.iter_content(chunk_size=64 * 1024):
                    if stopped.is_set() or (chunk and not send("chunk", chunk)):
                        return
            send("done")
        except Exception as exc:
            send("error", exc)

    check()
    Thread(target=read, daemon=True, name="updater-download").start()
    try:
        while True:
            check()
            try:
                kind, value = messages.get(timeout=0.1)
            except Empty:
                continue
            check()
            if kind == "done":
                return
            if kind == "error":
                raise value
            yield kind, value
    finally:
        stopped.set()


def validate_options(options):
    if not re.fullmatch(r"[0-9a-fA-F]{64}", options.sha256):
        raise ValueError("必須提供 GitHub 官方的 SHA-256，無法略過驗證。")
    if not getattr(options, "archive", "") and (not options.urls or any(
            urlsplit(url).scheme != "https" or not urlsplit(url).netloc for url in options.urls)):
        raise ValueError("請提供有效的 HTTPS 下載網址。")
    if Path(options.target).name != options.target or ":" in options.target or "\\" in options.target:
        raise ValueError("主程式名稱不可包含路徑。")


def protected_file(relative):
    name = relative.as_posix().casefold()
    return (relative.name.casefold() == ".env" or name.startswith("equip_presets/")
            or name in {"data/config.json", "data/workspace_session.json", "data/workspace_session_v3.json",
                        "data/.pending_data_updates.json", "data/.pending_data_updates.tmp"})


def archive_members(package):
    seen = set()
    for member in package.infolist():
        path = PurePosixPath(member.filename.replace("\\", "/"))
        if (path.is_absolute() or ".." in path.parts or any(":" in part for part in path.parts)
                or not path.parts or path.parts[0] != "ROItemSearchApp"
                or stat.S_ISLNK(member.external_attr >> 16)):
            raise ValueError(f"更新包包含無效路徑：{member.filename}")
        relative = Path(*path.parts[1:])
        if member.is_dir():
            continue
        key = relative.as_posix().casefold()
        if key in seen or not path.parts[1:]:
            raise ValueError(f"更新包包含重複或無效檔案：{member.filename}")
        seen.add(key)
        yield member, relative


def verify_archive(archive, expected_sha, check=lambda: None, progress=lambda value: None):
    digest = hashlib.sha256()
    with Path(archive).open("rb") as source:
        total = os.fstat(source.fileno()).st_size
        downloaded = 0
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            check()
            digest.update(chunk)
            downloaded += len(chunk)
            progress(min(99, downloaded * 100 // total) if total else 0)
    check()
    if digest.hexdigest() != expected_sha.lower():
        raise ValueError("SHA-256 不符，原程式與更新器未被替換。")
    progress(100)


def prepare_updater(archive, expected_sha, install_dir, runtime_dir, target, check=lambda: None):
    """Bootstrap only the updater from the authenticated ZIP, before app exit."""
    verify_archive(archive, expected_sha, check)
    runtime_exe = Path(runtime_dir) / "update.exe"
    with zipfile.ZipFile(archive) as package:
        members = {relative.as_posix(): member for member, relative in archive_members(package)}
        if target not in members or "update.exe" not in members:
            raise ValueError("更新包必須同時包含主程式及新版 update.exe。")
        with package.open(members["update.exe"]) as source, runtime_exe.open("wb") as output:
            shutil.copyfileobj(source, output)
    if not runtime_exe.stat().st_size:
        raise ValueError("更新包內的 update.exe 是空檔案。")
    check()
    destination = Path(install_dir) / "update.exe"
    if destination.exists():
        shutil.copy2(destination, Path(runtime_dir) / "previous-update.exe")
    # Use a sibling temporary file so replacement remains atomic across drives.
    descriptor, name = tempfile.mkstemp(prefix=".update-bootstrap-", suffix=".exe", dir=install_dir)
    os.close(descriptor)
    temporary = Path(name)
    try:
        shutil.copy2(runtime_exe, temporary)
        for attempt in range(21):
            check()
            try:
                os.replace(temporary, destination)
                break
            except PermissionError:
                if attempt == 20:
                    raise
                time.sleep(0.15)
    finally:
        temporary.unlink(missing_ok=True)
    return runtime_exe


def stage_archive(archive, staging, target):
    """Extract and check CRC before the application is asked to close."""
    with zipfile.ZipFile(archive) as package:
        for member, relative in archive_members(package):
            destination = staging / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            with package.open(member) as source, destination.open("wb") as output:
                shutil.copyfileobj(source, output)
    if not (staging / target).is_file() or not (staging / target).stat().st_size:
        raise ValueError(f"更新包缺少主程式：{target}")


def install_files(staging, install_dir, backup, progress=lambda *args: None):
    files = [path for path in staging.rglob("*") if path.is_file()
             and not protected_file(path.relative_to(staging))]
    installed = []
    try:
        for index, source in enumerate(files, 1):
            relative = source.relative_to(staging)
            destination = install_dir / relative
            if not destination.resolve().is_relative_to(install_dir.resolve()):
                raise ValueError(f"安裝路徑超出程式目錄：{relative}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            saved = backup / relative
            existed = destination.exists()
            if existed:
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(destination, saved)
            # os.replace is atomic for each file; record only successful writes.
            os.replace(source, destination)
            installed.append((destination, saved if existed else None))
            progress(index, len(files))
    except Exception as exc:
        errors = []
        for destination, saved in reversed(installed):
            try:
                if saved is None:
                    destination.unlink(missing_ok=True)
                else:
                    os.replace(saved, destination)
            except Exception as restore_error:
                errors.append(f"{destination}: {restore_error}")
        suffix = ("；還原未完成，備份位於 " + str(backup) + "：" + "; ".join(errors)
                  if errors else "；已還原原程式檔案。")
        raise RuntimeError(f"安裝失敗：{exc}{suffix}") from exc


class UpdateWorker(QThread):
    stage = Signal(str)
    detail = Signal(str)
    progress = Signal(int)
    installing = Signal(bool)
    done = Signal()
    failed = Signal(str)

    def __init__(self, options):
        super().__init__()
        validate_options(options)
        self.options = options
        self.condition = Condition()
        self.selection = 0
        self.revision = 0
        self.in_install = False

    def select_source(self, index):
        with self.condition:
            if not self.in_install:
                self.selection = index
                self.revision += 1
                self.condition.notify_all()

    def cancel(self):
        self.requestInterruption()
        with self.condition:
            self.condition.notify_all()

    def check(self, revision):
        if self.isInterruptionRequested():
            raise Cancelled()
        with self.condition:
            if revision != self.revision:
                raise SourceChanged()

    def download(self, path, revision, selection):
        urls = self.options.urls if selection == 0 else [self.options.urls[selection - 1]]
        errors = []
        for url in urls:
            self.check(revision)
            self.stage.emit("正在下載更新檔...")
            self.detail.emit(url)
            self.progress.emit(0)
            digest = hashlib.sha256()
            total = downloaded = 0
            events = network_events(url, lambda: self.check(revision))
            try:
                with path.open("wb") as output:
                    for kind, value in events:
                        if kind == "size":
                            total = int(value) if str(value).isdigit() else 0
                            continue
                        digest.update(value)
                        output.write(value)
                        downloaded += len(value)
                        self.progress.emit(min(99, downloaded * 100 // total) if total else 0)
                        self.detail.emit(f"{downloaded // 1024:,} KB" +
                                         (f" / {total // 1024:,} KB" if total else ""))
                self.check(revision)
                self.stage.emit("正在驗證 SHA-256...")
                if digest.hexdigest() != self.options.sha256.lower():
                    raise ValueError("SHA-256 不符，來源可能尚未同步，原程式已保留。")
                self.progress.emit(100)
                return
            except (Cancelled, SourceChanged):
                raise
            except Exception as exc:
                errors.append(f"{url}：{exc}")
                self.detail.emit(str(exc))
            finally:
                events.close()
        raise RuntimeError("所有指定來源均失敗，可切換來源或按重試。\n" + "\n".join(errors))

    def wait_for_parent(self):
        pid = self.options.parent_pid
        if pid <= 0:
            return
        try:
            parent = psutil.Process(pid)
            if self.options.parent_created and abs(parent.create_time() - self.options.parent_created) > 0.01:
                return
            self.stage.emit("驗證完成，等待主程式關閉...")
            parent.wait(timeout=120)
        except psutil.NoSuchProcess:
            pass
        except psutil.TimeoutExpired as exc:
            raise RuntimeError("主程式尚未關閉，請關閉主程式後按重試。") from exc

    def run(self):
        install_dir = Path(self.options.install_dir).resolve()
        while not self.isInterruptionRequested():
            with self.condition:
                revision, selection = self.revision, self.selection
            work = None
            keep_backup = False
            try:
                work = Path(tempfile.mkdtemp(prefix=".ro-update-", dir=install_dir))
                local_archive = getattr(self.options, "archive", "")
                if local_archive:
                    archive = Path(local_archive).resolve()
                    self.stage.emit("正在再次驗證本機更新包 SHA-256...")
                    verify_archive(archive, self.options.sha256,
                                   lambda: self.check(revision), self.progress.emit)
                else:
                    archive = work / "update.zip"
                    self.download(archive, revision, selection)
                self.stage.emit("正在檢查更新包...")
                staging = work / "staging"
                stage_archive(archive, staging, self.options.target)
                self.check(revision)
                with self.condition:
                    self.check(revision)
                    self.in_install = True
                self.installing.emit(True)
                if self.options.ready_file:
                    Path(self.options.ready_file).write_text("verified", encoding="ascii")
                self.wait_for_parent()
                self.stage.emit("正在備份並安裝更新...")
                keep_backup = True
                install_files(staging, install_dir, work / "backup",
                              lambda current, total: self.progress.emit(current * 100 // total))
                launch_args = [str(install_dir / self.options.target)]
                if getattr(self.options, "force_data_update", False):
                    launch_args.append("--complete-data-update")
                subprocess.Popen(launch_args, cwd=install_dir)
                keep_backup = False
                self.stage.emit("更新完成")
                self.done.emit()
                return
            except SourceChanged:
                continue
            except Cancelled:
                return
            except Exception as exc:
                self.failed.emit(str(exc) + (f"\n備份與紀錄保留於：{work}" if keep_backup else ""))
            finally:
                with self.condition:
                    self.in_install = False
                self.installing.emit(False)
                if work is not None and not keep_backup:
                    shutil.rmtree(work, ignore_errors=True)
            with self.condition:
                while revision == self.revision and not self.isInterruptionRequested():
                    self.condition.wait(timeout=0.2)


class UpdaterWindow(QWidget):
    def __init__(self, options, parent=None, worker_factory=UpdateWorker, close_on_done=True, start_worker=True):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(f"程式更新 {options.version}")
        self.setFixedSize(480, 210)
        self.label_stage = QLabel("準備下載...")
        self.sources = QComboBox()
        self.sources.addItem("自動（GitHub → 代理）")
        for index, url in enumerate(options.urls or []):
            self.sources.addItem("GitHub 官方" if urlsplit(url).hostname == "github.com"
                                 else f"代理 {index}：{urlsplit(url).hostname}")
        self.progress = QProgressBar()
        self.label_detail = QLabel("")
        self.retry = QPushButton("重試目前來源")
        if getattr(options, "archive", ""):
            self.sources.hide()
            self.retry.setText("重試驗證與安裝")
        for label in (self.label_stage, self.label_detail):
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            label.setMinimumWidth(0)
        layout = QVBoxLayout(self)
        for widget in (self.label_stage, self.sources, self.progress, self.label_detail, self.retry):
            layout.addWidget(widget)
        self.worker = worker_factory(options)
        self.worker.stage.connect(self.label_stage.setText)
        self.worker.detail.connect(self.label_detail.setText)
        self.worker.progress.connect(self.progress.setValue)
        self.worker.failed.connect(self.on_failed)
        self.worker.installing.connect(self.set_installing)
        if close_on_done:
            self.worker.done.connect(lambda: QTimer.singleShot(100, self.close))
        self.sources.activated.connect(self.worker.select_source)
        self.retry.clicked.connect(lambda: self.worker.select_source(self.sources.currentIndex()))
        if start_worker:
            self.worker.start()

    def set_installing(self, active):
        self.sources.setEnabled(not active and not getattr(self.worker, "prepared_package", None))
        self.retry.setEnabled(not active)

    def on_failed(self, message):
        local = getattr(self.worker.options, "archive", "") or getattr(self.worker, "prepared_package", None)
        self.label_stage.setText("驗證或安裝失敗，可重試" if local else "更新失敗，可切換來源或重試")
        self.label_detail.setText(message.replace("\n", " "))
        self.label_detail.setToolTip(message)
        self.progress.setValue(0)

    def closeEvent(self, event):
        if self.worker.isRunning():
            if self.worker.in_install:
                event.ignore()
                return
            self.worker.cancel()
            event.ignore()
            self.worker.finished.connect(self.close)
        else:
            event.accept()


def main():
    parser = argparse.ArgumentParser(description="獨立程式更新器（必須驗證 SHA-256）")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--url", dest="urls", action="append")
    source.add_argument("--archive", help="由主程式下載的本機更新 ZIP 完整路徑")
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--version", default="")
    parser.add_argument("--target", default="ItemSearchApp.exe")
    parser.add_argument("--install-dir", required=True)
    parser.add_argument("--parent-pid", type=int, default=0)
    parser.add_argument("--parent-created", type=float, default=0)
    parser.add_argument("--ready-file", default="")
    parser.add_argument("--force-data-update", action="store_true",
                        help="安裝後啟動一次線上資料補齊，不更改使用者設定")
    options = parser.parse_args()
    validate_options(options)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = UpdaterWindow(options)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
