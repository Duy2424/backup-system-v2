"""
Chay goi API ngoai luong giao dien (QThreadPool) - giao dien khong bao gio dung hinh khi mang cham.
Ket qua tra ve luong giao dien qua signal; widget da dong thi bo qua ket qua (khong loi "C++ object deleted").
"""
import logging
import traceback

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from shiboken6 import isValid

log = logging.getLogger("desktop.tasks")
_pool = QThreadPool.globalInstance()
_pool.setMaxThreadCount(max(8, _pool.maxThreadCount()))
_alive = set()  # giu tham chieu toi khi signal da phat


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(object)


class _Job(QRunnable):
    def __init__(self, fn, sig):
        super().__init__()
        self.fn, self.sig = fn, sig
        self.setAutoDelete(True)

    def run(self):
        try:
            res = self.fn()
        except Exception as e:  # noqa: BLE001 - moi loi deu tra ve giao dien
            if not hasattr(e, "status"):
                log.error("Lỗi trong tác vụ nền: %s\n%s", e, traceback.format_exc())
            self._emit("failed", e)
        else:
            self._emit("done", res)

    def _emit(self, which, value):
        try:
            if isValid(self.sig):
                getattr(self.sig, which).emit(value)
        except RuntimeError:  # app dang thoat: noi nhan ket qua da bi huy giua chung
            pass


def run(fn, on_ok=None, on_err=None, owner=None):
    """fn chay o luong nen; on_ok(ket_qua) / on_err(loi) chay o luong giao dien.
    owner: widget so huu - neu da bi huy khi co ket qua thi khong goi callback."""
    sig = _Signals()
    _alive.add(sig)

    def _ok(res):
        _alive.discard(sig)
        if on_ok and (owner is None or isValid(owner)):
            on_ok(res)

    def _err(e):
        _alive.discard(sig)
        if owner is not None and not isValid(owner):
            return
        if on_err:
            on_err(e)
        else:
            log.warning("Tác vụ nền lỗi: %s", e)

    sig.done.connect(_ok)
    sig.failed.connect(_err)
    _pool.start(_Job(fn, sig))
    return sig
