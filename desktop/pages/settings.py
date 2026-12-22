"""Cai dat: tai khoan (doi mat khau, token), nguoi dung, Telegram, thong tin server va dia chi cong khai, giao dien."""
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLineEdit, QRadioButton,
                               QTabWidget, QVBoxLayout, QWidget)

from desktop import fmt, theme
from desktop.pages.base import FormDialog, Page
from desktop.widgets import (Card, Pill, Table, button, clear_layout, confirm, copy_text, disk_kind, kv_grid, label,
                             progress, scroll, set_progress, set_ready, toast)


class UserDialog(FormDialog):
    def __init__(self, parent, api, user=None):
        super().__init__(parent)
        self.api, self.user = api, user
        self.setWindowTitle("Sửa người dùng" if user else "Thêm người dùng")
        self.resize(440, 260)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        f = QFormLayout()
        self.name = QLineEdit((user or {}).get("username", ""))
        self.name.setEnabled(user is None)
        f.addRow("Tên đăng nhập", self.name)
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.Password)
        self.pw.setPlaceholderText("Để trống = giữ nguyên" if user else "Ít nhất 8 ký tự")
        f.addRow("Mật khẩu", self.pw)
        self.role = QComboBox()
        self.role.addItem("Người dùng", "user")
        self.role.addItem("Quản trị viên", "admin")
        self.role.setCurrentIndex(1 if (user or {}).get("role") == "admin" else 0)
        f.addRow("Quyền", self.role)
        v.addLayout(f)
        self.ok = button("Lưu", "check", "primary", on_click=self._go)
        self.add_foot(v, self.ok)

    def _go(self):
        body = {"role": self.role.currentData()}
        if self.pw.text():
            body["password"] = self.pw.text()

        def call():
            if self.user:
                return self.api.patch(f"/api/ui/users/{self.user['id']}", body)
            return self.api.post("/api/ui/users", {**body, "username": self.name.text().strip()})
        self.submit(self.ok, call)


