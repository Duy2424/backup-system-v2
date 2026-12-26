"""Khung chung cua moi man hinh (tieu de, tu lam moi khi dang hien, goi API nen khong chong cheo) va cua hop thoai nhap
lieu."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from desktop import fmt, tasks
from desktop.widgets import Dialog, PageHeader, button, scroll, set_busy, toast


class FormDialog(Dialog):
    """Hop thoai nhap lieu. Server nhan xong moi dong, loi thi bao va giu nguyen nhung gi da nhap."""
    sending = False

    def reject(self):
        """Huỷ, Esc hay nut X. Yeu cau da gui thi dong hop khong rut lai duoc, nen luc do khong cho dong: nguoi dung se
        tuong da huy trong khi may tram van khoi phuc."""
        if self.sending:
            return toast("Đã gửi yêu cầu, đang chờ server trả lời", "info")
        super().reject()

    def add_foot(self, lay, *actions, default=None):
        """Hang nut cuoi: Huỷ, roi cac nut hanh dong. Enter bam nut `default`, khong truyen thi la nut cuoi."""
        lay.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        for b in (button("Huỷ", on_click=self.reject), *actions):
            row.addWidget(b)
        (default or actions[-1]).setDefault(True)
        lay.addLayout(row)

    def submit(self, btn, fn, keep=None, busy_text="Đang xử lý…"):
        """Goi API nen, khoa nut trong luc cho. keep la ten cac truong cua ket qua can giu cho noi mo hop thoai, luu
        thanh thuoc tinh cung ten, vd "job" thanh self.job."""
        if self.sending:  # hop co 2 nut gui (Chạy thử / Khôi phục), moi luc mot yeu cau
            return
        self.sending = True
        set_busy(btn, True, busy_text)

        def ok(res):
            self.sending = False
            if keep:
                setattr(self, keep, res.get(keep))
            self.accept()

        def err(e):
            self.sending = False
            set_busy(btn, False)
            toast(str(e), "err")
        tasks.run(fn, ok, err, owner=self)


class Page(QWidget):
    key = ""
    title = ""
    subtitle = ""
    icon = "info"
    admin_only = False
    refresh_ms = 0          # tu lam moi khi man hinh dang hien, 0 la khong
    scrollable = False      # True cho trang dang form dai, de cuon duoc
    toast_lift = 0          # trang co hang nut o cuoi thi thong bao nam cao len chung nay, khong de len nut

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._inflight = set()
        self._queued = {}
        self._missed = set()    # cac lan tai hong vi mat mang, chua tai lai duoc
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        inner = QWidget()
        inner.setObjectName("content")
        self.lay = QVBoxLayout(inner)
        self.lay.setContentsMargins(28, 22, 28, 22)
        self.lay.setSpacing(16)
        self.header = PageHeader(self.title, self.subtitle, self.header_actions())
        self.lay.addWidget(self.header)
        self.area = scroll(inner) if self.scrollable else None
        outer.addWidget(self.area or inner)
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
        """Mo trang kem tham so tu trang khac, vd chon san may."""

    def select_wanted(self, table, attr="_want"):
        """Sau khi tai, chon dong ma trang khac yeu cau (open_with(select=id)). Dong do chua co trong bang thi giu yeu
        cau cho lan tai sau. Khong co yeu cau ma bang chua chon gi thi chon dong dau."""
        want = getattr(self, attr, None)
        if want is not None and want in table._ids:
            row = table._ids.index(want)
            table.selectRow(row)
            table.scrollToItem(table.item(row, 0))
            setattr(self, attr, None)
        elif table.selected_id() is None and table.rowCount():
            table.selectRow(0)

    def on_overview(self, data):
        """Co du lieu tong quan moi, cua so chinh lay dinh ky."""

    # --- vong doi
    def back_online(self):
        """Co mang tro lai thi tai lai phan bi hong. Trang khong tu lam moi, vd Sao luu ngay, can cho nay de khong bi
        trong mai."""
        if self._missed:
            self.refresh()

    def activate(self):
        self.refresh()
        if self.refresh_ms:
            self._timer.start(self.refresh_ms)

    def deactivate(self):
        self._timer.stop()

    def _tick(self):
        if self.isVisible():
            self._ticking = True
            try:
                self.refresh()
            finally:
                self._ticking = False

    def load(self, key, fn, on_ok, on_err=None, quiet=False):
        """Goi API nen. Cung `key` dang chay thi lam moi dinh ky duoc bo qua, de mang cham khong chong yeu cau. Con
        nguoi dung vua doi bo loc thi xep hang, chay ngay khi yeu cau truoc xong."""
        if key in self._inflight:
            if not getattr(self, "_ticking", False):
                self._queued[key] = (fn, on_ok, on_err, quiet)
            return
        self._inflight.add(key)

        def done():
            self._inflight.discard(key)
            nxt = self._queued.pop(key, None)
            if nxt:
                self.load(key, *nxt)

        def ok(res):
            self._missed.discard(key)
            try:
                on_ok(res)
            finally:
                done()

        def err(e):
            if getattr(e, "status", None) == 0:
                self._missed.add(key)
            try:
                if on_err:
                    on_err(e)
                elif not quiet and getattr(e, "status", None) != 401 and not self._offline(e):
                    toast(str(e), "err")
            finally:
                done()
        tasks.run(fn, ok, err, owner=self)

    def _offline(self, e):
        """Loi mang (status 0) khi cua so chinh da biet mat ket noi. Thanh trang thai dang bao roi nen lam moi dinh ky
        khong hien them thong bao loi moi vai giay."""
        return getattr(e, "status", None) == 0 and getattr(self.ctx, "_online", None) is False

    def act(self, fn, on_ok=None, button=None, busy_text="Đang xử lý…", ok_msg=None, on_err=None):
        """Thao tac nguoi dung bam nut: khoa nut trong luc cho, loi thi hien thong bao."""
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

    def job_dialog(self, dlg):
        """Mo hop thoai giao viec cho may tram. Server nhan viec (dlg.job) thi bao va sang trang Tac vu."""
        if dlg.exec() and dlg.job:
            j = dlg.job
            toast(f"Đã tạo tác vụ #{j['id']}: {fmt.job_title(j)} trên {fmt.job_machine(j)}")
            self.show_job(j)

    def show_job(self, j):
        """Sang trang Tac vu xem viec vua giao. Server tra loi cham ma nguoi dung da tu sang trang khac thi de yen."""
        if self.isVisible():
            self.ctx.navigate("jobs", select=j["id"])
