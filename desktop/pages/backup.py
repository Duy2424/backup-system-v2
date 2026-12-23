"""
Sao luu ngay: chon may, thanh phan (du lieu, cau hinh mang, he thong), nguon duyet tu xa tren chinh may tram va noi luu,
roi theo doi tien do.

Noi luu la kho tap trung (ma hoa, khu trung lap, day len cloud) hoac chep nguyen file ra o dia / NAS.
"""
import json
from html import escape

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QListWidget,
                               QRadioButton, QVBoxLayout, QWidget)

from desktop import fmt, tasks
from desktop.pages.base import Page
from desktop.picker import pick_remote
from desktop.widgets import (Card, ask_text, boxed, button, clear_layout, job_pill, label, progress, set_busy,
                             set_progress, toast)
from shared.text import natural

NET_SET = ["ipv4", "ipv6", "firewall", "hosts", "shares", "route", "portproxy", "router", "wifi", "proxy"]


def agent_combo_text(a):
    st = "đã khoá" if a.get("disabled") else ("trực tuyến" if a.get("online") else "ngoại tuyến")
    return f"{a['name']}  —  {st}" + (f"  ·  {a['ip']}" if a.get("ip") else "")


class BackupPage(Page):
    key = "backup"
    title = "Sao lưu ngay"
    subtitle = "Tạo bản sao lưu cho một máy trạm - dữ liệu và cấu hình hệ thống"
    icon = "upload"
    scrollable = True

    def build(self):
        self.agents, self.job_id = [], None
        self.st = QSettings()

        c1 = Card("1. Máy cần sao lưu")
        row = QHBoxLayout()
        self.agent = QComboBox()
        self.agent.setMinimumWidth(420)
        self.agent.currentIndexChanged.connect(self._agent_changed)
        row.addWidget(self.agent, 1)
        row.addWidget(button("Làm mới", "refresh", on_click=self.refresh))
        c1.lay.addLayout(row)
        self.agent_note = label("", "subtle", wrap=True)
        c1.add(self.agent_note)
        self.lay.addWidget(c1)

        c2 = Card("2. Thành phần", (button("Chỉ cấu hình mạng", on_click=lambda: self._preset(NET_SET)),
                                    button("Toàn bộ", on_click=lambda: self._preset(list(fmt.COMPONENTS))),
                                    button("Bỏ chọn", "x", "ghost", on_click=lambda: self._preset([]))))
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(8)
        self.checks = {}
        col = 0
        for gkey, gname in fmt.GROUPS:
            comps = [(c, lab, desc) for c, (lab, desc, grp) in fmt.COMPONENTS.items() if grp == gkey]
            cols = 2 if len(comps) > 5 else 1  # 10 muc mang xep 1 cot thi cao gan het man hinh, buoc 3-4 bi khuat
            per = -(-len(comps) // cols)
            grid.addWidget(label(gname.upper(), "tileLabel"), 0, col, 1, cols)
            for i, (c, lab, desc) in enumerate(comps):
                cb = QCheckBox(lab)
                cb.setToolTip(desc)
                cb.toggled.connect(self._changed)
                self.checks[c] = cb
                grid.addWidget(cb, 1 + 2 * (i % per), col + i // per)
                grid.addWidget(label(desc, "subtle", wrap=True), 2 + 2 * (i % per), col + i // per, Qt.AlignTop)
            col += cols
        for i in range(col):
            grid.setColumnStretch(i, 1)
        c2.add(boxed(grid))
        self.lay.addWidget(c2)

        self.c3 = Card("3. Dữ liệu: nguồn và nơi lưu")
        self.st_kho = QRadioButton("Đưa vào kho tập trung trên server  (khuyến nghị)")
        self.st_copy = QRadioButton("Chép nguyên file ra thư mục khác (ổ USB, NAS, thư mục chia sẻ)")
        self.storage = QButtonGroup(self)
        for b in (self.st_kho, self.st_copy):
            self.storage.addButton(b)
            b.toggled.connect(self._changed)
        self.c3.add(self.st_kho)
        self.c3.add(label("Mã hoá AES-256, khử trùng lặp (chỉ gửi phần thay đổi), kiểm tra toàn vẹn, đẩy được lên "
                          "cloud bất biến. Khôi phục từng file hoặc cả thư mục.", "subtle", wrap=True))
        self.c3.add(self.st_copy)
        self.c3.add(label("File đọc được trực tiếp ở nơi lưu, không mã hoá. Hợp cho ổ rời mang đi.", "subtle", wrap=True))
        self.c3.add(label("Thư mục nguồn (trên máy trạm)", "h3"))
        srow = QHBoxLayout()
        self.sources = QListWidget()
        self.sources.setObjectName("plainList")
        self.sources.setMaximumHeight(140)
        srow.addWidget(self.sources, 1)
        sb = QVBoxLayout()
        self.b_add = button("Chọn trên máy…", "folder", on_click=self._add_remote)
        sb.addWidget(self.b_add)
        sb.addWidget(button("Nhập đường dẫn…", "edit", on_click=self._add_typed))
        sb.addWidget(button("Bỏ mục đã chọn", "x", "ghost", on_click=self._remove_source))
        sb.addStretch(1)
        srow.addLayout(sb)
        self.c3.lay.addLayout(srow)
        self.copy_box = QWidget()
        cb = QVBoxLayout(self.copy_box)
        cb.setContentsMargins(0, 6, 0, 0)
        cb.addWidget(label("Nơi lưu (trên máy trạm hoặc \\\\NAS\\share)", "h3"))
        drow = QHBoxLayout()
        self.dest = QLineEdit()
        self.dest.setPlaceholderText("vd E:\\Backup  hoặc  \\\\nas\\backup\\ketoan")
        self.dest.textChanged.connect(self._changed)
        drow.addWidget(self.dest, 1)
        drow.addWidget(button("Chọn…", "folder", on_click=self._pick_dest))
        cb.addLayout(drow)
        self.mode_replace = QRadioButton("Thay thế bản cũ (giữ 1 bản mới nhất)")
        self.mode_new = QRadioButton("Lưu thành bản mới (thêm ngày giờ vào tên)")
        self.mode_replace.setChecked(True)
        mg = QButtonGroup(self)
        mg.addButton(self.mode_replace)
        mg.addButton(self.mode_new)
        cb.addWidget(self.mode_replace)
        cb.addWidget(self.mode_new)
        self.c3.add(self.copy_box)
        self.lay.addWidget(self.c3)

        self.c4 = c4 = Card("4. Xác nhận")
        self.summary = label("", wrap=True, rich=True)
        c4.add(self.summary)
        r4 = QHBoxLayout()
        r4.addStretch(1)
        self.go = button("Bắt đầu sao lưu", "upload", "primary", on_click=self.start)
        self.go.setMinimumWidth(180)
        r4.addWidget(self.go)
        c4.lay.addLayout(r4)
        self.lay.addWidget(c4)

        self.progress_card = Card("Tiến độ", (button("Mở trang Tác vụ", "chev", "ghost",
                                                     on_click=lambda: self.ctx.navigate("jobs", select=self.job_id)),))
        self.p_title = label("", "h3")
        self.p_pill = QHBoxLayout()
        top = QHBoxLayout()
        top.addWidget(self.p_title, 1)
        top.addLayout(self.p_pill)
        self.progress_card.lay.addLayout(top)
        self.p_bar = progress(0)
        self.progress_card.add(self.p_bar)
        self.p_msg = label("", "muted", wrap=True)
        self.progress_card.add(self.p_msg)
        self.progress_card.hide()
        self.lay.addWidget(self.progress_card)
        self.lay.addStretch(1)
        self._job_timer = QTimer(self, timeout=self._poll_job, interval=1500)

        saved = self._saved()
        self._preset(saved.get("components") or ["files", "ipv4", "firewall", "hosts"])
        (self.st_copy if saved.get("storage") == "copy" else self.st_kho).setChecked(True)
        for p in saved.get("paths") or []:
            self.sources.addItem(p)
        self.dest.setText(saved.get("dest") or "")
        (self.mode_new if saved.get("copy_mode") == "new" else self.mode_replace).setChecked(True)
        self._changed()

    def _saved(self):
        try:
            return json.loads(self.st.value("backup/last", "{}") or "{}")
        except ValueError:
            return {}

    def open_with(self, agent_id=None, **_):
        self._want_agent = agent_id
        self._select_wanted()

    def refresh(self):
        self.load("agents", lambda: self.api.get("/api/ui/agents"), self._agents_ok)

    def _agents_ok(self, d):
        # Lan dau danh sach con rong nen currentData() la None, trung voi muc "May bat ky" du chua ai chon gi. Khi do
        # chon may dau tien (dang truc tuyen).
        first = self.agent.count() == 0
        cur = self.agent.currentData()
        self.agents = d.get("agents") or []
        self.agent.blockSignals(True)
        self.agent.clear()
        if len(self.agents) != 1:
            self.agent.addItem("Máy bất kỳ của tài khoản (máy nào nhận trước)" if self.agents else "Chưa có máy trạm nào",
                               None)
        for a in sorted(self.agents,
                        key=lambda a: (bool(a.get("disabled")), not a.get("online"), natural(a.get("name")))):
            self.agent.addItem(agent_combo_text(a), a["id"])
            if a.get("disabled"):
                self.agent.model().item(self.agent.count() - 1).setEnabled(False)
        idx = -1 if first else self.agent.findData(cur)
        self.agent.setCurrentIndex(idx if idx >= 0 else (1 if len(self.agents) > 1 and self.agent.count() > 1 else 0))
        self.agent.blockSignals(False)
        self._select_wanted()
        self._agent_changed()

    def _select_wanted(self):
        w = getattr(self, "_want_agent", None)
        if w is not None:
            i = self.agent.findData(w)
            if i >= 0:
                self.agent.setCurrentIndex(i)
                self._want_agent = None

    def _agent(self):
        aid = self.agent.currentData()
        return next((a for a in self.agents if a["id"] == aid), None)

    def _agent_changed(self, *_):
        a = self._agent()
        if not self.agents:
            self.agent_note.setText("Vào trang Máy trạm > Thêm máy để cài agent lên máy cần sao lưu.")
        elif a is None:
            self.agent_note.setText("Tác vụ giao cho máy đầu tiên liên lạc với server. Nên chọn cụ thể một máy.")
        else:
            bits = [f"Engine {(a.get('engine') or '?').upper()}"]
            if a.get("elevated") is False:
                bits.append("agent không có quyền quản trị: vẫn sao lưu được, Windows chỉ từ chối khi khôi phục cấu hình mạng")
            if not a.get("online"):
                bits.append("máy đang ngoại tuyến: tác vụ chờ tới khi máy bật lại")
            if a.get("engine") == "v1":
                bits.append("kho tập trung: dữ liệu đóng gói .bkup gửi lên server")
            self.agent_note.setText(" · ".join(bits))
        self.b_add.setEnabled(bool(a and a.get("connected")))
        self.b_add.setToolTip("" if a and a.get("connected") else "Chọn một máy đang trực tuyến để duyệt thư mục")
        self._changed()

    def _preset(self, comps):
        for c, cb in self.checks.items():
            cb.blockSignals(True)
            cb.setChecked(c in comps)
            cb.blockSignals(False)
        self._changed()

    def _comps(self):
        return [c for c, cb in self.checks.items() if cb.isChecked()]

    def _paths(self):
        return [self.sources.item(i).text() for i in range(self.sources.count())]

    def _changed(self, *_):
        if not hasattr(self, "go"):
            return
        comps = self._comps()
        files = "files" in comps
        self.c3.setVisible(files)
        self.c4.title_label.setText(f"{4 if files else 3}. Xác nhận")
        copy = self.st_copy.isChecked()
        self.copy_box.setVisible(copy)
        a = self._agent()
        parts, ok = [], bool(comps)
        if not comps:
            parts.append("Chọn ít nhất một thành phần.")
        sysc = [c for c in comps if c != "files"]
        if sysc:
            parts.append(f"Cấu hình hệ thống: {fmt.comp_summary(sysc, 6)} → kho tập trung.")
        if files:
            paths = self._paths()
            if not paths:
                parts.append("Dữ liệu: chọn ít nhất một thư mục nguồn.")
                ok = False
            elif copy:
                dest = self.dest.text().strip()
                if not dest:
                    parts.append("Dữ liệu: chọn nơi lưu.")
                    ok = False
                else:
                    parts.append(f"Dữ liệu: chép {len(paths)} mục → {dest} "
                                 f"({'lưu bản mới' if self.mode_new.isChecked() else 'thay thế bản cũ'}).")
            else:
                parts.append(f"Dữ liệu: {len(paths)} thư mục → kho tập trung (mã hoá, khử trùng lặp).")
        parts = [escape(p) for p in parts]  # noi luu do nguoi dung go, ten may do agent khai: khong duoc hieu la HTML
        if a:
            parts.insert(0, f"Máy: <b>{escape(a['name'])}</b>")
        self.summary.setText("<br>".join(parts))
        # Chua tai xong danh sach may, hoac chua co may nao, thi khong gui viec cho "may bat ky" ngoai y nguoi dung
        self.go.setEnabled(ok and bool(self.agents) and not (a and a.get("disabled")))

    # --- nguon va noi luu
    def _add_remote(self):
        a = self._agent()
        if not a:
            return toast("Chọn một máy cụ thể để duyệt thư mục", "info")
        p = pick_remote(self, self.api, a["id"], a["name"], "Chọn thư mục nguồn")
        if p and p not in self._paths():
            self.sources.addItem(p)
            self._changed()

    def _add_typed(self):
        p = ask_text(self, "Thêm thư mục nguồn", "Đường dẫn đầy đủ trên máy trạm:", "", "vd D:\\KeToan")
        if p and p not in self._paths():
            self.sources.addItem(p)
            self._changed()

    def _remove_source(self):
        for it in self.sources.selectedItems():
            self.sources.takeItem(self.sources.row(it))
        self._changed()

    def _pick_dest(self):
        a = self._agent()
        if not a or not a.get("connected"):
            return toast("Chọn một máy đang trực tuyến để duyệt, hoặc gõ đường dẫn", "info")
        p = pick_remote(self, self.api, a["id"], a["name"], "Chọn nơi lưu", self.dest.text().strip())
        if p:
            self.dest.setText(p)

    # --- chay
    def start(self):
        comps = self._comps()
        body = {"components": comps, "agent_id": self.agent.currentData()}
        if "files" in comps:
            body["paths"] = self._paths()
            if self.st_copy.isChecked():
                body.update(dest=self.dest.text().strip(), copy_mode="new" if self.mode_new.isChecked() else "replace")
            else:
                body["storage"] = "kho"
        self.st.setValue("backup/last", json.dumps({
            "components": comps, "storage": "copy" if self.st_copy.isChecked() else "kho", "paths": self._paths(),
            "dest": self.dest.text().strip(), "copy_mode": "new" if self.mode_new.isChecked() else "replace"},
            ensure_ascii=False))
        set_busy(self.go, True, "Đang gửi…")

        def ok(d):
            set_busy(self.go, False)
            j = d["job"]
            self.job_id = j["id"]
            toast(f"Đã tạo tác vụ sao lưu #{j['id']} cho {fmt.job_machine(j)}")
            self._show_job(j)
            self._job_timer.start()
            # The Tien do nam duoi nut vua bam, thuong ngoai man hinh, nen keo toi do de thay viec dang chay
            QTimer.singleShot(0, self, lambda: self.area.ensureWidgetVisible(self.progress_card))

        def err(e):
            set_busy(self.go, False)
            toast(str(e), "err")
        tasks.run(lambda: self.api.post("/api/ui/backups", body), ok, err, owner=self)

    def _poll_job(self):
        if not self.job_id:
            return self._job_timer.stop()
        self.load("job", lambda: self.api.get(f"/api/ui/jobs/{self.job_id}"), lambda d: self._show_job(d["job"]),
                  quiet=True)

    def _show_job(self, j):
        self.progress_card.show()
        self.p_title.setText(f"#{j['id']} {fmt.job_title(j)} · {fmt.job_machine(j)}")
        clear_layout(self.p_pill)
        self.p_pill.addWidget(job_pill(j["status"]))
        set_progress(self.p_bar, j.get("progress"), {"completed": "ok", "failed": "err"}.get(j["status"]))
        msg = j.get("message") or ("Đang chờ máy trạm nhận việc…" if j["status"] == "pending" else "")
        self.p_msg.setText(msg)
        if j["status"] not in ("pending", "running"):
            self._job_timer.stop()

    def deactivate(self):
        super().deactivate()
        self._job_timer.stop()

    def activate(self):
        super().activate()
        if self.job_id:
            self._job_timer.start()
