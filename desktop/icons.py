"""Bo icon net (stroke 1.8, 24x24) - cung bo voi giao dien web (templates/app.html) + vai icon rieng cua app."""
import re

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from desktop import theme

PATHS = {
    "home": '<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/><path d="M10 20v-6h4v6"/>',
    "upload": '<path d="M12 15V3"/><path d="m7 8 5-5 5 5"/><path d="M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/>',
    "archive": '<rect x="3" y="4" width="18" height="5" rx="1"/><path d="M5 9v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9"/><path d="M10 13h4"/>',
    "list": '<path d="M9 6h11M9 12h11M9 18h11"/><path d="M4.5 6h.01M4.5 12h.01M4.5 18h.01"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "users": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.6a3.5 3.5 0 0 1 0 6.8"/><path d="M21.5 20a6.5 6.5 0 0 0-3.6-5.8"/>',
    "sliders": '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
    "logout": '<path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3"/><path d="M10 17l-5-5 5-5"/><path d="M5 12h11"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "drive": '<rect x="3" y="13" width="18" height="7" rx="2"/><path d="M5 13 7.5 5h9L19 13"/><path d="M7 16.5h.01M10.5 16.5h.01"/>',
    "check": '<path d="M5 12.5 10 17l9-10"/>',
    "ok": '<circle cx="12" cy="12" r="9"/><path d="m8 12.5 3 3 5-6"/>',
    "x": '<path d="M6 6l12 12M18 6 6 18"/>',
    "err": '<circle cx="12" cy="12" r="9"/><path d="m9 9 6 6M15 9l-6 6"/>',
    "alert": '<path d="M10.3 4.2 2.6 17.5A2 2 0 0 0 4.3 20.5h15.4a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0z"/><path d="M12 10v4M12 17h.01"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
    "restore": '<path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/>',
    "play": '<path d="M7 5v14l11-7z"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "trash": '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
    "refresh": '<path d="M20 12a8 8 0 1 1-2.3-5.7"/><path d="M20 4v5h-5"/>',
    "copy": '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
    "eye": '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "key": '<circle cx="8" cy="15" r="4"/><path d="m11 12 9-9M17 6l3 3M14.5 8.5l2 2"/>',
    "server": '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>',
    "shield": '<path d="M12 3 4.5 6v6c0 4.4 3.2 7.8 7.5 9 4.3-1.2 7.5-4.6 7.5-9V6z"/><path d="m8.8 12.2 2.4 2.4 4.2-4.8"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    "stop": '<rect x="6.5" y="6.5" width="11" height="11" rx="2"/>',
    "chev": '<path d="m9 6 6 6-6 6"/>',
    "up": '<path d="M12 19V5"/><path d="m6 11 6-6 6 6"/>',
    "back": '<path d="M19 12H5"/><path d="m11 6-6 6 6 6"/>',
    "forward": '<path d="M5 12h14"/><path d="m13 6 6 6-6 6"/>',
    "grid": '<rect x="4" y="4" width="6.5" height="6.5" rx="1.2"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.2"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.2"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.2"/>',
    "loader": '<path d="M12 3a9 9 0 1 0 9 9"/>',
    "network": '<rect x="9" y="3" width="6" height="5" rx="1"/><rect x="3" y="16" width="6" height="5" rx="1"/><rect x="15" y="16" width="6" height="5" rx="1"/><path d="M12 8v4M6 16v-2h12v2"/>',
    "bell": '<path d="M6 16v-5a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
    "file": '<path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5"/>',
    "router": '<rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 16.5h.01M11 16.5h.01"/><path d="M15 13V9"/><path d="M12 7a4.5 4.5 0 0 1 6 0"/><path d="M9.5 4.5a8 8 0 0 1 11 0"/>',
    "download": '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>',
    "diff": '<path d="M6 3v12"/><path d="M3 6h6"/><path d="M15 18h6"/><path d="M18 9v12"/><circle cx="18" cy="5" r="2"/><circle cx="6" cy="19" r="2"/>',
    "lock": '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "unlock": '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 7.5-2"/>',
    "send": '<path d="M21 3 10 14"/><path d="m21 3-7 18-4-7-7-4z"/>',
    # rieng app desktop
    "computer": '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
    "cloud": '<path d="M7 18a4.5 4.5 0 0 1-.6-9 6 6 0 0 1 11.4 1.6A3.8 3.8 0 0 1 17.5 18z"/>',
    "cloud-up": '<path d="M7 18a4.5 4.5 0 0 1-.6-9 6 6 0 0 1 11.4 1.6A3.8 3.8 0 0 1 17.5 18"/><path d="M12 12v8"/><path d="m9 15 3-3 3 3"/>',
    "calendar": '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
    "edit": '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m13.5 6.5 4 4"/>',
    "activity": '<path d="M3 12h4l3 8 4-16 3 8h4"/>',
    "database": '<ellipse cx="12" cy="5.5" rx="7.5" ry="2.5"/><path d="M4.5 5.5v13c0 1.4 3.4 2.5 7.5 2.5s7.5-1.1 7.5-2.5v-13"/><path d="M4.5 12c0 1.4 3.4 2.5 7.5 2.5s7.5-1.1 7.5-2.5"/>',
    "link": '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    "terminal": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="m7 9 3 3-3 3M13 15h4"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
}

