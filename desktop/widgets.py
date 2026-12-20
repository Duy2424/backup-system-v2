"""Thanh phan giao dien dung chung: the, nhan trang thai, bang, thong bao noi, hop xac nhan, trang thai rong."""
import difflib
from contextlib import contextmanager

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFrame,
                               QGraphicsOpacityEffect, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout,
                               QWidget)

from desktop import fmt, icons, theme


# --- chu
def label(text="", role=None, wrap=False, select=False):
    lb = QLabel(text)
    if role:
        lb.setObjectName(role)
    lb.setWordWrap(wrap)
    if select:
        lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lb


def hline():
    f = QFrame()
    f.setObjectName("hline")
    f.setFrameShape(QFrame.NoFrame)
    return f


# --- nut
def button(text, icon_name=None, kind=None, tip=None, on_click=None):
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if icon_name:
        col = {"primary": theme.color("primary-ink"), "danger-solid": "#ffffff", "danger": theme.color("err"),
               "link": theme.color("primary")}.get(kind, theme.color("ink-2"))
        b.setIcon(icons.icon(icon_name, col, 16))
        b.setIconSize(QSize(16, 16))
    if tip:
        b.setToolTip(tip)
    if on_click:
        b.clicked.connect(on_click)
    b.setCursor(Qt.PointingHandCursor)
    return b


def tool_button(icon_name, tip, on_click=None, color=None):
    b = QToolButton()
    b.setIcon(icons.icon(icon_name, color or theme.color("ink-2"), 18))
    b.setIconSize(QSize(18, 18))
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setCursor(Qt.PointingHandCursor)
    if on_click:
        b.clicked.connect(on_click)
    return b


def set_busy(btn, on, text="Đang xử lý…"):
    if on:
        if btn.property("_label") is None:
            btn.setProperty("_label", btn.text())
        btn.setText(text)
        btn.setEnabled(False)
    else:
        if btn.property("_label") is not None:
            btn.setText(btn.property("_label"))
            btn.setProperty("_label", None)
        btn.setEnabled(True)


# --- nhan trang thai (luon kem chu, khong chi mau)
class Pill(QLabel):
    def __init__(self, text="", kind="", large=False):
        super().__init__(text)
        self.setObjectName("pill")
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        if large:
            self.setProperty("size", "lg")
        self.set(text, kind)

    def set(self, text, kind=""):
        self.setText(text)
        self.setProperty("kind", kind or "")
        theme.repolish(self)


class Lazy(tuple):
    """O bang ve bang CellDelegate (khong tao QWidget): Lazy(("pill", text, kind, tip)) | Lazy(("bar", value, kind,
    width)). Bang hang nghin dong ve, lam moi va cuon nhanh; o khong doi thi khong ve lai."""


def pill_cell(text, kind="", tip=None):
    return Lazy(("pill", str(text), kind or "", tip or ""))


def bar_cell(value, kind=None, width=110):
    return Lazy(("bar", int(value or 0), kind or "", width))


def _job_status(status):
    return fmt.JOB_STATUS.get(status, (status, ""))


def _rpo(status):
    return fmt.RPO.get(status or "do", fmt.RPO["do"])


def _agent_state(a):
    if a.get("disabled"):
        return "Đã khoá", "warn"
    if a.get("online"):
        return "Trực tuyến", "ok"
    return "Ngoại tuyến", ""


def job_pill(status):
    return Pill(*_job_status(status))


def job_pill_cell(status):
    return pill_cell(*_job_status(status))


def rpo_pill(status, large=False):
    text, kind = _rpo(status)
    return Pill(text, kind, large)


def rpo_pill_cell(status):
    return pill_cell(*_rpo(status))


def agent_pill(a):
    return Pill(*_agent_state(a))


def agent_pill_cell(a):
    return pill_cell(*_agent_state(a))


