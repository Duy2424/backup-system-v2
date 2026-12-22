"""
Giao dien sang va toi cua app: nen trung tinh hoi nga xanh navy, mot mau nhan navy. Mac dinh nen sang vi de doc tren may
chieu.
"""
import os
import tempfile

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

LIGHT = {
    "bg": "#f4f6f8", "surface": "#ffffff", "surface-2": "#ecf0f5", "surface-hover": "#e6ecf3",
    "ink": "#171d26", "ink-2": "#414853", "ink-3": "#5e646d", "line": "#d9dde2", "line-strong": "#b9bec6",
    "brand": "#223d64", "primary": "#214f8d", "primary-hover": "#123e78", "primary-ink": "#fcfcfc",
    "primary-soft": "#e2eefe", "focus": "#397fdd",
    "ok": "#146d34", "ok-bg": "#dcf7e1", "warn": "#8d5406", "warn-bg": "#fff0cc", "err": "#b02b27",
    "err-bg": "#ffe9e5", "info": "#245496", "info-bg": "#e4f0ff", "idle": "#606469", "idle-bg": "#e9ebef",
    # thanh ben navy dam
    "side": "#1a2d4a", "side-2": "#22395c", "side-ink": "#c7d3e4", "side-ink-2": "#8ea2bf", "side-active": "#2e5288", "badge": "#c62f2a",
}
DARK = {
    "bg": "#11151a", "surface": "#1a1e25", "surface-2": "#161a20", "surface-hover": "#242931",
    "ink": "#e8ebf1", "ink-2": "#bfc5cc", "ink-3": "#a0a5ac", "line": "#2e333a", "line-strong": "#484e56",
    "brand": "#acc6eb", "primary": "#3c71bc", "primary-hover": "#4a81cc", "primary-ink": "#fcfcfc",
    "primary-soft": "#212e42", "focus": "#69a6fb",
    "ok": "#7cd591", "ok-bg": "#1a3520", "warn": "#f4c26a", "warn-bg": "#403012", "err": "#ff958a",
    "err-bg": "#4d2622", "info": "#94c0fe", "info-bg": "#212e42", "idle": "#aaaeb4", "idle-bg": "#2b2e33",
    "side": "#0c1117", "side-2": "#141b24", "side-ink": "#c2ccd8", "side-ink-2": "#7f8b9a", "side-active": "#223a5e", "badge": "#d23f36",
}

FONT_FAMILIES = ["Segoe UI Variable Text", "Segoe UI", "Inter", "Helvetica Neue", "Arial"]
MONO = "Cascadia Mono, Consolas, Courier New, monospace"


class _Current:
    name = "light"
    c = LIGHT


current = _Current()


def color(key):
    return current.c[key]