_cache = {}


def svg(name, color, stroke=1.8, fill="none"):
    inner = PATHS.get(name, PATHS["info"])
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{fill}" stroke="{color}" '
            f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{inner}</svg>')


def pixmap(name, color=None, size=18, ratio=2.0):
    color = color or theme.color("ink-2")
    key = (name, color, size, ratio)
    pm = _cache.get(key)
    if pm is None:
        r = QSvgRenderer(QByteArray(svg(name, color).encode()))
        pm = QPixmap(int(size * ratio), int(size * ratio))
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        r.render(p, QRectF(0, 0, size * ratio, size * ratio))
        p.end()
        pm.setDevicePixelRatio(ratio)
        _cache[key] = pm
    return pm


def icon(name, color=None, size=18, active_color=None):
    """QIcon; active_color: mau khi nut dang chon (thanh ben)."""
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size), QIcon.Normal, QIcon.Off)
    if active_color:
        ic.addPixmap(pixmap(name, active_color, size), QIcon.Normal, QIcon.On)
        ic.addPixmap(pixmap(name, active_color, size), QIcon.Active, QIcon.Off)
    return ic


# --- bieu tuong co mau kieu Explorer cho hop chon thu muc (desktop/picker.py): cung hinh voi ban web
# (server/static/js/picker.js), luoi 48x48, mau ghi thang trong hinh. {page}: nen trang giay, doi theo giao dien toi.
_PAGE = ('<path d="M12 5h17l10 10v27a2 2 0 0 1-2 2H12a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z" fill="{page}" stroke="#9aa5b4" '
         'stroke-width="1.5" stroke-linejoin="round"/>'
         '<path d="M29 5v8a2 2 0 0 0 2 2h8" fill="#e7ebf0" stroke="#9aa5b4" stroke-width="1.5" stroke-linejoin="round"/>')
_LINES = '<path d="M16 23h16M16 28h16M16 33h11" fill="none" stroke="{c}" stroke-width="2.2" stroke-linecap="round"/>'
_SCREEN = ('<rect x="5" y="8" width="38" height="26" rx="3" fill="#5b6778"/>'
           '<rect x="8" y="11" width="32" height="20" rx="1.5" fill="{c}"/>'
           '<path d="M24 34v5M17 40h14" fill="none" stroke="#5b6778" stroke-width="3" stroke-linecap="round"/>')
SHELL = {
    "folder": '<path fill="#dc9d16" d="M5 11.5A2.5 2.5 0 0 1 7.5 9h9.3a2.5 2.5 0 0 1 1.8.7l2.9 2.8h19A2.5 2.5 0 0 1 43 15v4H5z"/>'
              '<path fill="#ffc83d" d="M5 18.5A2.5 2.5 0 0 1 7.5 16h33a2.5 2.5 0 0 1 2.5 2.5v18a2.5 2.5 0 0 1-2.5 2.5h-33'
              'A2.5 2.5 0 0 1 5 36.5z"/>',
    "drive": '<path d="M9.5 21 13 12.2a2.5 2.5 0 0 1 2.3-1.6h17.4a2.5 2.5 0 0 1 2.3 1.6L38.5 21z" fill="#eef1f5" '
             'stroke="#8792a2" stroke-width="1.5" stroke-linejoin="round"/>'
             '<rect x="6" y="20.5" width="36" height="15" rx="3" fill="#d4dae2" stroke="#8792a2" stroke-width="1.5"/>'
             '<path d="M11 28h15" fill="none" stroke="#8792a2" stroke-width="2.4" stroke-linecap="round"/>'
             '<circle cx="36" cy="28" r="2" fill="#22a95c"/>',
    "pc": _SCREEN.replace("{c}", "#3ba7f0"),
    "desktop": _SCREEN.replace("{c}", "#1fa8a0"),
    "doc": _PAGE + _LINES.replace("{c}", "#2f6fd1"),
    "file": _PAGE + _LINES.replace("{c}", "#c4cbd5"),
    "download": '<circle cx="24" cy="24" r="18" fill="#1a8fe3"/><path d="M24 14v18M16.5 25l7.5 7.5 7.5-7.5" fill="none" '
                'stroke="#ffffff" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>',
    "image": '<rect x="5" y="9" width="38" height="30" rx="3" fill="#2b9e8f"/><circle cx="16" cy="19" r="4" fill="#ffe58a"/>'
             '<path d="M5 34 16 23l8 8 6-6 13 13v.2a2.8 2.8 0 0 1-2.8 2.8H7.8A2.8 2.8 0 0 1 5 36.2z" fill="#bff0e6"/>',
    "user": '<circle cx="24" cy="16" r="8" fill="#6b6fe8"/><path d="M8 42a16 16 0 0 1 32 0z" fill="#6b6fe8"/>',
    "users": '<circle cx="31" cy="15" r="6.5" fill="#a5a8f3"/><path d="M22 39a13 13 0 0 1 22-9.4V39z" fill="#a5a8f3"/>'
             '<circle cx="18" cy="17" r="7.5" fill="#6b6fe8"/><path d="M3 42a15 15 0 0 1 30 0z" fill="#6b6fe8"/>',
}
# mau nhan duoi file (giong icon Office / PDF tren Windows) - cung bang mau voi ban web
_EXT_COLORS = [(re.compile(rf"(?:{rx})"), col) for rx, col in (
    (r"xlsx?|xlsm|xlsb|csv|ods", "#1d6f42"), (r"docx?|rtf|odt", "#2b579a"), (r"pptx?|odp", "#c43e1c"), (r"pdf", "#d93025"),
    (r"zip|rar|7z|tar|gz|bkup|iso", "#a16207"), (r"jpe?g|png|gif|bmp|webp|svg|heic|tiff?", "#7c3aed"),
    (r"mp4|mkv|avi|mov|wmv", "#be185d"), (r"mp3|wav|flac|m4a", "#db2777"), (r"exe|msi|bat|cmd|ps1|dll", "#334155"),
    (r"sql|bak|mdf|ldf|db|sqlite|accdb", "#0f766e"), (r"txt|log|md|ini|cfg|conf|json|xml|ya?ml", "#64748b"))]


