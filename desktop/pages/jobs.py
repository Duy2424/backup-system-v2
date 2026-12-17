"""Tac vu: moi viec giao cho may tram - tien do truc tiep, may nhan / may chay, ket qua, huy."""
import json

from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QPlainTextEdit, QSplitter, QVBoxLayout

from desktop import fmt
from desktop.pages.base import Page
from desktop.widgets import Card, EmptyState, Table, button, confirm, hline, job_pill, kv_grid, label, progress, scroll


class JobsPage(Page):
    key = "jobs"
    title = "Tác vụ"
    subtitle = "Việc đã giao cho các máy trạm - tự cập nhật khi đang chạy"
    icon = "activity"
    refresh_ms = 2500

    def header_actions(self):
        return (button("Làm mới", "refresh", on_click=self.refresh),)

    def build(self):
        self.jobs, self.agents = [], []
        bar = QHBoxLayout()
        self.f_agent = QComboBox()
        self.f_agent.setMinimumWidth(220)
        self.f_agent.addItem("Tất cả máy", None)
        self.f_status = QComboBox()
        self.f_status.addItem("Mọi trạng thái", None)
        for k, (t, _k) in fmt.JOB_STATUS.items():
            self.f_status.addItem(t, k)
        for cb in (self.f_agent, self.f_status):
            cb.currentIndexChanged.connect(self._render)
        bar.addWidget(label("Máy", "muted"))
        bar.addWidget(self.f_agent)
        bar.addWidget(label("Trạng thái", "muted"))
        bar.addWidget(self.f_status)
        bar.addStretch(1)
        self.lay.addLayout(bar)

        split = QSplitter()
        split.setChildrenCollapsible(False)
        c = Card(None).set_flush()
        self.table = Table(["#", "Tác vụ", "Máy", "Trạng thái", "Tiến độ", "Tạo lúc", "Thời gian chạy", "Kết quả"], stretch=7)
        self.table.itemSelectionChanged.connect(self._detail)
        c.add(self.table, 1)
        self.empty = EmptyState("activity", "Chưa có tác vụ nào")
        self.empty.hide()
        c.add(self.empty)
        split.addWidget(c)
        self.detail = QFrame()
        self.detail.setObjectName("card")
        self.detail.setMinimumWidth(360)
        self.detail.setMaximumWidth(480)
        self.dl = QVBoxLayout(self.detail)
        self.dl.setContentsMargins(18, 16, 18, 16)
        split.addWidget(scroll(self.detail))
        split.setStretchFactor(0, 1)
        split.setSizes([860, 420])
        self.lay.addWidget(split, 1)
        self._detail()

    def open_with(self, select=None, **_):
        self._want = select

    def refresh(self):
        def ok(res):
            j, a = res
            self.jobs, self.agents = j.get("jobs") or [], a.get("agents") or []
            cur = self.f_agent.currentData()
            self.f_agent.blockSignals(True)
            self.f_agent.clear()
            self.f_agent.addItem("Tất cả máy", None)
            for ag in self.agents:
                self.f_agent.addItem(ag["name"], ag["id"])
            self.f_agent.setCurrentIndex(max(self.f_agent.findData(cur), 0))
            self.f_agent.blockSignals(False)
            self._render()
        self.load("list", lambda: (self.api.get("/api/ui/jobs", {"limit": 150}), self.api.get("/api/ui/agents")), ok,
                  quiet=True)

    def _render(self, *_):
        aid, st = self.f_agent.currentData(), self.f_status.currentData()
        rows = []
        for j in self.jobs:
            if aid is not None and aid not in (j.get("agent_id"), j.get("claimed_by")):
                continue
            if st and j["status"] != st:
                continue
            secs = fmt.seconds_between(j.get("started_at"), j.get("completed_at")) if j.get("started_at") else None
            pb = progress(j.get("progress") or 0, {"completed": "ok", "failed": "err"}.get(j["status"]))
            pb.setFixedWidth(110)
            rows.append((j["id"], [str(j["id"]), fmt.job_title(j), fmt.job_machine(j), job_pill(j["status"]), pb,
                                   (fmt.fmt_relative(j.get("created_at")), fmt.fmt_date(j.get("created_at"))),
                                   fmt.fmt_duration(secs) if secs is not None else "–",
                                   (j.get("message") or "", j.get("message"))]))
        self.table.fill(rows)
        has = bool(self.jobs)
        self.table.setVisible(has)
        self.empty.setVisible(not has)
        want = getattr(self, "_want", None)
        if want is not None and want in self.table._ids:
            self.table.selectRow(self.table._ids.index(want))
            self._want = None
        elif self.table.selected_id() is None and rows:
            self.table.selectRow(0)
        self._detail()
        active = any(j["status"] in ("pending", "running") for j in self.jobs)
        self._timer.setInterval(2500 if active else 8000)

    def _current(self):
        jid = self.table.selected_id()
        return next((j for j in self.jobs if j["id"] == jid), None)

    def _detail(self):
        j = self._current()
        sig = repr(j)
        if sig == getattr(self, "_sig", None):
            return
        self._sig = sig
        while self.dl.count():
            it = self.dl.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
            elif it.layout():
                it.layout().deleteLater()
        if not j:
            self.dl.addWidget(label("Chọn một tác vụ.", "muted"))
            self.dl.addStretch(1)
            return
        top = QHBoxLayout()
        top.addWidget(label(f"#{j['id']} {fmt.job_title(j)}", "h2"), 1)
        top.addWidget(job_pill(j["status"]))
        self.dl.addLayout(top)
        self.dl.addWidget(progress(j.get("progress") or 0, {"completed": "ok", "failed": "err"}.get(j["status"])))
        if j.get("message"):
            self.dl.addWidget(label(j["message"], wrap=True, select=True))
        secs = fmt.seconds_between(j.get("started_at"), j.get("completed_at")) if j.get("started_at") else None
        p = j.get("params") or {}
        pairs = [("Loại", fmt.JOB_TYPE.get(j["type"], j["type"])),
                 ("Giao cho", j.get("agent_name") or "Máy bất kỳ"),
                 ("Máy đã chạy", j.get("claimed_by_name") or "–"),
                 ("Tạo lúc", fmt.fmt_date(j.get("created_at"))), ("Bắt đầu", fmt.fmt_date(j.get("started_at"))),
                 ("Kết thúc", fmt.fmt_date(j.get("completed_at"))),
                 ("Thời gian chạy", fmt.fmt_duration(secs) if secs is not None else "–")]
        if p.get("components"):
            pairs.append(("Thành phần", ", ".join(map(fmt.comp_label, p["components"]))))
        if p.get("paths"):
            pairs.append(("Nguồn", "\n".join(p["paths"])))
        if p.get("dest"):
            pairs.append(("Nơi lưu", p["dest"]))
        if p.get("target_dir"):
            pairs.append(("Khôi phục vào", p["target_dir"]))
        if j.get("backup_id"):
            pairs.append(("Bản sao lưu", f"#{j['backup_id']}"))
        if j.get("cancel_requested") and j["status"] in ("pending", "running"):
            pairs.append(("Huỷ", "Đã yêu cầu huỷ - chờ máy trạm dừng"))
        self.dl.addWidget(kv_grid(pairs, 110))
        res = j.get("result")
        if res:
            self.dl.addWidget(hline())
            self.dl.addWidget(label("Kết quả chi tiết", "h3"))
            t = QPlainTextEdit()
            t.setObjectName("mono")
            t.setReadOnly(True)
            try:
                t.setPlainText(json.dumps(json.loads(res) if isinstance(res, str) else res, ensure_ascii=False, indent=2))
            except (TypeError, ValueError):
                t.setPlainText(str(res))
            t.setMinimumHeight(180)
            self.dl.addWidget(t)
        if j["status"] in ("pending", "running") and not j.get("cancel_requested"):
            self.dl.addWidget(button("Huỷ tác vụ", "stop", "danger", on_click=lambda: self.cancel(j)))
        if j.get("backup_id") and j["type"] == "backup" and j["status"] == "completed":
            self.dl.addWidget(button("Xem bản sao lưu", "archive", on_click=lambda: self.ctx.navigate("backups")))
        self.dl.addStretch(1)

    def cancel(self, j):
        if not confirm(self, "Huỷ tác vụ", f"Huỷ #{j['id']} {fmt.job_title(j)}?",
                       ["Tác vụ đang chờ: huỷ ngay", "Đang chạy: máy trạm dừng ở bước an toàn kế tiếp"], "Huỷ tác vụ",
                       danger=True):
            return
        self.act(lambda: self.api.post(f"/api/ui/jobs/{j['id']}/cancel"), lambda _r: self.refresh(),
                 ok_msg="Đã gửi yêu cầu huỷ")
