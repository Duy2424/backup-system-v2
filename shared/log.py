"""Ghi log ra console va file xoay vong trong work/logs/."""
import contextlib
import logging
import os
import queue
import sys
import threading
from logging.handlers import RotatingFileHandler

from shared.startup import vietnamese_console
from shared.text import os_reason

_FMT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"


class Screen(logging.Handler):
    """In log ra cua so dong lenh bang mot luong rieng.

    Bam chuot vao cua so PowerShell thi Windows giu moi lenh ghi ra do toi khi bo chon. Ghi thang thi luong dang ghi log dung
    lai ma van giu khoa cua logging, cac luong khac dung theo, may khac goi toi deu het gio."""

    def __init__(self, stream):
        super().__init__()
        self.stream, self.lines = stream, queue.Queue(10_000)
        threading.Thread(target=self._print, name="log-screen", daemon=True).start()

    def emit(self, record):
        try:
            self.lines.put_nowait(self.format(record))
        except queue.Full:  # cua so bi giu qua lau, dong nay chi con trong file log
            pass
        except Exception:  # noqa: BLE001 - dong log viet sai khong duoc lam hong viec dang chay
            self.handleError(record)

    def _print(self):
        while True:
            line = self.lines.get()
            with contextlib.suppress(OSError, ValueError):  # cua so da dong
                self.stream.write(line + "\n")
                self.stream.flush()
            self.lines.task_done()

    def flush(self):
        """logging goi luc thoat, de in not may dong cuoi. Cua so dang bi giu thi thoi, khong cho mai."""
        with self.lines.all_tasks_done:
            self.lines.all_tasks_done.wait_for(lambda: not self.lines.unfinished_tasks, 2)


def setup_logging(name, logs_dir=None, level=logging.INFO):
    """Goi mot lan luc khoi dong server / agent. Tra ve logger goc cua ung dung."""
    vietnamese_console()
    root = logging.getLogger()
    root.setLevel(level)
    if not any(getattr(h, "_backup_system", False) for h in root.handlers):
        console = Screen(sys.stdout)
        console.setFormatter(logging.Formatter(_FMT, "%H:%M:%S"))
        console._backup_system = True
        root.addHandler(console)
        if logs_dir:
            try:
                os.makedirs(logs_dir, exist_ok=True)
                fh = RotatingFileHandler(os.path.join(logs_dir, f"{name}.log"),
                                         maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8",
                                         errors="backslashreplace")  # gap ten file la van ghi duoc dong log
            except OSError as e:  # cai chay nen xong thi thu muc da khoa quyen, ma nguoi dung bam start_*.bat
                sys.exit(f"Không ghi được vào {logs_dir} ({os_reason(e)}). Hãy chạy bằng quyền Administrator. Nếu {name} đã "
                         "được cài chạy nền thì không cần chạy tay nữa.")
            fh.setFormatter(logging.Formatter(_FMT))
            fh._backup_system = True
            root.addHandler(fh)
    # App hoi lien tuc, bo log tung yeu cau cua werkzeug / waitress
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    log_crashes()
    return logging.getLogger(name)


def log_crashes():
    """Loi khong ai bat thi ghi ra file log, ke ca loi trong luong nen. Tac vu SYSTEM va app quan tri chay khong co cua so
    dong lenh, chi in ra man hinh thi mat dau."""
    def write(kind, error, trace):
        if not issubclass(kind, (KeyboardInterrupt, SystemExit)):
            logging.getLogger("crash").critical("Lỗi chưa được xử lý", exc_info=(kind, error, trace))
    sys.excepthook = write
    threading.excepthook = lambda a: write(a.exc_type, a.exc_value, a.exc_traceback)
