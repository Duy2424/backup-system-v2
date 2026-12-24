"""
May tram: danh sach va chi tiet tung may (RPO rieng, quyen admin, engine), them may moi (dia chi Tailscale/LAN, cau hinh
dan vao agent), thong tin he thong va duyet thu muc qua kenh dieu khien, doi ten, khoa, go may.
"""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPlainTextEdit, QSpinBox, QVBoxLayout, QWidget

from desktop import fmt, tasks, theme
from desktop.os_image import OsImageDialog
from desktop.pages.base import Page
from desktop.picker import RemoteFolderDialog
from desktop.widgets import (Card, Dialog, EmptyState, ListDetail, Table, agent_pill, agent_pill_cell, ask_text, boxed,
                             button, clear_layout, confirm, copy_text, disk_kind, fit_to_screen, hline, kv_grid,
                             label, pill_cell, progress, rpo_pill, rpo_pill_cell, scroll, set_busy, toast)


EXPIRY_CHOICES = (("1 giờ", 1), ("24 giờ", 24), ("3 ngày", 72), ("7 ngày", 168))
MAX_JOBS = 8  # nhu MAX_JOBS_LIMIT cua server
LIVE = ("last_seen", "running_jobs", "current_job")  # doi lien tuc, chi thay chu chu khong ve lai ca khung chi tiet
CODE_STATUS = {"active": ("Còn hiệu lực", "ok"), "used": ("Đã dùng hết", ""), "expired": ("Hết hạn", ""),
               "revoked": ("Đã thu hồi", "err")}


def install_cmd(url, code):
    return f"powershell -ExecutionPolicy Bypass -File deploy\\agent\\cai_dat_agent.ps1 -ServerUrl {url} -Token {code}"


def mode_text(n):
    return f"Đa luồng, tối đa {n} tác vụ cùng lúc" if n > 1 else "Đơn luồng, lần lượt từng tác vụ"


def from_1_7(a):
    """Agent truoc 1.7 dang chay mot viec thi khong hoi them, chon da luong cung nhu khong. No cung chua biet tao anh he
    dieu hanh."""
    try:
        return tuple(int(x) for x in (a.get("version") or "").split(".")[:2]) >= (1, 7)
    except ValueError:
        return True


class ModeBox(QComboBox):
    """Chon don luong hay da luong, chon la doi ngay."""

    def __init__(self, n):
        super().__init__()
        self.addItems([mode_text(i + 1) for i in range(MAX_JOBS)])
        self.setCurrentIndex(n - 1)
        self.setMaxVisibleItems(MAX_JOBS)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)  # khung chi tiet hep thi co lai theo
        self.setToolTip("Có hiệu lực ngay. Tác vụ đang chạy vẫn chạy tiếp.")

    def wheelEvent(self, e):
        e.ignore()  # dang cuon trang ma lan qua day thi khong duoc doi


