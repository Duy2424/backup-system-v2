"""
Xem file trong mot ban sao luu kho v2 va tai ve tung file / thu muc.
Server khong giu mat khau kho: mot agent dang truc tuyen mo snapshot va chi giai ma DANH SACH (ten, kich thuoc,
ngay sua). Noi dung van ma hoa trong kho va cloud; chi giai ma khi tai ve, tren may nhan file.
"""
from html import escape

from PySide6.QtCore import QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QComboBox, QDialog, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout)

from desktop import fmt, icons, tasks, theme
from desktop.picker import SearchEdit, pick_remote
from desktop.widgets import Banner, button, confirm, fit_to_screen, label, plain_tip, set_busy, toast, tool_button

PAGE = 300
BROWSE_TIMEOUT = 130  # server cho agent toi 120 giay (lan dau mo ban lon); cho them chut cho duong mang
LAST_TARGET = "browse/last_target"


class BrowseDialog(QDialog):
    def __init__(self, parent, api, b, agents):
        super().__init__(parent)
        self.api, self.b = api, b
        self.agents = [a for a in agents if not a.get("disabled")]
        self.job = None
        self.path, self.query = "", ""   # thu muc dang xem ("" = goc) / tu khoa tim theo ten
        self.rows, self.total, self.reader = [], 0, ""
        self.by_path = {}                 # duong dan -> muc cua danh sach dang hien
        self.picked = {}                  # duong dan -> muc da chon (giu khi chuyen thu muc / tim)
        self._seq = 0                     # chi nhan ket qua cua lan hoi moi nhat
        self.st = QSettings()

        self.setWindowTitle(f"Xem file · bản #{b['id']}")
        fit_to_screen(self, 940, 680)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        v.addWidget(label("Xem file và tải từng file", "h1"))
        v.addWidget(label(f"Bản #{b['id']} · {fmt.fmt_date(b.get('created_at'))} · máy {fmt.backup_machine(b, agents)} · "
                          f"{fmt.fmt_int(b.get('files'))} file", "muted", wrap=True))
        note = Banner()
        note.set("info", "Chỉ tên file được giải mã để xem",
                 "Danh sách do một máy trạm có mật khẩu kho đọc từ bản sao lưu. Nội dung file vẫn mã hoá trong kho và "
                 "cloud, chỉ được giải mã khi tải về - trên máy nhận file.", "lock")
        v.addWidget(note)

        bar = QHBoxLayout()
        self.up_btn = tool_button("up", "Lên thư mục cha", self._up)
        bar.addWidget(self.up_btn)
        self.crumbs = label("", "muted")
        self.crumbs.setTextFormat(Qt.RichText)
        self.crumbs.linkActivated.connect(self._crumb)
        bar.addWidget(self.crumbs, 1)
        self.search = SearchEdit()  # Esc: xoa tu khoa truoc, lan nua moi dong hop
        self.search.setPlaceholderText("Tìm theo tên trong thư mục này")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(280)
        bar.addWidget(self.search)
        bar.addWidget(tool_button("refresh", "Tải lại", lambda: self._load()))
        v.addLayout(bar)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Tên", "Dung lượng", "Ngày sửa"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setIconSize(QSize(18, 18))
        self.tree.setAlternatingRowColors(True)
        hd = self.tree.header()
        hd.setStretchLastSection(False)
        hd.setSectionResizeMode(0, QHeaderView.Stretch)
        hd.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hd.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tree.itemActivated.connect(self._enter)  # nhan dup / Enter: mo thu muc
        self.tree.itemChanged.connect(self._checked)
        v.addWidget(self.tree, 1)

        more = QHBoxLayout()
        self.status = label("", "subtle")
        more.addWidget(self.status, 1)
        self.all_btn = button("Chọn hết mục đang hiện", kind="link", on_click=self._check_all)
        more.addWidget(self.all_btn)
        self.more_btn = button("Tải thêm", on_click=lambda: self._load(append=True))
        more.addWidget(self.more_btn)
        v.addLayout(more)

        dest = QGridLayout()  # 2 hang: ten may dai khong lan cho o duong dan
        dest.setHorizontalSpacing(10)
        dest.setVerticalSpacing(8)
        dest.setColumnStretch(1, 1)
        self.agent = QComboBox()
        for a in self.agents:
            st = "trực tuyến" if a.get("online") else "ngoại tuyến"
            self.agent.addItem(f"{a['name']}  —  {st}" + ("  (máy đã sao lưu)" if a["id"] == b.get("agent_id") else ""),
                               a["id"])
        i = self.agent.findData(b.get("agent_id"))
        if i >= 0:
            self.agent.setCurrentIndex(i)
        self.target = QLineEdit(self.st.value(LAST_TARGET, "") or "")
        self.target.setPlaceholderText("vd D:\\TaiVe")
        self.target.returnPressed.connect(lambda: self.ok.click())
        dest.addWidget(label("Tải về máy", "muted"), 0, 0)
        dest.addWidget(self.agent, 0, 1, 1, 2)
        dest.addWidget(label("Vào thư mục", "muted"), 1, 0)
        dest.addWidget(self.target, 1, 1)
        dest.addWidget(button("Chọn…", "folder", on_click=self._pick), 1, 2)
        v.addLayout(dest)

        foot = QHBoxLayout()
        self.sel = label("", "muted")
        foot.addWidget(self.sel, 1)
        self.clear_btn = button("Bỏ chọn", on_click=self._clear)
        foot.addWidget(self.clear_btn)
        foot.addWidget(button("Đóng", on_click=self.reject))
        self.ok = button("Tải về", "download", "primary", on_click=self._go)
        foot.addWidget(self.ok)
        v.addLayout(foot)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(350)
        self._timer.timeout.connect(self._search_now)
        self.search.textChanged.connect(lambda _t: self._timer.start())
        self.search.returnPressed.connect(self._search_now)
        self.search.down.connect(self._into_list)
        self._sync()
        self._load()

    # --- tai danh sach
    def _load(self, append=False):
        self._seq += 1
        seq = self._seq
        params = {"path": self.path, "offset": len(self.rows) if append else 0, "limit": PAGE}
        if self.query:
            params["q"] = self.query
        self._crumbs()
        self.more_btn.setEnabled(False)
        if not append:
            self.rows, self.total = [], 0
            self._message("Đang mở bản sao lưu trên máy trạm… (lần đầu với bản lớn có thể mất vài chục giây)")
        url = f"/api/ui/backups/{self.b['id']}/files"
        tasks.run(lambda: self.api.get(url, params, timeout=BROWSE_TIMEOUT),
                  lambda d: self._loaded(seq, append, d), lambda e: self._failed(seq, append, e), owner=self)

    def _loaded(self, seq, append, d):
        if seq != self._seq:  # nguoi dung da chuyen thu muc / tim tu khac trong luc cho
            return
        new = d.get("entries") or []
        self.rows = self.rows + new if append else list(new)
        self.total = d.get("total", len(self.rows))
        self.reader = d.get("agent_name") or ""
        self._render(new if append else None)

    def _failed(self, seq, append, e):
        if seq != self._seq:
            return
        if append:
            self.more_btn.setEnabled(True)
            return toast(str(e), "err")
        self._message(str(e), err=True)

    # --- hien thi
    def _message(self, text, err=False):
        self.tree.blockSignals(True)
        self.tree.clear()
        it = QTreeWidgetItem([text])
        it.setFlags(Qt.ItemIsEnabled)
        if err:
            it.setForeground(0, QColor(theme.color("err")))
        self.tree.addTopLevelItem(it)
        it.setFirstColumnSpanned(True)
        self.tree.blockSignals(False)
        self.by_path = {}
        self.status.setText("")
        self.all_btn.setEnabled(False)
        self._sync()

    def _item(self, e):
        is_dir = e.get("type") == "dir"
        # ket qua tim: hien duong dan tinh tu thu muc dang xem de biet file nam o dau
        name = e["path"][len(self.path) + 1 if self.path else 0:] if self.query else e["name"]
        if e.get("system"):
            name += "  (cấu hình hệ thống)"
        size = (f"{fmt.fmt_bytes(e.get('size'))} · {fmt.fmt_int(e.get('files'))} file" if is_dir
                else fmt.fmt_bytes(e.get("size")))
        it = QTreeWidgetItem([name, size, fmt.fmt_date(e["mtime"]) if e.get("mtime") else "–"])
        it.setIcon(0, icons.icon("folder" if is_dir else "file", theme.color("primary" if is_dir else "ink-3")))
        it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
        it.setCheckState(0, Qt.Checked if e["path"] in self.picked else Qt.Unchecked)
        it.setData(0, Qt.UserRole, e["path"])
        tip = e["path"]
        if e.get("source"):
            tip += f"\nThư mục gốc trên máy đã sao lưu: {e['source']}"
        if is_dir:
            tip += "\nNhấn đúp để mở"
        it.setToolTip(0, plain_tip(tip))
        it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
        return it

    def _render(self, new=None):
        self.tree.blockSignals(True)  # setCheckState khi dung danh sach khong phai la nguoi dung bam
        if new is None:
            self.tree.clear()
            self.by_path = {}
        for e in (self.rows if new is None else new):
            self.by_path[e["path"]] = e
            self.tree.addTopLevelItem(self._item(e))
        self.tree.blockSignals(False)
        if not self.rows:
            self._message("Không có mục nào khớp." if self.query else "Thư mục trống.")
        self.status.setText(f"{fmt.fmt_int(len(self.rows))} / {fmt.fmt_int(self.total)} mục"
                            + (f" · danh sách đọc qua máy {self.reader}" if self.reader else ""))
        self.more_btn.setVisible(len(self.rows) < self.total)
        self.more_btn.setEnabled(True)
        self.all_btn.setEnabled(bool(self.rows))
        self._sync()

    def _crumbs(self):
        parts = self.path.split("/") if self.path else []
        links = ['<a href="0">Bản sao lưu</a>'] + [f'<a href="{i}">{escape(p)}</a>' for i, p in enumerate(parts, 1)]
        if self.query:
            links.append(f"tìm “{escape(self.query)}”")
        self.crumbs.setText(" › ".join(links))
        self.up_btn.setEnabled(bool(self.path or self.query))

    def _sync(self):
        n = len(self.picked)
        size = sum(e.get("size") or 0 for e in self.picked.values())
        self.sel.setText(f"Đã chọn {fmt.fmt_int(n)} mục · {fmt.fmt_bytes(size)}" if n
                         else "Đánh dấu file hoặc thư mục cần tải")
        self.clear_btn.setVisible(bool(n))
        self.ok.setEnabled(bool(n) and self.agent.count() > 0)

    # --- dieu huong
    def _open(self, path):
        self.path, self.query = path, ""
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._timer.stop()
        self._load()

    def _crumb(self, href):
        parts = self.path.split("/") if self.path else []
        self._open("/".join(parts[:int(href)]))

    def _up(self):
        if self.query:
            return self._open(self.path)
        if self.path:
            self._open(self.path.rsplit("/", 1)[0] if "/" in self.path else "")

    def _enter(self, it, _col=0):
        e = self.by_path.get(it.data(0, Qt.UserRole))
        if e and e.get("type") == "dir":
            self._open(e["path"])

    def _into_list(self):
        """Mui ten xuong trong o tim: sang danh sach ket qua."""
        self.tree.setFocus()
        if self.rows and self.tree.currentItem() is None:
            self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def _search_now(self):
        self._timer.stop()
        q = self.search.text().strip()
        if q != self.query:
            self.query = q
            self._load()

    # --- chon
    def _checked(self, it, col):
        e = self.by_path.get(it.data(0, Qt.UserRole))
        if col != 0 or not e:
            return
        if it.checkState(0) == Qt.Checked:
            self.picked[e["path"]] = e
        else:
            self.picked.pop(e["path"], None)
        self._sync()

    def _check_all(self):
        on = not all(e["path"] in self.picked for e in self.rows)  # da chon het -> bam lan nua la bo chon
        for e in self.rows:
            if on:
                self.picked[e["path"]] = e
            else:
                self.picked.pop(e["path"], None)
        self._render()

    def _clear(self):
        self.picked.clear()
        self._render()

    # --- tai ve
    def _agent(self):
        return next((a for a in self.agents if a["id"] == self.agent.currentData()), None)

    def _pick(self):
        a = self._agent()
        if not a or not a.get("connected"):
            return toast("Máy chưa trực tuyến - gõ đường dẫn trực tiếp", "info")
        p = pick_remote(self, self.api, a["id"], a["name"], "Chọn thư mục lưu file tải về", self.target.text().strip())
        if p:
            self.target.setText(p)

    def _go(self):
        a = self._agent()
        target = self.target.text().strip()
        if not a:
            return toast("Chọn máy nhận file", "err")
        if not target:
            self.target.setFocus()
            return toast("Chọn thư mục lưu file tải về", "err")
        items = list(self.picked)
        shown = [p.rsplit("/", 1)[-1] for p in items[:8]]
        if len(items) > len(shown):
            shown.append(f"… và {fmt.fmt_int(len(items) - len(shown))} mục khác")
        detail = None if a.get("online") else "Máy đang ngoại tuyến: tác vụ chờ tới khi máy bật lại."
        if not confirm(self, "Tải các mục đã chọn?",
                       f"Ghi vào {target} trên máy {a['name']}. File trùng tên trong thư mục đó sẽ bị ghi đè.",
                       shown, "Tải về", detail=detail):
            return
        body = {"include": items, "target_dir": target, "agent_id": a["id"]}
        set_busy(self.ok, True, "Đang gửi…")

        def ok(d):
            self.st.setValue(LAST_TARGET, target)
            self.job = d["job"]
            self.accept()

        def err(e):
            set_busy(self.ok, False)
            toast(str(e), "err")
        tasks.run(lambda: self.api.post(f"/api/ui/backups/{self.b['id']}/restore", body), ok, err, owner=self)