class SettingsPage(Page):
    key = "settings"
    title = "Cài đặt"
    subtitle = "Tài khoản, người dùng, cảnh báo và thông tin hệ thống"
    icon = "settings"

    def build(self):
        tabs = QTabWidget()
        # Cuon duoc, khong thi man hinh thap (laptop zoom 150%) ep cac o mat khau det lai, khong doc hay go duoc
        tabs.addTab(scroll(self._account_tab()), "Tài khoản")
        if self.api.is_admin:
            tabs.addTab(self._users_tab(), "Người dùng")
            tabs.addTab(scroll(self._telegram_tab()), "Telegram")
        tabs.addTab(scroll(self._server_tab()), "Server")
        tabs.addTab(scroll(self._look_tab()), "Giao diện")
        self.lay.addWidget(tabs, 1)
        # Form con trong, luu luc nay la xoa cau hinh dang co tren server
        self.save_btns = (self.b_tg, self.b_pub) if self.api.is_admin else ()
        set_ready(self.save_btns, False, "Chưa tải xong cấu hình từ server")

    # --- tai khoan
    def _account_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 12, 0, 0)
        v.setSpacing(14)
        u = self.api.user
        c = Card("Tài khoản đang đăng nhập")
        c.add(kv_grid([("Tên đăng nhập", u.get("username")),
                       ("Quyền", "Quản trị viên" if u.get("role") == "admin" else "Người dùng"),
                       ("Server", self.api.base)], 130))
        v.addWidget(c)
        pc = Card("Đổi mật khẩu")
        f = QFormLayout()
        self.cur_pw, self.new_pw, self.new_pw2 = QLineEdit(), QLineEdit(), QLineEdit()
        for e, t in ((self.cur_pw, "Mật khẩu hiện tại"), (self.new_pw, "Mật khẩu mới (≥ 8 ký tự)"),
                     (self.new_pw2, "Nhập lại mật khẩu mới")):
            e.setEchoMode(QLineEdit.Password)
            f.addRow(t, e)
        pc.lay.addLayout(f)
        self.b_pw = button("Đổi mật khẩu", "key", "primary", on_click=self.change_pw)
        self.new_pw2.returnPressed.connect(self.b_pw.click)
        pc.add(self.b_pw)
        v.addWidget(pc)
        tc = Card("Token webhook", subtitle="Chỉ dùng cho script / công cụ gửi cảnh báo vào /api/notify. KHÔNG dùng "
                                            "cho máy trạm: thêm máy bằng mã đăng ký (Máy trạm > Thêm máy); máy trạm "
                                            "dùng khoá riêng nên không bị ảnh hưởng khi đổi token.")
        tr = QHBoxLayout()
        self.token = QLineEdit()
        self.token.setReadOnly(True)
        self.token.setEchoMode(QLineEdit.Password)
        tr.addWidget(self.token, 1)
        tr.addWidget(button("Hiện", "eye", on_click=lambda: self.token.setEchoMode(
            QLineEdit.Normal if self.token.echoMode() == QLineEdit.Password else QLineEdit.Password)))
        tr.addWidget(button("Chép", "copy", on_click=lambda: copy_text(self.token.text(), "Đã chép token")))
        self.b_tok = button("Tạo token mới", "refresh", "danger", on_click=self.rotate_token)
        tr.addWidget(self.b_tok)
        tc.lay.addLayout(tr)
        v.addWidget(tc)
        v.addStretch(1)
        return w

    def change_pw(self):
        if self.new_pw.text() != self.new_pw2.text():
            return toast("Hai lần nhập mật khẩu mới không khớp", "err")
        body = {"current": self.cur_pw.text(), "new": self.new_pw.text()}

        def ok(_d):
            for e in (self.cur_pw, self.new_pw, self.new_pw2):
                e.clear()
        self.act(lambda: self.api.post("/api/ui/me/password", body), ok, button=self.b_pw, ok_msg="Đã đổi mật khẩu")

    def rotate_token(self):
        if confirm(self, "Tạo token mới", "Token cũ hết hiệu lực ngay.",
                   ["Máy trạm (dùng khoá riêng của máy) vẫn chạy bình thường",
                    "Script / webhook gửi vào /api/notify phải cập nhật token mới"], "Tạo token mới", danger=True):
            self.act(lambda: self.api.post("/api/ui/me/token"), lambda d: self.token.setText(d.get("token", "")),
                     button=self.b_tok, ok_msg="Đã tạo token mới")

    # --- nguoi dung
    def _users_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 12, 0, 0)
        bar = QHBoxLayout()
        bar.addWidget(button("Thêm người dùng", "plus", "primary", on_click=self.add_user))
        bar.addStretch(1)
        self.b_uedit = button("Sửa", "edit", on_click=self.edit_user)
        self.b_udel = button("Xoá", "trash", "danger", on_click=self.delete_user)
        bar.addWidget(self.b_uedit)
        bar.addWidget(self.b_udel)
        v.addLayout(bar)
        c = Card(None).set_flush()
        self.utable = Table(["Tên đăng nhập", "Quyền", "Tạo lúc"], stretch=0)
        self.utable.itemSelectionChanged.connect(self._usel)
        self.utable.activated_id.connect(lambda _i: self.edit_user())
        c.add(self.utable, 1)
        v.addWidget(c, 1)
        self.users = []
        self._usel()
        return w

    def _ucur(self):
        uid = self.utable.selected_id()
        return next((u for u in self.users if u["id"] == uid), None)

    def _usel(self):
        u = self._ucur()
        self.b_uedit.setEnabled(bool(u))
        self.b_udel.setEnabled(bool(u) and u["id"] != self.api.user.get("id"))  # server khong cho tu xoa minh

    def add_user(self):
        if UserDialog(self, self.api).exec():
            toast("Đã thêm người dùng")
            self.refresh()

    def edit_user(self):
        u = self._ucur()
        if u and UserDialog(self, self.api, u).exec():
            toast("Đã lưu người dùng")
            self.refresh()

    def delete_user(self):
        u = self._ucur()
        if u and confirm(self, "Xoá người dùng", f"Xoá tài khoản {u['username']}?",
                         ["Bản sao lưu đã có trong kho không bị xoá"], "Xoá", danger=True):
            self.act(lambda: self.api.delete(f"/api/ui/users/{u['id']}"), lambda _d: self.refresh(),
                     ok_msg="Đã xoá người dùng")

    # --- telegram
    def _telegram_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 12, 0, 0)
        c = Card("Cảnh báo qua Telegram", subtitle="Bot gửi cảnh báo kèm nút Bình thường / Sự cố; xác nhận ở đây hoặc "
                                                   "trên Telegram đều đồng bộ.")
        f = QFormLayout()
        self.tg_token = QLineEdit()
        self.tg_token.setEchoMode(QLineEdit.Password)
        f.addRow("Token bot", self.tg_token)
        self.tg_chat = QLineEdit()
        self.tg_chat.setPlaceholderText("vd -1001234567890")
        f.addRow("Chat ID", self.tg_chat)
        self.tg_on = QCheckBox("Gửi cảnh báo")
        self.tg_ok = QCheckBox("Gửi cả tin sao lưu thành công")
        f.addRow("", self.tg_on)
        f.addRow("", self.tg_ok)
        c.lay.addLayout(f)
        self.tg_state = label("", "subtle", wrap=True)
        c.add(self.tg_state)
        row = QHBoxLayout()
        self.b_tg = button("Lưu", "check", "primary", on_click=self.save_tg)
        self.b_tgt = button("Gửi tin thử", "send", on_click=self.test_tg)
        row.addWidget(self.b_tg)
        row.addWidget(self.b_tgt)
        row.addStretch(1)
        c.lay.addLayout(row)
        v.addWidget(c)
        v.addStretch(1)
        return w

    def _tg_loaded(self, d):
        self.tg_token.setPlaceholderText(d.get("token_masked") or "123456789:ABC…  (lấy từ @BotFather)")
        self.tg_chat.setText(d.get("chat_id") or "")
        self.tg_on.setChecked(bool(d.get("enabled")))
        self.tg_ok.setChecked(bool(d.get("notify_ok")))
        self.tg_state.setText(("Đã cấu hình" if d.get("configured") else "Chưa cấu hình") +
                              (" · token lấy từ biến môi trường của server" if d.get("from_env") else ""))

    def save_tg(self):
        body = {"chat_id": self.tg_chat.text().strip(), "enabled": self.tg_on.isChecked(), "notify_ok": self.tg_ok.isChecked()}
        if self.tg_token.text().strip():
            body["token"] = self.tg_token.text().strip()

        def ok(d):
            self.tg_token.clear()
            self._tg_loaded(d)
        self.act(lambda: self.api.post("/api/ui/settings/telegram", body), ok, button=self.b_tg, ok_msg="Đã lưu Telegram")

    def test_tg(self):
        self.act(lambda: self.api.post("/api/ui/settings/telegram/test", timeout=30), button=self.b_tgt,
                 ok_msg="Đã gửi tin thử - kiểm tra Telegram")

    # --- server
    def _server_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 12, 0, 0)
        v.setSpacing(14)
        self.sys_card = Card("Máy chủ")
        self.sys_body = QVBoxLayout()
        self.sys_card.lay.addLayout(self.sys_body)
        self.disk_bar = progress(0)
        self.sys_card.add(self.disk_bar)
        v.addWidget(self.sys_card)
        if self.api.is_admin:
            pc = Card("Địa chỉ cho máy trạm", subtitle="Địa chỉ đưa vào cấu hình agent khi Thêm máy. Dùng tên Tailscale "
                                                       "(MagicDNS) hoặc IP 100.x - KHÔNG dùng 127.0.0.1 / localhost.")
            row = QHBoxLayout()
            self.public = QComboBox()
            self.public.setEditable(True)
            self.public.lineEdit().setPlaceholderText("http://may-chu.tailnet.ts.net:5000")
            row.addWidget(self.public, 1)
            self.b_pub = button("Lưu", "check", "primary", on_click=self.save_public)
            row.addWidget(self.b_pub)
            pc.lay.addLayout(row)
            self.addr_list = label("", "subtle", wrap=True, select=True)
            pc.add(self.addr_list)
            v.addWidget(pc)
        v.addStretch(1)
        return w

    def save_public(self):
        url = self.public.currentText().strip()
        self.act(lambda: self.api.post("/api/ui/settings/public-url", {"url": url}), button=self.b_pub,
                 ok_msg=f"Đã lưu địa chỉ: {url}" if url else "Đã xoá địa chỉ mặc định")

    # --- giao dien
    def _look_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 12, 0, 0)
        c = Card("Giao diện")
        self.light = QRadioButton("Sáng (dễ đọc trên máy chiếu)")
        self.dark = QRadioButton("Tối")
        g = QButtonGroup(w)
        g.addButton(self.light)
        g.addButton(self.dark)
        (self.dark if theme.current.name == "dark" else self.light).setChecked(True)
        c.add(self.light)
        c.add(self.dark)
        c.add(button("Áp dụng", "check", "primary", on_click=self.apply_theme))
        v.addWidget(c)
        v.addStretch(1)
        return w

    def apply_theme(self):
        name = "dark" if self.dark.isChecked() else "light"
        QSettings().setValue("ui/theme", name)
        if self.ctx.controller:
            self.ctx.controller.set_theme(name)

    # --- tai du lieu
    def refresh(self):
        def ok(res):
            me, sysd, users, tg, enroll = res
            self.token.setText((me.get("user") or {}).get("token", ""))
            clear_layout(self.sys_body)
            disk = sysd.get("disk") or {}
            self.sys_body.addWidget(kv_grid([
                ("Tên máy", sysd.get("hostname")), ("Phiên bản", sysd.get("version")), ("Hệ điều hành", sysd.get("platform")),
                ("Thư mục lưu trữ", sysd.get("storage_dir") or "–"), ("Giờ server", fmt.fmt_date(sysd.get("server_time"))),
                ("Ổ lưu trữ", f"còn trống {fmt.fmt_bytes(disk.get('free'))} / {fmt.fmt_bytes(disk.get('total'))}" if disk else "–"),
            ], 140))
            if disk.get("total"):
                used = 100 * (disk.get("used") or 0) / disk["total"]
                set_progress(self.disk_bar, used, disk_kind(used))
            if users is not None:
                self.users = users.get("users") or []
                me_id = self.api.user.get("id")
                self.utable.fill([(u["id"], [u["username"] + (" (bạn)" if u["id"] == me_id else ""),
                                             Pill("Quản trị viên", "info") if u["role"] == "admin" else "Người dùng",
                                             fmt.fmt_date(u.get("created_at"))]) for u in self.users])
                self._usel()
            if tg is not None:
                self._tg_loaded(tg)
            if enroll is not None and hasattr(self, "public"):
                cur = self.public.currentText()
                self.public.clear()
                cands = (enroll.get("addresses") or {}).get("candidates") or []
                for c in cands:
                    self.public.addItem(c["url"])
                self.public.setCurrentText(enroll.get("public_url") or cur or "")
                self.addr_list.setText("Địa chỉ server phát hiện được:\n" + "\n".join(
                    f"• {c['url']}  - {c.get('note') or c.get('kind')}" for c in cands))
            set_ready(self.save_btns, True)

        admin = self.api.is_admin

        def fetch():
            return (self.api.get("/api/ui/me"), self.api.get("/api/ui/system"),
                    self.api.get("/api/ui/users") if admin else None,
                    self.api.get("/api/ui/settings/telegram") if admin else None,
                    self.api.get("/api/ui/enroll") if admin else None)
        self.load("all", fetch, ok)