QSS = """
* {{ outline: 0; }}
QWidget {{ color: {ink}; font-size: 10pt; }}
QMainWindow, #content, QDialog {{ background: {bg}; }}
QToolTip {{ background: {ink}; color: {surface}; border: 0; padding: 6px 8px; border-radius: 6px; }}

/* thanh ben */
#sidebar {{ background: {side}; }}
#sidebar QLabel {{ color: {side-ink}; }}
#brandTitle {{ color: #ffffff; font-size: 13pt; font-weight: 600; }}
#brandSub {{ color: {side-ink-2}; font-size: 9pt; }}
#navGroup {{ color: {side-ink-2}; font-size: 8.5pt; font-weight: 600; padding: 10px 14px 4px 16px; }}
#navButton {{ color: {side-ink}; background: transparent; border: 0; border-radius: 7px; text-align: left;
              padding: 4px 12px; font-size: 10pt; }}
#navButton:hover {{ background: {side-2}; color: #ffffff; }}
#navButton:checked {{ background: {side-active}; color: #ffffff; font-weight: 600; }}
#navBadge {{ background: {badge}; color: #ffffff; border-radius: 9px; padding: 0 6px; font-size: 8.5pt; font-weight: 700; }}
#sideUser {{ color: #ffffff; font-weight: 600; }}
#sideRole {{ color: {side-ink-2}; font-size: 9pt; }}
#sideFoot QPushButton {{ color: {side-ink}; background: transparent; border: 1px solid {side-2}; border-radius: 6px;
                         padding: 5px 10px; }}
#sideFoot QPushButton:hover {{ background: {side-2}; color: #ffffff; }}

/* chu */
#h1 {{ font-size: 17pt; font-weight: 600; color: {ink}; }}
#h2 {{ font-size: 12pt; font-weight: 600; color: {ink}; }}
#h3 {{ font-size: 10.5pt; font-weight: 600; color: {ink}; }}
#muted {{ color: {ink-2}; }}
#subtle {{ color: {ink-3}; font-size: 9pt; }}
#mono {{ font-family: {mono}; }}
#bigNumber {{ font-size: 20pt; font-weight: 600; color: {ink}; }}
#tileLabel {{ color: {ink-2}; font-size: 9pt; font-weight: 600; }}
#errorText {{ color: {err}; }}
#okText {{ color: {ok}; }}

/* the / khung */
#card {{ background: {surface}; border: 1px solid {line}; border-radius: 10px; }}
#card #cardHead {{ border-bottom: 1px solid {line}; }}
#banner {{ border-radius: 10px; border: 1px solid {line}; background: {surface}; }}
#offlineStrip {{ border-radius: 0; border: 0; border-bottom: 1px solid {line}; background: {err-bg}; }}
#offlineStrip QLabel {{ background: transparent; }}
#offlineStrip #bannerTitle {{ color: {err}; font-size: 10.5pt; }}
#banner[kind="ok"] {{ background: {ok-bg}; border-color: {ok-bg}; }}
#banner[kind="warn"] {{ background: {warn-bg}; border-color: {warn-bg}; }}
#banner[kind="err"] {{ background: {err-bg}; border-color: {err-bg}; }}
#banner[kind="info"] {{ background: {info-bg}; border-color: {info-bg}; }}
#banner QLabel {{ background: transparent; }}
#banner[kind="ok"] #bannerTitle {{ color: {ok}; }}
#banner[kind="warn"] #bannerTitle {{ color: {warn}; }}
#banner[kind="err"] #bannerTitle {{ color: {err}; }}
#banner[kind="info"] #bannerTitle {{ color: {info}; }}
#bannerTitle {{ font-size: 12pt; font-weight: 600; }}
QFrame#hline {{ background: {line}; max-height: 1px; min-height: 1px; border: 0; }}

/* nhan trang thai */
#pill {{ border-radius: 10px; padding: 2px 9px; font-size: 9pt; font-weight: 600; background: {idle-bg}; color: {idle}; }}
#pill[kind="ok"] {{ background: {ok-bg}; color: {ok}; }}
#pill[kind="warn"] {{ background: {warn-bg}; color: {warn}; }}
#pill[kind="err"] {{ background: {err-bg}; color: {err}; }}
#pill[kind="info"] {{ background: {info-bg}; color: {info}; }}

/* nut */
QPushButton {{ background: {surface}; color: {ink}; border: 1px solid {line-strong}; border-radius: 6px;
               padding: 6px 14px; min-height: 20px; }}
QPushButton:hover {{ background: {surface-hover}; }}
QPushButton:pressed {{ background: {surface-2}; }}
QPushButton:disabled {{ color: {ink-3}; border-color: {line}; background: {surface-2}; }}
QPushButton:focus {{ border-color: {focus}; }}
QPushButton[kind="primary"] {{ background: {primary}; color: {primary-ink}; border-color: {primary}; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {primary-hover}; border-color: {primary-hover}; }}
QPushButton[kind="primary"]:disabled {{ background: {line-strong}; border-color: {line-strong}; color: {ink-2}; }}
QPushButton[kind="danger"] {{ color: {err}; }}
QPushButton[kind="danger"]:hover {{ background: {err-bg}; }}
QPushButton[kind="danger-solid"] {{ background: {badge}; color: #ffffff; border-color: {badge}; font-weight: 600; }}
QPushButton[kind="ghost"] {{ background: transparent; border-color: transparent; }}
QPushButton[kind="ghost"]:hover {{ background: {surface-hover}; }}
QPushButton[kind="link"] {{ background: transparent; border: 0; color: {primary}; padding: 2px 4px; }}
QPushButton[kind="link"]:hover {{ text-decoration: underline; }}
QPushButton[kind="danger"]:disabled, QPushButton[kind="ghost"]:disabled, QPushButton[kind="link"]:disabled {{ color: {ink-3}; }}
QPushButton[compact="true"] {{ padding: 2px 10px; min-height: 18px; }}
QToolButton {{ border: 0; border-radius: 6px; padding: 4px; background: transparent; }}
QToolButton:hover {{ background: {surface-hover}; }}

/* o nhap */
QLineEdit, QComboBox, QSpinBox, QTimeEdit, QDateTimeEdit, QPlainTextEdit, QTextEdit {{
    background: {surface}; color: {ink}; border: 1px solid {line-strong}; border-radius: 6px; padding: 5px 8px;
    selection-background-color: {primary}; selection-color: {primary-ink}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: {focus}; }}
QLineEdit:disabled, QComboBox:disabled {{ background: {surface-2}; color: {ink-3}; }}
QComboBox {{ padding-right: 28px; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; border: 0; width: 26px; }}
QComboBox::down-arrow {{ image: url({arrow-down}); width: 12px; height: 12px; }}
QComboBox::down-arrow:disabled {{ image: url({arrow-down-off}); }}
QAbstractSpinBox {{ padding-right: 24px; min-height: 20px; min-width: 56px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ subcontrol-origin: border; width: 22px; border: 0;
    background: transparent; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 6px; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 6px; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {surface-hover}; }}
QAbstractSpinBox::up-arrow {{ image: url({arrow-up}); width: 10px; height: 10px; }}
QAbstractSpinBox::down-arrow {{ image: url({arrow-down}); width: 10px; height: 10px; }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{ image: url({arrow-up-off}); }}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{ image: url({arrow-down-off}); }}
QComboBox QAbstractItemView {{ background: {surface}; border: 1px solid {line-strong}; selection-background-color: {primary-soft};
                               selection-color: {ink}; padding: 4px; }}
QPlainTextEdit#mono, QTextEdit#mono {{ font-family: {mono}; font-size: 9.5pt; }}
/* o danh dau / nut tron: tu ve vien - kieu Fusion lay mau vien toi hon nen, giao dien toi nhin nhu khong co o nao */
QCheckBox, QRadioButton {{ spacing: 8px; }}
QCheckBox::indicator, QRadioButton::indicator, QTreeView::indicator {{ width: 14px; height: 14px; background: {surface};
    border: 1px solid {ink-3}; border-radius: 3px; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover, QTreeView::indicator:hover {{ border-color: {primary}; }}
QCheckBox::indicator:focus, QRadioButton::indicator:focus {{ border: 2px solid {focus}; width: 12px; height: 12px; }}
QCheckBox::indicator:checked, QRadioButton::indicator:checked, QTreeView::indicator:checked {{ background: {primary};
    border-color: {primary}; image: url({tick}); }}
QRadioButton::indicator:checked {{ image: url({dot}); }}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{ background: {surface-2}; border-color: {line-strong}; }}
QCheckBox::indicator:checked:disabled, QRadioButton::indicator:checked:disabled {{ background: {line-strong}; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {ink-3}; }}
QGroupBox {{ border: 1px solid {line}; border-radius: 8px; margin-top: 14px; padding: 12px 10px 10px 10px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {ink-2}; }}

/* bang */
QTableView, QTreeView, QListView {{ background: {surface}; alternate-background-color: {surface-2}; border: 0;
    gridline-color: {line}; selection-background-color: {primary-soft}; selection-color: {ink}; }}
QTableView::item, QTreeView::item {{ padding: 4px 8px 4px 5px; border: 0; }}
QTableView::item:selected, QTreeView::item:selected, QListView::item:selected {{ background: {primary-soft}; color: {ink}; }}
QHeaderView::section {{ background: {surface}; color: {ink-2}; font-weight: 600; font-size: 9pt; border: 0;
    border-bottom: 1px solid {line}; padding: 7px 8px; }}
QTableCornerButton::section {{ background: {surface}; border: 0; }}
QListWidget#plainList {{ border: 1px solid {line}; border-radius: 6px; padding: 3px; }}
QListWidget#plainList::item {{ padding: 3px 4px; }}

/* tab */
QTabWidget::pane {{ border: 0; }}
QTabBar::tab {{ background: transparent; color: {ink-2}; padding: 8px 14px; border: 0; border-bottom: 2px solid transparent;
                font-weight: 600; }}
QTabBar::tab:hover {{ color: {ink}; }}
QTabBar::tab:selected {{ color: {primary}; border-bottom: 2px solid {primary}; }}

/* tien do */
QProgressBar {{ background: {idle-bg}; border: 0; border-radius: 4px; height: 8px; max-height: 8px; text-align: center;
                color: transparent; }}
QProgressBar::chunk {{ background: {primary}; border-radius: 4px; }}
QProgressBar[kind="ok"]::chunk {{ background: {ok}; }}
QProgressBar[kind="err"]::chunk {{ background: {err}; }}

/* cuon */
QScrollArea {{ border: 0; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {line-strong}; border-radius: 4px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {line-strong}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QAbstractScrollArea::corner {{ background: transparent; border: 0; }}

/* thanh trang thai, menu, thong bao noi */
QStatusBar {{ background: {surface}; border-top: 1px solid {line}; color: {ink-2}; }}
QStatusBar QLabel {{ color: {ink-2}; padding: 0 6px; }}
QMenu {{ background: {surface}; border: 1px solid {line-strong}; padding: 4px; border-radius: 6px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {primary-soft}; color: {ink}; }}
#toast {{ background: {surface}; border: 1px solid {line-strong}; border-radius: 8px; }}
#toast[kind="ok"] {{ border-left: 4px solid {ok}; }}
#toast[kind="err"] {{ border-left: 4px solid {err}; }}
#toast[kind="info"] {{ border-left: 4px solid {info}; }}
#toast QLabel {{ background: transparent; }}
#loginPanel {{ background: {surface}; border: 1px solid {line}; border-radius: 12px; }}
#loginSide {{ background: {side}; border-top-left-radius: 12px; border-bottom-left-radius: 12px; }}
#loginSide QLabel {{ color: {side-ink}; background: transparent; }}
"""


