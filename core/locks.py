"""
Repository locks: any number of shared users OR one exclusive maintenance task (prune), never both.

Shared users are everything that reads or adds packs: the kho API server (for its whole lifetime), backups, restores,
restore tests and integrity checks. Prune deletes and repacks packs, so it must not run under any of them.

Files in <repo>/locks/:
  shared-<random>.lock  one per active user
  prune.lock            exclusive (name kept from earlier versions)

Both sides announce themselves first and look for the other side second, so two racing processes cannot both
proceed. Live locks are refreshed every minute; a lock untouched for STALE_SECONDS belongs to a dead process
and is ignored.
"""
import json
import logging
import os
import secrets
import socket
import threading
import time
from pathlib import Path

from core.errors import RepoError

log = logging.getLogger("core.locks")

STALE_SECONDS = 15 * 60
REFRESH_SECONDS = 60
EXCLUSIVE_NAME = "prune.lock"
SHARED_GLOB = "shared-*.lock"


def _is_stale(path, now=None):
    try:
        return (now or time.time()) - path.stat().st_mtime > STALE_SECONDS
    except FileNotFoundError:
        return True
    except OSError:  # Windows: just deleted by its owner but still open elsewhere (antivirus, SMB) - treat as live
        return False


def _info(kind):
    return json.dumps({"kind": kind, "pid": os.getpid(), "host": socket.gethostname(),
                       "time": time.strftime("%Y-%m-%dT%H:%M:%S")}).encode()


def live_shared(root):
    d = Path(root) / "locks"
    return [p for p in d.glob(SHARED_GLOB) if not _is_stale(p)] if d.is_dir() else []


class RepoLock:
    """Context manager. exclusive=False: shared lock; exclusive=True: maintenance lock.
    best_effort (shared only): if the lock file cannot be created (read-only share, ACL), carry on without it."""

    def __init__(self, root, exclusive=False, best_effort=False):
        self.dir = Path(root) / "locks"
        self.exclusive = exclusive
        self.best_effort = best_effort and not exclusive
        self.path = None
        self._stop = threading.Event()
        self._thread = None

    # --- acquire / release
    def acquire(self):
        if self.exclusive:
            self._acquire_exclusive()
        else:
            self._acquire_shared()
        self._thread = threading.Thread(target=self._refresh, name="repo-lock-refresh", daemon=True)
        self._thread.start()
        return self

    def _acquire_exclusive(self):
        path, tries = self.dir / EXCLUSIVE_NAME, 5
        while True:
            tries -= 1
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                if tries and _is_stale(path):
                    log.warning("Bỏ khoá dọn kho cũ của tiến trình đã dừng: %s", path)
                    self._unlink(path)
                    continue
                raise RepoError(f"Đang có tiến trình dọn kho khác ({path}). Nếu chắc chắn không có, xoá file này "
                                f"(hoặc chờ {STALE_SECONDS // 60} phút để khoá tự hết hạn)") from None
            except OSError as e:  # Windows: previous lock deleted but still open elsewhere (antivirus, SMB)
                if not tries:
                    raise RepoError(f"Không tạo được khoá {path}: {e}") from None
                time.sleep(0.2)
        with os.fdopen(fd, "wb") as f:
            f.write(_info("prune"))
        self.path = path
        users = live_shared(self.dir.parent)  # announced first, now look for users
        if users:
            self.release()
            raise RepoError(f"Kho đang được dùng ({len(users)} tiến trình: dịch vụ API kho, sao lưu, khôi phục hoặc "
                            f"kiểm tra đang chạy). Dừng dịch vụ API kho, chờ các tác vụ xong rồi chạy lại.")
        for p in self.dir.glob(SHARED_GLOB):  # leftovers of crashed processes
            if _is_stale(p):
                self._unlink(p)

    def _acquire_shared(self):
        path = self.dir / f"shared-{secrets.token_hex(8)}.lock"
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_info("shared"))
            self.path = path
        except OSError as e:
            if not self.best_effort:
                raise RepoError(f"Không tạo được khoá trong {self.dir}: {e}") from None
            log.warning("Không tạo được khoá trong %s (%s) - tiếp tục không khoá", self.dir, e)
        ex = self.dir / EXCLUSIVE_NAME
        if ex.exists() and not _is_stale(ex):  # announced first, now look for a running prune
            self.release()
            raise RepoError("Kho đang được dọn (prune) - thử lại sau khi dọn xong")

    def release(self):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(5)
        if self.path is not None:
            self._unlink(self.path)
            self.path = None

    def _refresh(self):
        while not self._stop.wait(REFRESH_SECONDS):
            p = self.path
            if p is None:
                return
            try:
                os.utime(p)
            except OSError:
                pass

    @staticmethod
    def _unlink(p):
        try:
            os.chmod(p, 0o600)
            os.remove(p)
        except FileNotFoundError:
            pass
        except OSError as e:
            log.warning("Không xoá được khoá %s: %s", p, e)

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
