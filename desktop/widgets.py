"""Thanh phan giao dien dung chung: the, nhan trang thai, bang, thong bao noi, hop xac nhan, trang thai rong."""
from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFrame,
                               QGraphicsOpacityEffect, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QProgressBar, QPushButton, QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem,
                               QToolButton, QVBoxLayout, QWidget)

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


def hbox(*items, spacing=8, margins=(0, 0, 0, 0), stretch_at=None):
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    for i, it in enumerate(items):
        if i == stretch_at:
            lay.addStretch(1)
        if it is None:
            continue
        if isinstance(it, int):
            lay.addSpacing(it)
        elif hasattr(it, "setParent"):
            lay.addWidget(it)
    if stretch_at is not None and stretch_at >= len(items):
        lay.addStretch(1)
    return w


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


def job_pill(status):
    text, kind = fmt.JOB_STATUS.get(status, (status, ""))
    return Pill(text, kind)


def rpo_pill(status, large=False):
    text, kind = fmt.RPO.get(status or "do", fmt.RPO["do"])
    return Pill(text, kind, large)


def agent_pill(a):
    if a.get("disabled"):
        return Pill("Đã khoá", "warn")
    if a.get("online"):
        return Pill("Trực tuyến", "ok")
    return Pill("Ngoại tuyến", "")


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


def scroll(widget):
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setWidget(widget)
    return sa


# --- bang
CELL_PAD = 16  # QTableView::item padding trai + phai trong theme.QSS


class _Cell(QWidget):
    """O chua widget (pill, thanh tien do): QTableView tinh do rong cot theo sizeHint cua widget nhung lai tru padding
    cua o khi dat widget vao -> cong bu phan padding de chu khong bi cat."""

    def sizeHint(self):
        s = super().sizeHint()
        return QSize(s.width() + CELL_PAD, s.height())


class Table(QTableWidget):
    """Bang chi doc: cot co ten, dong mang theo id (giu dong dang chon khi lam moi)."""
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
        if stretch is not None:
            hh.setSectionResizeMode(stretch, QHeaderView.Stretch)
        for i, wdt in (widths or {}).items():
            hh.setSectionResizeMode(i, QHeaderView.Interactive)
            self.setColumnWidth(i, wdt)
        self._ids = []
        self.cellDoubleClicked.connect(lambda r, _c: self.activated_id.emit(self._ids[r] if r < len(self._ids) else None))

    def selected_id(self):
        r = self.currentRow()
        return self._ids[r] if 0 <= r < len(self._ids) and self.selectionModel().hasSelection() else None

    def fill(self, rows):
        """rows: [(id, [o1, o2, ...])]; o la str | QWidget | (text, tooltip)."""
        keep = self.selected_id()
        self.setUpdatesEnabled(False)
        self.clearContents()
        self.setRowCount(len(rows))
        self._ids = [r[0] for r in rows]
        for i, (_rid, cells) in enumerate(rows):
            for j, c in enumerate(cells):
                if isinstance(c, QWidget):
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
        if keep is not None and keep in self._ids:
            self.selectRow(self._ids.index(keep))
        self.setUpdatesEnabled(True)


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
