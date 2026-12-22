"""Thanh phan giao dien dung chung: the, nhan trang thai, bang, thong bao noi, hop xac nhan, trang thai rong."""
import difflib
import html
import re
import unicodedata
from contextlib import contextmanager

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QKeySequence, QPainter
from PySide6.QtGui import Qt as GuiQt  # Qt.mightBeRichText nam o QtGui
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFileDialog, QFrame,
                               QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMenu, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSplitter,
                               QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableWidget, QTableWidgetItem,
                               QToolButton, QVBoxLayout, QWidget)
from shiboken6 import isValid

from desktop import fmt, icons, theme


# --- chu
def plain_tip(text):
    """Tooltip hien dung tung ky tu: Qt tu doan HTML cho tooltip (khong tat duoc) -> chu ma Qt se coi la HTML (vd
    ten may "<b>x</b>" do agent khai) thi boc HTML da escape, giu xuong dong; chu thuong giu nguyen."""
    if not text:
        return ""
    text = str(text)
    if not GuiQt.mightBeRichText(text):
        return text
    return "<p style='white-space:pre-wrap'>" + html.escape(text) + "</p>"


_BREAK, _JOIN = "\u200b", "\u2060"  # ky tu an: duoc xuong dong o day / khong xuong dong o day
_SEPS = "\\/_-.,;:=&?@"


def soft_wrap(text):
    """Cho xuong dong giua chuoi dai khong co khoang trang (duong dan, dia chi, ten file): QLabel chi ngat o khoang
    trang nen duong dan dai bi cat mat o mep khung. Ngat sau dau phan cach, khong tach "C:" khoi "\\"."""
    out = []
    for tok in re.split(r"(\s+)", text):
        if len(tok) < 25 or tok.isspace():
            out.append(tok)
            continue
        run = 0
        for c, nxt in zip(tok, tok[1:] + " "):
            out.append(c)
            run += 1
            if c in _SEPS and nxt in _SEPS:
                out.append(_JOIN)
            elif (c in _SEPS or run >= 16) and not unicodedata.combining(nxt):
                out.append(_BREAK)
                run = 0
    return "".join(out)


class Label(QLabel):
    """Nhan chu: chu dai xuong dong duoc (soft_wrap) nhung text() va chep ra clipboard luon la chu goc - truoc day
    duong dan chep tu app mang theo ky tu an, dan vao Explorer bi bao khong ton tai."""

    def setText(self, text):
        self._raw = "" if text is None else str(text)
        wrap = self.wordWrap() and self.textFormat() != Qt.RichText
        super().setText(soft_wrap(self._raw) if wrap else self._raw)

    def text(self):
        return getattr(self, "_raw", "")

    def _copy(self):
        s = self.selectedText().replace(_BREAK, "").replace(_JOIN, "")
        QGuiApplication.clipboard().setText(re.sub("[\u2028\u2029]", "\n", s))

    def keyPressEvent(self, e):
        if e.matches(QKeySequence.Copy) and self.hasSelectedText():
            return self._copy()
        super().keyPressEvent(e)

    def contextMenuEvent(self, e):
        if not self.textInteractionFlags() & Qt.TextSelectableByMouse:
            return super().contextMenuEvent(e)
        m = QMenu(self)
        m.addAction("Chép phần đang chọn", self._copy).setEnabled(self.hasSelectedText())
        m.addAction("Chép tất cả", lambda: QGuiApplication.clipboard().setText(self.text()))
        m.exec(e.globalPos())
        m.deleteLater()


def label(text="", role=None, wrap=False, select=False, rich=False):
    """Mac dinh CHU THUAN: QLabel tu doan "co the la HTML" nen ten may / duong dan / loi do agent khai (vd
    "<a href=...>Bam de cap nhat</a>", "<img ...>") tung hien thanh lien ket, anh, chu khong lo. rich=True chi cho
    chu cua chinh app (phan dong phai html.escape)."""
    lb = Label()
    lb.setTextFormat(Qt.RichText if rich else Qt.PlainText)
    if role:
        lb.setObjectName(role)
    lb.setWordWrap(wrap)
    lb.setText(text)
    if select:
        lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lb.setFocusPolicy(Qt.ClickFocus)  # khong nhan focus thi boi den roi Ctrl+C khong chep duoc
    return lb


def hline():
    f = QFrame()
    f.setObjectName("hline")
    f.setFrameShape(QFrame.NoFrame)
    return f


