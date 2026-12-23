"""
Mang va router: profile cau hinh mang (chup tu may, nhap file, ap len may khac co chay thu va ghep card), router
MikroTik (SSH, sao luu .rsc/.backup, xem, so sanh cau hinh, khoi phuc).
"""
import json
import os

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout,
                               QLineEdit, QPlainTextEdit, QSpinBox, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from desktop import fmt
from desktop.pages.base import FormDialog, Page
from desktop.widgets import (Card, Dialog, EmptyState, Table, button, choose, confirm, fill_combo, first_online,
                             fit_to_screen, label, toast)
from shared.text import file_error

SOURCE = {"capture": "Chụp từ máy", "manual": "Nhập tay", "import": "Nhập file"}


def _save(path, data):
    """Ghi nguyen byte ra file nguoi dung chon. Loi thi bao bang tieng Viet, khong phai "[Errno 13] Permission
    denied"."""
    try:
        with open(path, "wb") as f:
            f.write(data)
    except OSError as e:
        raise OSError(f"Không ghi được {file_error(e, path)}") from None


def text_dialog(parent, title, text, save_name=None):
    dlg = Dialog(parent)
    dlg.setWindowTitle(title)
    fit_to_screen(dlg, 900, 640)
    v = QVBoxLayout(dlg)
    v.setContentsMargins(20, 18, 20, 16)
    t = QPlainTextEdit(text)
    t.setObjectName("mono")
    t.setReadOnly(True)
    v.addWidget(t, 1)
    row = QHBoxLayout()
    row.addStretch(1)
    if save_name:
        def save():
            p, _ = QFileDialog.getSaveFileName(dlg, "Lưu file", fmt.file_name(save_name))
            if p:
                try:
                    _save(p, text.encode("utf-8"))
                except OSError as e:
                    return toast(str(e), "err")
                toast(f"Đã lưu {p}")
        row.addWidget(button("Lưu ra file…", "download", on_click=save))
    close = button("Đóng", on_click=dlg.accept)
    close.setDefault(True)
    row.addWidget(close)
    v.addLayout(row)
    dlg.exec()


def _agent_combo(agents, host=None):
    """host la hostname cua may nen chon san neu con, khong thi chon may truc tuyen dau tien."""
    cb = QComboBox()
    live = [a for a in agents if not a.get("disabled")]
    if len(live) != 1:
        cb.addItem("Máy bất kỳ", None)
    for a in live:
        cb.addItem(f"{a['name']} · {'trực tuyến' if a.get('online') else 'ngoại tuyến'}", a["id"])
    want = next((a["id"] for a in live if host and a.get("hostname") == host), None) or first_online(live)
    cb.setCurrentIndex(max(cb.findData(want), 0))
    return cb


def _adapter_text(a):
    """Tra ve (ten card, dia chi) de hien thi. Profile cu hoac chup tu may loi co the thieu ten hay prefix, khong duoc
    hien "None"."""
    if a.get("dhcp"):
        addr = "DHCP"
    else:
        ip, prefix = a.get("ip"), a.get("prefix")
        addr = f"{ip}/{prefix}" if ip and prefix not in (None, "") else (str(ip) if ip else "chưa có IP")
    return str(a.get("name") or "").strip(), addr


