"""
Hop chon thu muc / file tren may tram (khong phai may dang chay app), lam theo cua so Open cua Windows: nut lui / tien /
len, thanh dia chi bam tung cap, o tim trong thu muc, khung loi tat ben trai, luoi bieu tuong hoac danh sach chi tiet, o
duong dan va nut Chon / Huy o duoi.

Danh sach lay qua kenh dieu khien nguoc: app hoi server, server hoi agent dang giu long-poll. May tram khong mo cong nao
nen chay duoc qua NAT hay Tailscale. Hop Open that cua Windows chi duyet duoc o dia cua may dang chay app nen khong dung
duoc o day.
"""
import re

from PySide6.QtCore import QEvent, QRect, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QKeySequence, QShortcut, QTextLayout, QTextOption
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMenu,
                               QSizePolicy, QSplitter, QStackedWidget, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from desktop import fmt, icons, tasks, theme
from desktop.widgets import Dialog, button, copy_text, fit_to_screen, hline, label, plain_tip, tool_button
from shared.text import fold, natural

VIEW_KEY = "picker/view"  # "icons" hoac "details", nho cach xem lan truoc
LIST_TIMEOUT = 25
QUICK_KIND = {"desktop": "desktop", "doc": "doc", "download": "download", "image": "image", "user": "user",
              "users": "users", "drive": "drive"}
_DRIVE = re.compile(r"[A-Za-z]:\\?")


# --- ham thuan, khong dung Qt
def ext_of(name):
    m = re.search(r"\.([0-9A-Za-z]{1,6})$", name or "")
    return m.group(1).lower() if m else ""


def drive_label(name):
    return f"Ổ đĩa ({(name or '').rstrip(chr(92) + '/')})"


def label_of(e):
    return drive_label(e["name"]) if e.get("is_drive") else e["name"]


def kind_of(e):
    return "drive" if e.get("is_drive") else "folder" if e["dir"] else "file"


def type_of(e):
    if e.get("is_drive"):
        return "Ổ đĩa"
    if e["dir"]:
        return "Thư mục"
    x = ext_of(e["name"])
    return f"File {x.upper()}" if x else "File"


def crumbs_of(path):
    """Tach duong dan thanh cac cap: 'C:\\Users\\Duy' ra [('C:\\', 'C:\\'), ('Users', 'C:\\Users'), ('Duy',
    'C:\\Users\\Duy')]. '/home/a' cung vay."""
    if not path:
        return []
    win = bool(re.match(r"[A-Za-z]:", path))
    sep = "\\" if win else "/"
    out, acc = [], "" if win else "/"
    for i, part in enumerate(p for p in re.split(r"[\\/]+", path) if p):
        if win and i == 0:
            acc = part + "\\"
            out.append((acc, acc))
        else:
            acc = acc + part if acc.endswith(sep) else acc + sep + part
            out.append((part, acc))
    return out


def parent_of(p):
    """Thu muc cha tinh tu duong dan, "" la danh sach o dia. Dung khi agent chua tra ve parent."""
    if not p:
        return None
    t = p.rstrip("\\/")
    if not t or re.fullmatch(r"[A-Za-z]:", t):
        return ""
    i = max(t.rfind("\\"), t.rfind("/"))
    if i < 0:
        return ""
    up = t[:i]
    return up + "\\" if re.fullmatch(r"[A-Za-z]:", up) else (up or "/")


def norm(p):
    return (p or "").rstrip("\\/").lower()


SORTS = (  # theo cot Ten, Ngay sua, Loai, Kich thuoc; bang nhau thi theo ten
    lambda e: e["_n"],
    lambda e: (e.get("mtime") or "", e["_n"]),
    lambda e: (fold(type_of(e)), e["_n"]),
    lambda e: (e.get("size") or 0, e["_n"]),
)


def sort_entries(items, col=0, desc=False):
    """Thu muc luon dung truoc file nhu Explorer, trong moi nhom thi sap theo cot da chon."""
    key = SORTS[col]
    dirs = sorted((e for e in items if e["dir"]), key=key, reverse=desc)
    return dirs + sorted((e for e in items if not e["dir"]), key=key, reverse=desc)


def _sub16(text, start, length=None):
    """Cat chuoi theo vi tri UTF-16 cua Qt, vi mot emoji la 1 ky tu Python nhung 2 don vi UTF-16."""
    b = text.encode("utf-16-le")
    return b[2 * start:None if length is None else 2 * (start + length)].decode("utf-16-le", errors="replace")