class AddMachineDialog(Dialog):
    def __init__(self, parent, api, known_ids):
        super().__init__(parent)
        self.api = api
        self.known = set(known_ids) or None  # None: chua co may nao, hoac mo khi danh sach may chua tai xong
        self.info = None
        self.created = None   # ket qua tao ma dang ky; ma chi hien mot lan, khong lay lai duoc tu server
        self._seen_new = set()
        self.setWindowTitle("Thêm máy trạm")
        fit_to_screen(self, 800, 780)
        # Noi dung nam trong vung cuon, chan trang (nut Dong) nam ngoai, de man hinh thap hay zoom 125-150% van dong
        # duoc
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(20, 18, 20, 10)
        v.setSpacing(10)
        v.addWidget(label("Thêm máy trạm", "h1"))
        v.addWidget(label("Máy mới đăng ký bằng MÃ ĐĂNG KÝ (có hạn, dùng cho số máy định trước) rồi nhận khoá riêng "
                          "của máy; agent đăng ký xong tự xoá mã khỏi file cấu hình. Máy trạm không giữ token tài "
                          "khoản. Gỡ máy là thu hồi khoá ngay - thêm lại máy đó cần mã mới.", "muted", wrap=True))

        steps = [
            "Cài Tailscale trên máy trạm, đăng nhập cùng tailnet với server (hoặc nối VPN / cùng mạng LAN).",
            "Chép bộ cài agent sang máy trạm (thư mục chương trình hoặc BackupAgent.exe).",
            "Bấm Tạo mã đăng ký, dán cấu hình vào agent\\agent_config.txt (tạo thêm file mật khẩu kho nếu dùng "
            "ENGINE=v2) - hoặc dùng luôn lệnh cài đặt bên dưới.",
            "PowerShell quyền Administrator: deploy\\agent\\cai_dat_agent.ps1 - agent chạy nền bằng SYSTEM khi máy "
            "khởi động; thư mục chương trình bị khoá chỉ Administrators/SYSTEM được sửa.",
            "Máy tự xuất hiện trong danh sách sau vài giây; mã đăng ký bị trừ 1 lượt.",
        ]
        for i, s in enumerate(steps, 1):
            row = QHBoxLayout()
            n = label(str(i), "pill")
            n.setProperty("kind", "info")
            n.setFixedWidth(26)
            n.setAlignment(Qt.AlignCenter)
            row.addWidget(n, 0, Qt.AlignTop)
            row.addWidget(label(s, wrap=True), 1)
            v.addLayout(row)

        v.addWidget(hline())
        v.addWidget(label("Địa chỉ server cho máy trạm", "h3"))
        self.addr = QComboBox()
        self.addr.setEditable(True)
        self.addr.currentTextChanged.connect(self._render)
        v.addWidget(self.addr)
        self.addr_note = label("", "subtle", wrap=True)
        v.addWidget(self.addr_note)
        if api.is_admin:
            self.save_addr = button("Lưu làm địa chỉ mặc định cho mọi máy", "check", on_click=self._save_public)
            self.save_addr.setEnabled(False)  # o dia chi con trong, luu luc nay la xoa dia chi mac dinh
            v.addWidget(self.save_addr, 0, Qt.AlignLeft)

        v.addWidget(label("Mã đăng ký", "h3"))
        gen = QHBoxLayout()
        gen.addWidget(label("Hiệu lực", "subtle"))
        self.expiry = QComboBox()
        for text, hours in EXPIRY_CHOICES:
            self.expiry.addItem(text, hours)
        self.expiry.setCurrentIndex(1)
        gen.addWidget(self.expiry)
        gen.addSpacing(12)
        gen.addWidget(label("Số máy dùng được", "subtle"))
        self.uses = QSpinBox()
        self.uses.setRange(1, 500)
        self.uses.setValue(1)
        self.uses.setToolTip("Mỗi máy đăng ký trừ 1 lượt; hết lượt / hết hạn thì mã vô hiệu. Cài hàng loạt: đặt "
                             "bằng số máy sẽ cài.")
        gen.addWidget(self.uses)
        gen.addStretch(1)
        self.gen_btn = button("Tạo mã đăng ký", "key", "primary", on_click=self._create)
        gen.addWidget(self.gen_btn)
        v.addLayout(gen)
        cr = QHBoxLayout()
        self.code = QLineEdit()
        self.code.setObjectName("mono")
        self.code.setReadOnly(True)
        self.code.setPlaceholderText("Chưa tạo mã")
        cr.addWidget(self.code, 1)
        copy_code = button("Chép mã", "copy", on_click=lambda: copy_text(self.code.text(), "Đã chép mã đăng ký"))
        cr.addWidget(copy_code)
        v.addLayout(cr)
        self.code_note = label("Mã chỉ hiện MỘT lần ngay sau khi tạo - server chỉ lưu mã đã băm.", "subtle", wrap=True)
        v.addWidget(self.code_note)

        hdr = QHBoxLayout()
        hdr.addWidget(label("Cấu hình agent_config.txt", "h3"), 1)
        copy_cfg = button("Chép cấu hình", "copy",
                          on_click=lambda: copy_text(self.cfg.toPlainText(), "Đã chép cấu hình agent"))
        hdr.addWidget(copy_cfg)
        v.addLayout(hdr)
        self.cfg = QPlainTextEdit()
        self.cfg.setObjectName("mono")
        self.cfg.setReadOnly(True)
        self.cfg.setMinimumHeight(110)
        self.cfg.setPlaceholderText("Bấm Tạo mã đăng ký để có cấu hình dán vào agent\\agent_config.txt")
        v.addWidget(self.cfg, 1)
        ch = QHBoxLayout()
        ch.addWidget(label("Hoặc lệnh cài đặt (PowerShell Administrator, trong thư mục chương trình)", "h3"), 1)
        copy_cmd = button("Chép lệnh", "copy", on_click=lambda: copy_text(self.cmd.text(), "Đã chép lệnh cài đặt"))
        ch.addWidget(copy_cmd)
        v.addLayout(ch)
        self.cmd = QLineEdit()
        self.cmd.setObjectName("mono")
        self.cmd.setReadOnly(True)
        self.cmd.setPlaceholderText("Bấm Tạo mã đăng ký để có lệnh cài đặt")
        v.addWidget(self.cmd)
        self.copy_btns = (copy_code, copy_cfg, copy_cmd)
        for b in self.copy_btns:
            b.setEnabled(False)  # chua co ma thi chua co gi de chep

        v.addWidget(label("Mã đã tạo", "h3"))
        self.codes = Table(["Mã", "Đã dùng", "Hết hạn", "Trạng thái", "Tạo bởi", ""], stretch=4)
        self.codes.setMaximumHeight(160)
        v.addWidget(self.codes)

        outer.addWidget(scroll(body), 1)
        footw = QWidget()
        foot = QHBoxLayout(footw)
        foot.setContentsMargins(20, 8, 20, 14)
        self.live = label("Đang chờ máy mới kết nối…", "subtle")
        foot.addWidget(self.live, 1)
        foot.addWidget(button("Đóng", on_click=self.accept))
        outer.addWidget(footw)

        tasks.run(lambda: api.get("/api/ui/enroll"), self._loaded, lambda e: self.live.setText(f"✗ {e}"), owner=self)
        self._load_codes()
        if self.known is None:
            self._check_new()
        self._watch = QTimer(self, timeout=self._check_new, interval=3000)
        self._watch.start()

    def _loaded(self, d):
        self.info = d
        self.addr.blockSignals(True)
        self.addr.clear()
        notes = {}
        for c in (d.get("addresses") or {}).get("candidates") or []:
            self.addr.addItem(c["url"])
            notes[c["url"]] = c.get("note") or c.get("kind")
        self._notes = notes
        url = d.get("server_url") or ""
        if url and self.addr.findText(url) < 0:
            self.addr.insertItem(0, url)
            notes[url] = "Địa chỉ mặc định đã lưu" if d.get("public_url") else "Địa chỉ app đang dùng"
        self.addr.setCurrentText(url)
        self.addr.blockSignals(False)
        self._render()

    def _url(self):
        return self.addr.currentText().strip().rstrip("/")

    def _render(self, *_):
        url = self._url()
        if self.info is not None:
            note = getattr(self, "_notes", {}).get(url, "")
            warn = " - KHÔNG dùng được từ máy khác!" if url.split("//", 1)[-1].startswith(("127.", "localhost")) else ""
            self.addr_note.setText((note or "") + warn)
        if self.api.is_admin:
            self.save_addr.setEnabled(bool(url))
        for b in self.copy_btns:
            b.setEnabled(bool(self.created))
        if not self.created:
            self.cfg.setPlainText("")
            self.cmd.setText("")
            return
        url = url or self.created.get("server_url") or ""  # o trong (tai loi, vua xoa) thi dung dia chi server da chon
        lines = (self.created.get("config_text") or "").splitlines()
        self.cfg.setPlainText("\n".join(f"SERVER_URL={url}" if ln.startswith("SERVER_URL=") else ln
                                        for ln in lines) + "\n")
        self.cmd.setText(install_cmd(url, self.created.get("code") or ""))
        self.cmd.setCursorPosition(0)  # lenh dai hon o, hien phan dau chu khong phai phan duoi

    def _create(self):
        body = {"hours": self.expiry.currentData(), "uses": self.uses.value(), "server_url": self._url() or None}
        set_busy(self.gen_btn, True, "Đang tạo…")

        def ok(d):
            set_busy(self.gen_btn, False)
            self.created = d
            t = d.get("token") or {}
            self.code.setText(d.get("code") or "")
            self.code_note.setText(f"Mã #{t.get('id')} · dùng cho {t.get('max_uses')} máy · hết hạn "
                                   f"{fmt.fmt_date(t.get('expires_at'))}. Mã chỉ hiện MỘT lần: đóng cửa sổ này là "
                                   f"không xem lại được (cần thì tạo mã mới).")
            self._render()
            self._load_codes()

        def err(e):
            set_busy(self.gen_btn, False)
            toast(str(e), "err")
        tasks.run(lambda: self.api.post("/api/ui/enroll-tokens", body), ok, err, owner=self)

    def _load_codes(self):
        tasks.run(lambda: self.api.get("/api/ui/enroll-tokens"), self._codes_loaded, lambda _e: None, owner=self)

    def _codes_loaded(self, d):
        rows = []
        for t in (d.get("tokens") or [])[:30]:
            text, kind = CODE_STATUS.get(t.get("status"), (t.get("status") or "?", ""))
            act = ""
            if t.get("status") == "active":
                act = button("Thu hồi", "x", "danger", on_click=lambda _c=False, t=t: self._revoke(t))
                act.setProperty("compact", True)  # vua dong 38 px cua bang, nut thuong bi cat mat vien duoi
            rows.append((t["id"], [(f"#{t['id']}", t.get("note")), f"{t.get('uses')}/{t.get('max_uses')}",
                                   fmt.fmt_date(t.get("expires_at")), pill_cell(text, kind),
                                   t.get("created_by") or "–", act]))
        self.codes.fill(rows)

    def _revoke(self, t):
        if not confirm(self, "Thu hồi mã đăng ký", f"Thu hồi mã #{t['id']}?",
                       ["Máy chưa đăng ký không dùng được mã này nữa",
                        "Máy đã đăng ký bằng mã này KHÔNG bị ảnh hưởng (muốn chặn máy: Khoá / Gỡ máy)"],
                       "Thu hồi", danger=True):
            return

        def ok(_d):
            toast(f"Đã thu hồi mã #{t['id']}")
            if self.created and (self.created.get("token") or {}).get("id") == t["id"]:
                self.created = None
                self.code.setText("")
                self.code_note.setText(f"Mã #{t['id']} đã thu hồi.")
                self._render()
            self._load_codes()
        tasks.run(lambda: self.api.delete(f"/api/ui/enroll-tokens/{t['id']}"), ok, lambda e: toast(str(e), "err"),
                  owner=self)

    def _save_public(self):
        url = self._url()
        tasks.run(lambda: self.api.post("/api/ui/settings/public-url", {"url": url}),
                  lambda _d: toast(f"Đã lưu địa chỉ mặc định: {url}"), lambda e: toast(str(e), "err"), owner=self)

    def _check_new(self):
        def ok(d):
            agents = d.get("agents") or []
            if self.known is None:  # lan tra loi dau la moc, may xuat hien sau do moi la may moi
                self.known = {a["id"] for a in agents}
            new = [a for a in agents if a["id"] not in self.known]
            if new:
                self.live.setText("✓ Máy mới đã kết nối: " + ", ".join(a["name"] for a in new))
                self.live.setObjectName("okText")
                theme.repolish(self.live)
                ids = {a["id"] for a in new}
                if ids != self._seen_new:  # may moi vua dang ky thi so luot da dung cua ma doi
                    self._seen_new = ids
                    self._load_codes()
        tasks.run(lambda: self.api.get("/api/ui/agents"), ok, lambda _e: None, owner=self)

    def done(self, r):
        self._watch.stop()
        super().done(r)


