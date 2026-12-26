"""
Ban sao cua kho tren cloud S3 / MinIO / B2 / Wasabi co Object Lock, chi danh cho quan tri: cau hinh, thu ket noi, tao
bucket co khoa, day len theo lich, xem cac ban sao luu theo ngay gio, kiem tra, thu xoa (phai bi tu choi), dung lai kho
tu cloud.
"""
from datetime import datetime

from PySide6.QtCore import Qt, QTime
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit,
                               QSpinBox, QTimeEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from desktop import fmt
from desktop.browse import BrowseDialog
from desktop.pages.backups import RestoreDialog
from desktop.pages.base import Page
from desktop.widgets import (Banner, Card, EmptyState, Pill, Table, ask_text, boxed, button, confirm, label, progress,
                             set_ready, toast)

OPS = {"sync": "Đẩy lên cloud", "verify": "Kiểm tra cloud", "restore": "Dựng lại kho từ cloud"}
LOCK_HELP = {
    "COMPLIANCE": "Không ai xoá / sửa được trước hạn, kể cả tài khoản root của cloud. Chống ransomware mạnh nhất.",
    "GOVERNANCE": "Chỉ tài khoản có quyền BypassGovernanceRetention mới xoá được trước hạn.",
    "NONE": "Không khoá - bản trên cloud có thể bị xoá nếu lộ khoá truy cập. Không khuyến nghị.",
}


class DayTree(QTreeWidget):
    """Cac ban sao luu tren cloud xep theo thang, ngay, gio, moi nhat o tren."""
    ROWS = 10  # cao toi da ngan nay dong roi cuon, de cua so nho nhat van thay du hai nut ben duoi

    def __init__(self):
        super().__init__()
        self.setHeaderLabels(["Thời gian", "Máy", "Số file", "Dữ liệu gốc"])
        self.setUniformRowHeights(True)
        hd = self.header()
        hd.setStretchLastSection(False)
        hd.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hd.setSectionResizeMode(1, QHeaderView.Stretch)
        for col in (2, 3):
            hd.setSectionResizeMode(col, QHeaderView.ResizeToContents)
            self.headerItem().setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
        self.backups, self.closed, self.opened = {}, set(), set()  # closed, opened: nhanh nguoi dung tu dong, tu mo
        self.itemExpanded.connect(lambda it: self._toggled(it, self.opened, self.closed))
        self.itemCollapsed.connect(lambda it: self._toggled(it, self.closed, self.opened))

    def _toggled(self, it, into, out):
        into.add(it.data(0, Qt.UserRole))
        out.discard(it.data(0, Qt.UserRole))
        self._fit()

    def _fit(self):
        rows, it = 0, self.topLevelItem(0)
        while it:
            rows, it = rows + 1, self.itemBelow(it)
        row = self.sizeHintForRow(0) if rows else 0
        self.setFixedHeight(self.header().sizeHint().height() + max(row, 24) * min(max(rows, 1), self.ROWS) + 4)

    def current(self):
        """Ban sao luu dang chon, None neu dang chon thang, ngay hoac chua chon gi."""
        it = self.currentItem()
        return self.backups.get(it.data(0, Qt.UserRole)) if it and it.isSelected() else None

    def fill(self, backups, names):
        """names la {agent_id: ten dang dung}. Tai lai thi giu nhanh dang mo va ban dang chon."""
        chosen, groups = self.current(), {}
        self.backups = {b["sid"]: b for b in backups}
        for b in backups:
            d = fmt.parse_iso(b.get("created_at")) or datetime.fromtimestamp(0)
            groups.setdefault(d.strftime("%m/%Y"), {}).setdefault(d.strftime("%d/%m/%Y"), []).append((d, b))
        self.blockSignals(True)
        self.clear()
        newest = True
        for month, days in groups.items():
            top = self._branch(self, month, f"Tháng {month}", sum(map(len, days.values())), newest)
            for day, found in days.items():
                node = self._branch(top, day, f"{fmt.DAYS[found[0][0].weekday()]} {day}", len(found), newest)
                newest = False
                for d, b in found:
                    it = QTreeWidgetItem(node, [d.strftime("%H:%M:%S"), names.get(b.get("agent_id")) or b.get("host")
                                                or "Không rõ máy", fmt.fmt_int(b.get("files")),
                                                fmt.fmt_bytes(b.get("source_bytes"))])
                    it.setData(0, Qt.UserRole, b["sid"])
                    for col in (2, 3):
                        it.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
                    if chosen and chosen["sid"] == b["sid"]:
                        self.setCurrentItem(it)
        self.blockSignals(False)
        self._fit()

    def _branch(self, parent, key, text, n, newest):
        it = QTreeWidgetItem(parent, [f"{text}  ({fmt.fmt_int(n)} bản)"])
        it.setData(0, Qt.UserRole, key)
        it.setExpanded(key in self.opened or (newest and key not in self.closed))  # chua ai dong thi mo san ngay moi nhat
        return it