# --- the (card)
class Card(QFrame):
    def __init__(self, title=None, actions=(), subtitle=None, padding=16):
        super().__init__()
        self.setObjectName("card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.head = None
        if title is not None:
            self.head = QWidget()
            self.head.setObjectName("cardHead")
            hl = QHBoxLayout(self.head)
            hl.setContentsMargins(padding, 12, padding - 4, 12)
            tv = QVBoxLayout()
            tv.setSpacing(2)
            self.title_label = label(title, "h2")
            tv.addWidget(self.title_label)
            if subtitle:
                self.subtitle_label = label(subtitle, "subtle", wrap=True)
                tv.addWidget(self.subtitle_label)
            hl.addLayout(tv, 1)
            for a in actions:
                hl.addWidget(a)
            outer.addWidget(self.head)
        self.body = QWidget()
        self.lay = QVBoxLayout(self.body)
        self.lay.setContentsMargins(padding, padding, padding, padding)
        self.lay.setSpacing(10)
        outer.addWidget(self.body, 1)

    def add(self, w, stretch=0):
        if isinstance(w, QPushButton):  # nut le trong the: canh trai, khong keo het chieu ngang
            self.lay.addWidget(w, stretch, Qt.AlignLeft)
        else:
            self.lay.addWidget(w, stretch)
        return w

    def set_flush(self):
        """Noi dung sat mep (bang)."""
        self.lay.setContentsMargins(0, 0, 0, 0)
        return self


class StatTile(QFrame):
    def __init__(self, title, icon_name=None):
        super().__init__()
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(4)
        top = QHBoxLayout()
        if icon_name:
            ic = QLabel()
            ic.setPixmap(icons.pixmap(icon_name, theme.color("ink-3"), 16))
            top.addWidget(ic)
        top.addWidget(label(title.upper(), "tileLabel"))
        top.addStretch(1)
        self.badge = Pill("", "")
        self.badge.hide()
        top.addWidget(self.badge)
        lay.addLayout(top)
        self.value = label("–", "bigNumber")
        lay.addWidget(self.value)
        self.sub = label("", "subtle", wrap=True)
        lay.addWidget(self.sub)
        lay.addStretch(1)

    def set(self, value, sub="", badge=None, badge_kind=""):
        self.value.setText(value)
        self.sub.setText(sub)
        if badge:
            self.badge.set(badge, badge_kind)
            self.badge.show()
        else:
            self.badge.hide()


class Banner(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("banner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(14)
        self.ic = QLabel()
        lay.addWidget(self.ic, 0, Qt.AlignTop)
        v = QVBoxLayout()
        v.setSpacing(3)
        self.title = label("", "bannerTitle", wrap=True)
        self.text = label("", "muted", wrap=True)
        v.addWidget(self.title)
        v.addWidget(self.text)
        lay.addLayout(v, 1)
        self.right = QHBoxLayout()
        lay.addLayout(self.right)

    def set(self, kind, title, text="", icon_name=None):
        self.setProperty("kind", kind)
        theme.repolish(self)
        col = theme.color({"ok": "ok", "warn": "warn", "err": "err"}.get(kind, "info"))
        self.ic.setPixmap(icons.pixmap(icon_name or {"ok": "shield", "warn": "alert", "err": "alert"}.get(kind, "info"),
                                       col, 26))
        self.title.setText(title)
        self.text.setText(text)
        self.text.setVisible(bool(text))


class PageHeader(QWidget):
    def __init__(self, title, subtitle="", actions=()):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 4)
        v = QVBoxLayout()
        v.setSpacing(2)
        v.addWidget(label(title, "h1"))
        self.subtitle = label(subtitle, "muted", wrap=True)
        v.addWidget(self.subtitle)
        self.subtitle.setVisible(bool(subtitle))
        lay.addLayout(v, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        for a in actions:
            self.actions.addWidget(a)
        lay.addLayout(self.actions)


class EmptyState(QWidget):
    def __init__(self, icon_name, title, text="", action=None):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 28, 24, 28)
        lay.setAlignment(Qt.AlignCenter)
        ic = QLabel()
        ic.setPixmap(icons.pixmap(icon_name, theme.color("ink-3"), 32))
        ic.setAlignment(Qt.AlignCenter)
        lay.addWidget(ic)
        t = label(title, "h3")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        if text:
            s = label(text, "muted", wrap=True)
            s.setAlignment(Qt.AlignCenter)
            s.setMaximumWidth(460)
            lay.addWidget(s, 0, Qt.AlignCenter)
        if action:
            lay.addSpacing(6)
            lay.addWidget(action, 0, Qt.AlignCenter)


def progress(value=0, kind=None):
    p = QProgressBar()
    p.setRange(0, 100)
    p.setValue(int(value or 0))
    p.setTextVisible(False)
    p.setFixedHeight(8)
    if kind:
        p.setProperty("kind", kind)
    return p


def fit_to_screen(win, width, height, margin=0.9):
    """resize(width, height) nhung khong vuot vung lam viec cua man hinh (tru thanh tac vu) - man hinh 768 dong /
    zoom 150% khong day nut cuoi hop thoai ra ngoai man hinh."""
    par = win.parentWidget()
    scr = (par.screen() if par is not None else None) or QGuiApplication.primaryScreen()
    if scr is not None:
        geo = scr.availableGeometry()
        width, height = min(width, int(geo.width() * margin)), min(height, int(geo.height() * margin))
    win.resize(width, height)


def clear_layout(lay):
    """Xoa het noi dung layout, ke ca widget nam trong layout con. Chi deleteLater() layout con thi widget ben trong
    (cha la widget chua layout) van con, nam nguyen cho cu -> chu cu de len chu moi."""
    while lay.count():
        it = lay.takeAt(0)
        w, sub = it.widget(), it.layout()
        if w is not None:
            w.hide()
            w.deleteLater()
        elif sub is not None:
            clear_layout(sub)
            sub.deleteLater()


def scroll(widget):
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setWidget(widget)
    return sa


def fill_combo(combo, items, select=...):
    """items: [(nhan, du_lieu)]. Chi dung lai danh sach khi no thuc su doi (lam moi dinh ky khong dong menu dang mo,
    khong lam mat lua chon). select: du lieu can chon (mac dinh giu lua chon hien tai). Tra ve True neu da dung lai."""
    cur = combo.currentData() if select is ... else select
    old = [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())]
    changed = old != list(items)
    combo.blockSignals(True)
    if changed:
        combo.clear()
        for text, data in items:
            combo.addItem(text, data)
    combo.setCurrentIndex(max(combo.findData(cur), 0))
    combo.blockSignals(False)
    return changed


# --- bang
CELL_PAD = 16  # QTableView::item padding trai + phai trong theme.QSS
CELL_ROLE = Qt.UserRole + 41  # du lieu o ve bang CellDelegate: ("pill", text, kind, tip) | ("bar", value, kind, width)
PILL_FONT_PT, PILL_PAD_X, PILL_PAD_Y = 9, 9, 2  # nhu #pill trong theme.QSS


_PILL_FM = {}  # font goc -> (font nhan, QFontMetrics): khong tao lai moi lan ve / do


def _pill_font(base):
    k = base.key()
    if k not in _PILL_FM:
        f = QFont(base)
        f.setPointSizeF(PILL_FONT_PT)
        f.setWeight(QFont.DemiBold)
        _PILL_FM[k] = (f, QFontMetrics(f))
    return _PILL_FM[k]


class CellDelegate(QStyledItemDelegate):
    """Ve nhan trang thai / thanh tien do thang trong o bang, cung mau voi Pill / progress() - truoc day moi o la 1
    QWidget (hang nghin widget, bang 1000 dong dung hinh ~1 giay moi lan ve lai)."""

    def paint(self, p, opt, index):
        spec = index.data(CELL_ROLE)
        if not spec:
            return super().paint(p, opt, index)
        o = QStyleOptionViewItem(opt)
        self.initStyleOption(o, index)
        o.text = ""  # nen o (chon, xen ke dong) do style ve; noi dung ve ben duoi
        st = o.widget.style() if o.widget is not None else QApplication.style()
        st.drawControl(QStyle.CE_ItemViewItem, o, p, o.widget)
        r = QRectF(opt.rect).adjusted(CELL_PAD / 2, 0, -CELL_PAD / 2, 0)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if spec[0] == "pill":
            f, fm = _pill_font(opt.font)
            k = spec[2] if spec[2] in ("ok", "warn", "err", "info") else "idle"
            h = fm.height() + 2 * PILL_PAD_Y
            box = QRectF(r.left(), r.center().y() - h / 2, min(fm.horizontalAdvance(spec[1]) + 2 * PILL_PAD_X + 1,
                                                                 r.width()), h)
            p.setBrush(QColor(theme.color(k + "-bg")))
            p.drawRoundedRect(box, h / 2, h / 2)
            p.setPen(QColor(theme.color(k)))
            p.setFont(f)
            p.drawText(box, Qt.AlignCenter, fm.elidedText(spec[1], Qt.ElideRight, int(box.width()) - 2 * PILL_PAD_X + 2))
        else:
            track = QRectF(r.left(), r.center().y() - 4, min(float(spec[3]), r.width()), 8)
            p.setBrush(QColor(theme.color("idle-bg")))
            p.drawRoundedRect(track, 4, 4)
            v = max(0, min(int(spec[1]), 100))
            if v:
                p.setBrush(QColor(theme.color({"ok": "ok", "err": "err"}.get(spec[2], "primary"))))
                p.drawRoundedRect(QRectF(track.left(), track.top(), max(8.0, track.width() * v / 100), 8), 4, 4)
        p.restore()

    def sizeHint(self, opt, index):
        spec = index.data(CELL_ROLE)
        if not spec:
            return super().sizeHint(opt, index)
        if spec[0] == "pill":
            fm = _pill_font(opt.font)[1]
            return QSize(fm.horizontalAdvance(spec[1]) + 2 * PILL_PAD_X + 1 + CELL_PAD, fm.height() + 2 * PILL_PAD_Y)
        return QSize(int(spec[3]) + CELL_PAD, 12)


class _Cell(QWidget):
    """O chua widget (pill, thanh tien do): QTableView tinh do rong cot theo sizeHint cua widget nhung lai tru padding
    cua o khi dat widget vao -> cong bu phan padding de chu khong bi cat."""

    def sizeHint(self):
        s = super().sizeHint()
        return QSize(s.width() + CELL_PAD, s.height())


def _sig(c):
    """Dau van tay cua 1 o de biet o co doi khong (lam moi dinh ky ma du lieu y nguyen -> khong ve lai)."""
    if isinstance(c, Lazy):
        return c
    if isinstance(c, QProgressBar):
        return ("bar", c.value(), c.property("kind"))
    if isinstance(c, QLabel):
        return ("lbl", c.text(), c.property("kind"), c.toolTip())
    if isinstance(c, QWidget):
        return ("w", id(c))  # widget khac: khong so sanh duoc -> luon dat lai
    return c


class Table(QTableWidget):
    """Bang chi doc: cot co ten, dong mang theo id (giu dong dang chon khi lam moi).
    Lam moi dinh ky: du lieu khong doi -> khong dung toi bang; chi vai dong doi (tien do...) -> chi ve lai cac dong
    do; giu vi tri cuon va dong dang chon. Bang hang nghin dong: do rong cot chi tinh tren 100 dong dau."""
    activated_id = Signal(object)

    def __init__(self, columns, stretch=None, widths=None):
        super().__init__(0, len(columns))
        self.setHorizontalHeaderLabels(columns)
        self.verticalHeader().hide()
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.verticalHeader().setDefaultSectionSize(38)
        hh = self.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setResizeContentsPrecision(100)  # khong do moi dong khi bang lon (ResizeToContents mac dinh do het)
        if stretch is not None:
            hh.setSectionResizeMode(stretch, QHeaderView.Stretch)
        for i, wdt in (widths or {}).items():
            hh.setSectionResizeMode(i, QHeaderView.Interactive)
            self.setColumnWidth(i, wdt)
        self._ids = []
        self._sigs = []
        self.setItemDelegate(CellDelegate(self))
        self.cellDoubleClicked.connect(lambda r, _c: self.activated_id.emit(self._ids[r] if r < len(self._ids) else None))

    def selected_id(self):
        r = self.currentRow()
        return self._ids[r] if 0 <= r < len(self._ids) and self.selectionModel().hasSelection() else None

    def _set_cell(self, i, j, c):
        if self.cellWidget(i, j) is not None:
            self.removeCellWidget(i, j)
        if isinstance(c, Lazy):
            it = QTableWidgetItem(c[1] if c[0] == "pill" else "")
            it.setData(CELL_ROLE, tuple(c))
            if c[0] == "pill" and c[3]:
                it.setToolTip(c[3])
            self.setItem(i, j, it)
        elif isinstance(c, QWidget):
            holder = _Cell()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.addWidget(c)
            if c.sizePolicy().horizontalPolicy() != QSizePolicy.Expanding:
                hl.addStretch(1)
            self.setCellWidget(i, j, holder)
            self.setItem(i, j, QTableWidgetItem(""))
        else:
            text, tip = (c if isinstance(c, tuple) else (c, None))
            it = QTableWidgetItem("" if text is None else str(text))
            if tip:
                it.setToolTip(str(tip))
            self.setItem(i, j, it)

    @contextmanager
    def _bulk(self):
        """Cap nhat nhieu o: tam tat ve va tu do do rong cot. Cot ResizeToContents do lai SAU MOI setItem (~100 dong x
        so cot lan sizeHint) -> bang 500 dong dang hien ve lai mat ~25 giay; tat roi bat lai = do 1 lan."""
        hh = self.horizontalHeader()
        auto = [i for i in range(self.columnCount()) if hh.sectionResizeMode(i) == QHeaderView.ResizeToContents]
        for i in auto:
            hh.setSectionResizeMode(i, QHeaderView.Fixed)
        self.setUpdatesEnabled(False)
        # chen / xoa dong phia tren dong dang chon lam no doi vi tri -> itemSelectionChanged moi lan; trang dung lai
        # khung chi tiet moi lan (do: 33 lan ~6 ms trong 1 lan lam moi). fill() bao 1 lan o cuoi neu that su doi.
        blocked = self.blockSignals(True)
        try:
            yield
        finally:
            self.blockSignals(blocked)
            for i in auto:
                hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
            self.setUpdatesEnabled(True)

    def _sel_state(self):
        sid = self.selected_id()
        return sid, (self._sigs[self._ids.index(sid)] if sid is not None else None)

    def _sel_notify(self, before):
        """Dong dang chon doi (dong khac, het chon, hay noi dung dong do doi) -> bao 1 lan."""
        if self._sel_state() != before:
            self.itemSelectionChanged.emit()

    def fill(self, rows):
        """rows: [(id, [o1, o2, ...])]; o la str | (text, tooltip) | Lazy (pill_cell / bar_cell - nen dung cho bang
        lam moi dinh ky) | QWidget. Tra ve so dong da ve lai.
        Lam moi: so dong cu / moi theo id - dong moi chen vao, dong mat di bi xoa, dong doi noi dung ve lai, dong y
        nguyen khong dung toi (ban sao luu moi o dau bang 500 dong: ve 1 dong, khong ve lai 500)."""
        ids = [r[0] for r in rows]
        sigs = [tuple(_sig(c) for c in cells) for _rid, cells in rows]
        before = self._sel_state()
        if self._ids and len(set(ids)) == len(ids):
            ops = difflib.SequenceMatcher(None, self._ids, ids, autojunk=False).get_opcodes()
            work = sum((i2 - i1) + (j2 - j1) for tag, i1, i2, j1, j2 in ops if tag != "equal")  # xoa + chen
            work += sum(1 for tag, i1, i2, j1, _j2 in ops if tag == "equal"
                        for k in range(i2 - i1) if sigs[j1 + k] != self._sigs[i1 + k])
            if work <= max(20, len(rows) // 4):
                if work:
                    with self._bulk():
                        self._patch(ops, rows, sigs)
                self._ids, self._sigs = ids, sigs
                self._sel_notify(before)
                return work
        keep = self.selected_id()
        scroll = self.verticalScrollBar().value()
        with self._bulk():
            self.clearContents()
            self.setRowCount(len(rows))
            self._ids, self._sigs = ids, sigs
            for i, (_rid, cells) in enumerate(rows):
                self._set_row(i, cells)
            if keep is not None and keep in self._ids:
                self.selectRow(self._ids.index(keep))
        self.verticalScrollBar().setValue(scroll)
        self._sel_notify(before)
        return len(rows)

    def _patch(self, ops, rows, sigs):
        """Ap thay doi theo id: tu duoi len (chi so dong phia tren chua doi)."""
        for tag, i1, i2, j1, j2 in reversed(ops):
            if tag == "equal":
                for k in range(i2 - i1):
                    if sigs[j1 + k] != self._sigs[i1 + k]:
                        self._set_row(i1 + k, rows[j1 + k][1])
                continue
            for _ in range(i2 - i1):
                self.removeRow(i1)
            for k in range(j2 - j1):
                self.insertRow(i1 + k)
                self._set_row(i1 + k, rows[j1 + k][1])

    def _set_row(self, i, cells):
        for j, c in enumerate(cells):
            self._set_cell(i, j, c)


# --- thong bao noi goc duoi phai
class Toast(QFrame):
    def __init__(self, parent, message, kind="ok", timeout=None):
        super().__init__(parent)
        self.setObjectName("toast")
        self.setProperty("kind", kind)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 8, 10)
        ic = QLabel()
        ic.setPixmap(icons.pixmap({"ok": "ok", "err": "alert"}.get(kind, "info"),
                                  theme.color({"ok": "ok", "err": "err"}.get(kind, "info")), 18))
        lay.addWidget(ic, 0, Qt.AlignTop)
        t = label(message, wrap=True)
        t.setMaximumWidth(380)
        lay.addWidget(t, 1)
        close = tool_button("x", "Đóng", self.dismiss)
        lay.addWidget(close, 0, Qt.AlignTop)
        self.adjustSize()
        self.eff = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.eff)
        self.anim = QPropertyAnimation(self.eff, b"opacity", self)
        self.anim.setDuration(160)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        QTimer.singleShot(timeout or (8000 if kind == "err" else 4500), self.dismiss)

    def dismiss(self):
        if self.anim.state() == QPropertyAnimation.Running:
            return
        self.anim.setStartValue(1.0)
        self.anim.setEndValue(0.0)
        self.anim.finished.connect(self._gone)
        self.anim.start()

    def _gone(self):
        host = self.parent()
        self.deleteLater()
        if hasattr(host, "_restack_toasts"):
            QTimer.singleShot(0, host._restack_toasts)