class SysinfoDialog(Dialog):
    def __init__(self, parent, api, agent):
        super().__init__(parent)
        self.setWindowTitle(f"Thông tin hệ thống - {agent['name']}")
        fit_to_screen(self, 640, 600)
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(20, 18, 20, 16)
        self.v.addWidget(label(agent["name"], "h1"))
        self.state = label("Đang hỏi máy trạm (tối đa 20 giây)…", "muted", wrap=True)
        self.v.addWidget(self.state)
        self.body = QVBoxLayout()
        self.v.addLayout(self.body)
        self.v.addStretch(1)  # chua co gi trong body thi ten may va thong bao van nam tren cung
        foot = QHBoxLayout()
        foot.addStretch(1)
        close = button("Đóng", on_click=self.accept)
        close.setDefault(True)
        foot.addWidget(close)
        self.v.addLayout(foot)
        tasks.run(lambda: api.get(f"/api/ui/agents/{agent['id']}/sysinfo", timeout=30), self._ok,
                  lambda e: self.state.setText(f"✗ {e}"), owner=self)

    def _ok(self, d):
        self.state.setText(f"Lấy lúc {fmt.fmt_time(d.get('time'))}")
        mem = d.get("memory") or {}
        up = d.get("uptime_seconds")
        pairs = [
            ("Tên máy", d.get("hostname")), ("Hệ điều hành", d.get("os")),
            ("CPU", f"{d.get('cpu_count') or '?'} luồng · {d.get('machine') or ''}"),
            ("Bộ nhớ", f"{fmt.fmt_bytes(mem.get('total'))} · còn trống {fmt.fmt_bytes(mem.get('free'))} "
                       f"({mem.get('load')}% đang dùng)" if mem else "–"),
            ("Đã chạy", fmt.fmt_duration(up) if up else "–"),
            ("Địa chỉ IP", ", ".join(d.get("ips") or []) or "–"),
            ("Agent", f"{d.get('agent_version')} · Python {d.get('python')} · engine {d.get('engine')}"),
            ("Quyền quản trị", "Có (SYSTEM / Administrator)" if d.get("elevated") else
             "Không: vẫn sao lưu được, Windows chỉ từ chối khi khôi phục cấu hình mạng"),
            ("Server", d.get("server_url")), ("Kho v2", d.get("v2_repo") or "– (engine v1)"),
        ]
        self.body.addWidget(kv_grid(pairs, 130))
        self.body.addSpacing(8)
        self.body.addWidget(label("Ổ đĩa", "h3"))
        for disk in d.get("disks") or []:
            total, free = disk.get("total") or 0, disk.get("free") or 0
            used = 100 * (total - free) / total if total else 0
            row = QHBoxLayout()
            row.addWidget(label(disk.get("drive"), "h3"))
            row.addWidget(progress(used, disk_kind(used)), 1)
            row.addWidget(label(f"còn {fmt.fmt_bytes(free)} / {fmt.fmt_bytes(total)}", "muted"))
            self.body.addWidget(boxed(row))


