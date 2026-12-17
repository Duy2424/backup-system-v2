"""Khung chung cua moi man hinh: tieu de, tu lam moi khi dang hien, goi API nen khong chong cheo."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QVBoxLayout, QWidget

from desktop import tasks
from desktop.widgets import PageHeader, scroll, toast


class Page(QWidget):
    key = ""
    title = ""
    subtitle = ""
    icon = "info"
    admin_only = False
    refresh_ms = 0          # tu lam moi khi man hinh dang hien (0 = khong)
    scrollable = False      # trang dang form dai -> cuon

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._inflight = set()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        inner = QWidget()
        inner.setObjectName("content")
        self.lay = QVBoxLayout(inner)
        self.lay.setContentsMargins(28, 22, 28, 22)
        self.lay.setSpacing(16)
        self.header = PageHeader(self.title, self.subtitle, self.header_actions())
        self.lay.addWidget(self.header)
        outer.addWidget(scroll(inner) if self.scrollable else inner)
        self._timer = QTimer(self, timeout=self._tick)
        self.build()

    @property
    def api(self):
        return self.ctx.api

    # --- de lop con viet lai
    def header_actions(self):
        return ()

    def build(self):
        pass

    def refresh(self):
        pass

    def open_with(self, **kw):
        """Mo trang kem tham so (vd chon san may) tu trang khac."""

    def on_overview(self, data):
        """Du lieu tong quan moi (cua so chinh lay dinh ky)."""

    # --- vong doi
    def activate(self):
        self.refresh()
        if self.refresh_ms:
            self._timer.start(self.refresh_ms)

    def deactivate(self):
        self._timer.stop()

    def _tick(self):
        if self.isVisible():
            self.refresh()

    def load(self, key, fn, on_ok, on_err=None, quiet=False):
        """Goi API nen; cung `key` dang chay thi bo qua (khong chong yeu cau khi mang cham)."""
        if key in self._inflight:
            return
        self._inflight.add(key)

        def ok(res):
            self._inflight.discard(key)
            on_ok(res)

        def err(e):
            self._inflight.discard(key)
            if on_err:
                on_err(e)
            elif not quiet and getattr(e, "status", None) != 401:
                toast(str(e), "err")
        tasks.run(fn, ok, err, owner=self)

    def act(self, fn, on_ok=None, button=None, busy_text="Đang xử lý…", ok_msg=None, on_err=None):
        """Thao tac nguoi dung (bam nut): khoa nut, bao loi bang thong bao noi, xong thi lam moi."""
        from desktop.widgets import set_busy
        if button is not None:
            set_busy(button, True, busy_text)

        def ok(res):
            if button is not None:
                set_busy(button, False)
            if ok_msg:
                toast(ok_msg(res) if callable(ok_msg) else ok_msg, "ok")
            if on_ok:
                on_ok(res)

        def err(e):
            if button is not None:
                set_busy(button, False)
            if on_err:
                on_err(e)
            elif getattr(e, "status", None) != 401:
                toast(str(e), "err")
        tasks.run(fn, ok, err, owner=self)
