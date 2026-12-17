"""
May tram: danh sach + chi tiet tung may (RPO rieng, quyen admin, engine), them may moi (dia chi Tailscale/LAN,
cau hinh dan vao agent), thong tin he thong va duyet thu muc qua kenh dieu khien, doi ten / khoa / go may.
"""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QDialog, QFrame, QHBoxLayout, QLineEdit, QPlainTextEdit, QSplitter,
                               QVBoxLayout, QWidget)

from desktop import fmt, tasks, theme
from desktop.pages.base import Page
from desktop.widgets import (Card, EmptyState, Table, agent_pill, agent_pill_cell, ask_text, button, confirm,
                             copy_text, hline, kv_grid, label, pill_cell, progress, rpo_pill, rpo_pill_cell, scroll, toast)


class AddMachineDialog(QDialog):
    def __init__(self, parent, api, known_ids):
        super().__init__(parent)
        self.api, self.known = api, set(known_ids)
        self.info = None
        self.setWindowTitle("Thêm máy trạm")
        self.resize(760, 680)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(12)
        v.addWidget(label("Thêm máy trạm", "h1"))
        v.addWidget(label("Agent chủ động kết nối tới server (không cần mở cổng trên máy trạm), tự đăng ký và nhận "
                          "khoá riêng của máy. Quản trị viên khoá / gỡ từng máy mà không ảnh hưởng máy khác.",
                          "muted", wrap=True))

        steps = [
            "Cài Tailscale trên máy trạm, đăng nhập cùng tailnet với server (hoặc nối VPN / cùng mạng LAN).",
            "Chép bộ cài agent sang máy trạm (thư mục chương trình hoặc BackupAgent.exe).",
            "Dán cấu hình bên dưới vào agent\\agent_config.txt (và tạo file mật khẩu kho nếu dùng ENGINE=v2).",
            "PowerShell quyền Administrator: deploy\\agent\\cai_dat_agent.ps1 - agent chạy nền bằng SYSTEM khi máy khởi động.",
            "Máy tự xuất hiện trong danh sách sau vài giây.",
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
            v.addWidget(self.save_addr, 0, Qt.AlignLeft)

        v.addWidget(label("Token đăng ký (token tài khoản - chỉ dùng lần đầu, sau đó máy dùng khoá riêng)", "h3"))
        tr = QHBoxLayout()
        self.token = QLineEdit()
        self.token.setReadOnly(True)
        self.token.setEchoMode(QLineEdit.Password)
        tr.addWidget(self.token, 1)
        show = button("Hiện", "eye", on_click=lambda: self.token.setEchoMode(
            QLineEdit.Normal if self.token.echoMode() == QLineEdit.Password else QLineEdit.Password))
        tr.addWidget(show)
        tr.addWidget(button("Chép", "copy", on_click=lambda: copy_text(self.token.text(), "Đã chép token")))
        v.addLayout(tr)

        hdr = QHBoxLayout()
        hdr.addWidget(label("Cấu hình agent_config.txt", "h3"), 1)
        hdr.addWidget(button("Chép cấu hình", "copy", "primary",
                             on_click=lambda: copy_text(self.cfg.toPlainText(), "Đã chép cấu hình agent")))
        v.addLayout(hdr)
        self.cfg = QPlainTextEdit()
        self.cfg.setObjectName("mono")
        self.cfg.setReadOnly(True)
        self.cfg.setMinimumHeight(130)
        v.addWidget(self.cfg, 1)

        foot = QHBoxLayout()
        self.live = label("Đang chờ máy mới kết nối…", "subtle")
        foot.addWidget(self.live, 1)
        foot.addWidget(button("Đóng", on_click=self.accept))
        v.addLayout(foot)

        tasks.run(lambda: api.get("/api/ui/enroll"), self._loaded, lambda e: self.live.setText(f"✗ {e}"), owner=self)
        self._watch = QTimer(self, timeout=self._check_new, interval=3000)
        self._watch.start()

    def _loaded(self, d):
        self.info = d
        self.token.setText(d.get("token") or "")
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

    def _render(self, *_):
        if not self.info:
            return
        url = self.addr.currentText().strip().rstrip("/")
        note = getattr(self, "_notes", {}).get(url, "")
        warn = ""
        if url.split("//", 1)[-1].startswith(("127.", "localhost")):
            warn = " - KHÔNG dùng được từ máy khác!"
        self.addr_note.setText((note or "") + warn)
        lines = self.info.get("config_text", "").splitlines()
        out = [f"SERVER_URL={url}" if ln.startswith("SERVER_URL=") else ln for ln in lines]
        self.cfg.setPlainText("\n".join(out) + "\n")

    def _save_public(self):
        url = self.addr.currentText().strip().rstrip("/")
        tasks.run(lambda: self.api.post("/api/ui/settings/public-url", {"url": url}),
                  lambda _d: toast(f"Đã lưu địa chỉ mặc định: {url}"), lambda e: toast(str(e), "err"), owner=self)

    def _check_new(self):
        def ok(d):
            new = [a for a in d.get("agents") or [] if a["id"] not in self.known]
            if new:
                self.live.setText("✓ Máy mới đã kết nối: " + ", ".join(a["name"] for a in new))
                self.live.setObjectName("okText")
                theme.repolish(self.live)
        tasks.run(lambda: self.api.get("/api/ui/agents"), ok, lambda _e: None, owner=self)

    def done(self, r):
        self._watch.stop()
        super().done(r)


class SysinfoDialog(QDialog):
    def __init__(self, parent, api, agent):
        super().__init__(parent)
        self.setWindowTitle(f"Thông tin hệ thống - {agent['name']}")
        self.resize(640, 600)
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(20, 18, 20, 16)
        self.v.addWidget(label(agent["name"], "h1"))
        self.state = label("Đang hỏi máy trạm (tối đa 20 giây)…", "muted")
        self.v.addWidget(self.state)
        self.body = QVBoxLayout()
        self.v.addLayout(self.body, 1)
        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(button("Đóng", on_click=self.accept))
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
             "KHÔNG - sao lưu / khôi phục cấu hình mạng sẽ lỗi"),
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
            pb = progress(used, "err" if used > 90 else None)
            row.addWidget(pb, 1)
            row.addWidget(label(f"còn {fmt.fmt_bytes(free)} / {fmt.fmt_bytes(total)}", "muted"))
            w = QWidget()
            w.setLayout(row)
            self.body.addWidget(w)
        self.body.addStretch(1)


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
        self.agents = []
        self.split = QSplitter()
        self.split.setChildrenCollapsible(False)
        left = Card(None)
        left.set_flush()
        self.table = Table(["Máy", "Trạng thái", "Điều khiển", "Địa chỉ IP", "RPO", "Sao lưu gần nhất",
                            "Phiên bản", "Engine"], stretch=0)
        self.table.itemSelectionChanged.connect(self._show_detail)
        self.table.activated_id.connect(lambda _i: self.sysinfo())
        left.add(self.table, 1)
        self.empty = EmptyState("computer", "Chưa có máy trạm nào",
                                "Bấm Thêm máy để lấy cấu hình cho agent trên máy cần sao lưu.",
                                button("Thêm máy", "plus", "primary", on_click=self.add_machine))
        left.add(self.empty)
        self.empty.hide()
        self.split.addWidget(left)

        self.detail = QFrame()
        self.detail.setObjectName("card")
        self.detail.setMinimumWidth(340)
        self.detail.setMaximumWidth(440)
        self.dl = QVBoxLayout(self.detail)
        self.dl.setContentsMargins(18, 16, 18, 16)
        self.split.addWidget(scroll(self.detail))
        self.split.setStretchFactor(0, 1)
        self.split.setSizes([900, 380])
        self.lay.addWidget(self.split, 1)
        self._render_detail(None)

    def open_with(self, select=None, add=False, **_):
        self._want = select
        if add:
            QTimer.singleShot(0, self.add_machine)

    def refresh(self):
        self.load("agents", lambda: self.api.get("/api/ui/agents"), self._loaded)

    def _loaded(self, d):
        self.agents = d.get("agents") or []
        rows = []
        for a in self.agents:
            ctrl = pill_cell(*(("Đã nối", "ok") if a.get("connected") else ("Chưa nối", "")),
                             tip="Kênh điều khiển (duyệt thư mục, thông tin hệ thống) qua long-poll từ agent")
            rpo = a.get("rpo") or {}
            name_tip = f"{a.get('hostname')} · mã {a.get('uid') or 'token cũ'}"
            rows.append((a["id"], [(a["name"], name_tip), agent_pill_cell(a), ctrl, a.get("ip") or "–",
                                   rpo_pill_cell(rpo.get("status")) if a.get("last_backup") or rpo else "–",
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
        sig = repr(sorted((k, v) for k, v in a.items() if k != "last_seen")) if a else None
        if sig == getattr(self, "_detail_sig", ""):
            return  # khong doi -> khong ve lai (tranh nhap nhay moi lan tu lam moi)
        self._detail_sig = sig
        self._render_detail(a)

    def _render_detail(self, a):
        while self.dl.count():
            it = self.dl.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
            elif it.layout():
                it.layout().deleteLater()
        if not a:
            self.dl.addWidget(label("Chọn một máy để xem chi tiết.", "muted"))
            self.dl.addStretch(1)
            return
        top = QHBoxLayout()
        top.addWidget(label(a["name"], "h2"), 1)
        top.addWidget(agent_pill(a))
        self.dl.addLayout(top)
        if a.get("display_name") and a["display_name"] != a["hostname"]:
            self.dl.addWidget(label(f"Tên máy: {a['hostname']}", "subtle"))
        rpo = a.get("rpo") or {}
        if rpo:
            r = QHBoxLayout()
            r.addWidget(rpo_pill(rpo.get("status")))
            r.addWidget(label(rpo.get("message") or "", "muted", wrap=True), 1)
            self.dl.addLayout(r)
        elev = a.get("elevated")
        self.dl.addWidget(kv_grid([
            ("Mã máy", a.get("uid") or "Token tài khoản (agent cũ)"),
            ("Hệ điều hành", a.get("os") or a.get("platform")),
            ("Quyền quản trị", "–" if elev is None else ("Có" if elev else "KHÔNG - cần chạy bằng SYSTEM")),
            ("Địa chỉ IP", a.get("ip")), ("Phiên bản agent", a.get("version")),
            ("Engine", (a.get("engine") or "–").upper()),
            ("Liên lạc gần nhất", fmt.fmt_relative(a.get("last_seen"))),
            ("Đăng ký lúc", fmt.fmt_date(a.get("enrolled_at")) if a.get("enrolled_at") else "–"),
            ("Đang làm", f"Tác vụ #{a['current_job']}" if a.get("current_job") else "–"),
        ], 120))
        if elev is False:
            warn = label("Agent không chạy bằng quyền quản trị: sao lưu / khôi phục IP, tường lửa, route sẽ thất bại. "
                         "Cài lại bằng deploy\\agent\\cai_dat_agent.ps1.", "errorText", wrap=True)
            self.dl.addWidget(warn)
        self.dl.addWidget(hline())
        live = a.get("connected")
        b_backup = button("Sao lưu máy này", "upload", "primary",
                          on_click=lambda: self.ctx.navigate("backup", agent_id=a["id"]))
        b_backup.setEnabled(not a.get("disabled"))
        self.dl.addWidget(b_backup)
        b_restore = button("Khôi phục về máy này", "restore", on_click=lambda: self.ctx.navigate("backups", agent_id=a["id"]))
        self.dl.addWidget(b_restore)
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

    def browse(self, a):
        from desktop.picker import RemoteFolderDialog
        RemoteFolderDialog(self, self.api, a["id"], a["name"], "Duyệt thư mục", allow_files=True).exec()

    def rename(self, a):
        name = ask_text(self, "Đổi tên máy", f"Tên hiển thị cho máy {a['hostname']} (để trống = dùng tên máy):",
                        a.get("display_name") or "", "vd Kế toán 01")
        if name is None:
            return
        self.act(lambda: self.api.patch(f"/api/ui/agents/{a['id']}", {"display_name": name}),
                 lambda _r: self.refresh(), ok_msg="Đã đổi tên máy")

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
                       ["Khoá của máy bị thu hồi - agent phải đăng ký lại (cần token) mới dùng tiếp",
                        "Tác vụ đang chờ của máy bị huỷ, lịch của máy bị tắt",
                        "Bản sao lưu đã có KHÔNG bị xoá"], "Gỡ máy", danger=True):
            return
        self.act(lambda: self.api.delete(f"/api/ui/agents/{a['id']}"), lambda _r: self.refresh(),
                 ok_msg=f"Đã gỡ máy {a['name']}")
