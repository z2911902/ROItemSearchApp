"""GitHub content identities and durable, non-destructive data update requests."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys

import requests

PENDING_NAME = ".pending_data_updates.json"
USER_FILENAMES = ("USER_iteminfo_new.lua", "USER_EquipmentProperties.lua",
                  "USER_AttackTriggers.lua", "USER_SkillTriggers.lua")


def canonical_data_filename(name):
    return next((value for value in USER_FILENAMES if value.casefold() == name.casefold()), name)


def git_blob_sha(path):
    path = Path(path)
    with path.open("rb") as stream:
        digest = hashlib.sha1(f"blob {os.fstat(stream.fileno()).st_size}\0".encode("ascii"))
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch_github_blobs(owner="z2911902", repo="ROItemSearchApp", branch="main", *, session=None):
    from dotenv import load_dotenv
    for candidate in (Path.cwd() / ".env", Path(__file__).resolve().parent / ".env",
                      Path(sys.executable).resolve().parent / ".env"):
        if candidate.is_file():
            load_dotenv(candidate, override=False)
            break
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "ROItemSearchApp-Updater"}
    token = os.environ.get("GITHUB_PAT")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    client = session or requests.Session()
    try:
        response = client.get(
            f"https://api.github.com/repos/{owner}/{repo}/git/trees/{branch}",
            params={"recursive": "1"}, headers=headers, timeout=(4, 15),
        )
        response.raise_for_status()
        data = response.json()
        if data.get("truncated") or not isinstance(data.get("tree"), list):
            raise RuntimeError("GitHub 檔案雜湊清單不完整，請稍後重試。")
        blobs = {entry["path"]: entry["sha"] for entry in data["tree"]
                 if entry.get("type") == "blob" and entry.get("mode") in ("100644", "100755")}
        if not blobs or any(not re.fullmatch(r"[0-9a-f]{40}", sha) for sha in blobs.values()):
            raise RuntimeError("GitHub 檔案雜湊清單格式錯誤。")
        return blobs
    finally:
        if session is None:
            client.close()


def read_pending(data_folder):
    path = Path(data_folder) / PENDING_NAME
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or any(
        not isinstance(name, str) or name in ("", ".", "..") or "/" in name or "\\" in name
        or ":" in name or not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha)
        for name, sha in data.items()
    ):
        raise ValueError("待更新資料清單格式錯誤。")
    return {canonical_data_filename(name): sha for name, sha in data.items()}


def write_pending(data_folder, files):
    path = Path(data_folder) / PENDING_NAME
    if not files:
        path.unlink(missing_ok=True)
        return
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(files, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def queue_online_updates(data_folder, filenames, blobs):
    pending = read_pending(data_folder)
    for name in filenames:
        if "/" in name or "\\" in name or ":" in name or name in ("", ".", ".."):
            raise ValueError("無效的資料檔名")
        path = f"data/{name}"
        match = next(((key, sha) for key, sha in blobs.items() if key.casefold() == path.casefold()), None)
        if match is None:
            raise RuntimeError(f"GitHub 缺少檔案雜湊：{name}")
        name = canonical_data_filename(match[0].split("/")[-1])
        pending = {key: value for key, value in pending.items() if key.casefold() != name.casefold()}
        pending[name] = match[1]
    write_pending(data_folder, pending)
