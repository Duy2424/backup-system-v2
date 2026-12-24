"""Tac vu: moi viec giao cho may tram, kem tien do, may nhan / may chay, ket qua va nut huy."""
import json
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPlainTextEdit

from desktop import fmt
from desktop.pages.base import Page
from desktop.widgets import (Card, EmptyState, ListDetail, Table, bar_cell, button, clear_layout, confirm, fill_combo,
                             hline, job_pill, job_pill_cell, kv_grid, label, progress)

AGENTS_EVERY = 30.0  # giay; danh sach may (cho o loc) it doi nen khong tai lai moi 2,5 giay


def _arrows(text):
    """Hai ky tu "->" bi ngat lam doi o cuoi dong."""
    return text.replace("->", "→")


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
        self.f_agent.currentIndexChanged.connect(self.refresh)  # server loc theo may, du 150 viec moi nhat cua may do
        self.f_status.currentIndexChanged.connect(self._render)
        self._agents_at = -1e9
        bar.addWidget(label("Máy", "muted"))
        bar.addWidget(self.f_agent)
        bar.addWidget(label("Trạng thái", "muted"))
        bar.addWidget(self.f_status)
        bar.addStretch(1)
        self.lay.addLayout(bar)

        c = Card(None).set_flush()
        self.table = Table(["#", "Tác vụ", "Máy", "Trạng thái", "Tiến độ", "Tạo lúc", "Thời gian chạy", "Kết quả"], stretch=7,
                           optional=(6, 5, 4, 7), min_stretch=230)
        self.table.itemSelectionChanged.connect(self._detail)
        c.add(self.table, 1)
        self.empty = EmptyState("activity", "Chưa có tác vụ nào")
        c.add(self.empty)
        split = ListDetail(c)
        self.detail, self.dl = split.card, split.body
        self.lay.addWidget(split, 1)
        self._detail()

    def open_with(self, select=None, **_):
        self._want = select

    def refresh(self, *_):
        aid = self.f_agent.currentData()
        need_agents = time.monotonic() - self._agents_at > AGENTS_EVERY

        def ok(res):
            j, a = res
            self.jobs = j.get("jobs") or []
            if a is not None:
                self._agents_at = time.monotonic()
                self.agents = a.get("agents") or []
                fill_combo(self.f_agent, [("Tất cả máy", None)] + [(ag["name"], ag["id"]) for ag in self.agents])
            self._render()

        def work():
            q = {"limit": 150, **({"agent_id": aid} if aid is not None else {})}
            return self.api.get("/api/ui/jobs", q), (self.api.get("/api/ui/agents") if need_agents else None)
        self.load("list", work, ok, quiet=True)

    def _render(self, *_):
        st = self.f_status.currentData()
        rows = []
        for j in self.jobs:  # server da loc theo may
            if st and j["status"] != st:
                continue
            secs = fmt.seconds_between(j.get("started_at"), j.get("completed_at")) if j.get("started_at") else None
            pb = bar_cell(j.get("progress") or 0, {"completed": "ok", "failed": "err"}.get(j["status"]))
            rows.append((j["id"], [str(j["id"]), fmt.job_title(j), fmt.job_machine(j), job_pill_cell(j["status"]), pb,
                                   (fmt.fmt_relative(j.get("created_at")), fmt.fmt_date(j.get("created_at"))),
                                   fmt.fmt_duration(secs) if secs is not None else "–",
                                   (j.get("message") or "", j.get("message"))]))
        self.table.fill(rows)
        self.table.setVisible(bool(rows))
        self.empty.hide()
        if not rows:
            self.empty.show_for(filtered=bool(st) or self.f_agent.currentData() is not None)
        self.select_wanted(self.table)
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
        clear_layout(self.dl)
        if not j:
            self.dl.addWidget(label("Chọn một tác vụ.", "muted"))
            self.dl.addStretch(1)
            return
        top = QHBoxLayout()
        top.addWidget(label(f"#{j['id']} {fmt.job_title(j)}", "h2", wrap=True), 1)
        top.addWidget(job_pill(j["status"]), 0, Qt.AlignTop)
        self.dl.addLayout(top)
        self.dl.addWidget(progress(j.get("progress") or 0, {"completed": "ok", "failed": "err"}.get(j["status"])))
        if j.get("message"):
            self.dl.addWidget(label(_arrows(j["message"]), wrap=True, select=True))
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
        if p.get("dest") or p.get("target"):
            pairs.append(("Nơi lưu", p.get("dest") or p["target"]))
        if p.get("target_dir"):
            pairs.append(("Khôi phục vào", p["target_dir"]))
        if j.get("backup_id"):
            pairs.append(("Bản sao lưu", f"#{j['backup_id']}"))
        if j.get("cancel_requested") and j["status"] in ("pending", "running"):
            pairs.append(("Huỷ", "Đã yêu cầu huỷ - chờ máy trạm dừng"))
        self.dl.addWidget(kv_grid(pairs, 110))
        if j.get("has_result"):
            self.dl.addWidget(hline())
            self.dl.addWidget(label("Kết quả chi tiết", "h3"))
            t = QPlainTextEdit()
            t.setObjectName("mono")
            t.setReadOnly(True)
            t.setPlaceholderText("Đang tải…")
            t.setMinimumHeight(180)
            self.dl.addWidget(t)
            self._load_result(j["id"], t, sig)
        if j["status"] in ("pending", "running") and not j.get("cancel_requested"):
            self.dl.addWidget(button("Huỷ tác vụ", "stop", "danger", on_click=lambda: self.cancel(j)))
        if j.get("backup_id") and j["type"] == "backup" and j["status"] == "completed":
            self.dl.addWidget(button("Xem bản sao lưu", "archive",
                                     on_click=lambda: self.ctx.navigate("backups", select=j["backup_id"])))
        if j["type"] == "backup" and j["status"] in ("failed", "cancelled"):
            row = QHBoxLayout()
            row.addWidget(button("Chạy lại", "refresh", on_click=lambda: self.retry(j, False)))
            if "BẤT THƯỜNG" in (j.get("message") or ""):
                row.addWidget(button("Bỏ qua cổng chặn lần này", "alert", "danger", on_click=lambda: self.retry(j, True)))
            row.addStretch(1)
            self.dl.addLayout(row)
        self.dl.addStretch(1)

    def _load_result(self, jid, box, sig):
        """Ket qua chi tiet khong nam trong danh sach, tai rieng cho viec dang mo."""
        def ok(r):
            if self._sig != sig:  # da mo viec khac, o nay khong con
                return
            res = r["job"].get("result") or ""
            try:
                res = json.dumps(json.loads(res), ensure_ascii=False, indent=2)
            except ValueError:
                pass
            box.setPlainText(_arrows(res))

        def err(_e):
            self._sig = None  # lan lam moi sau dung lai o nay va tai lai
        self.load("result", lambda: self.api.get(f"/api/ui/jobs/{jid}"), ok, err)

    def retry(self, j, force):
        if force and not confirm(
                self, "Bỏ qua cổng chặn bất thường", f"Chạy lại #{j['id']} và KHÔNG chặn lần này?",
                ["Chỉ làm khi đã kiểm tra: thay đổi hàng loạt là có chủ đích, không phải mã độc tống tiền",
                 "Bản sao lưu mới chứa đúng trạng thái hiện tại của file; các bản cũ vẫn còn nguyên",
                 "Việc bỏ qua được ghi vào Cảnh báo & sự kiện"], "Bỏ qua và sao lưu", danger=True):
            return
        self.act(lambda: self.api.post(f"/api/ui/jobs/{j['id']}/retry", {"force": force}), lambda _r: self.refresh(),
                 ok_msg="Đã tạo tác vụ sao lưu mới")

    def cancel(self, j):
        what = ("Máy trạm chưa nhận việc: tác vụ được huỷ ngay" if j["status"] == "pending"
                else "Tác vụ đang chạy: máy trạm dừng ở bước an toàn kế tiếp")
        if not confirm(self, "Huỷ tác vụ", f"Huỷ #{j['id']} {fmt.job_title(j)}?", [what], "Huỷ tác vụ", danger=True,
                       cancel_label="Không huỷ"):
            return
        self.act(lambda: self.api.post(f"/api/ui/jobs/{j['id']}/cancel"), lambda _r: self.refresh(),
                 ok_msg="Đã gửi yêu cầu huỷ")