def toast(message, kind="ok", timeout=None):
    """Hien thong bao o cua so chinh (neu co) - goi tu bat ky man hinh nao."""
    win = QApplication.activeWindow()
    from desktop.mainwindow import MainWindow  # tranh vong import
    for w in QApplication.topLevelWidgets():
        if isinstance(w, MainWindow) and w.isVisible():
            win = w
            break
    if win is None:
        return
    t = Toast(win, message, kind, timeout)
    t.show()
    t.raise_()
    if hasattr(win, "_restack_toasts"):
        win._restack_toasts()


# --- hop thoai
def confirm(parent, title, message, items=None, confirm_label="Đồng ý", danger=False, detail=None):
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Warning if danger else QMessageBox.Question)
    text = message
    if items:
        text += "\n\n" + "\n".join(f"•  {i}" for i in items)
    box.setText(text)
    if detail:
        box.setInformativeText(detail)
    yes = box.addButton(confirm_label, QMessageBox.AcceptRole)
    no = box.addButton("Huỷ", QMessageBox.RejectRole)
    yes.setProperty("kind", "danger-solid" if danger else "primary")
    box.setDefaultButton(no if danger else yes)
    box.exec()
    return box.clickedButton() is yes


def choose(parent, title, message, options, danger=False):
    """Hop chon 1 trong nhieu cach: options = [(khoa, nhan)]. Tra ve khoa hoac None (Huy)."""
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Warning if danger else QMessageBox.Question)
    box.setText(message)
    btns = {}
    for key, text in options:
        b = box.addButton(text, QMessageBox.AcceptRole)
        btns[b] = key
    cancel = box.addButton("Huỷ", QMessageBox.RejectRole)
    box.setDefaultButton(cancel)
    box.exec()
    return btns.get(box.clickedButton())


