# recompile_service.py
from pathlib import Path
from build_v3 import CATALOG_FILE, bundled_catalog
from git_data_updates import fetch_github_blobs, git_blob_sha

from concurrent.futures import ThreadPoolExecutor, as_completed
from PySide6.QtCore import QObject, QThread, Signal, Slot
class RecompileWorker(QObject):
    finished = Signal(list)          # [(filename, default_checked), ...]
    error = Signal(str)
    progress = Signal(int, int)      # done, total

    def __init__(self, data_folder: str, items: list, owner: str, repo: str, branch: str, parent=None):
        super().__init__(parent)
        self.data_folder = data_folder
        self.items = items
        self.owner = owner
        self.repo = repo
        self.branch = branch
        self._abort = False
        self.remote_blobs = {}

    def abort(self):
        self._abort = True

    @Slot()
    def run(self):
        try:
            files = self._build_files_to_delete()
            self.finished.emit(files)
        except Exception as e:
            self.error.emit(str(e))

    def _build_files_to_delete(self):
        self.remote_blobs = fetch_github_blobs(self.owner, self.repo, self.branch)
        total = len(self.items)
        out = [None] * total
        done = 0

        def check_one(idx: int, filename: str, github_path: str):
            if self._abort:
                return idx, (filename, False)

            local_path = Path(self.data_folder, filename)
            remote_sha = self.remote_blobs.get(github_path)
            if filename == CATALOG_FILE:
                # A mirror may still be serving the release before the catalog was published.
                if remote_sha is None:
                    return idx, (filename, False)
                if not local_path.is_file():
                    local_path = bundled_catalog()
            if remote_sha is None:
                raise RuntimeError(f"GitHub 缺少檔案雜湊：{github_path}")
            default_checked = not local_path.is_file() or git_blob_sha(local_path) != remote_sha
            return idx, (filename, default_checked)

        max_workers = min(6, max(1, total))

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [
                executor.submit(check_one, idx, filename, github_path)
                for idx, (filename, github_path) in enumerate(self.items)
            ]

            for future in as_completed(futures):
                if self._abort:
                    executor.shutdown(wait=False, cancel_futures=True)
                    return []

                idx, result = future.result()
                out[idx] = result
                done += 1
                self.progress.emit(done, total)

        return out


def find_outdated_data_files(*, data_folder: str, items: list, owner: str,
                             repo: str, branch: str = "main") -> list:
    """Use the update dialog's Blob SHA comparison for changed or missing files."""
    worker = RecompileWorker(data_folder, items, owner, repo, branch)
    return worker._build_files_to_delete()


class RecompileService(QObject):
    """
    可重用的非同步服務：
    - start() 之後會在背景抓 GitHub 資訊
    - 完成 emit finished(list)
    - 出錯 emit error(str)
    - 進度 emit progress(done, total)
    """
    finished = Signal(list)
    error = Signal(str)
    progress = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread: QThread | None = None
        self._worker: RecompileWorker | None = None

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    def cancel(self):
        if self._worker is not None:
            self._worker.abort()

    def start(self, *, data_folder: str, items: list, owner: str, repo: str, branch: str = "main"):
        if self.is_running():
            return  # 或 raise，隨你

        self._thread = QThread()
        self._worker = RecompileWorker(data_folder, items, owner, repo, branch)
        self._worker.moveToThread(self._thread)

        # pipe signals
        self._worker.progress.connect(self.progress)
        self._worker.finished.connect(self._receive_files)
        self._worker.error.connect(self.error)

        # cleanup
        self._worker.finished.connect(self._cleanup)
        self._worker.error.connect(self._cleanup)

        self._thread.started.connect(self._worker.run)
        self._thread.start()

    @Slot(list)
    def _receive_files(self, files):
        self.remote_blobs = dict(self._worker.remote_blobs)
        self.finished.emit(files)

    @Slot()
    def _cleanup(self):
        # 這個 slot 會在主執行緒被呼叫
        if self._thread is not None:
            self._thread.quit()
            self._thread.wait()

        if self._worker is not None:
            self._worker.deleteLater()
        if self._thread is not None:
            self._thread.deleteLater()

        self._worker = None
        self._thread = None
