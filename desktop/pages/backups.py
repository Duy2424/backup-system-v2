"""
Ban sao luu: loc theo may, xem chi tiet, khoi phuc. Khoi phuc co the chay thu truoc, ghi ra thu muc khac de khong de len
du lieu dang co, hoac dung lai tren may khac khi may cu hong.
"""
from PySide6.QtWidgets import QButtonGroup, QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QRadioButton, QVBoxLayout

from desktop import fmt
from desktop.browse import BrowseDialog
from desktop.pages.base import FormDialog, Page
from desktop.picker import pick_remote
from desktop.widgets import (Card, EmptyState, ListDetail, Pill, Table, button, clear_layout, confirm, fill_combo,
                             fit_to_screen, hline, kv_grid, label, pill_cell, plain_tip, toast)

PAGE = 500  # so ban moi lan tai; server phan trang nen hang nghin ban khong tai het mot luc
STATUS = {"completed": ("Hoàn tất", "ok"), "failed": ("Lỗi", "err"), "pending": ("Đang tạo", "info")}


def _system_parts(b):
    """[(chu o o tick, chu o cau hoi xac nhan)] cua phan cau hinh he thong. Ban .bkup chon toan bo con giu CSDL SQL
    Server va Registry. Ban cu khong ghi lai la co nhung gi nen databases la None."""
    parts, dbs = [("Áp lại cấu hình hệ thống (IP, DNS, tường lửa, route…)",
                   "Cấu hình mạng / tường lửa của máy được thay bằng bản cũ")], b.get("databases")
    if dbs:
        names = ", ".join(dbs[:5]) + ("…" if len(dbs) > 5 else "")
        parts.append((f"{fmt.fmt_int(len(dbs))} CSDL SQL Server",
                      f"CSDL SQL Server {names} sẽ bị GHI ĐÈ, dữ liệu nhập sau lúc sao lưu sẽ mất"))
    if b.get("registry"):
        parts.append(("Registry", "Registry được nhập lại từ bản cũ, nếu đúng là máy đã tạo bản này"))
    if dbs is None and b.get("kind") == "bkup" and b.get("backup_type") == "full":
        parts.append(("CSDL SQL Server và Registry (nếu có)", "CSDL SQL Server và Registry (nếu có) được thay bằng bản cũ"))
    return parts