def error(parent, title, e):
    QMessageBox.critical(parent, title, str(e))


def ask_text(parent, title, prompt, value="", placeholder=""):
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    lay = QVBoxLayout(dlg)
    lay.addWidget(label(prompt, wrap=True))
    ed = QLineEdit(value)
    ed.setPlaceholderText(placeholder)
    ed.selectAll()
    lay.addWidget(ed)
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.button(QDialogButtonBox.Ok).setProperty("kind", "primary")
    bb.button(QDialogButtonBox.Cancel).setText("Huỷ")
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    lay.addWidget(bb)
    dlg.resize(420, dlg.sizeHint().height())
    return ed.text().strip() if dlg.exec() == QDialog.Accepted else None


def copy_text(text, what="Đã chép"):
    QGuiApplication.clipboard().setText(text)
    toast(what, "ok", 2500)


def kv_grid(pairs, label_width=150):
    """Luoi nhan - gia tri (chi doc, chon de chep duoc)."""
    from PySide6.QtWidgets import QGridLayout
    w = QWidget()
    g = QGridLayout(w)
    g.setContentsMargins(0, 0, 0, 0)
    g.setHorizontalSpacing(16)
    g.setVerticalSpacing(8)
    g.setColumnMinimumWidth(0, label_width)
    g.setColumnStretch(1, 1)
    for i, (k, v) in enumerate(pairs):
        kl = label(k, "muted")
        g.addWidget(kl, i, 0, Qt.AlignTop)
        if isinstance(v, QWidget):
            g.addWidget(v, i, 1)
        else:
            vl = label("–" if v in (None, "") else str(v), wrap=True, select=True)
            g.addWidget(vl, i, 1)
    return w