def _images(c):
    """Mui ten cua o chon / o so, dau tick, cham tron. QSS chi nhan anh tu file nen ghi cac SVG nho theo mau giao dien
    vao thu muc tam."""
    d = os.path.join(tempfile.gettempdir(), "backup-console-ui")
    os.makedirs(d, exist_ok=True)
    line = '<polyline points="{}" fill="none" stroke="{}" stroke-width="{}" stroke-linecap="round" stroke-linejoin="round"/>'
    out = {}
    for key, name, col, shape in (
            ("arrow-up", "up", c["ink-2"], line.format("3,10 8,5 13,10", c["ink-2"], 1.8)),
            ("arrow-up-off", "up", c["line-strong"], line.format("3,10 8,5 13,10", c["line-strong"], 1.8)),
            ("arrow-down", "down", c["ink-2"], line.format("3,6 8,11 13,6", c["ink-2"], 1.8)),
            ("arrow-down-off", "down", c["line-strong"], line.format("3,6 8,11 13,6", c["line-strong"], 1.8)),
            ("tick", "tick", c["primary-ink"], line.format("3.5,8.5 6.5,11.5 12.5,4.5", c["primary-ink"], 2.2)),
            ("dot", "dot", c["primary-ink"], f'<circle cx="8" cy="8" r="3.4" fill="{c["primary-ink"]}"/>')):
        p = os.path.join(d, f"{name}-{col.lstrip('#')}.svg")
        if not os.path.exists(p):
            with open(p, "w", encoding="ascii") as f:
                f.write(f'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">{shape}</svg>')
        out[key] = p.replace("\\", "/")
    return out