def boxed(lay):
    """Boc layout trong 1 widget KHONG le: QWidget tu them ~9 px moi phia lam cac the lech hang nhau."""
    lay.setContentsMargins(0, 0, 0, 0)
    w = QWidget()
    w.setLayout(lay)
    return w


# --- nut
class Button(QPushButton):
    """Enter bam nut dang co focus. Trong hop thoai, Enter o o nhap chi bam nut da chon ro bang setDefault(): de Qt tu
    chon thi no lay nut DAU TIEN - go xong thong tin router / nguoi dung roi Enter la bam "Huỷ", mat het."""

    def __init__(self, text=""):
        super().__init__(text)
        self.setAutoDefault(False)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not e.isAutoRepeat():
                self.click()
            return
        super().keyPressEvent(e)


def button(text, icon_name=None, kind=None, tip=None, on_click=None):
    b = Button(text)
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


def set_ready(btns, on, why=""):
    """Bat / tat nut theo du lieu vua tai; why: goi y khi re chuot vao nut dang tat. Nut dang gui thi set_busy giu."""
    for b in btns:
        if b.property("_label") is None:
            b.setEnabled(on)
            b.setToolTip("" if on else why)


# --- nhan trang thai (luon kem chu, khong chi mau)
class Pill(QLabel):
    def __init__(self, text="", kind=""):
        super().__init__(text)
        self.setTextFormat(Qt.PlainText)
        self.setObjectName("pill")
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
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


def rpo_pill(status):
    return Pill(*_rpo(status))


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
        """Noi dung sat mep (bang); chua vai px tren / duoi de bang khong de len goc bo tron cua the."""
        self.lay.setContentsMargins(1, 0 if self.head else 6, 1, 8)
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
        # QSS "#banner[kind=err] #bannerTitle" phu thuoc thuoc tinh cua KHUNG: Qt khong tu ap lai cho nhan con -> phai
        # ve lai ca nhan, neu khong tieu de giu mau cua lan dat dau tien (banner do ma tieu de mau xanh "info")
        for w in (self, self.title, self.text):
            theme.repolish(w)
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
        # Can giua bang khoang gian tren / duoi, khong dat alignment cho layout hay doan chu: Qt tinh chieu cao chu theo
        # be rong ca khung nhung chi cho chu be rong goi y (hep hon) -> chu xuong 2 dong, dong cuoi bi cat
        lay.addStretch(1)
        ic = QLabel()
        ic.setPixmap(icons.pixmap(icon_name, theme.color("ink-3"), 32))
        ic.setAlignment(Qt.AlignCenter)
        lay.addWidget(ic)
        self.title = label(title, "h3")
        self.title.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title)
        self.text = label(text, "muted", wrap=True)
        self.text.setAlignment(Qt.AlignCenter)
        self.text.setVisible(bool(text))
        lay.addWidget(self.text)
        self.action = action
        if action:
            lay.addSpacing(6)
            lay.addWidget(action, 0, Qt.AlignHCenter)
        lay.addStretch(1)
        self._first = (title, text)

    def show_for(self, filtered):
        """Rong vi chua co gi (chu + nut goc) hay vi bo loc / o tim khong khop muc nao."""
        title, text = ("Không có mục nào khớp bộ lọc", "") if filtered else self._first
        self.title.setText(title)
        self.text.setText(text)
        self.text.setVisible(bool(text))
        if self.action:
            self.action.setVisible(not filtered)
        self.show()


def progress(value=0, kind=None):
    p = QProgressBar()
    p.setRange(0, 100)
    set_progress(p, value)
    p.setTextVisible(False)
    p.setFixedHeight(8)
    if kind:
        p.setProperty("kind", kind)
    return p


def set_progress(bar, value, kind=None):
    bar.setValue(int(max(0, min(value or 0, 100))))
    if (bar.property("kind") or "") != (kind or ""):
        bar.setProperty("kind", kind or "")
        theme.repolish(bar)


def disk_kind(used):
    """Thanh dung luong o dia: do khi day tren 90%."""
    return "err" if used > 90 else None