def ext_color(ext):
    """Mau nhan cho duoi file (chu thuong, khong dau cham); None = file thuong, khong co nhan."""
    return next((col for rx, col in _EXT_COLORS if rx.fullmatch(ext or "")), None)


def shell_pixmap(kind, size=48, ext="", ratio=2.0):
    """Bieu tuong co mau: folder / drive / pc / desktop / doc / file / download / image / user / users.
    ext (chi voi kind="file"): ve them nhan mau co chu XLSX, PDF... Chu ve bang QPainter, khong chen ten file vao SVG."""
    col = ext_color(ext) if kind == "file" and ext else None
    tag = ext.upper()[:4] if col else ""
    dark = theme.current.name == "dark"
    key = ("shell", kind, tag, size, ratio, dark)
    pm = _cache.get(key)
    if pm is None:
        body = SHELL.get(kind, SHELL["file"]).replace("{page}", "#e9edf2" if dark else "#ffffff")
        r = QSvgRenderer(QByteArray(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">{body}</svg>'.encode()))
        px = int(size * ratio)
        pm = QPixmap(px, px)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        r.render(p, QRectF(0, 0, px, px))
        if tag:
            k = px / 48
            box = QRectF(6 * k, 25.5 * k, 27 * k, 12 * k)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(col))
            p.drawRoundedRect(box, 2 * k, 2 * k)
            if size >= 32:  # icon nho (danh sach chi tiet): chi dai mau, chu qua nho khong doc duoc
                f = QFont()
                f.setFamilies(theme.FONT_FAMILIES)
                f.setBold(True)
                f.setPixelSize(max(1, round(8.5 * k)))
                p.setFont(f)
                p.setPen(QColor("#ffffff"))
                p.drawText(box, Qt.AlignCenter, tag)
        p.end()
        pm.setDevicePixelRatio(ratio)
        _cache[key] = pm
    return pm


def shell_icon(kind, size=48, ext=""):
    key = ("shell-icon", kind, ext if kind == "file" and ext_color(ext) else "", size, theme.current.name)
    ic = _cache.get(key)
    if ic is None:
        ic = _cache[key] = QIcon()
        pm = shell_pixmap(kind, size, ext)
        for mode in (QIcon.Normal, QIcon.Active, QIcon.Selected):  # muc dang chon: giu nguyen mau, khong phu mau xam
            ic.addPixmap(pm, mode)
    return ic


def app_icon():
    """Icon ung dung: khien navy + dau check (cung y voi favicon web)."""
    ic = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        s = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
             f'<rect x="0.5" y="0.5" width="23" height="23" rx="5.5" fill="#223d64"/>'
             f'<g fill="none" stroke="#ffffff" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" '
             f'transform="translate(3.6 3.4) scale(0.7)">{PATHS["shield"]}</g></svg>')
        r = QSvgRenderer(QByteArray(s.encode()))
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        r.render(p)
        p.end()
        ic.addPixmap(pm)
    return ic


def clear_cache():
    _cache.clear()
