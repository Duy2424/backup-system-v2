"""
Ban sao cua kho tren cloud S3 / MinIO / B2 / Wasabi co Object Lock, chi danh cho quan tri: cau hinh, thu ket noi, tao
bucket co khoa, day len theo lich, kiem tra, thu xoa (phai bi tu choi), dung lai kho tu cloud.
"""
from PySide6.QtCore import QTime
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGridLayout, QHBoxLayout, QLineEdit, QSpinBox,
                               QTimeEdit, QVBoxLayout, QWidget)

from desktop import fmt
from desktop.pages.base import Page
from desktop.widgets import (Banner, Card, EmptyState, Pill, Table, ask_text, boxed, button, confirm, label, progress,
                             set_ready, toast)

OPS = {"sync": "Đẩy lên cloud", "verify": "Kiểm tra cloud", "restore": "Dựng lại kho từ cloud"}
LOCK_HELP = {
    "COMPLIANCE": "Không ai xoá / sửa được trước hạn, kể cả tài khoản root của cloud. Chống ransomware mạnh nhất.",
    "GOVERNANCE": "Chỉ tài khoản có quyền BypassGovernanceRetention mới xoá được trước hạn.",
    "NONE": "Không khoá - bản trên cloud có thể bị xoá nếu lộ khoá truy cập. Không khuyến nghị.",
}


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
        self.load("state", lambda: self.api.get("/api/ui/cloud"), self._loaded)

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
            self.banner.set("err", "Lần đẩy gần nhất bị lỗi", last.get("message") or "", "cloud")
        else:
            self.banner.set("info", "Đã cấu hình - chưa đẩy lần nào", "Bấm Đẩy lên cloud ngay để tạo bản đầu tiên.", "cloud")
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