def fit_to_screen(win, width, height, margin=0.9, minimum=None):
    """resize(width, height) nhung khong vuot vung lam viec cua man hinh (tru thanh tac vu) - man hinh 768 dong /
    zoom 150% khong day nut cuoi hop thoai ra ngoai man hinh. minimum=(w, h): kich thuoc nho nhat, cung khong vuot
    vung lam viec (laptop 1920x1080 zoom 150% chi con ~1280x672 - toi thieu 1100x680 day thanh trang thai xuong
    duoi thanh tac vu)."""
    par = win.parentWidget()
    scr = (par.screen() if par is not None else None) or QGuiApplication.primaryScreen()
    geo = scr.availableGeometry() if scr is not None else None
    if geo is not None:
        width, height = min(width, int(geo.width() * margin)), min(height, int(geo.height() * margin))
    if minimum:
        mw, mh = minimum
        if geo is not None:
            mw, mh = min(mw, geo.width()), min(mh, geo.height())
        win.setMinimumSize(mw, mh)
    win.resize(max(width, win.minimumWidth()), max(height, win.minimumHeight()))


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


class ListDetail(QSplitter):
    """Danh sach (trai) + the chi tiet cuon duoc (phai) cua trang May tram, Tac vu, Ban sao luu, Canh bao. Cua so hep
    thi the chi tiet co ve muc nho nhat truoc roi danh sach moi bi ep - truoc day danh sach chiu het: ten may con
    "Kế toán -…", cot noi dung con "…". Nguoi dung da tu keo vach chia thi giu theo ho."""
    LIST = 640                          # danh sach duoc rong toi muc nay truoc khi the chi tiet rong them
    LEAST, BEST, MOST = 340, 400, 460   # be rong the chi tiet

    def __init__(self, left):
        super().__init__()
        self.setChildrenCollapsible(False)
        self.addWidget(left)
        self.card = QFrame()
        self.card.setObjectName("card")
        self.card.setMinimumWidth(self.LEAST)
        self.card.setMaximumWidth(self.MOST)
        self.body = QVBoxLayout(self.card)
        self.body.setContentsMargins(18, 16, 18, 16)
        area = scroll(self.card)
        area.setMinimumWidth(self.LEAST + 14)  # chua cho thanh cuon doc: khong thi hien them thanh cuon ngang
        self.addWidget(area)
        self.setStretchFactor(0, 1)
        self._dragged = False
        self.splitterMoved.connect(self._on_drag)

    def _on_drag(self, *_):
        self._dragged = True

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not self._dragged:
            w = self.width() - self.handleWidth()
            side = max(self.widget(1).minimumWidth(), min(self.BEST, w - self.LIST))
            self.setSizes([w - side, side])


def first_online(agents):
    """id may chon san trong o "Máy" cua hop thoai: may truc tuyen dau tien, khong co thi may dau tien."""
    a = next((a for a in agents if a.get("online")), None) or next(iter(agents), None)
    return a and a["id"]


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
CELL_PAD = 16  # le trai + phai cua o bang: padding QTableView::item trong theme.QSS (5 + 8) + CELL_TEXT_X
CELL_TEXT_X = 3  # Qt tu chua 3 px truoc chu cua o -> nhan, thanh tien do lui bang the cho thang hang voi chu va tieu de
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
    """O chua widget (pill, nut): QTableView tinh do rong cot theo sizeHint cua widget nhung lai tru padding cua o khi
    dat widget vao -> cong bu phan padding de chu khong bi cat."""

    def sizeHint(self):
        s = super().sizeHint()
        return QSize(s.width() + CELL_PAD - CELL_TEXT_X, s.height())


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


def _level(widths, budget):
    """Muc cat chung sao cho cac cot vua `budget`: cot dai nhat bi cat truoc, cot ngan hon muc thi giu nguyen."""
    widths = sorted(widths, reverse=True)
    rest = sum(widths)
    for k, w in enumerate(widths, 1):
        rest -= w
        level = (budget - rest) / k
        if k == len(widths) or level >= widths[k]:
            return int(level)