def stylesheet(c):
    return QSS.format(mono=MONO, **c, **_images(c))


def _palette(c):
    p = QPalette()
    for role, key in ((QPalette.Window, "bg"), (QPalette.WindowText, "ink"), (QPalette.Base, "surface"),
                      (QPalette.AlternateBase, "surface-2"), (QPalette.Text, "ink"), (QPalette.Button, "surface"),
                      (QPalette.ButtonText, "ink"), (QPalette.Highlight, "primary"), (QPalette.HighlightedText, "primary-ink"),
                      (QPalette.ToolTipBase, "ink"), (QPalette.ToolTipText, "surface"), (QPalette.PlaceholderText, "ink-3"),
                      (QPalette.Link, "primary"), (QPalette.Mid, "line-strong"), (QPalette.Dark, "line-strong"),
                      (QPalette.Light, "surface")):
        p.setColor(role, QColor(c[key]))
    p.setColor(QPalette.Disabled, QPalette.Text, QColor(c["ink-3"]))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(c["ink-3"]))
    p.setColor(QPalette.Disabled, QPalette.WindowText, QColor(c["ink-3"]))
    return p


def apply(app: QApplication, name="light"):
    current.name = "dark" if name == "dark" else "light"
    current.c = DARK if current.name == "dark" else LIGHT
    app.setStyle(QStyleFactory.create("Fusion"))
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPointSizeF(10)
    f.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(f)
    app.setPalette(_palette(current.c))
    app.setStyleSheet(stylesheet(current.c))


def repolish(w):
    """Doi thuoc tinh dong (kind...) xong phai ve lai thi QSS moi ap dung."""
    st = w.style()
    st.unpolish(w)
    st.polish(w)
    w.update()