def wrap_lines(text, font, width, max_lines=2):
    """Chia ten thanh toi da max_lines dong, ngat ca giua tu dai nhu Explorer. Con thua thi dong cuoi them "…"."""
    lay = QTextLayout(text, font)
    opt = QTextOption()
    opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    lay.setTextOption(opt)
    spans = []
    lay.beginLayout()
    while True:
        line = lay.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        spans.append((line.textStart(), line.textLength()))
    lay.endLayout()
    out = [_sub16(text, s, n).strip() for s, n in spans[:max_lines]]
    if len(spans) > max_lines:
        out[-1] = QFontMetrics(font).elidedText(_sub16(text, spans[max_lines - 1][0]).strip(), Qt.ElideRight, width)
    return out


class _TileDelegate(QStyledItemDelegate):
    """O bieu tuong kieu Explorer: icon 48 o tren, ten toi da 2 dong. Phai tu ngat dong vi Qt chi ngat o khoang trang,
    ten dai khong dau cach se bi cat con 1 dong."""
    PAD, ICON, GAP = 5, 48, 4

    def __init__(self, parent, cell):
        super().__init__(parent)
        self.cell = cell

    def sizeHint(self, option, index):
        return QSize(self.cell.width() - 6, self.cell.height() - 4)

    def paint(self, p, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, ic = opt.text, QIcon(opt.icon)  # chep ra truoc, vi opt.icon tro thang vao option, gan lai ben duoi la mat
        opt.text, opt.icon = "", QIcon()
        w = opt.widget
        (w.style() if w else QApplication.style()).drawControl(QStyle.CE_ItemViewItem, opt, p, w)  # nen hover / chon
        r = opt.rect
        ic.paint(p, QRect(r.x() + (r.width() - self.ICON) // 2, r.y() + self.PAD, self.ICON, self.ICON))
        lh = opt.fontMetrics.height()
        y = r.y() + self.PAD + self.ICON + self.GAP
        p.save()
        p.setFont(opt.font)
        p.setPen(QColor(theme.color("ink")))
        for line in wrap_lines(text, opt.font, r.width() - 8):
            p.drawText(QRect(r.x() + 4, y, r.width() - 8, lh), Qt.AlignHCenter | Qt.AlignTop, line)
            y += lh
        p.restore()


def _qss():
    c = theme.color
    if theme.current.name == "dark":
        hover, sel, sel_line = "#222f3c", "#233f5b", "#3e6c9b"
    else:
        hover, sel, sel_line = "#e5f3ff", "#cce8ff", "#99d1ff"
    return f"""
QFrame#xpAddr {{ background: {c('surface')}; border: 1px solid {c('line-strong')}; border-radius: 6px; }}
QFrame#xpAddr[editing="true"] {{ border-color: {c('focus')}; }}
QToolButton#xpCrumb {{ padding: 3px 5px; border-radius: 4px; color: {c('ink')}; }}
QToolButton#xpCrumb:hover {{ background: {hover}; }}
QToolButton#xpCrumb::menu-indicator {{ image: none; width: 0; }}
QLabel#xpSep {{ color: {c('ink-3')}; padding: 0 1px; }}
QLineEdit#xpAddrIn {{ border: 0; padding: 3px 2px; background: transparent; }}
QFrame#xpMain {{ background: {c('surface')}; border: 1px solid {c('line')}; border-radius: 6px; }}
QSplitter#xpSplit::handle {{ background: {c('line')}; }}
QTreeWidget#xpNav, QTreeWidget#xpDetails, QListWidget#xpIcons {{ background: {c('surface')}; border: 0; }}
QTreeWidget#xpNav::item {{ padding: 4px 4px; border: 0; }}
QListWidget#xpIcons::item {{ border: 1px solid transparent; border-radius: 4px; padding: 4px 2px; color: {c('ink')}; }}
QTreeWidget#xpNav::item:hover, QTreeWidget#xpDetails::item:hover, QListWidget#xpIcons::item:hover {{
    background: {hover}; }}
QTreeWidget#xpNav::item:selected, QTreeWidget#xpDetails::item:selected {{ background: {sel}; color: {c('ink')}; }}
QListWidget#xpIcons::item:selected {{ background: {sel}; border-color: {sel_line}; color: {c('ink')}; }}
QToolButton#xpSeg {{ padding: 4px 10px; border: 1px solid transparent; color: {c('ink-2')}; }}
QToolButton#xpSeg:hover {{ background: {hover}; }}
QToolButton#xpSeg:checked {{ background: {sel}; border-color: {sel_line}; color: {c('ink')}; }}
QLabel#xpMsg {{ color: {c('ink-3')}; padding: 24px; }}
QLabel#xpMsg[err="true"] {{ color: {c('err')}; }}
"""


# --- thanh dia chi
class _AddrEdit(QLineEdit):
    cancelled = Signal()

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Escape:  # chi thoi go duong dan, khong dong ca hop
            ev.accept()
            self.cancelled.emit()
            return
        super().keyPressEvent(ev)

    def focusOutEvent(self, ev):
        super().focusOutEvent(ev)
        if ev.reason() not in (Qt.ActiveWindowFocusReason, Qt.PopupFocusReason):  # doi cua so, mo menu chuot phai: giu
            self.cancelled.emit()


class _AddressBar(QFrame):
    """Moi cap la mot nut bam duoc, bam vao cho trong thi thanh o go duong dan (Enter de mo, Esc de thoi). Duong dan dai
    thi an bot cap dau, cac cap bi an nam trong nut «."""
    navigate = Signal(str)
    reload = Signal()

    def __init__(self, root_label):
        super().__init__()
        self.setObjectName("xpAddr")
        self.setToolTip("Bấm vào chỗ trống để gõ đường dẫn (Ctrl+L)")
        self.root_label = root_label
        self.path = ""
        self.parts = []  # [(dau ›, nut, chu, duong dan)]
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 1, 2, 1)
        lay.setSpacing(2)
        pc = QLabel()
        pc.setPixmap(icons.shell_pixmap("pc", 18))
        lay.addWidget(pc)
        self.box = QWidget()
        self.box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # khong keo rong hop theo duong dan
        self.box_lay = QHBoxLayout(self.box)
        self.box_lay.setContentsMargins(0, 0, 0, 0)
        self.box_lay.setSpacing(0)
        self.more = QToolButton()
        self.more.setObjectName("xpCrumb")
        self.more.setText("«")
        self.more.setToolTip("Các cấp bị ẩn")
        self.more.setPopupMode(QToolButton.InstantPopup)
        self.more.setMenu(QMenu(self.more))
        self.more.hide()
        self.box_lay.addWidget(self.more)
        lay.addWidget(self.box, 1)
        self.edit = _AddrEdit()
        self.edit.setObjectName("xpAddrIn")
        self.edit.setAccessibleName("Đường dẫn")
        self.edit.hide()
        self.edit.returnPressed.connect(lambda: self.navigate.emit(self.edit.text().strip()))
        self.edit.cancelled.connect(self.end_edit)
        lay.addWidget(self.edit, 1)
        lay.addWidget(tool_button("refresh", "Tải lại (F5)", self.reload.emit))

    def set_path(self, path):
        """Dung lai cac nut theo duong dan. Tra ve ten cap cuoi, de ghi vao o tim."""
        self.path = path or ""
        self.end_edit(fit=False)
        while self.box_lay.count() > 1:  # giu nut « o dau
            w = self.box_lay.takeAt(1).widget()
            if w:
                w.hide()  # an ngay vi deleteLater con cho vong su kien; nut nay co the dang phat tin hieu clicked
                w.deleteLater()
        self.parts = []
        segs = [(self.root_label, "")] + [(drive_label(t) if i == 0 and _DRIVE.fullmatch(t) else t, p)
                                          for i, (t, p) in enumerate(crumbs_of(self.path))]
        fm = self.fontMetrics()
        for i, (text, p) in enumerate(segs):
            sep = None
            if i:
                sep = QLabel("›")
                sep.setObjectName("xpSep")
                self.box_lay.addWidget(sep)
            b = QToolButton()
            b.setObjectName("xpCrumb")
            b.setText(fm.elidedText(text, Qt.ElideMiddle, 220).replace("&", "&&"))
            b.setToolTip(plain_tip(p or self.root_label))
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, p=p: self.navigate.emit(p))
            self.box_lay.addWidget(b)
            self.parts.append((sep, b, text, p))
        self.box_lay.addStretch(1)
        QTimer.singleShot(0, self, self.fit)
        return segs[-1][0]

    def fit(self):
        if not self.parts or self.edit.isVisible():
            return
        widths = [(s.sizeHint().width() if s else 0) + b.sizeHint().width() for s, b, _t, _p in self.parts]
        total, k = sum(widths), 0
        while total > self.box.width() and k < len(self.parts) - 1:  # luon giu cap cuoi
            total -= widths[k]
            if k == 0:
                total += self.more.sizeHint().width()
            k += 1
        for i, (s, b, _t, _p) in enumerate(self.parts):
            b.setVisible(i >= k)
            if s:
                s.setVisible(i > k)  # de khong ra "« ›"
        self.more.setVisible(k > 0)
        menu = self.more.menu()
        menu.clear()
        for _s, _b, text, p in self.parts[:k]:
            menu.addAction(text.replace("&", "&&")).triggered.connect(lambda _c=False, p=p: self.navigate.emit(p))

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.fit()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.start_edit()
        super().mousePressEvent(ev)

    def start_edit(self):
        self.box.hide()
        self.edit.setText(self.path)
        self.edit.show()
        self.edit.setFocus(Qt.ShortcutFocusReason)
        self.edit.selectAll()
        self._editing(True)

    def end_edit(self, fit=True):
        if self.edit.isHidden():
            return
        self.edit.hide()
        self.box.show()
        self._editing(False)
        if fit:
            QTimer.singleShot(0, self, self.fit)

    def _editing(self, on):
        self.setProperty("editing", on)
        theme.repolish(self)


class SearchEdit(QLineEdit):
    down = Signal()

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Escape and self.text():  # lan dau xoa tu khoa, bam lan nua moi dong hop
            ev.accept()
            self.clear()
            return
        if ev.key() == Qt.Key_Down:
            ev.accept()
            self.down.emit()
            return
        super().keyPressEvent(ev)


# --- hop chon
class RemoteFolderDialog(Dialog):
    def __init__(self, parent, api, agent_id, agent_name, title="Chọn thư mục", initial="", allow_files=False,
                 pick=True):
        """pick=False la chi xem (trang May tram): khong co nut "Chọn", nhan dup vao file khong dong hop."""
        super().__init__(parent)
        self.api, self.agent_id, self.allow_files, self.pick = api, agent_id, allow_files, pick
        self.root_label = agent_name or "Máy trạm"
        self.result_path = None
        self.current, self.parent_path = "", None
        self.items, self.shown, self.more, self.sel = [], [], 0, -1
        self.filter, self.sort_col, self.sort_desc = "", 0, False
        self.quick, self._nav_items = [], []
        self.hist, self.hi = [], -1
        self._seq = 0
        self._focus_view = False
        self.st = QSettings()
        self.view = "details" if self.st.value(VIEW_KEY, "icons") == "details" else "icons"

        self.setWindowTitle(f"{title} - trên máy {self.root_label}")
        fit_to_screen(self, 1000, 640)
        self.setStyleSheet(_qss())
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.back_btn = tool_button("back", "Quay lại (Alt+←)", self._back)
        self.fwd_btn = tool_button("forward", "Tiến tới (Alt+→)", self._forward)
        self.up_btn = tool_button("up", "Lên thư mục cha (Alt+↑)", self._up)
        for b in (self.back_btn, self.fwd_btn, self.up_btn):
            bar.addWidget(b)
        self.addr = _AddressBar(self.root_label)
        self.addr.setMinimumHeight(34)
        self.addr.navigate.connect(lambda p: self._go(p, focus_view=True))
        self.addr.reload.connect(self._reload)
        bar.addSpacing(4)
        bar.addWidget(self.addr, 1)
        bar.addSpacing(4)
        self.search = SearchEdit()
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("search", theme.color("ink-3"), 16), QLineEdit.LeadingPosition)
        self.search.setAccessibleName("Tìm trong thư mục đang xem")
        self.search.setFixedWidth(250)
        self.search.down.connect(self._search_down)
        bar.addWidget(self.search)
        v.addLayout(bar)

        cmd = QHBoxLayout()
        cmd.addWidget(label("Nhấn đúp vào thư mục để mở, vào file để chọn" if allow_files and pick
                            else "Nhấn đúp vào thư mục để mở", "subtle"), 1)
        self.views = QButtonGroup(self)
        for key, icon_name, text, tip in (("icons", "grid", "Biểu tượng", "Biểu tượng lớn"),
                                          ("details", "list", "Chi tiết", "Danh sách chi tiết")):
            b = QToolButton()
            b.setObjectName("xpSeg")
            b.setCheckable(True)
            b.setChecked(key == self.view)
            b.setText(text)
            b.setToolTip(tip)
            b.setIcon(icons.icon(icon_name, theme.color("ink-2"), 16))
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, key=key: self._set_view(key))
            self.views.addButton(b)
            cmd.addWidget(b)
        v.addLayout(cmd)

        main = QFrame()
        main.setObjectName("xpMain")
        ml = QHBoxLayout(main)
        ml.setContentsMargins(1, 1, 1, 1)
        split = QSplitter()
        split.setObjectName("xpSplit")
        split.setHandleWidth(1)
        split.setChildrenCollapsible(False)

        self.nav = QTreeWidget()
        self.nav.setObjectName("xpNav")
        self.nav.setAccessibleName("Lối tắt")
        self.nav.setHeaderHidden(True)
        self.nav.setRootIsDecorated(False)
        self.nav.setItemsExpandable(False)
        self.nav.setIndentation(18)
        self.nav.setIconSize(QSize(20, 20))
        self.nav.setMinimumWidth(150)
        self.nav.itemClicked.connect(self._nav_go)
        self.nav.itemActivated.connect(self._nav_go)
        split.addWidget(self.nav)

        self.stack = QStackedWidget()
        self.grid = QListWidget()
        self.grid.setObjectName("xpIcons")
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setIconSize(QSize(48, 48))
        lh = self.grid.fontMetrics().height()
        cell = QSize(112, _TileDelegate.PAD + _TileDelegate.ICON + _TileDelegate.GAP + 2 * lh + 12)
        self.grid.setGridSize(cell)
        self.grid.setItemDelegate(_TileDelegate(self.grid, cell))
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.setAccessibleName("Nội dung thư mục")
        self.table = QTreeWidget()
        self.table.setObjectName("xpDetails")
        self.table.setAccessibleName("Nội dung thư mục")
        self.table.setHeaderLabels(["Tên", "Ngày sửa", "Loại", "Kích thước"])
        self.table.headerItem().setTextAlignment(3, Qt.AlignRight | Qt.AlignVCenter)
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setAllColumnsShowFocus(True)
        self.table.setIconSize(QSize(20, 20))
        hd = self.table.header()
        hd.setStretchLastSection(False)
        hd.setSectionResizeMode(0, QHeaderView.Stretch)
        for col, w in ((1, 150), (2, 120), (3, 100)):
            hd.setSectionResizeMode(col, QHeaderView.Interactive)
            self.table.setColumnWidth(col, w)
        hd.setSectionsClickable(True)
        hd.setSortIndicatorShown(True)
        hd.setSortIndicator(0, Qt.AscendingOrder)
        hd.sortIndicatorChanged.connect(self._sorted)
        self._viewports = (self.grid.viewport(), self.table.viewport())
        for view, vp in zip((self.grid, self.table), self._viewports):
            view.itemSelectionChanged.connect(self._view_sel)
            vp.installEventFilter(self)
        self.grid.itemActivated.connect(lambda it: self._activate(it.data(Qt.UserRole)))
        self.table.itemActivated.connect(lambda it, _c: self._activate(it.data(0, Qt.UserRole)))
        self.msg = QLabel()
        self.msg.setObjectName("xpMsg")
        self.msg.setTextFormat(Qt.PlainText)
        self.msg.setAlignment(Qt.AlignCenter)
        self.msg.setWordWrap(True)
        self.msg.setFocusPolicy(Qt.ClickFocus)
        for w in (self.grid, self.table, self.msg):
            self.stack.addWidget(w)
        split.addWidget(self.stack)
        split.setStretchFactor(1, 1)
        split.setSizes([210, 760])
        ml.addWidget(split)
        v.addWidget(main, 1)

        self.status = label("", "subtle")
        self.status.setTextFormat(Qt.PlainText)
        v.addWidget(self.status)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        foot.addWidget(label("Đường dẫn:" if not pick else "Tên file:" if allow_files else "Thư mục:", "muted"))
        self.name = QLineEdit(initial or "")
        self.name.setPlaceholderText("Gõ đường dẫn, vd D:\\DuLieu")
        self.name.setAccessibleName("Tên file hoặc thư mục" if allow_files else "Thư mục")
        self.name.textChanged.connect(lambda _t: self._sync())
        self.name.returnPressed.connect(self._accept if pick else self._open_typed)
        foot.addWidget(self.name, 1)
        if pick:
            self.ok = button("Chọn" if allow_files else "Chọn thư mục", kind="primary", on_click=self._accept)
        else:
            self.ok = button("Chép đường dẫn", "copy", on_click=lambda: copy_text(self.name.text().strip()))
        cancel = button("Huỷ" if pick else "Đóng", on_click=self.reject)
        for b in (self.ok, cancel):
            b.setMinimumWidth(110)
            foot.addWidget(b)
        v.addLayout(foot)

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(150)
        self._filter_timer.timeout.connect(self._apply_filter)
        self.search.textChanged.connect(lambda _t: self._filter_timer.start())

        for keys, fn in ((("Alt+Left",), self._back), (("Alt+Right",), self._forward), (("Alt+Up",), self._up),
                         (("F5",), self._reload), (("Ctrl+L", "Alt+D"), self.addr.start_edit),
                         (("Ctrl+E", "F3"), self._focus_search)):
            for k in keys:
                QShortcut(QKeySequence(k), self, activated=fn)
        QShortcut(QKeySequence(Qt.Key_Backspace), self.stack, activated=self._up,
                  context=Qt.WidgetWithChildrenShortcut)

        self._build_nav()
        tasks.run(lambda: self.api.get(f"/api/ui/agents/{agent_id}/fs/quick", timeout=20), self._quick_ok,
                  lambda _e: None, owner=self)  # khong co loi tat van duyet duoc bang thanh dia chi
        self._go(initial or "", fallback=bool(initial))
        self.name.setFocus()

    # --- tai danh sach
    def _go(self, path, push=True, reselect=None, fallback=False, keep_name=None, focus_view=None):
        """Mo thu muc `path`. fallback: duong dan ban dau la file hoac chua ton tai thi mo thu muc cha va chon san no,
        nhu hop Open."""
        path = (path or "").strip()
        if push and not (self.hi >= 0 and self.hist[self.hi] == path):  # nhan dup khung trai phat ca click va activated
            del self.hist[self.hi + 1:]
            self.hist.append(path)
            self.hi = len(self.hist) - 1
        if focus_view is None:
            fw = QApplication.focusWidget()
            focus_view = fw is not None and self.stack.isAncestorOf(fw)
        self._focus_view = focus_view
        self.current, self.parent_path = path, None
        self.items, self.more, self.sel = [], 0, -1
        self._filter_timer.stop()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.filter = ""
        self.name.setText(keep_name or path)
        self._address()
        self._mark_nav()
        self._message("Đang mở…")
        self.status.setText("")
        self._sync()
        self._seq += 1
        seq = self._seq
        url = f"/api/ui/agents/{self.agent_id}/fs/list"
        tasks.run(lambda: self.api.get(url, {"path": path}, timeout=LIST_TIMEOUT),
                  lambda d: self._loaded(seq, path, reselect, fallback, keep_name, d),
                  lambda e: self._failed(seq, path, False, keep_name, e), owner=self)  # loi mang / API thi bao luon

    def _loaded(self, seq, path, reselect, fallback, keep_name, d):
        if seq != self._seq:  # trong luc cho, nguoi dung da di cho khac
            return
        if d.get("error"):
            return self._failed(seq, path, fallback, keep_name, d["error"])
        if d.get("current") is not None:
            self.current = d["current"]  # agent chuan hoa duong dan, vd d:/ketoan thanh d:\ketoan
        self.hist[self.hi] = self.current
        self.parent_path = d.get("parent")
        items = [dict(f, dir=True) for f in d.get("folders") or []]
        if self.allow_files:
            items += [dict(f, dir=False) for f in d.get("files") or []]
        for e in items:
            e["_n"], e["_f"] = natural(e["name"]), fold(label_of(e))
        self.items = items
        self.more = (d.get("more_files") or 0) if self.allow_files else 0
        self._address()
        self._mark_nav()
        self._render(keep=reselect)
        e = self.shown[self.sel] if self.sel >= 0 else None
        # Chon san muc vua roi khi len cha hoac lui. Duong dan ban dau chua ton tai thi giu nguyen chu nguoi dung da go.
        self.name.setText(e["path"] if e and (e["dir"] or self.allow_files) else keep_name or self.current)
        self._sync()

    def _failed(self, seq, path, fallback, keep_name, e):
        if seq != self._seq:
            return
        up = parent_of(path) if fallback else None
        if up is not None and norm(up) != norm(path):  # lui dan toi cap con ton tai, cung lam la ve danh sach o dia
            return self._go(up, push=False, reselect=path, fallback=True, keep_name=keep_name or path,
                            focus_view=self._focus_view)
        self._focus_view = False
        self._message(f"{e}\n\nVẫn có thể gõ đường dẫn ở ô dưới rồi "
                      + (f"bấm “{self.ok.text()}”." if self.pick else "nhấn Enter để mở."), err=True)
        self.status.setText("")
        self._sync()

    def _quick_ok(self, d):
        self.quick = d.get("quick_picks") or []
        self._build_nav()

    # --- hien thi
    def _address(self):
        last = self.addr.set_path(self.current)
        self.search.setPlaceholderText(f"Tìm trong {last}")

    def _message(self, text, err=False):
        fw = QApplication.focusWidget()
        inside = fw is not None and self.stack.isAncestorOf(fw)
        self.msg.setText(text)
        self.msg.setProperty("err", err)
        theme.repolish(self.msg)
        self.stack.setCurrentWidget(self.msg)
        if inside:  # dang o vung danh sach thi giu focus o day, de Backspace van len thu muc cha
            self.msg.setFocus()

    def _icon(self, e, size):
        return icons.shell_icon(kind_of(e), size, "" if e["dir"] else ext_of(e["name"]))

    def _render(self, keep=None):
        """Loc, sap xep roi ve lai. keep la duong dan can giu chon, mac dinh la muc dang chon."""
        if keep is None and 0 <= self.sel < len(self.shown):
            keep = self.shown[self.sel]["path"]
        f = fold(self.filter)
        self.shown = sort_entries([e for e in self.items if f in e["_f"]] if f else self.items,
                                  self.sort_col, self.sort_desc)
        k = norm(keep) if keep else None
        self.sel = next((i for i, e in enumerate(self.shown) if norm(e["path"]) == k), -1) if k else -1
        if not self.shown:
            self._message(f"Không có mục nào khớp “{self.filter}”." if self.filter else "Thư mục trống."
                          if self.allow_files else "Không có thư mục con. Bấm “Chọn thư mục” để dùng thư mục đang mở.")
        elif self.view == "icons":
            self._fill_grid()
        else:
            self._fill_table()
        self._status()
        if self._focus_view:  # vua mo thu muc tu danh sach hay thanh dia chi: dua focus ve danh sach
            (self._active_view() if self.shown else self.msg).setFocus()
            self._focus_view = False

    def _fill_grid(self):
        g = self.grid
        g.blockSignals(True)
        g.setUpdatesEnabled(False)
        g.clear()
        for i, e in enumerate(self.shown):
            it = QListWidgetItem(self._icon(e, 48), label_of(e))
            it.setData(Qt.UserRole, i)
            it.setToolTip(plain_tip(e["path"]))
            g.addItem(it)
        if self.sel >= 0:
            g.setCurrentRow(self.sel)
            g.scrollToItem(g.item(self.sel))
        g.setUpdatesEnabled(True)
        g.blockSignals(False)
        self.stack.setCurrentWidget(g)

    def _fill_table(self):
        t = self.table
        t.blockSignals(True)
        t.setUpdatesEnabled(False)
        t.clear()
        rows = []
        for i, e in enumerate(self.shown):
            it = QTreeWidgetItem([label_of(e), fmt.fmt_date(e["mtime"]) if e.get("mtime") else "", type_of(e),
                                  "" if e["dir"] else fmt.fmt_bytes(e.get("size"))])
            it.setIcon(0, self._icon(e, 20))
            it.setData(0, Qt.UserRole, i)
            it.setToolTip(0, plain_tip(e["path"]))
            it.setTextAlignment(3, Qt.AlignRight | Qt.AlignVCenter)
            rows.append(it)
        t.addTopLevelItems(rows)
        hd = t.header()
        hd.blockSignals(True)
        hd.setSortIndicator(self.sort_col, Qt.DescendingOrder if self.sort_desc else Qt.AscendingOrder)
        hd.blockSignals(False)
        if self.sel >= 0:
            t.setCurrentItem(rows[self.sel])
            t.scrollToItem(rows[self.sel])
        t.setUpdatesEnabled(True)
        t.blockSignals(False)
        self.stack.setCurrentWidget(t)

    def _active_view(self):
        return self.grid if self.view == "icons" else self.table

    def _status(self):
        parts = [f"{fmt.fmt_int(len(self.shown))} mục"]
        if self.filter:
            parts.append(f"lọc “{self.filter}” trong {fmt.fmt_int(len(self.items))} mục")
        if 0 <= self.sel < len(self.shown):
            parts.append(f"đã chọn: {label_of(self.shown[self.sel])}")
        if self.more:
            files = sum(1 for e in self.items if not e["dir"])
            parts.append(f"chỉ hiện {fmt.fmt_int(files)} file đầu, còn {fmt.fmt_int(self.more)} file")
        self.status.setText("   ·   ".join(parts))

    def _sync(self):
        self.back_btn.setEnabled(self.hi > 0)
        self.fwd_btn.setEnabled(self.hi < len(self.hist) - 1)
        self.up_btn.setEnabled(self.current != "")
        self.ok.setEnabled(bool(self.name.text().strip()))

    # --- khung loi tat
    def _build_nav(self):
        self.nav.clear()
        self._nav_items = []
        places = [q for q in self.quick if q.get("icon") != "drive"]
        drives = [q for q in self.quick if q.get("icon") == "drive"]

        def add(kind, text, path, parent=None):
            it = QTreeWidgetItem([text])
            it.setIcon(0, icons.shell_icon(kind, 20))
            it.setData(0, Qt.UserRole, path)
            it.setToolTip(0, plain_tip(path or self.root_label))
            if parent:
                parent.addChild(it)
            else:
                self.nav.addTopLevelItem(it)
            self._nav_items.append(it)
            return it

        for q in places:
            add(QUICK_KIND.get(q.get("icon"), "folder"), q.get("name") or q.get("path") or "", q.get("path") or "")
        if places:
            sep = QTreeWidgetItem()
            sep.setFlags(Qt.NoItemFlags)
            sep.setSizeHint(0, QSize(10, 11))
            self.nav.addTopLevelItem(sep)
            holder = QWidget()
            hl = QVBoxLayout(holder)
            hl.setContentsMargins(8, 5, 8, 5)
            hl.addWidget(hline())
            self.nav.setItemWidget(sep, 0, holder)
        pc = add("pc", self.root_label, "")
        for q in drives:
            p = q.get("path") or ""
            add("drive", drive_label(p) if _DRIVE.fullmatch(p) else (q.get("name") or p), p, pc)
        self.nav.expandAll()
        self._mark_nav()

    def _mark_nav(self):
        cur = norm(self.current)
        hit = next((it for it in self._nav_items
                    if ((it.data(0, Qt.UserRole) or "") == "" and self.current == "")
                    or (self.current and it.data(0, Qt.UserRole) and norm(it.data(0, Qt.UserRole)) == cur)), None)
        self.nav.blockSignals(True)
        if hit:
            self.nav.setCurrentItem(hit)
        else:
            self.nav.clearSelection()
        self.nav.blockSignals(False)

    def _nav_go(self, it, _col=0):
        if it.flags() & Qt.ItemIsEnabled:
            self._go(it.data(0, Qt.UserRole) or "")

    # --- chon / mo
    def _view_sel(self):
        view = self._active_view()
        its = view.selectedItems()
        i = -1
        if its:
            i = its[0].data(Qt.UserRole) if view is self.grid else its[0].data(0, Qt.UserRole)
        self.sel = i if isinstance(i, int) and 0 <= i < len(self.shown) else -1
        e = self.shown[self.sel] if self.sel >= 0 else None
        self.name.setText(e["path"] if e and (e["dir"] or self.allow_files) else self.current)
        self._status()
        self._sync()

    def _activate(self, i):
        e = self.shown[i] if isinstance(i, int) and 0 <= i < len(self.shown) else None
        if not e:
            return
        if e["dir"]:
            self._go(e["path"], focus_view=True)
        elif self.allow_files and self.pick:
            self.result_path = e["path"]
            self.accept()

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.MouseButtonPress and any(obj is vp for vp in self._viewports):
            if ev.button() == Qt.BackButton:  # nut lui / tien tren chuot
                self._back()
                return True
            if ev.button() == Qt.ForwardButton:
                self._forward()
                return True
            view = self.grid if obj is self._viewports[0] else self.table
            if not view.indexAt(ev.position().toPoint()).isValid():
                view.clearSelection()  # bam cho trong: bo chon, dung thu muc dang mo
        return super().eventFilter(obj, ev)

    # --- dieu huong
    def _back(self):
        if self.hi > 0:
            frm = self.current
            self.hi -= 1
            self._go(self.hist[self.hi], push=False, reselect=frm)

    def _forward(self):
        if self.hi < len(self.hist) - 1:
            self.hi += 1
            self._go(self.hist[self.hi], push=False)

    def _up(self):
        if self.current == "":
            return
        p = self.parent_path if self.parent_path is not None else parent_of(self.current)
        if p is not None:
            self._go(p, reselect=self.current)  # len cha thi chon san thu muc vua roi, nhu Explorer

    def _reload(self):
        self._go(self.current, push=False)

    def _set_view(self, view):
        if view != self.view:
            self.view = view
            self.st.setValue(VIEW_KEY, view)
            if self.items:
                self._render()

    def _sorted(self, col, order):
        self.sort_col, self.sort_desc = col, order == Qt.DescendingOrder
        if self.items:
            self._render()

    def _apply_filter(self):
        self.filter = self.search.text().strip()
        if self.items:
            self._render()

    def _focus_search(self):
        self.search.setFocus(Qt.ShortcutFocusReason)
        self.search.selectAll()

    def _search_down(self):
        if self.shown:
            view = self._active_view()
            view.setFocus()
            if view is self.grid:
                view.setCurrentRow(max(self.sel, 0))
            else:
                view.setCurrentItem(view.topLevelItem(max(self.sel, 0)))

    def _open_typed(self):
        self._go(self.name.text(), focus_view=True)

    def _accept(self):
        v = self.name.text().strip()
        if v:
            self.result_path = v
            self.accept()


def pick_remote(parent, api, agent_id, agent_name, title="Chọn thư mục", initial="", allow_files=False):
    dlg = RemoteFolderDialog(parent, api, agent_id, agent_name, title, initial, allow_files)
    return dlg.result_path if dlg.exec() else None
