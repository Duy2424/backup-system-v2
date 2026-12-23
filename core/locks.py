"""
Khoa cua kho. Cung luc thi hoac nhieu ben dung chung, hoac mot minh viec bao tri (prune).

Dung chung la moi viec doc hay them pack: dich vu API kho (giu khoa suot luc chay), sao luu, khoi phuc, khoi phuc thu va
kiem tra toan ven. Prune xoa va gom lai pack nen khong duoc chay khi con ben nao trong so nay.

File trong <kho>/locks/:
  shared-<ngau nhien>.lock  moi ben dang dung mot file
  prune.lock                khoa doc quyen

Ben nao cung tao khoa cua minh truoc roi moi tim khoa cua ben kia, nen hai tien trinh chay dua khong the cung lot qua.

Tien trinh bi giet thi de lai file khoa. Tren cung mot may Windows thi biet ngay: ben giu khoa mo file do suot, ma Windows
khong cho doi ten file dang mo. Con lai thi theo gio sua: khoa dang dung duoc lam moi moi phut, khoa de yen qua
STALE_SECONDS la cua tien trinh da chet.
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
from shared.text import file_error

log = logging.getLogger("core.locks")

WINDOWS = os.name == "nt"
SHARING_VIOLATION = 32  # ma loi Windows khi file dang mo o tien trinh khac
STALE_SECONDS = 15 * 60
REFRESH_SECONDS = 60
DYING_SECONDS = 2
EXCLUSIVE_NAME = "prune.lock"
SHARED_GLOB = "shared-*.lock"


def _is_stale(path):
    """Tien trinh giu khoa nay da chet chua. Khong chac thi coi nhu con song."""
    try:
        info = json.loads(path.read_bytes())
        if WINDOWS and info.get("open") and info.get("host") == socket.gethostname():
            os.rename(path, path)
            return True
    except (OSError, ValueError, AttributeError) as e:
        if getattr(e, "winerror", None) == SHARING_VIOLATION:
            return False
    try:
        return time.time() - path.stat().st_mtime > STALE_SECONDS
    except FileNotFoundError:
        return True
    except OSError:  # Windows: vua bi xoa nhung noi khac con mo (diet virus, SMB)
        return False


def _held(check):
    """Goi lai check() cho toi khi khoa duoc nha hoac het gio. Tien trinh vua bi dung con giu file khoa them mot nhip, va co
    khi trinh diet virus dang mo file do."""
    end = time.monotonic() + DYING_SECONDS
    while (found := check()) and time.monotonic() < end:
        time.sleep(0.05)
    return found


def _create(path, kind):
    """Tao file khoa va giu no mo. Tra ve so hieu file, dong lai la nha khoa."""
    info = json.dumps({"kind": kind, "pid": os.getpid(), "host": socket.gethostname(), "open": WINDOWS,
                       "time": time.strftime("%Y-%m-%dT%H:%M:%S")}).encode()
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(fd, info)
    except OSError:
        os.close(fd)
        raise
    return fd


def live_shared(root):
    d = Path(root) / "locks"
    return [p for p in d.glob(SHARED_GLOB) if not _is_stale(p)] if d.is_dir() else []


class RepoLock:
    """Context manager. exclusive=False la khoa dung chung, exclusive=True la khoa bao tri.

    best_effort (chi voi khoa dung chung): khong tao duoc file khoa thi van lam tiep, vd thu muc chia se chi cho doc."""

    def __init__(self, root, exclusive=False, best_effort=False):
        self.dir = Path(root) / "locks"
        self.exclusive = exclusive
        self.best_effort = best_effort and not exclusive
        self.path = None
        self._fd = None
        self._stop = threading.Event()
        self._thread = None

    # --- lay va nha khoa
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
                self._fd = _create(path, "prune")
                break
            except FileExistsError:
                if tries and not _held(lambda: not _is_stale(path)):
                    log.warning("Bỏ khoá dọn kho cũ của tiến trình đã dừng: %s", path)
                    self._unlink(path)
                    continue
                raise RepoError(f"Đang có tiến trình dọn kho khác ({path}). Nếu chắc chắn không có, xoá file này "
                                f"(hoặc chờ {STALE_SECONDS // 60} phút để khoá tự hết hạn)") from None
            except OSError as e:  # Windows: khoa cu da xoa nhung noi khac con mo (diet virus, SMB)
                if not tries:
                    raise RepoError(f"Không tạo được khoá {file_error(e, path)}") from None
                time.sleep(0.2)
        self.path = path
        users = _held(lambda: live_shared(self.dir.parent))  # da dat khoa cua minh, gio moi tim ben dang dung
        if users:
            self.release()
            raise RepoError(f"Kho đang được dùng ({len(users)} tiến trình: dịch vụ API kho, sao lưu, khôi phục hoặc "
                            f"kiểm tra đang chạy). Dừng dịch vụ API kho, chờ các tác vụ xong rồi chạy lại.")
        for p in self.dir.glob(SHARED_GLOB):  # rac cua tien trinh da chet
            if _is_stale(p):
                self._unlink(p)

    def _acquire_shared(self):
        path = self.dir / f"shared-{secrets.token_hex(8)}.lock"
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._fd = _create(path, "shared")
            self.path = path
        except OSError as e:
            if not self.best_effort:
                raise RepoError(f"Không tạo được khoá trong {file_error(e, self.dir)}") from None
            log.warning("Không tạo được khoá trong %s (%s) - tiếp tục không khoá", self.dir, e)
        ex = self.dir / EXCLUSIVE_NAME
        if _held(lambda: ex.exists() and not _is_stale(ex)):  # da dat khoa cua minh, gio moi tim prune dang chay
            self.release()
            raise RepoError("Kho đang được dọn (prune) - thử lại sau khi dọn xong")

    def release(self):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(5)
        if self.path is not None:
            os.close(self._fd)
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