class CloudPage(Page):
    key = "cloud"
    title = "Cloud bất biến"
    subtitle = "Bản sao của kho trên S3 có Object Lock - lớp cuối cùng chống ransomware và mất trắng server"
    icon = "cloud"
    admin_only = True
    refresh_ms = 10000
    scrollable = True

    def header_actions(self):
        return (button("Làm mới", "refresh", on_click=self.refresh),)

    def build(self):
        self.state = None
        self.banner = Banner()
        self.banner.set("info", "Đang tải cấu hình cloud…")
        self.lay.addWidget(self.banner)
        self.run_box = QWidget()
        rl = QVBoxLayout(self.run_box)
        rl.setContentsMargins(0, 0, 0, 0)
        self.run_title = label("", "h3")
        rl.addWidget(self.run_title)
        self.run_bar = progress(0)
        rl.addWidget(self.run_bar)
        self.run_msg = label("", "muted", wrap=True)
        rl.addWidget(self.run_msg)
        self.run_box.hide()
        self.lay.addWidget(self.run_box)

        self.versions = Card("Bản sao lưu trên cloud", subtitle="Mỗi lần sao lưu là một bản riêng theo ngày giờ. Bản mới không "
                         "thay bản cũ, lấy một bản về thì các bản khác vẫn còn trên cloud.")
        self.tree, self.agents = DayTree(), []
        self.tree.itemSelectionChanged.connect(self._picked)
        self.tree.itemActivated.connect(lambda _it, _col: self.take())
        self.versions.add(self.tree)
        self.versions_note = label("", "muted", wrap=True)
        self.versions.add(self.versions_note)
        row = QHBoxLayout()
        self.b_take = button("Lấy bản này về…", "download", "primary", on_click=self.take)
        self.b_files = button("Xem file và tải từng file…", "search", on_click=self.browse)
        row.addWidget(self.b_take)
        row.addWidget(self.b_files)
        row.addStretch(1)
        self.versions.lay.addLayout(row)
        self.versions.hide()
        self.lay.addWidget(self.versions)
        self._picked()
        self._listed = None  # danh sach dang hien la cua bucket nao, sau lan day nao

        cols = QHBoxLayout()
        cols.setSpacing(14)
        conn = Card("Kết nối S3", subtitle="AWS S3, Backblaze B2, Wasabi hoặc MinIO tự dựng (qua Tailscale).")
        f = QFormLayout()
        f.setVerticalSpacing(9)
        self.endpoint = QLineEdit()
        self.endpoint.setPlaceholderText("Để trống = AWS S3;  MinIO: http://100.x.y.z:9000")
        f.addRow("Endpoint", self.endpoint)
        self.region = QLineEdit()
        self.region.setPlaceholderText("us-east-1")
        f.addRow("Region", self.region)
        self.bucket = QLineEdit()
        self.bucket.setPlaceholderText("vd congty-backup-batbien")
        f.addRow("Bucket", self.bucket)
        self.prefix = QLineEdit()
        self.prefix.setPlaceholderText("kho")
        f.addRow("Thư mục trên bucket", self.prefix)
        self.ak = QLineEdit()
        f.addRow("Access key", self.ak)
        self.sk = QLineEdit()
        self.sk.setEchoMode(QLineEdit.Password)
        f.addRow("Secret key", self.sk)
        self.path_style = QCheckBox("Path-style (MinIO)")
        self.verify_tls = QCheckBox("Kiểm tra chứng chỉ HTTPS")
        f.addRow("", self.path_style)  # moi o mot dong; 2 o canh nhau lam trang phai cuon ngang khi cua so hep
        f.addRow("", self.verify_tls)
        self.workers = QSpinBox()
        self.workers.setRange(1, 16)
        self.workers.setSuffix(" luồng song song")
        f.addRow("Tải lên", self.workers)
        conn.lay.addLayout(f)
        br = QHBoxLayout()
        self.b_test = button("Thử kết nối", "link", on_click=self.test)
        self.b_create = button("Tạo bucket (bật Object Lock)", "plus", on_click=self.create_bucket)
        br.addWidget(self.b_test)
        br.addWidget(self.b_create)
        br.addStretch(1)
        conn.lay.addLayout(br)
        self.test_out = label("", wrap=True, select=True)
        conn.add(self.test_out)
        cols.addWidget(conn, 3)

        right = QVBoxLayout()
        right.setSpacing(14)
        lock = Card("Khoá bất biến (Object Lock)")
        lf = QFormLayout()
        self.mode = QComboBox()
        for m in ("COMPLIANCE", "GOVERNANCE", "NONE"):
            self.mode.addItem(m, m)
        self.mode.currentIndexChanged.connect(lambda _i: self.mode_help.setText(LOCK_HELP[self.mode.currentData()]))
        lf.addRow("Chế độ", self.mode)
        self.days = QSpinBox()
        self.days.setRange(1, 3650)
        self.days.setSuffix(" ngày")
        lf.addRow("Giữ tối thiểu", self.days)
        lock.lay.addLayout(lf)
        self.mode_help = label("", "subtle", wrap=True)
        lock.add(self.mode_help)
        right.addWidget(lock)
        sched = Card("Đẩy tự động")
        sl = QHBoxLayout()
        self.enabled = QCheckBox("Đẩy kho lên cloud mỗi ngày lúc")
        sl.addWidget(self.enabled)
        self.time = QTimeEdit(QTime(2, 30))
        self.time.setDisplayFormat("HH:mm")
        sl.addWidget(self.time)
        sl.addStretch(1)
        sched.lay.addLayout(sl)
        self.next_auto = label("", "subtle")
        sched.add(self.next_auto)
        right.addWidget(sched)
        save_row = QHBoxLayout()
        save_row.addStretch(1)
        self.b_save = button("Lưu cấu hình", "check", "primary", on_click=self.save)
        save_row.addWidget(self.b_save)
        right.addLayout(save_row)
        right.addStretch(1)
        cols.addWidget(boxed(right), 2)
        self.lay.addWidget(boxed(cols))

        ops = Card("Thao tác")
        g = QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(10)
        self.b_sync = button("Đẩy lên cloud ngay", "cloud-up", "primary", on_click=lambda: self.start("sync"))
        self.b_verify = button("Kiểm tra cloud", "shield", on_click=lambda: self.start("verify"))
        self.b_del = button("Thử xoá bản đang khoá", "trash", on_click=self.test_delete)
        self.b_restore = button("Dựng lại kho từ cloud…", "download", on_click=self.restore)
        # 2 nut moi hang de vua man hinh laptop hep
        for i, b in enumerate((self.b_sync, self.b_verify, self.b_del, self.b_restore)):
            b.setMinimumWidth(220)
            g.addWidget(b, i // 2, i % 2)
        g.setColumnStretch(2, 1)
        ops.add(boxed(g))
        self.del_out = label("", wrap=True, select=True)
        ops.add(self.del_out)
        self.lay.addWidget(ops)

        hist = Card("Lịch sử").set_flush()
        self.hist = Table(["Lúc", "Việc", "Kết quả", "Nội dung", "Bởi", "Thời gian"], stretch=3, optional=(4, 5),
                          min_stretch=180)
        hist.add(self.hist, 1)
        self.hist_empty = EmptyState("cloud", "Chưa có lần đẩy nào", "Mỗi lần đẩy, kiểm tra hay dựng lại kho hiện ở đây.")
        hist.add(self.hist_empty)
        self.lay.addWidget(hist)
        self.lay.addStretch(1)
        self._filled = False
        # Form con trong, luu luc nay la xoa cau hinh dang co tren server
        self.form_btns = (self.b_test, self.b_create, self.b_save)
        set_ready(self.form_btns, False, "Chưa tải xong cấu hình từ server")

    def refresh(self):
        if not getattr(self, "_ticking", False):  # mo trang hay bam Làm mới; tu lam moi thi khong hoi cloud moi 10 giay
            self._listed = None
        self.load("state", lambda: self.api.get("/api/ui/cloud"), self._loaded)

    def _load_versions(self):
        def ok(res):
            found, self.agents = res[0].get("backups") or [], res[1].get("agents") or []
            self.tree.fill(found, {a["id"]: a["name"] for a in self.agents})
            self._picked()
            self.tree.setVisible(bool(found))
            self.versions_note.setText("" if found else "Trên cloud chưa có bản sao lưu nào.")
            self.versions_note.setVisible(not found)

        def err(e):
            self.versions_note.setText(f"{e}. Bấm Làm mới để đọc lại.")
            self.versions_note.show()
        if not self.tree.backups:
            self.tree.hide()
            self.versions_note.setText("Đang đọc danh sách từ cloud…")
            self.versions_note.show()
        self.load("versions", lambda: (self.api.get("/api/ui/cloud/backups", timeout=60), self.api.get("/api/ui/agents")), ok,
                  err)

    def _picked(self):
        b = self.tree.current()
        set_ready((self.b_take, self.b_files), bool(b), "Chọn một bản theo giờ trong danh sách")

    def take(self):
        b = self.tree.current()
        if b:
            self.job_dialog(RestoreDialog(self, self.api, b, self.agents))

    def browse(self):
        b = self.tree.current()
        if b:
            self.job_dialog(BrowseDialog(self, self.api, b, self.agents))

    def _loaded(self, d):
        self.state = d
        s = d.get("settings") or {}
        if not self._filled:  # khong ghi de khi nguoi dung dang sua form
            self.endpoint.setText(s.get("endpoint") or "")
            self.region.setText(s.get("region") or "")
            self.bucket.setText(s.get("bucket") or "")
            self.prefix.setText(s.get("prefix") or "")
            self.ak.setText(s.get("access_key") or "")
            self.path_style.setChecked(bool(s.get("path_style")))
            self.verify_tls.setChecked(bool(s.get("verify_tls", True)))
            self.workers.setValue(int(s.get("workers") or 4))
            self.mode.setCurrentIndex(max(self.mode.findData(s.get("lock_mode") or "COMPLIANCE"), 0))
            self.mode_help.setText(LOCK_HELP[self.mode.currentData()])
            self.days.setValue(int(s.get("retention_days") or 30))
            self.enabled.setChecked(bool(s.get("enabled")))
            hh, mm = (s.get("time") or "02:30").split(":")
            self.time.setTime(QTime(int(hh), int(mm)))
            self._filled = True
            set_ready(self.form_btns, True)
        self.sk.setPlaceholderText("•••••••• (đã lưu - để trống nếu không đổi)" if s.get("has_secret") else "Secret key")
        self.next_auto.setText(f"Lần tới: {fmt.fmt_date(d['next_auto'])} ({fmt.fmt_next(d['next_auto'])})"
                               if d.get("next_auto") else "Đang tắt")
        last = d.get("last_sync")
        if not d.get("configured"):
            self.banner.set("warn", "Chưa cấu hình cloud",
                            "Kho mới chỉ nằm trên server. Một bản bất biến ngoài server là điều kiện để phục hồi khi "
                            "server bị mã hoá / cháy / mất.")
        elif last and last.get("status") == "ok":
            self.banner.set("ok", f"Bản sao bất biến cập nhật {fmt.fmt_relative(last.get('finished_at'))}",
                            last.get("message") or "", "cloud")
        elif last:
            self.banner.set("err", "Lần kiểm tra cloud gần nhất không đạt" if last.get("op") == "verify" else
                            "Lần đẩy gần nhất bị lỗi", last.get("message") or "", "cloud")
        else:
            self.banner.set("info", "Đã cấu hình - chưa đẩy lần nào", "Bấm Đẩy lên cloud ngay để tạo bản đầu tiên.", "cloud")
        self.versions.setVisible(bool(d.get("configured")))
        shown = (s.get("endpoint"), s.get("bucket"), s.get("prefix"), (last or {}).get("finished_at"))
        if d.get("configured") and self._listed != shown and self.isVisible():
            self._listed = shown
            self._load_versions()
        st = d.get("status") or {}
        running = bool(st.get("running"))
        self.run_box.setVisible(running)
        if running:
            total = st.get("total") or 0
            self.run_title.setText(f"{OPS.get(st.get('op'), st.get('op'))} - đang chạy (bởi {st.get('by') or '?'})")
            self.run_bar.setValue(int(100 * (st.get("done") or 0) / total) if total else 0)
            self.run_msg.setText(st.get("message") or "")
        for b in (self.b_sync, self.b_verify, self.b_restore):
            b.setEnabled(not running and d.get("configured"))
        self.b_del.setEnabled(d.get("configured") and (s.get("lock_mode") != "NONE"))
        self._timer.setInterval(1500 if running else 10000)
        rows = []
        for i, h in enumerate(d.get("history") or []):
            okh = h.get("status") == "ok"
            rows.append((i, [(fmt.fmt_relative(h.get("finished_at")), fmt.fmt_date(h.get("finished_at"))),
                             OPS.get(h.get("op"), h.get("op")), Pill("OK" if okh else "Lỗi", "ok" if okh else "err"),
                             (h.get("message"), "\n".join(h.get("errors") or []) or h.get("message")), h.get("by") or "–",
                             fmt.fmt_duration(h.get("seconds"))]))
        self.hist.fill(rows)
        self.hist.fit_rows(10)
        self.hist.setVisible(bool(rows))
        self.hist_empty.setVisible(not rows)

    def _form(self):
        d = {"endpoint": self.endpoint.text().strip(), "region": self.region.text().strip(),
             "bucket": self.bucket.text().strip(), "prefix": self.prefix.text().strip(),
             "access_key": self.ak.text().strip(), "lock_mode": self.mode.currentData(),
             "retention_days": self.days.value(), "enabled": self.enabled.isChecked(),
             "time": self.time.time().toString("HH:mm"), "verify_tls": self.verify_tls.isChecked(),
             "path_style": self.path_style.isChecked(), "workers": self.workers.value()}
        if self.sk.text():
            d["secret_key"] = self.sk.text()
        return d

    def save(self):
        def ok(d):
            self.sk.clear()
            self._filled = False
            self._loaded(d)
        self.act(lambda: self.api.post("/api/ui/cloud", self._form()), ok, button=self.b_save, ok_msg="Đã lưu cấu hình cloud")

    def test(self):
        def ok(r):
            lines = [("✓ " if r.get("ok") else "") + (r.get("message") or "")]
            ol = r.get("object_lock") or {}
            if ol.get("enabled"):
                years = ol.get("default_years")  # bucket khoa theo ngay hoac theo nam, chi mot trong hai
                lines.append("Object Lock: BẬT · " + (
                    f"mặc định {ol['default_mode']} {years or ol.get('default_days')} {'năm' if years else 'ngày'}"
                    if ol.get("default_mode") else "bucket không đặt khoá mặc định"))
            lines += [f"⚠ {w}" for w in r.get("warnings") or []]
            self.test_out.setText("\n".join(lines))
        self.act(lambda: self.api.post("/api/ui/cloud/test", self._form(), timeout=40), ok, button=self.b_test,
                 busy_text="Đang thử…", on_err=lambda e: self.test_out.setText(f"✗ {e}"))

    def create_bucket(self):
        lock = (f"Khoá mặc định: {self.mode.currentData()} {self.days.value()} ngày" if self.mode.currentData() != "NONE"
                else "Không đặt khoá mặc định, vì đang chọn chế độ NONE")
        if not confirm(self, "Tạo bucket", f"Tạo bucket “{self.bucket.text().strip()}” có bật Object Lock?",
                       ["Lưu cấu hình hiện tại trước khi tạo", "Object Lock chỉ bật được lúc tạo bucket, không tắt được",
                        lock], "Tạo bucket"):
            return

        def go():
            self.api.post("/api/ui/cloud", self._form())
            return self.api.post("/api/ui/cloud/create-bucket", timeout=60)

        def ok(r):
            self.sk.clear()
            self.test_out.setText("✓ " + (r.get("message") or "Đã tạo bucket"))
            self._filled = False
            self.refresh()
        self.act(go, ok, button=self.b_create, busy_text="Đang tạo…", ok_msg="Đã tạo bucket có Object Lock")

    def start(self, op):
        b = self.b_sync if op == "sync" else self.b_verify
        self.act(lambda: self.api.post(f"/api/ui/cloud/{op}"), lambda _d: self.refresh(), button=b,
                 ok_msg=f"Đã bắt đầu: {OPS[op]}")

    def test_delete(self):
        def ok(r):
            lines = [("✓ " if r.get("ok") else "✗ ") + r.get("message", "")]
            for a in r.get("attempts") or []:
                lines.append(f"• {a['action']}: {'bị từ chối' if a['denied'] else 'XOÁ ĐƯỢC'} - {a['detail']}")
            lines.append(f"File thử: {r.get('key')} (tự hết khoá sau 1 ngày)")
            self.del_out.setText("\n".join(lines))
            toast(r.get("message", ""), "ok" if r.get("ok") else "err", 8000)
        self.act(lambda: self.api.post("/api/ui/cloud/test-delete", timeout=60), ok, button=self.b_del,
                 busy_text="Đang thử xoá…")

    def restore(self):
        p = ask_text(self, "Dựng lại kho từ cloud",
                     "Thư mục TRỐNG trên máy server để tải kho về (không được là thư mục kho đang chạy):", "",
                     "vd E:\\kho-tu-cloud")
        if not p:
            return
        self.act(lambda: self.api.post("/api/ui/cloud/restore", {"target_dir": p}), lambda _d: self.refresh(),
                 button=self.b_restore, ok_msg="Đã bắt đầu tải kho từ cloud")