class RestoreDialog(FormDialog):
    def __init__(self, parent, api, b, agents, dry=False):
        super().__init__(parent)
        self.api, self.b, self.agents = api, b, agents
        self.job = None
        cloud = bool(b.get("sid"))  # ban chon o trang Cloud
        self.setWindowTitle("Lấy bản sao lưu từ cloud về" if cloud else f"Khôi phục bản sao lưu #{b['id']}")
        fit_to_screen(self, 640, 560)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        v.addWidget(label("Lấy bản này về từ cloud" if cloud else "Khôi phục", "h1"))
        v.addWidget(label(f"{fmt.backup_line(b, agents)} · {fmt.KIND.get(b.get('kind'), b.get('kind'))} · "
                          f"{fmt.comp_summary(b.get('components'), 5)}", "muted", wrap=True))
        if cloud:
            v.addWidget(label("Chỉ tải phần dữ liệu của bản này. Các bản khác vẫn còn nguyên trên cloud.", "muted", wrap=True))
        v.addWidget(hline())

        v.addWidget(label("Khôi phục trên máy", "h3"))
        self.agent = QComboBox()
        for a in agents:
            if a.get("disabled"):
                continue
            same = a["id"] == b.get("agent_id")
            st = "trực tuyến" if a.get("online") else "ngoại tuyến"
            self.agent.addItem(f"{a['name']}  —  {st}" + ("  (máy đã tạo bản này)" if same else "  (dựng lại trên máy khác)"),
                               a["id"])
        i = self.agent.findData(b.get("agent_id"))
        if i >= 0:
            self.agent.setCurrentIndex(i)
        v.addWidget(self.agent)

        v.addWidget(label("Ghi vào đâu", "h3"))
        self.in_place = QRadioButton("Về đúng vị trí gốc (ghi đè file khác với bản sao lưu)")
        self.other = QRadioButton("Vào thư mục khác - an toàn, không đụng tới dữ liệu đang dùng")
        g = QButtonGroup(self)
        g.addButton(self.in_place)
        g.addButton(self.other)
        comps = b.get("components") or []  # trong: ban tren cloud ma server khong con ban ghi, chua biet co cau hinh khong
        self.has_sys = not comps or any(c != "files" for c in comps)
        # Ban chi co cau hinh: ghi ra thu muc khac thi khong ap duoc gi
        (self.in_place if comps and "files" not in comps else self.other).setChecked(True)
        v.addWidget(self.other)
        tr = QHBoxLayout()
        tr.setContentsMargins(24, 0, 0, 0)
        self.target = QLineEdit()
        self.target.setPlaceholderText("vd D:\\KhoiPhuc\\2026-12-17")
        tr.addWidget(self.target, 1)
        self.pick = button("Chọn…", "folder", on_click=self._pick)
        tr.addWidget(self.pick)
        v.addLayout(tr)
        v.addWidget(self.in_place)
        opt = QVBoxLayout()
        opt.setContentsMargins(24, 0, 0, 0)
        self.delete_extra = QCheckBox("Xoá file thừa (có trên máy nhưng không có trong bản sao lưu)")
        self.system_parts = _system_parts(b)
        self.restore_system = QCheckBox(", ".join(tick for tick, _ in self.system_parts))
        self.restore_system.setChecked(self.has_sys and bool(comps))
        opt.addWidget(self.delete_extra)
        opt.addWidget(self.restore_system)
        v.addLayout(opt)
        self.note = label("", "subtle", wrap=True)
        v.addWidget(self.note)
        for w in (self.in_place, self.other, self.restore_system):
            w.toggled.connect(self._update)
        self.agent.currentIndexChanged.connect(self._update)

        self.dry = button("Chạy thử (không ghi gì)", "eye", on_click=lambda: self._go(True))
        self.ok = button("Khôi phục", "restore", "primary", on_click=lambda: self._go(False))
        self.add_foot(v, self.dry, self.ok, default=self.dry if dry else self.ok)
        self._update()
        if dry:
            self.dry.setFocus()

    def _agent(self):
        return next((a for a in self.agents if a["id"] == self.agent.currentData()), None)

    def _update(self, *_):
        inp = self.in_place.isChecked()
        for w in (self.target, self.pick):
            w.setEnabled(not inp)
        self.delete_extra.setEnabled(inp)
        self.restore_system.setEnabled(inp and self.has_sys)
        a = self._agent()
        for w in (self.dry, self.ok):
            w.setEnabled(bool(a))
        notes = [] if a else ["Chưa có máy trạm nào nhận được dữ liệu: thêm máy, hoặc mở khoá một máy ở trang Máy trạm."]
        if a and a["id"] != self.b.get("agent_id"):
            notes.append("Dựng lại trên máy khác: dữ liệu ghi vào đúng đường dẫn cũ trên máy mới; cấu hình mạng "
                         "của máy cũ có thể không hợp với card mạng máy mới - nên chạy thử trước.")
        if a and not a.get("online"):
            notes.append("Máy đang ngoại tuyến: tác vụ chờ tới khi máy bật lại.")
        if inp and self.restore_system.isChecked():
            notes.append("Áp cấu hình mạng có thể làm máy mất kết nối vài giây.")
            if a and a.get("elevated") is False:
                notes.append("Agent trên máy này không có quyền quản trị: Windows sẽ từ chối đổi cấu hình hệ thống.")
        self.note.setText("\n".join(notes))

    def _pick(self):
        a = self._agent()
        if not a or not a.get("connected"):
            return toast("Máy chưa trực tuyến - gõ đường dẫn trực tiếp", "info")
        p = pick_remote(self, self.api, a["id"], a["name"], "Chọn thư mục khôi phục", self.target.text().strip())
        if p:
            self.target.setText(p)

    def _go(self, dry):
        inp = self.in_place.isChecked()
        target = self.target.text().strip()
        if not inp and not target:
            return toast("Chọn thư mục để khôi phục vào", "err")
        if not dry and inp:
            items = ["File khác với bản sao lưu sẽ bị GHI ĐÈ"]
            if self.delete_extra.isChecked():
                items.append("File không có trong bản sao lưu sẽ bị XOÁ")
            if self.restore_system.isChecked():
                items += [warning for _, warning in self.system_parts]
            if not confirm(self, "Khôi phục về vị trí gốc", "Khôi phục ghi trực tiếp lên dữ liệu đang dùng:", items,
                           "Khôi phục", danger=True, detail="Khuyên: bấm Chạy thử trước để xem sẽ thay đổi những gì."):
                return
        body = {"dry_run": dry, "agent_id": self.agent.currentData(), "target_dir": None if inp else target,
                "delete_extra": inp and self.delete_extra.isChecked(),
                "restore_system": inp and self.restore_system.isChecked()}
        self.submit(self.dry if dry else self.ok,
                    lambda: self.api.post(fmt.backup_api(self.b) + "/restore", body), "job", "Đang gửi…")


