"""Man hinh dang nhap: chon server (co luu lich su) va tai khoan. Mat khau khong bao gio luu tren may."""
import os

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QVBoxLayout, QWidget)

from desktop import APP_NAME, icons, tasks, theme
from desktop.api import Api, ApiError, normalize_url
from desktop.widgets import button, label
from shared import config

MAX_SERVERS = 8


def settings():
    return QSettings()


class LoginDialog(QDialog):
    def __init__(self, parent=None, message=None, server=None, username=None):
        super().__init__(parent)
        self.api = None
        self.setWindowTitle(f"{APP_NAME} - Đăng nhập")
        self.setWindowIcon(icons.app_icon())
        self.setMinimumSize(820, 500)
        st = settings()
        servers = st.value("login/servers", [], list) or []

        root = QHBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        panel = QWidget()
        panel.setObjectName("loginPanel")
        pl = QHBoxLayout(panel)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)
        root.addWidget(panel)

        # Ben trai: thuong hieu va gioi thieu
        side = QWidget()
        side.setObjectName("loginSide")
        side.setFixedWidth(300)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(28, 30, 28, 26)
        logo = QLabel()
        logo.setPixmap(icons.app_icon().pixmap(48, 48))
        sl.addWidget(logo)
        sl.addSpacing(10)
        t = QLabel(APP_NAME)
        t.setStyleSheet("color:#ffffff;font-size:17pt;font-weight:600;")
        sl.addWidget(t)
        sub = QLabel("Quản trị sao lưu tập trung cho doanh nghiệp")
        sub.setWordWrap(True)
        sl.addWidget(sub)
        sl.addSpacing(22)
        for ic, text in (("computer", "Nhiều máy trạm qua Tailscale / VPN, không mở cổng trên máy trạm"),
                         ("lock", "Kho mã hoá AES-256, khử trùng lặp, kiểm tra toàn vẹn"),
                         ("cloud", "Bản sao bất biến trên S3 (Object Lock) chống ransomware"),
                         ("activity", "Theo dõi RPO từng máy, cảnh báo Telegram")):
            row = QHBoxLayout()
            i = QLabel()
            i.setPixmap(icons.pixmap(ic, "#9fb6d6", 18))
            row.addWidget(i, 0, Qt.AlignTop)
            tx = QLabel(text)
            tx.setWordWrap(True)
            row.addWidget(tx, 1)
            sl.addLayout(row)
            sl.addSpacing(6)
        sl.addStretch(1)
        ver = QLabel(f"Phiên bản {config.VERSION}")
        ver.setStyleSheet(f"color:{theme.color('side-ink-2')};font-size:9pt;")
        sl.addWidget(ver)
        pl.addWidget(side)

        # Ben phai: form
        form_w = QWidget()
        fl = QVBoxLayout(form_w)
        fl.setContentsMargins(34, 30, 34, 26)
        fl.addWidget(label("Đăng nhập", "h1"))
        fl.addWidget(label("Dùng tài khoản trên server sao lưu.", "muted", wrap=True))
        fl.addSpacing(14)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        form.setFormAlignment(Qt.AlignTop)
        form.setVerticalSpacing(12)
        self.server = QComboBox()
        self.server.setEditable(True)
        self.server.addItems(servers)
        self.server.setCurrentText(server or (servers[0] if servers else ""))
        self.server.lineEdit().setPlaceholderText("http://may-chu.tailnet.ts.net:5000")
        self.server.setToolTip("Địa chỉ Tailscale (MagicDNS hoặc 100.x.y.z) / LAN / tên miền của server")
        form.addRow("Server", self.server)
        self.server_state = label("", "subtle", wrap=True)
        form.addRow("", self.server_state)
        self.user = QLineEdit(username or st.value("login/user", "admin"))
        self.user.setPlaceholderText("Tên đăng nhập")
        form.addRow("Tài khoản", self.user)
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.Password)
        self.pw.setPlaceholderText("Mật khẩu")
        form.addRow("Mật khẩu", self.pw)
        fl.addLayout(form)

        self.adv = QCheckBox("HTTPS dùng chứng chỉ riêng của công ty (CA tự ký)")
        fl.addWidget(self.adv)
        self.ca_row = QWidget()
        cr = QHBoxLayout(self.ca_row)
        cr.setContentsMargins(24, 0, 0, 0)
        self.ca = QLineEdit(st.value("login/ca", ""))
        self.ca.setPlaceholderText("Đường dẫn file CA (.crt / .pem)")
        cr.addWidget(self.ca, 1)
        cr.addWidget(button("Chọn…", on_click=self._pick_ca))
        fl.addWidget(self.ca_row)
        self.adv.toggled.connect(self.ca_row.setVisible)
        self.adv.setChecked(bool(self.ca.text()))
        self.ca_row.setVisible(bool(self.ca.text()))

        fl.addSpacing(6)
        self.err = label(message or "", "errorText", wrap=True)
        self.err.setVisible(bool(message))
        fl.addWidget(self.err)
        fl.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(label("Mật khẩu không được lưu trên máy này.", "subtle"))
        row.addStretch(1)
        self.btn = button("Đăng nhập", "chev", "primary", on_click=self._submit)
        self.btn.setMinimumWidth(140)
        row.addWidget(self.btn)
        fl.addLayout(row)
        pl.addWidget(form_w, 1)

        for ed in (self.server.lineEdit(), self.user, self.pw, self.ca):
            ed.returnPressed.connect(self._enter)
            ed.textChanged.connect(self.err.hide)  # da sua lai thi loi cu khong con dung nua
        self._ping_timer = QTimer(self, singleShot=True, interval=600, timeout=self._ping)
        self.server.currentTextChanged.connect(lambda _t: self._ping_timer.start())
        QTimer.singleShot(0, self, self._ping)
        (self.pw if self.server.currentText() and self.user.text() else self.server).setFocus()

    def _pick_ca(self):
        p, _ = QFileDialog.getOpenFileName(self, "Chọn file CA của server", "", "Chứng chỉ (*.crt *.pem *.cer);;Tất cả (*)")
        if p:
            self.ca.setText(p)

    def _verify(self):
        ca = self.ca.text().strip() if self.adv.isChecked() else ""
        return ca if ca and os.path.isfile(ca) else True

    def _ping(self):
        text = self.server.currentText().strip()
        if not text:
            self.server_state.setText("")
            return
        try:
            api = Api(text, verify=self._verify(), timeout=6)
        except ValueError as e:
            self.server_state.setText(str(e))
            return
        self.server_state.setText("Đang kiểm tra kết nối…")

        def ok(d):
            if self.server.currentText().strip() == text:
                self.server_state.setText(f"✓ Đã thấy server - phiên bản {d.get('version', '?')}")

        def fail(e):
            if self.server.currentText().strip() == text:
                self.server_state.setText(f"✗ {e}")
        tasks.run(api.ping, ok, fail, owner=self)

    def _enter(self):
        """Enter o o nao cung sang o con trong ke tiep, du roi thi dang nhap. Khong dung nut mac dinh cua Qt vi no bam
        luon "Đăng nhập" khi vua go xong ten tai khoan."""
        blank = next((w for w, text in ((self.server, self.server.currentText()), (self.user, self.user.text()),
                                        (self.pw, self.pw.text())) if not text.strip()), None)
        if blank is not None and not blank.hasFocus():
            blank.setFocus()
        elif self.btn.isEnabled():
            self._submit()

    def _submit(self):
        self.err.hide()
        try:
            base = normalize_url(self.server.currentText())
        except ValueError as e:
            return self._fail(str(e))
        if not self.user.text().strip() or not self.pw.text():
            return self._fail("Nhập tài khoản và mật khẩu")
        if self.adv.isChecked() and self.ca.text().strip() and not os.path.isfile(self.ca.text().strip()):
            return self._fail("Không thấy file CA đã chọn")
        api = Api(base, verify=self._verify())
        self.btn.setEnabled(False)
        self.btn.setText("Đang đăng nhập…")
        user, pw = self.user.text().strip(), self.pw.text()
        tasks.run(lambda: api.login(user, pw), lambda _d: self._done(api), self._fail_api, owner=self)

    def _fail_api(self, e):
        self.btn.setEnabled(True)
        self.btn.setText("Đăng nhập")
        self._fail(str(e) if isinstance(e, ApiError) else f"Lỗi: {e}")
        self.pw.selectAll()
        self.pw.setFocus()

    def _fail(self, msg):
        self.err.setText(msg)
        self.err.show()

    def _done(self, api):
        st = settings()
        servers = [api.base] + [s for s in (st.value("login/servers", [], list) or []) if s != api.base]
        st.setValue("login/servers", servers[:MAX_SERVERS])
        st.setValue("login/user", self.user.text().strip())
        st.setValue("login/ca", self.ca.text().strip() if self.adv.isChecked() else "")
        self.pw.clear()
        self.api = api
        self.accept()