class AgentsPage(Page):
    key = "agents"
    title = "Máy trạm"
    subtitle = "Các máy được bảo vệ - mỗi máy có khoá riêng, RPO riêng"
    icon = "computer"
    refresh_ms = 5000

    def header_actions(self):
        return (button("Làm mới", "refresh", on_click=self.refresh),
                button("Thêm máy", "plus", "primary", on_click=self.add_machine))

    def build(self):
        self.agents, self.mode, self._detail_sig = [], None, ""
        left = Card(None).set_flush()
        self.table = Table(["Máy", "Trạng thái", "Điều khiển", "Địa chỉ IP", "RPO", "Sao lưu gần nhất",
                            "Phiên bản", "Engine"], stretch=0, optional=(7, 6, 3, 2), min_stretch=170)
        self.table.itemSelectionChanged.connect(self._show_detail)
        self.table.activated_id.connect(lambda _i: self.sysinfo())
        left.add(self.table, 1)
        self.empty = EmptyState("computer", "Chưa có máy trạm nào",
                                "Bấm Thêm máy để lấy cấu hình cho agent trên máy cần sao lưu.",
                                button("Thêm máy", "plus", "primary", on_click=self.add_machine))
        left.add(self.empty)
        split = ListDetail(left)
        self.detail, self.dl = split.card, split.body
        self.lay.addWidget(split, 1)
        self._render_detail(None)

    def open_with(self, select=None, add=False, **_):
        self._want = select
        if add:
            QTimer.singleShot(0, self, self.add_machine)

    def refresh(self):
        self.load("agents", lambda: self.api.get("/api/ui/agents"), self._loaded)

    def _loaded(self, d):
        self.agents = d.get("agents") or []
        rows = []
        for a in self.agents:
            ctrl = pill_cell(*(("Đã nối", "ok") if a.get("connected") else ("Chưa nối", "")),
                             tip="Kênh điều khiển (duyệt thư mục, thông tin hệ thống) qua long-poll từ agent")
            rpo = a.get("rpo") or {}
            name_tip = f"{a.get('hostname')} · mã {a.get('uid') or 'chưa đăng ký (bản cũ)'}"
            rows.append((a["id"], [(a["name"], name_tip), agent_pill_cell(a), ctrl, a.get("ip") or "–",
                                   rpo_pill_cell(rpo) if a.get("last_backup") or rpo else "–",
                                   (fmt.fmt_relative(a.get("last_backup")), rpo.get("message")),
                                   a.get("version") or "–", (a.get("engine") or "–").upper()]))
        self.table.fill(rows)
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        want = getattr(self, "_want", None)
        if want is not None and want in self.table._ids:
            self.table.selectRow(self.table._ids.index(want))
            self._want = None
        elif self.table.selected_id() is None and rows:
            self.table.selectRow(0)
        self._show_detail()

    def _current(self):
        aid = self.table.selected_id()
        return next((a for a in self.agents if a["id"] == aid), None)

    def _show_detail(self):
        a = self._current()
        sig = repr(sorted((k, v) for k, v in a.items() if k not in LIVE)) if a else None
        # Khong doi thi khong ve lai, khoi nhap nhay moi lan tu lam moi. Danh sach chon dang so xuong thi doi lan sau
        if sig != self._detail_sig and not (self.mode and self.mode.view().isVisible()):
            self._detail_sig = sig
            self._render_detail(a)
        elif a:
            self._show_live(a)

    def _show_live(self, a):
        self.doing.setText("\n".join(fmt.doing(a)) or "–")
        self.seen.setText(fmt.fmt_relative(a.get("last_seen")))

    def _render_detail(self, a):
        clear_layout(self.dl)
        self.mode = None
        if not a:
            self.dl.addWidget(label("Chọn một máy để xem chi tiết.", "muted"))
            self.dl.addStretch(1)
            return
        top = QHBoxLayout()
        top.addWidget(label(a["name"], "h2", wrap=True), 1)
        top.addWidget(agent_pill(a), 0, Qt.AlignTop)
        self.dl.addLayout(top)
        if a.get("display_name") and a["display_name"] != a["hostname"]:
            self.dl.addWidget(label(f"Tên máy: {a['hostname']}", "subtle"))
        rpo = a.get("rpo") or {}
        if rpo:
            r = QHBoxLayout()
            r.addWidget(rpo_pill(rpo))
            r.addWidget(label(rpo.get("message") or "", "muted", wrap=True), 1)
            self.dl.addLayout(r)
        elev = a.get("elevated")
        self.doing, self.seen = label("", wrap=True, select=True), label("", wrap=True, select=True)
        self._show_live(a)
        self.dl.addWidget(kv_grid([
            ("Mã máy", a.get("uid") or "Chưa đăng ký (agent bản cũ - cần mã đăng ký)"),
            ("Hệ điều hành", a.get("os") or a.get("platform")),
            ("Quyền quản trị", "–" if elev is None else ("Có" if elev else "KHÔNG - cần chạy bằng SYSTEM")),
            ("Địa chỉ IP", a.get("ip")), ("Phiên bản agent", a.get("version")),
            ("Engine", (a.get("engine") or "–").upper()),
            ("Liên lạc gần nhất", self.seen),
            ("Đăng ký lúc", (fmt.fmt_date(a.get("enrolled_at")) if a.get("enrolled_at") else "–")
             + (f" · mã #{a['enroll_token_id']}" if a.get("enroll_token_id") else "")),
            ("Đang làm", self.doing),
        ], 120))
        if a.get("max_jobs"):  # server ban cu khong gui
            self.dl.addWidget(label("Cách chạy tác vụ", "muted"))
            if from_1_7(a):
                self.mode = ModeBox(a["max_jobs"])
                self.mode.activated.connect(lambda i: self.set_mode(a, i + 1))
            self.dl.addWidget(self.mode or label("Lần lượt từng tác vụ. Cập nhật agent để chạy nhiều tác vụ cùng lúc.",
                                                 wrap=True))
        if elev is False:
            warn = label("Agent không chạy bằng quyền quản trị: vẫn sao lưu được nhưng Windows sẽ từ chối khi khôi phục IP, "
                         "tường lửa, route. Cài lại bằng deploy\\agent\\cai_dat_agent.ps1.", "errorText", wrap=True)
            self.dl.addWidget(warn)
        self.dl.addWidget(hline())
        live = a.get("connected")
        b_backup = button("Sao lưu máy này", "upload", "primary",
                          on_click=lambda: self.ctx.navigate("backup", agent_id=a["id"]))
        b_backup.setEnabled(not a.get("disabled"))
        self.dl.addWidget(b_backup)
        b_restore = button("Khôi phục về máy này", "restore", on_click=lambda: self.ctx.navigate("backups", agent_id=a["id"]))
        self.dl.addWidget(b_restore)
        b_image = button("Sao lưu hệ điều hành…", "computer", on_click=lambda: self.os_image(a))
        b_image.setEnabled(not a.get("disabled"))
        self.dl.addWidget(b_image)
        row = QHBoxLayout()
        b_fs = button("Duyệt thư mục", "folder", on_click=lambda: self.browse(a))
        b_info = button("Thông tin hệ thống", "info", on_click=self.sysinfo)
        for b in (b_fs, b_info):
            b.setEnabled(bool(live))
            b.setToolTip("" if live else "Máy chưa nối kênh điều khiển (agent tắt hoặc mất mạng)")
            row.addWidget(b)
        self.dl.addLayout(row)
        row2 = QHBoxLayout()
        row2.addWidget(button("Đổi tên", "edit", on_click=lambda: self.rename(a)))
        lock = button("Mở khoá" if a.get("disabled") else "Khoá máy", "unlock" if a.get("disabled") else "lock",
                      on_click=lambda: self.toggle_lock(a))
        row2.addWidget(lock)
        self.dl.addLayout(row2)
        self.dl.addWidget(button("Gỡ máy khỏi hệ thống", "trash", "danger", on_click=lambda: self.remove(a)))
        self.dl.addStretch(1)

    # --- thao tac
    def add_machine(self):
        AddMachineDialog(self, self.api, [a["id"] for a in self.agents]).exec()
        self.refresh()

    def sysinfo(self):
        a = self._current()
        if a:
            SysinfoDialog(self, self.api, a).exec()

    def os_image(self, a):
        self.job_dialog(OsImageDialog(self, self.api, a, old_agent=not from_1_7(a)))

    def browse(self, a):
        RemoteFolderDialog(self, self.api, a["id"], a["name"], "Duyệt thư mục", allow_files=True, pick=False).exec()

    def rename(self, a):
        name = ask_text(self, "Đổi tên máy", f"Tên hiển thị cho máy {a['hostname']} (để trống = dùng tên máy):",
                        a.get("display_name") or "", "vd Kế toán 01")
        if name is None:
            return
        self.act(lambda: self.api.patch(f"/api/ui/agents/{a['id']}", {"display_name": name}),
                 lambda _r: self.refresh(), ok_msg="Đã đổi tên máy")

    def set_mode(self, a, n):
        def failed(e):
            if getattr(e, "status", None) != 401:
                toast(str(e), "err")
            self._detail_sig = ""  # hien lai che do dang dung
            self._show_detail()
        if n != a["max_jobs"]:
            self.act(lambda: self.api.patch(f"/api/ui/agents/{a['id']}", {"max_jobs": n}), lambda _r: self.refresh(),
                     ok_msg=f"{a['name']}: {mode_text(n)}", on_err=failed)

    def toggle_lock(self, a):
        if not a.get("disabled") and not confirm(
                self, "Khoá máy", f"Khoá máy {a['name']}?",
                ["Agent trên máy bị từ chối ngay ở lần liên lạc tới", "Không giao được tác vụ mới cho máy này",
                 "Bản sao lưu cũ của máy vẫn giữ nguyên; mở khoá lại được bất cứ lúc nào"], "Khoá máy", danger=True):
            return
        self.act(lambda: self.api.patch(f"/api/ui/agents/{a['id']}", {"disabled": not a.get("disabled")}),
                 lambda _r: self.refresh(), ok_msg="Đã mở khoá máy" if a.get("disabled") else "Đã khoá máy")

    def remove(self, a):
        if not confirm(self, "Gỡ máy", f"Gỡ máy {a['name']} khỏi hệ thống?",
                       ["Khoá của máy bị thu hồi ngay; agent KHÔNG tự đăng ký lại - muốn thêm lại máy cần mã "
                        "đăng ký mới (Thêm máy)",
                        "Tác vụ đang chờ của máy bị huỷ, lịch của máy bị tắt",
                        "Bản sao lưu đã có KHÔNG bị xoá"], "Gỡ máy", danger=True):
            return
        self.act(lambda: self.api.delete(f"/api/ui/agents/{a['id']}"), lambda _r: self.refresh(),
                 ok_msg=f"Đã gỡ máy {a['name']}")