def _comp_checks(lay, comps):
    """Luoi o chon thanh phan, chon san het. Tra ve {thanh phan: o}."""
    g, checks = QGridLayout(), {}
    for i, c in enumerate(comps):
        cb = checks[c] = QCheckBox(fmt.comp_label(c))
        cb.setChecked(True)
        g.addWidget(cb, i // 3, i % 3)
    lay.addLayout(g)
    return checks


class CaptureDialog(FormDialog):
    def __init__(self, parent, api, agents, comps):
        super().__init__(parent)
        self.api, self.job = api, None
        self.setWindowTitle("Chụp profile mạng từ máy")
        self.resize(560, 420)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        f = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("vd Phòng lab - cấu hình chuẩn")
        f.addRow("Tên profile", self.name)
        self.desc = QLineEdit()
        f.addRow("Mô tả", self.desc)
        self.agent = _agent_combo(agents)
        f.addRow("Chụp từ máy", self.agent)
        v.addLayout(f)
        v.addWidget(label("Thành phần", "h3"))
        self.checks = _comp_checks(v, comps)
        self.ok = button("Chụp", "play", "primary", on_click=self._go)
        self.add_foot(v, self.ok)

    def _go(self):
        body = {"mode": "capture", "name": self.name.text().strip(), "description": self.desc.text().strip(),
                "components": [c for c, cb in self.checks.items() if cb.isChecked()], "agent_id": self.agent.currentData()}
        self.submit(self.ok, lambda: self.api.post("/api/ui/net/profiles", body), "job")


class ApplyDialog(FormDialog):
    def __init__(self, parent, api, agents, profile):
        super().__init__(parent)
        self.api, self.p, self.job = api, profile, None
        self.setWindowTitle(f"Áp profile “{profile['name']}”")
        fit_to_screen(self, 640, 560)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.addWidget(label(f"Áp profile “{profile['name']}” lên máy", "h2", wrap=True))
        f = QFormLayout()
        self.agent = _agent_combo(agents, profile.get("host"))  # thuong ap lai len chinh may da chup
        f.addRow("Máy đích", self.agent)
        v.addLayout(f)
        v.addWidget(label("Thành phần áp dụng", "h3"))
        self.checks = _comp_checks(v, profile.get("components") or [])
        ads = (profile.get("summary") or {}).get("adapters") or []
        self.maps = {}
        if ads:
            v.addWidget(label("Ghép card mạng (tên card trên máy đích, để trống = cùng tên)", "h3"))
            mf = QFormLayout()
            for a in ads:
                name, addr = _adapter_text(a)
                if not name:  # card khong ten (profile loi) thi agent khong ghep duoc, bo qua
                    continue
                ed = QLineEdit()
                ed.setPlaceholderText(name)
                mf.addRow(label(f"{name}  ({addr})"), ed)  # ten card do agent khai, hien chu thuan
                self.maps[name] = ed
            v.addLayout(mf)
        self.dry = QCheckBox("Chạy thử - chỉ liệt kê thay đổi, không áp")
        self.dry.setChecked(True)
        v.addWidget(self.dry)
        v.addWidget(label("Áp cấu hình IP có thể làm máy mất kết nối tới server vài giây; agent tự báo kết quả khi "
                          "nối lại.", "subtle", wrap=True))
        self.ok = button("Gửi", "send", "primary", on_click=self._go)
        self.add_foot(v, self.ok)

    def _go(self):
        dry = self.dry.isChecked()
        if not dry and not confirm(self, "Áp profile", f"Áp “{self.p['name']}” lên {self.agent.currentText()}?",
                                   ["Cấu hình mạng hiện tại của máy bị thay", "Nên chạy thử trước"], "Áp profile",
                                   danger=True):
            return
        body = {"dry_run": dry, "agent_id": self.agent.currentData(),
                "components": [c for c, cb in self.checks.items() if cb.isChecked()],
                "map": {k: e.text().strip() for k, e in self.maps.items() if e.text().strip()}}
        self.submit(self.ok, lambda: self.api.post(f"/api/ui/net/profiles/{self.p['id']}/apply", body), "job")


class RouterDialog(FormDialog):
    def __init__(self, parent, api, router=None):
        super().__init__(parent)
        self.api, self.r = api, router
        self.setWindowTitle("Sửa router" if router else "Thêm router MikroTik")
        self.resize(480, 340)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        f = QFormLayout()
        self.name = QLineEdit((router or {}).get("name", ""))
        self.name.setPlaceholderText("vd R1 phòng máy chủ")
        f.addRow("Tên", self.name)
        self.host = QLineEdit((router or {}).get("host", ""))
        self.host.setPlaceholderText("192.168.88.1")
        f.addRow("Địa chỉ", self.host)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(int((router or {}).get("port") or 22))
        f.addRow("Cổng SSH", self.port)
        self.user = QLineEdit((router or {}).get("username", "admin"))
        f.addRow("Tài khoản", self.user)
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.Password)
        self.pw.setPlaceholderText("Để trống = giữ mật khẩu cũ" if router else "Mật khẩu SSH")
        self.accepted.connect(self.pw.clear)
        f.addRow("Mật khẩu", self.pw)
        v.addLayout(f)
        v.addWidget(label("Mật khẩu được server mã hoá AES-256-GCM; agent dùng để SSH tới router.", "subtle", wrap=True))
        self.ok = button("Lưu", "check", "primary", on_click=self._go)
        self.add_foot(v, self.ok)

    def _go(self):
        body = {"name": self.name.text().strip(), "host": self.host.text().strip(), "port": self.port.value(),
                "username": self.user.text().strip()}
        if self.pw.text():
            body["password"] = self.pw.text()

        def call():
            if self.r:
                return self.api.patch(f"/api/ui/net/routers/{self.r['id']}", body)
            return self.api.post("/api/ui/net/routers", body)
        self.submit(self.ok, call)