class BackupsPage(Page):
    key = "backups"
    title = "Bản sao lưu"
    subtitle = "Mọi bản sao lưu của các máy - chọn một bản để xem chi tiết và khôi phục"
    icon = "archive"
    refresh_ms = 15000

    def header_actions(self):
        return (button("Làm mới", "refresh", on_click=self.refresh),)

    def build(self):
        self.items, self.agents = [], []
        bar = QHBoxLayout()
        self.f_agent = QComboBox()
        self.f_agent.setMinimumWidth(240)
        self.f_agent.currentIndexChanged.connect(self.refresh)  # server loc theo may, moi trang PAGE ban
        self.total, self.shown = 0, PAGE
        bar.addWidget(label("Máy", "muted"))
        bar.addWidget(self.f_agent)
        self.f_text = QLineEdit()
        self.f_text.setPlaceholderText("Tìm theo tên bản, thành phần, đường dẫn…")
        self.f_text.textChanged.connect(self._render)
        bar.addWidget(self.f_text, 1)
        self.count = label("", "subtle")
        bar.addWidget(self.count)
        self.more = button("Tải thêm", "download", on_click=self._load_more)
        self.more.setToolTip(f"Tải thêm {PAGE} bản cũ hơn")
        self.more.hide()
        bar.addWidget(self.more)
        self.lay.addLayout(bar)

        c = Card(None).set_flush()
        self.table = Table(["#", "Thời gian", "Máy", "Loại", "Thành phần", "Số file", "Dung lượng", "Trạng thái"],
                           stretch=4, optional=(5, 3, 6, 4), min_stretch=170)
        self.table.itemSelectionChanged.connect(self._detail)
        self.table.activated_id.connect(lambda _i: self.restore())
        c.add(self.table, 1)
        self.empty = EmptyState("archive", "Chưa có bản sao lưu nào", "Tạo bản đầu tiên ở trang Sao lưu ngay.",
                                button("Sao lưu ngay", "upload", "primary", on_click=lambda: self.ctx.navigate("backup")))
        c.add(self.empty)
        split = ListDetail(c)
        self.detail, self.dl = split.card, split.body
        self.lay.addWidget(split, 1)
        self._detail()

    def open_with(self, agent_id=None, select=None, **_):
        self._want_agent = agent_id
        self._want = select
        if select is not None and agent_id is None:  # mo mot ban cu the thi bo loc dang dat co the dang giau no
            self.f_text.clear()
            self.f_agent.blockSignals(True)
            self.f_agent.setCurrentIndex(0)
            self.f_agent.blockSignals(False)

    def refresh(self, *_):
        want = getattr(self, "_want_agent", None)
        self._want_agent = None
        aid = want if want is not None else self.f_agent.currentData()
        if want is None and self.sender() is self.f_agent:
            self.shown = PAGE  # doi may thi ve trang dau

        def ok(res):
            b, a = res
            self.items, self.agents = b.get("backups") or [], a.get("agents") or []
            self.total = b.get("total", len(self.items))
            fill_combo(self.f_agent, [("Tất cả máy", None)] + [(ag["name"], ag["id"]) for ag in self.agents], aid)
            self._render()

        def err(e):
            if aid is not None and getattr(e, "status", None) == 404:  # may dang loc vua bi go: ve "Tat ca may"
                self.f_agent.blockSignals(True)
                self.f_agent.setCurrentIndex(0)
                self.f_agent.blockSignals(False)
                self.refresh()
            elif getattr(e, "status", None) != 401:
                toast(str(e), "err")

        def work():
            q = {"limit": self.shown, **({"agent_id": aid} if aid is not None else {})}
            return self.api.get("/api/ui/backups", q), self.api.get("/api/ui/agents")
        self.load("list", work, ok, err)

    def _load_more(self):
        self.shown = min(self.shown + PAGE, 5000)
        self.refresh()

    def _filtered(self):
        q = self.f_text.text().strip().lower()
        out = []
        for b in self.items:  # server da loc theo may
            if q:
                hay = " ".join([b.get("filename") or "", b.get("host") or "", fmt.comp_summary(b.get("components"), 20),
                                " ".join(b.get("paths") or [])]).lower()
                if q not in hay:
                    continue
            out.append(b)
        return out

    def _render(self, *_):
        names = {a["id"]: a["name"] for a in self.agents}
        rows = []
        for b in self._filtered():
            st, kind = STATUS.get(b.get("status"), (b.get("status"), ""))
            size = b.get("size") or 0
            rows.append((b["id"], [str(b["id"]), (fmt.fmt_relative(b.get("created_at")), fmt.fmt_date(b.get("created_at"))),
                                   names.get(b.get("agent_id")) or b.get("host") or "–",
                                   fmt.KIND.get(b.get("kind"), b.get("kind")),
                                   (fmt.comp_summary(b.get("components")), ", ".join(map(fmt.comp_label, b.get("components") or []))),
                                   fmt.fmt_int(b.get("files")),
                                   (fmt.fmt_bytes(b.get("source_bytes") or size),
                                    f"Dữ liệu gốc {fmt.fmt_bytes(b.get('source_bytes'))}, đã gửi {fmt.fmt_bytes(size)}"),
                                   pill_cell(st, kind)]))
        self.table.fill(rows)
        more = self.total > len(self.items)
        shown, loaded, total = map(fmt.fmt_int, (len(rows), len(self.items), self.total))
        self.count.setText(f"{shown} bản (mới nhất {loaded} / {total})" if more else f"{shown} / {total} bản")
        self.more.setVisible(more and len(self.items) < 5000)
        self.table.setVisible(bool(rows))
        self.empty.hide()
        if not rows:
            self.empty.show_for(filtered=bool(self.items) or self.f_agent.currentData() is not None)
        self.select_wanted(self.table)
        self._detail()

    def _current(self):
        bid = self.table.selected_id()
        return next((b for b in self.items if b["id"] == bid), None)

    def _detail(self):
        b = self._current()
        sig = repr(b)
        if sig == getattr(self, "_sig", None):
            return
        self._sig = sig
        clear_layout(self.dl)
        if not b:
            self.dl.addWidget(label("Chọn một bản sao lưu.", "muted"))
            self.dl.addStretch(1)
            return
        st, kind = STATUS.get(b.get("status"), (b.get("status") or "?", ""))
        top = QHBoxLayout()
        top.addWidget(label(f"Bản #{b['id']}", "h2"), 1)
        top.addWidget(Pill(st, kind))
        self.dl.addLayout(top)
        self.dl.addWidget(label(fmt.fmt_date(b.get("created_at")), "muted"))
        s = b.get("stats") or {}
        name = next((a["name"] for a in self.agents if a["id"] == b.get("agent_id")), None)
        pairs = [("Máy", name or b.get("host") or "–")]  # cung ten voi cot May cua bang
        if name and b.get("host") and name != b.get("host"):
            pairs.append(("Tên máy", b.get("host")))
        pairs += [("Loại", fmt.KIND.get(b.get("kind"), b.get("kind"))),
                 ("Thành phần", ", ".join(map(fmt.comp_label, b.get("components") or [])) or "–"),
                 ("Số file", fmt.fmt_int(b.get("files"))), ("Dữ liệu gốc", fmt.fmt_bytes(b.get("source_bytes")))]
        if b.get("kind") == "v2":
            pairs.append(("Đã gửi lên kho", fmt.fmt_bytes(s.get("bytes_uploaded", b.get("size")))))
            if s.get("chunks") is not None:  # khong co so lieu thi khong hien "– / –"
                pairs.append(("Mẩu mới / tổng", f"{fmt.fmt_int(s.get('chunks_new'))} / {fmt.fmt_int(s.get('chunks'))}"))
            if s.get("seconds") is not None:
                pairs.append(("Thời gian chạy", fmt.fmt_duration(s.get("seconds"))))
            pairs.append(("Snapshot", (b.get("filename") or "")[3:19] + "…"))
        elif b.get("kind") == "copy":
            cp = b.get("copy") or {}
            pairs += [("Nơi lưu", cp.get("dest")), ("Chế độ", "Lưu bản mới" if cp.get("mode") == "new" else "Thay thế bản cũ")]
        else:
            pairs += [("File", b.get("filename")), ("Dung lượng", fmt.fmt_bytes(b.get("size")))]
            if b.get("databases"):
                pairs.append(("CSDL SQL Server", ", ".join(b["databases"])))
        if s.get("skipped"):
            pairs.append(("Bỏ qua", f"{fmt.fmt_int(s['skipped'])} file không đọc được"))
        if s.get("anomaly_alarm"):
            pairs.append(("Bất thường", "Có dấu hiệu bất thường - kiểm tra trước khi dùng"))
        self.dl.addWidget(kv_grid(pairs, 120))
        if b.get("paths"):
            self.dl.addWidget(label("Thư mục nguồn", "h3"))
            for p in b["paths"][:12]:
                lb = label(p, "mono", wrap=True, select=True)
                lb.setToolTip(plain_tip(p))
                self.dl.addWidget(lb)
            if len(b["paths"]) > 12:
                self.dl.addWidget(label(f"… và {len(b['paths']) - 12} thư mục khác", "subtle"))
        self.dl.addWidget(hline())
        can = b.get("status") == "completed"
        if not can:  # nut bi khoa thi noi ly do, dung de nguoi dung tu doan
            self.dl.addWidget(label("Bản này chưa tạo xong hoặc tạo lỗi - không dùng để khôi phục được. "
                                    "Chọn một bản “Hoàn tất” khác của máy này.", "muted", wrap=True))
        r = button("Khôi phục…", "restore", "primary", on_click=self.restore)
        r.setEnabled(can)
        self.dl.addWidget(r)
        d = button("Chạy thử khôi phục", "eye", on_click=lambda: self.restore(dry=True))
        d.setEnabled(can)
        self.dl.addWidget(d)
        if b.get("kind") == "v2":  # kho v2: xem ten file va tai ve tung file / thu muc
            x = button("Xem file và tải từng file…", "search", on_click=self.browse,
                       tip="Xem tên file trong bản này; nội dung chỉ được giải mã khi tải về máy nhận.")
            x.setEnabled(can)
            self.dl.addWidget(x)
        self.dl.addStretch(1)

    def restore(self, dry=False):
        b = self._current()
        if not b or b.get("status") != "completed":
            return
        self.job_dialog(RestoreDialog(self, self.api, b, self.agents, dry))

    def browse(self):
        b = self._current()
        if not b or b.get("status") != "completed" or b.get("kind") != "v2":
            return
        self.job_dialog(BrowseDialog(self, self.api, b, self.agents))