class Table(QTableWidget):
    """Bang chi doc: cot co ten, dong mang theo id (giu dong dang chon khi lam moi).
    Lam moi dinh ky: du lieu khong doi -> khong dung toi bang; chi vai dong doi (tien do...) -> chi ve lai cac dong
    do; giu vi tri cuon va dong dang chon. Bang hang nghin dong: do rong cot chi tinh tren 100 dong dau."""
    activated_id = Signal(object)
    NARROW = 130    # cot hep (so, ngay gio, trang thai) giu nguyen; cot dai hon the (ten may, ten lich) rut gon duoc
    SHORTEST = 96   # rut gon toi day la cung
    USEFUL = 120    # cot gian hep hon the thi chi con "…"

    def __init__(self, columns, stretch=None, optional=(), whole=(), min_stretch=150):
        """stretch: cot gian lap day bang, giu it nhat min_stretch. optional: cot phu, an dan (cot dau danh sach an
        truoc) khi bang hep - man hinh 1366 / zoom 150% khong day cot Trang thai ra ngoai; cot gian ma nam trong
        optional thi cung an khi chi con cho cho "…". whole: cot dai nhung khong duoc rut gon (vd tan suat lich)."""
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
        self.verticalHeader().setResizeContentsPrecision(100)  # sizeHintForColumn doc so dong o header doc
        if stretch is not None:
            hh.setSectionResizeMode(stretch, QHeaderView.Stretch)
        self._stretch, self._optional, self._whole = stretch, tuple(optional), tuple(whole)
        self._min_stretch = min_stretch
        self._natural = None            # be rong tu nhien (theo noi dung) tung cot, do lai khi noi dung doi
        self._head = {}                 # be rong tieu de tung cot (cot dang an giu so do luc con hien)
        self._fit_timer = QTimer(self, singleShot=True, interval=0, timeout=self._fit_columns)
        self._ids = []
        self._sigs = []
        self.setItemDelegate(CellDelegate(self))
        self.cellDoubleClicked.connect(lambda r, _c: self.activated_id.emit(self._ids[r] if r < len(self._ids) else None))

    def fit_rows(self, most):
        """Cao vua du so dong (toi da `most`): bang nam trong trang cuon khong co them thanh cuon rieng giua trang."""
        self.setMinimumHeight(self.horizontalHeader().sizeHint().height() + 2 * self.frameWidth()
                              + min(self.rowCount(), most) * self.verticalHeader().defaultSectionSize())

    def selected_id(self):
        r = self.currentRow()
        return self._ids[r] if 0 <= r < len(self._ids) and self.selectionModel().hasSelection() else None

    # --- vua be rong bang
    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._stretch is not None:
            self._fit_timer.start()

    def _measure(self):
        hh = self.horizontalHeader()
        # cot dang an: Qt tra goi y 0 -> giu so do luc con hien. Truoc day lay 0: cot phu tuong vua -> hien -> chat
        # -> an lai, bat / tat moi lan du lieu doi
        for i in range(self.columnCount()):
            if not hh.isSectionHidden(i):
                self._head[i] = hh.sectionSizeHint(i)
        self._natural = {i: max(self.sizeHintForColumn(i), self._head.get(i, 0))
                         for i in range(self.columnCount()) if i != self._stretch}
        return self._natural

    def _fit_columns(self):
        """An cot phu theo thu tu uu tien cho toi khi vua; van thieu cho thi rut gon cot chu dai (cot dai nhat truoc),
        cot hep - ngay gio, trang thai - khong bao gio bi cat."""
        avail = self.viewport().width()
        if self._stretch is None or avail <= 0:
            return
        st, nat = self._stretch, self._natural or self._measure()
        room = max(self._min_stretch, self._head.get(st, 0))  # cot gian khong hep hon tieu de cua chinh no
        hide = set()
        for i in self._optional:
            if i != st and room + sum(w for c, w in nat.items() if c not in hide) > avail:
                hide.add(i)
        shown = [i for i in nat if i not in hide]
        long = [i for i in shown if nat[i] > self.NARROW and i not in self._whole]
        free = avail - sum(nat[i] for i in shown if i not in long)  # phan cho cot chu dai + cot gian
        if st in self._optional and free - sum(min(nat[i], self.NARROW) for i in long) < self.USEFUL:
            hide.add(st)
            room = 0
        cut = None
        if long and sum(nat[i] for i in long) > free - room:
            cut = max(self.SHORTEST, _level([nat[i] for i in long], free - room))
        hh = self.horizontalHeader()
        for i in self._optional:
            if hh.isSectionHidden(i) != (i in hide):
                hh.setSectionHidden(i, i in hide)
        for i in nat:
            short = cut is not None and i in long and nat[i] > cut
            mode = QHeaderView.Fixed if short else QHeaderView.ResizeToContents
            if hh.sectionResizeMode(i) != mode:
                hh.setSectionResizeMode(i, mode)
            if short and hh.sectionSize(i) != cut:
                hh.resizeSection(i, cut)

    def _set_cell(self, i, j, c):
        if self.cellWidget(i, j) is not None:
            self.removeCellWidget(i, j)
        if isinstance(c, Lazy):
            it = QTableWidgetItem(c[1] if c[0] == "pill" else "")
            it.setData(CELL_ROLE, tuple(c))
            if c[0] == "pill" and c[3]:
                it.setToolTip(plain_tip(c[3]))
            self.setItem(i, j, it)
        elif isinstance(c, QWidget):
            holder = _Cell()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(CELL_TEXT_X, 0, 0, 0)
            hl.addWidget(c)
            if c.sizePolicy().horizontalPolicy() != QSizePolicy.Expanding:
                hl.addStretch(1)
            self.setCellWidget(i, j, holder)
            self.setItem(i, j, QTableWidgetItem(""))
        else:
            text, tip = (c if isinstance(c, tuple) else (c, None))
            it = QTableWidgetItem("" if text is None else str(text))
            if tip:
                it.setToolTip(plain_tip(tip))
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
                    self._refit()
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
        self._refit()
        self._sel_notify(before)
        return len(rows)

    def _refit(self):
        if self._stretch is not None:
            self._natural = None
            self._fit_timer.start()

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