class NetworkPage(Page):
    key = "network"
    title = "Mạng & router"
    subtitle = "Profile cấu hình mạng của máy trạm và cấu hình router MikroTik"
    icon = "network"
    refresh_ms = 20000

    def header_actions(self):
        return (button("Làm mới", "refresh", on_click=self.refresh),)

    def build(self):
        self.profiles, self.routers, self.agents, self.comps, self.rbackups = [], [], [], [], []
        self._rb_for = None  # (router, ban moi nhat) cua danh sach ban sao luu dang hien
        tabs = QTabWidget()
        # --- profile
        pw = QWidget()
        pl = QVBoxLayout(pw)
        pl.setContentsMargins(0, 10, 0, 0)
        bar = QHBoxLayout()
        self.b_capture = button("Chụp từ máy…", "play", "primary", on_click=self.capture)
        bar.addWidget(self.b_capture)
        bar.addWidget(button("Nhập file JSON…", "upload", on_click=self.import_file))
        bar.addStretch(1)
        self.b_view = button("Xem / xuất", "eye", on_click=self.view_profile)
        self.b_apply = button("Áp lên máy…", "send", on_click=self.apply_profile)
        self.b_recap = button("Chụp lại", "refresh", on_click=self.recapture)
        self.b_pdel = button("Xoá", "trash", "danger", on_click=self.delete_profile)
        for b in (self.b_view, self.b_apply, self.b_recap, self.b_pdel):
            bar.addWidget(b)
        pl.addLayout(bar)
        c = Card(None).set_flush()
        self.ptable = Table(["Tên", "Nguồn", "Máy", "Card mạng", "Route", "Rule tường lửa", "Thành phần", "Cập nhật"], stretch=0,
                            optional=(5, 4, 3, 6), min_stretch=160)
        self.ptable.itemSelectionChanged.connect(self._psel)
        self.ptable.activated_id.connect(lambda _i: self.view_profile())
        c.add(self.ptable, 1)
        self.pempty = EmptyState("network", "Chưa có profile mạng", " ")  # chu doi tuy da co may tram chua, xem refresh
        c.add(self.pempty)
        pl.addWidget(c, 1)
        tabs.addTab(pw, "Profile mạng")
        # --- router
        rw = QWidget()
        rl = QVBoxLayout(rw)
        rl.setContentsMargins(0, 10, 0, 0)
        rbar = QHBoxLayout()
        rbar.addWidget(button("Thêm router", "plus", "primary", on_click=self.add_router))
        rbar.addWidget(label("Agent chạy việc SSH:", "muted"))
        self.r_agent = QComboBox()
        self.r_agent.setMinimumWidth(220)
        rbar.addWidget(self.r_agent)
        rbar.addStretch(1)
        self.b_rtest = button("Kiểm tra kết nối", "link", on_click=lambda: self.router_job("test"))
        self.b_rbak = button("Sao lưu ngay", "upload", on_click=lambda: self.router_job("backup"))
        self.b_redit = button("Sửa", "edit", on_click=self.edit_router)
        self.b_rdel = button("Xoá", "trash", "danger", on_click=self.delete_router)
        for b in (self.b_rtest, self.b_rbak, self.b_redit, self.b_rdel):
            rbar.addWidget(b)
        rl.addLayout(rbar)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        rc = Card(None).set_flush()
        self.rtable = Table(["Tên", "Địa chỉ", "Tài khoản", "RouterOS", "Sao lưu gần nhất"], stretch=0, optional=(2, 3),
                            min_stretch=140)
        self.rtable.itemSelectionChanged.connect(self._rsel)
        rc.add(self.rtable, 1)
        split.addWidget(rc)
        bc = Card("Bản sao lưu của router").set_flush()
        self.btable = Table(["#", "Lúc", "Identity", "Phiên bản", ".rsc", ".backup"], stretch=2)
        bc.add(self.btable, 1)
        bb = QHBoxLayout()
        bb.setContentsMargins(12, 8, 12, 4)
        self.b_rsc = button("Xem cấu hình", "file", on_click=self.view_rsc)
        self.b_diff = button("So với bản trước", "diff", on_click=self.diff_rsc)
        self.b_dl = button("Tải về…", "download", on_click=self.download)
        self.b_rrestore = button("Khôi phục…", "restore", "danger", on_click=self.restore_router)
        for b in (self.b_rsc, self.b_diff, self.b_dl, self.b_rrestore):
            bb.addWidget(b)
        bw = QWidget()
        bw.setLayout(bb)
        bc.add(bw)
        split.addWidget(bc)
        split.setSizes([520, 640])
        rl.addWidget(split, 1)
        tabs.addTab(rw, "Router MikroTik")
        self.lay.addWidget(tabs, 1)
        self.btable.itemSelectionChanged.connect(self._bsel)
        self._psel()
        self._rsel()

    def refresh(self):
        def ok(res):
            p, r, a = res
            self.profiles, self.comps = p.get("profiles") or [], p.get("components") or []
            self.routers, self.agents = r.get("routers") or [], a.get("agents") or []
            rows = []
            for x in self.profiles:
                s = x.get("summary") or {}
                ads = s.get("adapters") or []
                tip = "\n".join(f"{n or 'card không tên'}: {addr}" for n, addr in map(_adapter_text, ads))
                rows.append((x["id"], [(x["name"], x.get("description")), SOURCE.get(x.get("source"), x.get("source")),
                                       x.get("host") or "–", (str(len(ads)), tip),
                                       fmt.fmt_int(s.get("routes")), fmt.fmt_int(s.get("firewall_rules")),
                                       fmt.comp_summary(x.get("components")),
                                       fmt.fmt_relative(x.get("updated_at") or x.get("created_at"))]))
            self.ptable.fill(rows)
            self.ptable.setVisible(bool(rows))
            self.pempty.setVisible(not rows)
            live = [(a["name"], a["id"]) for a in self.agents if not a.get("disabled")]
            self.b_capture.setEnabled(bool(live))
            self.pempty.text.setText("Chụp cấu hình mạng chuẩn của một máy để áp lại khi máy bị đổi cấu hình hoặc thay máy."
                                     if live else "Thêm máy trạm trước, rồi chụp cấu hình mạng chuẩn của máy đó.")
            fill_combo(self.r_agent, live if len(live) == 1 else [("Máy bất kỳ", None)] + live)
            rrows = []
            for x in self.routers:
                info, lb = x.get("info") or {}, x.get("last_backup")
                rrows.append((x["id"], [x["name"], f"{x['host']}:{x['port']}", x["username"], info.get("version") or "–",
                                        fmt.fmt_relative(lb["created_at"]) if lb else "Chưa có"]))
            self.rtable.fill(rrows)
            self._psel()
            self._rsel()
        self.load("all", lambda: (self.api.get("/api/ui/net/profiles"), self.api.get("/api/ui/net/routers"),
                                  self.api.get("/api/ui/agents")), ok)

    # --- profile
    def _pcur(self):
        pid = self.ptable.selected_id()
        return next((p for p in self.profiles if p["id"] == pid), None)

    def _psel(self):
        on = self._pcur() is not None
        for b in (self.b_view, self.b_apply, self.b_recap, self.b_pdel):
            b.setEnabled(on)

    def _job_created(self, d):
        j = d.get("job") if isinstance(d, dict) else None
        if j:
            toast(f"Đã tạo tác vụ #{j['id']}: {fmt.job_title(j)} trên {fmt.job_machine(j)}")
            self.show_job(j)

    def capture(self):
        dlg = CaptureDialog(self, self.api, self.agents, self.comps or fmt.COMPONENTS)
        if dlg.exec() and dlg.job:
            self._job_created({"job": dlg.job})

    def import_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "Chọn file profile mạng", "", "JSON (*.json);;Tất cả (*)")
        if not p:
            return
        try:
            with open(p, encoding="utf-8-sig") as f:
                state = json.load(f)
        except OSError as e:
            return toast(f"Không đọc được {file_error(e, p)}", "err")
        except (ValueError, RecursionError) as e:  # JSON hong, khong phai UTF-8, long qua sau
            where = f" (dòng {e.lineno}, cột {e.colno})" if isinstance(e, json.JSONDecodeError) else ""
            return toast(f"{os.path.basename(p)} không phải file JSON hợp lệ{where}", "err")
        if isinstance(state, dict) and "state" in state and "name" in state:
            state = state["state"]  # file xuat tu app
        name = os.path.splitext(os.path.basename(p))[0][:60]
        self.act(lambda: self.api.post("/api/ui/net/profiles", {"mode": "import", "name": name, "state": state}),
                 lambda _d: self.refresh(), ok_msg=f"Đã nhập profile “{name}”")

    def view_profile(self):
        p = self._pcur()
        if p:
            self.act(lambda: self.api.get(f"/api/ui/net/profiles/{p['id']}"),
                     lambda d: text_dialog(self, f"Profile “{p['name']}”",
                                           json.dumps({"name": p["name"], "state": d["profile"].get("state")},
                                                      ensure_ascii=False, indent=2), f"{p['name']}.json"))

    def apply_profile(self):
        p = self._pcur()
        if p:
            dlg = ApplyDialog(self, self.api, self.agents, p)
            if dlg.exec() and dlg.job:
                self._job_created({"job": dlg.job})

    def recapture(self):
        p = self._pcur()
        if not p:
            return
        src = next((a for a in self.agents if a["hostname"] == p.get("host") and not a.get("disabled")), None)
        where = f"máy {src['name']}" if src else "máy bất kỳ của tài khoản"
        if confirm(self, "Chụp lại", f"Chụp lại “{p['name']}” từ {where}?",
                   ["Nội dung profile được thay bằng cấu hình hiện tại của máy"], "Chụp lại"):
            self.act(lambda: self.api.post(f"/api/ui/net/profiles/{p['id']}/recapture",
                                           {"agent_id": src["id"] if src else None}), self._job_created)

    def delete_profile(self):
        p = self._pcur()
        if p and confirm(self, "Xoá profile", f"Xoá profile “{p['name']}”?", None, "Xoá", danger=True):
            self.act(lambda: self.api.delete(f"/api/ui/net/profiles/{p['id']}"), lambda _d: self.refresh(),
                     ok_msg="Đã xoá profile")

    # --- router
    def _rcur(self):
        rid = self.rtable.selected_id()
        return next((r for r in self.routers if r["id"] == rid), None)

    def _rsel(self):
        r = self._rcur()
        for b in (self.b_rtest, self.b_rbak, self.b_redit, self.b_rdel):
            b.setEnabled(bool(r))
        want = (r["id"], (r.get("last_backup") or {}).get("id")) if r else None
        if want != self._rb_for:
            if not (want and self._rb_for and want[0] == self._rb_for[0]):
                self._rb_fill([])  # sang router khac thi khong de ban cua router truoc nam lai duoi ten moi
            self._rb_for = want
            if r:
                self.load("rb", lambda: self.api.get(f"/api/ui/net/routers/{r['id']}/backups"),
                          lambda d: self._rb_for == want and self._rb_fill(d.get("backups") or []), self._rb_failed)
        self._bsel()

    def _rb_failed(self, e):
        self._rb_for = None  # de lan lam moi sau tai lai
        if getattr(e, "status", None) != 401 and not self._offline(e):
            toast(str(e), "err")

    def _rb_fill(self, backups):
        self.rbackups = backups
        self.btable.fill([(b["id"], [str(b["id"]), fmt.fmt_date(b.get("created_at")), b.get("identity") or "–",
                                     b.get("version") or "–", fmt.fmt_bytes(b.get("rsc_size")),
                                     fmt.fmt_bytes(b.get("bin_size")) if b.get("has_binary") else "–"])
                          for b in backups])
        self._bsel()

    def _bcur(self):
        bid = self.btable.selected_id()
        return next((b for b in self.rbackups if b["id"] == bid), None)

    def _bsel(self):
        on = self._bcur() is not None
        for b in (self.b_rsc, self.b_diff, self.b_dl, self.b_rrestore):
            b.setEnabled(on)

    def add_router(self):
        dlg = RouterDialog(self, self.api)
        if dlg.exec():
            toast("Đã thêm router")
            self.refresh()

    def edit_router(self):
        r = self._rcur()
        if r and RouterDialog(self, self.api, r).exec():
            toast("Đã lưu router")
            self.refresh()

    def delete_router(self):
        r = self._rcur()
        if r and confirm(self, "Xoá router", f"Xoá router “{r['name']}”?", ["Bản sao lưu của router trên server cũng bị xoá"],
                         "Xoá", danger=True):
            self.act(lambda: self.api.delete(f"/api/ui/net/routers/{r['id']}"), lambda _d: self.refresh(),
                     ok_msg="Đã xoá router")

    def router_job(self, kind):
        r = self._rcur()
        if r:
            body = {"agent_id": self.r_agent.currentData()}
            self.act(lambda: self.api.post(f"/api/ui/net/routers/{r['id']}/{kind}", body), self._job_created)

    def view_rsc(self):
        b = self._bcur()
        if b:
            self.act(lambda: self.api.get(f"/api/ui/net/router-backups/{b['id']}/rsc"),
                     lambda d: text_dialog(self, f"Cấu hình router - bản #{b['id']}", d.get("text") or "",
                                           f"router_{b['id']}.rsc"))

    def diff_rsc(self):
        b = self._bcur()
        if b:
            self.act(lambda: self.api.get(f"/api/ui/net/router-backups/{b['id']}/diff"),
                     lambda d: text_dialog(self, f"So sánh: +{d.get('added')} / -{d.get('removed')} dòng",
                                           d.get("diff") or "(không khác)"))

    def download(self):
        b = self._bcur()
        if not b:
            return
        kind = "rsc"
        if b.get("has_binary"):
            kind = choose(self, "Tải về", f"Tải file nào của bản #{b['id']}?",
                          [("rsc", "Script .rsc (đọc được)"), ("backup", "File .backup (nhị phân)")])
            if not kind:
                return
        path, _ = QFileDialog.getSaveFileName(self, "Lưu file", f"router_{b['id']}.{kind}")
        if not path:
            return

        def fetch():
            r = self.api.request("GET", f"/api/ui/net/router-backups/{b['id']}/download/{kind}", raw=True, timeout=60)
            _save(path, r.content)
        self.act(fetch, ok_msg=f"Đã lưu {path}")

    def restore_router(self):
        b = self._bcur()
        r = self._rcur()
        if not b or not r:
            return
        opts = [("import", "Nhập script .rsc")]
        ways = ["Nhập script .rsc chỉ thêm vào cấu hình đang chạy và dừng ở mục đầu tiên router đã có sẵn, "
                "nên hợp với router vừa xoá trắng."]
        if b.get("has_binary"):
            opts.append(("binary", "Nạp file .backup (router khởi động lại)"))
            ways.append("Nạp file .backup thay toàn bộ cấu hình hiện tại.")
        mode = choose(self, "Khôi phục router", "\n\n".join([
            f"Khôi phục “{r['name']}” từ bản #{b['id']} ({fmt.fmt_date(b.get('created_at'))})", *ways]), opts, danger=True)
        if not mode:
            return
        self.act(lambda: self.api.post(f"/api/ui/net/router-backups/{b['id']}/restore",
                                       {"mode": mode, "agent_id": self.r_agent.currentData()}), self._job_created)
