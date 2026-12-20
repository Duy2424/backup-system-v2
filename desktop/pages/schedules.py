"""Lich tu dong: sao luu / khoi phuc thu dinh ky, gan voi tung may."""
from PySide6.QtCore import QTime
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFormLayout, QGridLayout, QHBoxLayout,
                               QLineEdit, QListWidget, QRadioButton, QSpinBox, QTimeEdit, QVBoxLayout, QWidget)

from desktop import fmt, tasks
from desktop.pages.base import Page
from desktop.picker import pick_remote
from desktop.widgets import (Card, EmptyState, Pill, Table, ask_text, button, confirm, fit_to_screen, label, set_busy,
                             toast)


class ScheduleDialog(QDialog):
    def __init__(self, parent, api, agents):
        super().__init__(parent)
        self.api, self.agents = api, [a for a in agents if not a.get("disabled")]
        self.created = None
        self.setWindowTitle("Tạo lịch tự động")
        fit_to_screen(self, 720, 720)  # 720 dong cao hon ca vung lam viec cua laptop zoom 150% (672)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.addWidget(label("Lịch tự động", "h1"))
        f = QFormLayout()
        f.setVerticalSpacing(10)
        self.name = QLineEdit()
        self.name.setPlaceholderText("vd Sao lưu kế toán hằng đêm")
        f.addRow("Tên lịch", self.name)
        self.agent = QComboBox()
        if len(self.agents) != 1:
            self.agent.addItem("Máy bất kỳ (máy nào nhận trước)", None)
        for a in self.agents:
            self.agent.addItem(a["name"], a["id"])
        if len(self.agents) > 1:
            self.agent.setCurrentIndex(1)
        f.addRow("Máy", self.agent)
        self.jt = QComboBox()
        self.jt.addItem("Sao lưu", "backup")
        self.jt.addItem("Khôi phục thử (kiểm chứng bản mới nhất khôi phục được)", "verify")
        f.addRow("Việc", self.jt)
        freq = QHBoxLayout()
        self.stype = QComboBox()
        for k, t in (("daily", "Hằng ngày"), ("weekly", "Hằng tuần"), ("hourly", "Mỗi N giờ")):
            self.stype.addItem(t, k)
        freq.addWidget(self.stype)
        self.hours = QSpinBox()
        self.hours.setRange(1, 720)
        self.hours.setValue(6)
        self.hours.setSuffix(" giờ")
        freq.addWidget(self.hours)
        self.dow = QComboBox()
        self.dow.addItems(fmt.DAYS)
        freq.addWidget(self.dow)
        self.tod = QTimeEdit(QTime(2, 0))
        self.tod.setDisplayFormat("HH:mm")
        freq.addWidget(label("lúc", "muted"))
        freq.addWidget(self.tod)
        freq.addStretch(1)
        fw = QWidget()
        fw.setLayout(freq)
        f.addRow("Tần suất", fw)
        v.addLayout(f)

        self.backup_box = QWidget()
        bl = QVBoxLayout(self.backup_box)
        bl.setContentsMargins(0, 8, 0, 0)
        bl.addWidget(label("Thành phần", "h3"))
        grid = QGridLayout()
        self.checks = {}
        for i, (c, (lab, desc, _g)) in enumerate(fmt.COMPONENTS.items()):
            cb = QCheckBox(lab)
            cb.setToolTip(desc)
            cb.setChecked(c in ("files", "ipv4", "firewall", "hosts"))
            cb.toggled.connect(self._update)
            self.checks[c] = cb
            grid.addWidget(cb, i // 4, i % 4)
        bl.addLayout(grid)
        self.files_box = QWidget()
        fl = QVBoxLayout(self.files_box)
        fl.setContentsMargins(0, 6, 0, 0)
        self.st_kho = QRadioButton("Dữ liệu vào kho tập trung (mã hoá, khử trùng lặp)")
        self.st_copy = QRadioButton("Chép nguyên file ra thư mục khác")
        g = QButtonGroup(self)
        g.addButton(self.st_kho)
        g.addButton(self.st_copy)
        self.st_kho.setChecked(True)
        for b in (self.st_kho, self.st_copy):
            b.toggled.connect(self._update)
            fl.addWidget(b)
        fl.addWidget(label("Thư mục nguồn trên máy đã chọn", "muted"))  # truoc day: o trang khong ghi gi
        sr = QHBoxLayout()
        self.sources = QListWidget()
        self.sources.setObjectName("plainList")
        self.sources.setMaximumHeight(100)
        sr.addWidget(self.sources, 1)
        sb = QVBoxLayout()
        sb.addWidget(button("Chọn trên máy…", "folder", on_click=self._add_remote))
        sb.addWidget(button("Nhập đường dẫn…", "edit", on_click=self._add_typed))
        sb.addWidget(button("Bỏ", "x", "ghost", on_click=lambda: [self.sources.takeItem(self.sources.row(i))
                                                                  for i in self.sources.selectedItems()]))
        sr.addLayout(sb)
        fl.addLayout(sr)
        self.copy_box = QWidget()
        cl = QHBoxLayout(self.copy_box)
        cl.setContentsMargins(0, 0, 0, 0)
        self.dest = QLineEdit()
        self.dest.setPlaceholderText("Nơi lưu, vd \\\\nas\\backup\\ketoan")
        cl.addWidget(self.dest, 1)
        self.mode = QComboBox()
        self.mode.addItem("Thay thế bản cũ", "replace")
        self.mode.addItem("Lưu bản mới", "new")
        cl.addWidget(self.mode)
        fl.addWidget(self.copy_box)
        bl.addWidget(self.files_box)
        v.addWidget(self.backup_box)
        v.addStretch(1)

        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(button("Huỷ", on_click=self.reject))
        self.ok = button("Tạo lịch", "check", "primary", on_click=self._save)
        foot.addWidget(self.ok)
        v.addLayout(foot)
        for w in (self.stype, self.jt):
            w.currentIndexChanged.connect(self._update)
        self._update()

    def _agent(self):
        return next((a for a in self.agents if a["id"] == self.agent.currentData()), None)

    def _update(self, *_):
        st = self.stype.currentData()
        self.hours.setVisible(st == "hourly")
        self.dow.setVisible(st == "weekly")
        self.tod.setVisible(st != "hourly")
        backup = self.jt.currentData() == "backup"
        self.backup_box.setVisible(backup)
        self.files_box.setVisible(backup and self.checks["files"].isChecked())
        self.copy_box.setVisible(self.st_copy.isChecked())

    def _paths(self):
        return [self.sources.item(i).text() for i in range(self.sources.count())]

    def _add_remote(self):
        a = self._agent()
        if not a or not a.get("connected"):
            return toast("Chọn một máy đang trực tuyến để duyệt, hoặc nhập đường dẫn", "info")
        p = pick_remote(self, self.api, a["id"], a["name"], "Chọn thư mục nguồn")
        if p and p not in self._paths():
            self.sources.addItem(p)

    def _add_typed(self):
        p = ask_text(self, "Thêm thư mục nguồn", "Đường dẫn đầy đủ trên máy trạm:", "", "vd D:\\KeToan")
        if p and p not in self._paths():
            self.sources.addItem(p)

    def _save(self):
        body = {"name": self.name.text().strip(), "schedule_type": self.stype.currentData(),
                "interval_hours": self.hours.value(), "time_of_day": self.tod.time().toString("HH:mm"),
                "day_of_week": self.dow.currentIndex(), "job_type": self.jt.currentData(),
                "agent_id": self.agent.currentData()}
        if body["job_type"] == "backup":
            body["components"] = [c for c, cb in self.checks.items() if cb.isChecked()]
            if "files" in body["components"]:
                body["paths"] = self._paths()
                if self.st_copy.isChecked():
                    body.update(dest=self.dest.text().strip(), copy_mode=self.mode.currentData())
                else:
                    body["storage"] = "kho"
        set_busy(self.ok, True, "Đang lưu…")

        def ok(d):
            self.created = d.get("schedule")
            self.accept()

        def err(e):
            set_busy(self.ok, False)
            toast(str(e), "err")
        tasks.run(lambda: self.api.post("/api/ui/schedules", body), ok, err, owner=self)


class SchedulesPage(Page):
    key = "schedules"
    title = "Lịch tự động"
    subtitle = "Sao lưu và khôi phục thử định kỳ cho từng máy"
    icon = "calendar"
    refresh_ms = 20000

    def header_actions(self):
        return (button("Làm mới", "refresh", on_click=self.refresh),
                button("Tạo lịch", "plus", "primary", on_click=self.create))

    def build(self):
        self.items, self.agents = [], []
        c = Card(None).set_flush()
        self.table = Table(["Tên", "Máy", "Việc", "Tần suất", "Thành phần / nơi lưu", "Lần tới", "Lần trước", "Trạng thái"],
                           stretch=4, optional=(6, 2), min_stretch=140)
        c.add(self.table, 1)
        self.empty = EmptyState("calendar", "Chưa có lịch nào", "Lịch giúp sao lưu đều đặn mà không cần nhớ bấm.",
                                button("Tạo lịch", "plus", "primary", on_click=self.create))
        self.empty.hide()
        c.add(self.empty)
        self.lay.addWidget(c, 1)
        bar = QHBoxLayout()
        bar.addStretch(1)
        self.b_run = button("Chạy ngay", "play", on_click=self.run_now)
        self.b_toggle = button("Bật / tắt", "clock", on_click=self.toggle)
        self.b_del = button("Xoá lịch", "trash", "danger", on_click=self.delete)
        for b in (self.b_run, self.b_toggle, self.b_del):
            bar.addWidget(b)
        self.lay.addLayout(bar)
        self.table.itemSelectionChanged.connect(self._sel)
        self._sel()

    def refresh(self):
        def ok(res):
            s, a = res
            self.items, self.agents = s.get("schedules") or [], a.get("agents") or []
            rows = []
            for x in self.items:
                what = ("Khôi phục thử" if x.get("job_type") == "verify" else "Sao lưu")
                if x.get("job_type") == "verify":
                    detail = "20 file ngẫu nhiên của bản mới nhất"
                else:
                    detail = fmt.comp_summary(x.get("components"))
                    if "files" in (x.get("components") or []):
                        detail += f" → {x['dest']}" if x.get("dest") else " → kho"
                # lich cua may da go: server khong con ten may -> noi ro thay vi "May bat ky" (sai: lich khong chay)
                machine = x.get("agent_name") or (f"Máy đã gỡ (#{x['agent_id']})" if x.get("agent_id") else "Máy bất kỳ")
                rows.append((x["id"], [x["name"], machine, what, fmt.schedule_text(x),
                                       (detail, "\n".join(x.get("paths") or [])),
                                       (fmt.fmt_relative(x.get("next_run")), fmt.fmt_date(x.get("next_run"))) if x.get("enabled") else "–",
                                       fmt.fmt_relative(x.get("last_run")) if x.get("last_run") else "Chưa chạy",
                                       Pill("Đang bật", "ok") if x.get("enabled") else Pill("Đã tắt", "")]))
            self.table.fill(rows)
            self.table.setVisible(bool(rows))
            self.empty.setVisible(not rows)
            self._sel()
        self.load("list", lambda: (self.api.get("/api/ui/schedules"), self.api.get("/api/ui/agents")), ok)

    def _current(self):
        sid = self.table.selected_id()
        return next((s for s in self.items if s["id"] == sid), None)

    def _sel(self):
        s = self._current()
        for b in (self.b_run, self.b_toggle, self.b_del):
            b.setEnabled(bool(s))
        if s:
            self.b_toggle.setText("Tắt lịch" if s.get("enabled") else "Bật lịch")

    def create(self):
        dlg = ScheduleDialog(self, self.api, self.agents)
        if dlg.exec() and dlg.created:
            toast(f"Đã tạo lịch “{dlg.created['name']}” - lần tới {fmt.fmt_relative(dlg.created.get('next_run'))}")
            self.refresh()

    def run_now(self):
        s = self._current()
        if s:
            self.act(lambda: self.api.post(f"/api/ui/schedules/{s['id']}/run"),
                     lambda d: self.ctx.navigate("jobs", select=d["job"]["id"]), button=self.b_run,
                     ok_msg=lambda d: f"Đã tạo tác vụ #{d['job']['id']} từ lịch “{s['name']}”")

    def toggle(self):
        s = self._current()
        if s:
            self.act(lambda: self.api.post(f"/api/ui/schedules/{s['id']}/toggle"), lambda _d: self.refresh(),
                     ok_msg="Đã tắt lịch" if s.get("enabled") else "Đã bật lịch")

    def delete(self):
        s = self._current()
        if s and confirm(self, "Xoá lịch", f"Xoá lịch “{s['name']}”?", ["Bản sao lưu đã tạo không bị xoá"], "Xoá lịch",
                         danger=True):
            self.act(lambda: self.api.delete(f"/api/ui/schedules/{s['id']}"), lambda _d: self.refresh(),
                     ok_msg="Đã xoá lịch")