# --- thong bao noi: goc duoi phai cua so chinh, hoac tren hang nut cua hop thoai dang mo
class Toast(QFrame):
    MAX_VISIBLE = 4  # nhieu hon thi dong cai cu nhat - khong phu kin cua so
    LINE = 26        # cao 1 hang = nut dong: bieu tuong, dong chu dau va nut thang hang nhau

    def __init__(self, parent, message, kind="ok", timeout=None):
        super().__init__(parent)
        self.setObjectName("toast")
        self.setProperty("kind", kind)
        self.message, self.kind = message, kind
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 8, 10)
        ic = QLabel()
        ic.setPixmap(icons.pixmap({"ok": "ok", "err": "alert"}.get(kind, "info"),
                                  theme.color({"ok": "ok", "err": "err"}.get(kind, "info")), 18))
        ic.setFixedHeight(self.LINE)
        lay.addWidget(ic, 0, Qt.AlignTop)
        self.text = label(message, wrap=True)
        self.text.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        pad = max(0, (self.LINE - self.text.fontMetrics().height()) // 2)
        self.text.setContentsMargins(0, pad, 0, pad)
        lay.addWidget(self.text, 1)
        close = tool_button("x", "Đóng", self.dismiss)
        close.setFixedHeight(self.LINE)
        lay.addWidget(close, 0, Qt.AlignTop)
        self.eff = QGraphicsOpacityEffect(self)
        self.eff.setOpacity(1.0)  # mac dinh cua Qt la 0,7: thong bao mo, chu / nut phia sau lo qua (thay tren man that)
        self.setGraphicsEffect(self.eff)
        self.anim = QPropertyAnimation(self.eff, b"opacity", self)
        self.anim.setDuration(160)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.timer = QTimer(self, singleShot=True, timeout=self.dismiss)
        self.bump(timeout)

    def fit(self, most):
        """Rong theo noi dung (300 .. `most`), cao dung so dong: sizeHint cua nhan tu xuong dong tinh thua chieu cao."""
        fm = self.text.fontMetrics()
        chrome = self.sizeHint().width() - self.text.sizeHint().width()
        want = chrome + 6 + max(fm.horizontalAdvance(ln) for ln in self.message.split("\n"))
        w = min(most, max(300, want))
        self.resize(w, self.heightForWidth(w))

    def bump(self, timeout=None):
        """Cung thong bao lap lai (vd moi lan lam moi deu loi): giu 1 cai va dem lai gio, khong chong them."""
        self.timer.start(timeout or (8000 if self.kind == "err" else 4500))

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
        QTimer.singleShot(0, lambda: isValid(host) and restack_toasts(host))


def restack_toasts(win):
    """Xep lai cac thong bao cua mot cua so, cai moi nhat o duoi cung."""
    main = hasattr(win, "statusBar")
    y = win.height() - (win.statusBar().height() + 16 if main else 64)  # hop thoai: chua hang nut cuoi hop
    for t in reversed([c for c in win.children() if isinstance(c, Toast) and c.isVisible()]):
        t.fit(min(460, win.width() - 24))
        y -= t.height()
        t.move(win.width() - t.width() - 20 if main else (win.width() - t.width()) // 2, y)
        t.raise_()
        y -= 10


def _toast_host():
    """Hop thoai dang mo (thong bao o cua so chinh bi no che, nguoi dung bam nut ma tuong khong co gi xay ra), khong
    co thi cua so chinh."""
    from desktop.mainwindow import MainWindow  # tranh vong import
    w = QApplication.activeModalWidget()
    while isinstance(w, (QMessageBox, QFileDialog)):  # hop nho cua Qt / Windows: lay hop thoai da mo no
        w = w.parentWidget() and w.parentWidget().window()
    if isinstance(w, QDialog) and w.isVisible():
        return w
    return next((w for w in QApplication.topLevelWidgets() if isinstance(w, MainWindow) and w.isVisible()),
                QApplication.activeWindow())


def toast(message, kind="ok", timeout=None, host=None):
    """Thong bao noi tu tat - goi tu bat ky man hinh nao. host: cua so hien (mac dinh noi nguoi dung dang thao tac)."""
    win = host or _toast_host()
    if win is None:
        return
    live = [c for c in win.children() if isinstance(c, Toast) and c.isVisible()
            and c.anim.state() != QPropertyAnimation.Running]
    for c in live:
        if c.message == message and c.kind == kind:
            c.bump(timeout)
            return
    for c in live[:max(0, len(live) - Toast.MAX_VISIBLE + 1)]:
        c.dismiss()
    Toast(win, message, kind, timeout).show()
    restack_toasts(win)


# --- hop thoai
class Dialog(QDialog):
    """Hop thoai dong lai la huy han. Qt giu moi hop da dong (ca danh sach trong no) toi khi cua so cha dong: mo hop chon
    thu muc 40 lan ton them gan 200 MB."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.finished.connect(self.deleteLater)  # xoa sau khi noi goi exec() doc xong ket qua


def _msgbox(parent, title, icon):
    """Hop thong bao hien CHU THUAN: QMessageBox mac dinh doan HTML va tu mo lien ket ra trinh duyet - ten may
    "<a href='...'>Bam de cap nhat</a>" do agent khai tung thanh lien ket bam duoc trong hop "Go may?"."""
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(icon)
    box.setTextFormat(Qt.PlainText)
    return box


def _plain_labels(box):
    for lb in box.findChildren(QLabel):  # informativeText khong theo setTextFormat
        if lb.objectName() == "qt_msgbox_informativelabel":
            lb.setTextFormat(Qt.PlainText)
            lb.setOpenExternalLinks(False)


def confirm(parent, title, message, items=None, confirm_label="Đồng ý", danger=False, detail=None,
            cancel_label="Huỷ"):
    box = _msgbox(parent, title, QMessageBox.Warning if danger else QMessageBox.Question)
    text = message
    if items:
        text += "\n\n" + "\n".join(f"•  {i}" for i in items)
    box.setText(text)
    if detail:
        box.setInformativeText(detail)
        _plain_labels(box)
    yes = box.addButton(confirm_label, QMessageBox.AcceptRole)
    no = box.addButton(cancel_label, QMessageBox.RejectRole)
    yes.setProperty("kind", "danger-solid" if danger else "primary")
    theme.repolish(yes)  # addButton da ve nut theo kieu thuong: khong ve lai thi nut nguy hiem khong do
    box.setDefaultButton(no if danger else yes)
    box.exec()
    return box.clickedButton() is yes


def choose(parent, title, message, options, danger=False):
    """Hop chon 1 trong nhieu cach: options = [(khoa, nhan)]. Tra ve khoa hoac None (Huy)."""
    box = _msgbox(parent, title, QMessageBox.Warning if danger else QMessageBox.Question)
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
    box = _msgbox(parent, title, QMessageBox.Critical)
    box.setText(str(e))
    box.addButton(QMessageBox.Ok)
    box.exec()


def ask_text(parent, title, prompt, value="", placeholder=""):
    dlg = Dialog(parent)
    dlg.setWindowTitle(title)
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(20, 18, 20, 16)
    lay.setSpacing(10)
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
    dlg.resize(460, dlg.sizeHint().height())
    return ed.text().strip() if dlg.exec() == QDialog.Accepted else None


def copy_text(text, what="Đã chép"):
    if not text:  # vd token chua tai xong: dung bao "Đã chép" va xoa mat thu dang co trong bo nho tam
        return toast("Chưa có gì để chép", "err")
    QGuiApplication.clipboard().setText(text)
    toast(what, "ok", 2500)


def kv_grid(pairs, label_width=150):
    """Luoi nhan - gia tri (chi doc, chon de chep duoc)."""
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
