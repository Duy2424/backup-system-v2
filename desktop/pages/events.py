"""Canh bao & su kien: sao luu xong / loi, bat thuong, RPO doi mau, cloud... xac nhan Binh thuong / Su co."""
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QSplitter, QVBoxLayout

from desktop import fmt
from desktop.pages.base import Page
from desktop.widgets import Card, EmptyState, Pill, Table, button, hline, kv_grid, label, pill_cell, scroll


class EventsPage(Page):
    key = "events"
    title = "Cảnh báo & sự kiện"
    subtitle = "Xác nhận từng cảnh báo là Bình thường hoặc Sự cố - đồng bộ với nút trên Telegram"
    icon = "bell"
    refresh_ms = 8000

    def header_actions(self):
        return (button("Làm mới", "refresh", on_click=self.refresh),)

    def build(self):
        self.events = []
        bar = QHBoxLayout()
        self.only_open = QCheckBox("Chỉ cảnh báo chưa xác nhận")
        self.only_open.toggled.connect(self.refresh)
        bar.addWidget(self.only_open)
        bar.addStretch(1)
        self.count = label("", "subtle")
        bar.addWidget(self.count)
        self.lay.addLayout(bar)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        c = Card(None).set_flush()
        self.table = Table(["Thời gian", "Mức", "Loại", "Nội dung", "Xác nhận"], stretch=3)
        self.table.itemSelectionChanged.connect(self._detail)
        c.add(self.table, 1)
        self.empty = EmptyState("bell", "Không có sự kiện nào")
        self.empty.hide()
        c.add(self.empty)
        split.addWidget(c)
        self.detail = QFrame()
        self.detail.setObjectName("card")
        self.detail.setMinimumWidth(340)
        self.detail.setMaximumWidth(460)
        self.dl = QVBoxLayout(self.detail)
        self.dl.setContentsMargins(18, 16, 18, 16)
        split.addWidget(scroll(self.detail))
        split.setStretchFactor(0, 1)
        split.setSizes([880, 400])
        self.lay.addWidget(split, 1)
        self._detail()

    def open_with(self, select=None, **_):
        self._want = select
        if select is not None:
            self.only_open.setChecked(False)  # su kien da xac nhan cung phai hien de chon duoc

    def refresh(self):
        params = {"limit": 200}
        if self.only_open.isChecked():
            params["open"] = "1"
        self.load("list", lambda: self.api.get("/api/ui/events", params), self._loaded, quiet=True)

    def _loaded(self, d):
        self.events = d.get("events") or []
        rows = []
        for e in self.events:
            lvl, lk = fmt.EVENT_LEVEL.get(e.get("level"), (e.get("level"), ""))
            ack = fmt.ACK.get(e.get("ack")) if e.get("ack") else ("Chờ xác nhận" if e.get("level") in ("warn", "err") else "–")
            rows.append((e["id"], [(fmt.fmt_relative(e.get("created_at")), fmt.fmt_date(e.get("created_at"))),
                                   pill_cell(lvl, lk), fmt.EVENT_KIND.get(e.get("kind"), e.get("kind")),
                                   (e.get("title"), e.get("message")),
                                   pill_cell(ack, "warn") if ack == "Chờ xác nhận" else ack]))
        self.table.fill(rows)
        self.count.setText(f"{d.get('alerts_open') or 0} cảnh báo chưa xác nhận")
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.select_wanted(self.table)
        self._detail()

    def _current(self):
        eid = self.table.selected_id()
        return next((e for e in self.events if e["id"] == eid), None)

    def _detail(self):
        e = self._current()
        sig = repr(e)
        if sig == getattr(self, "_sig", None):
            return
        self._sig = sig
        while self.dl.count():
            it = self.dl.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
            elif it.layout():
                it.layout().deleteLater()
        if not e:
            self.dl.addWidget(label("Chọn một sự kiện.", "muted"))
            self.dl.addStretch(1)
            return
        lvl, lk = fmt.EVENT_LEVEL.get(e.get("level"), (e.get("level"), ""))
        top = QHBoxLayout()
        top.addWidget(label(e.get("title") or "", "h2"), 1)
        top.addWidget(Pill(lvl, lk))
        self.dl.addLayout(top)
        self.dl.addWidget(label(fmt.fmt_date(e.get("created_at")) + " · " + fmt.EVENT_KIND.get(e.get("kind"), e.get("kind") or ""),
                                "muted"))
        if e.get("message"):
            self.dl.addWidget(label(e["message"], wrap=True, select=True))
        pairs = [("Gửi Telegram", "Có" if e.get("telegram") else "Không")]
        if e.get("ack"):
            pairs += [("Xác nhận", fmt.ACK.get(e["ack"], e["ack"])), ("Bởi", e.get("ack_by")),
                      ("Lúc", fmt.fmt_date(e.get("ack_at")))]
        self.dl.addWidget(kv_grid(pairs, 110))
        if e.get("level") in ("warn", "err") and not e.get("ack"):
            self.dl.addWidget(hline())
            self.dl.addWidget(label("Đánh giá cảnh báo này", "h3"))
            row = QHBoxLayout()
            row.addWidget(button("Bình thường", "check", on_click=lambda: self.ack(e, "binh_thuong")))
            row.addWidget(button("Sự cố", "alert", "danger", on_click=lambda: self.ack(e, "su_co")))
            self.dl.addLayout(row)
        self.dl.addStretch(1)

    def ack(self, e, verdict):
        self.act(lambda: self.api.post(f"/api/ui/events/{e['id']}/ack", {"verdict": verdict}),
                 lambda _r: (self.refresh(), self.ctx.poll()), ok_msg=f"Đã xác nhận: {fmt.ACK[verdict]}")
