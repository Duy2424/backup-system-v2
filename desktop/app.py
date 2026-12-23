"""
Khoi dong app quan tri: dang nhap roi mo cua so chinh. Dang xuat, doi giao dien, doi tai khoan khong phai mo lai app.

Nhat ky: %APPDATA%\\BackupSystem\\Backup Console\\logs\\console.log
"""
import argparse
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import QSettings, QStandardPaths, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from desktop import APP_NAME, ORG_NAME, icons, theme
from shared import config
from shared.log import log_crashes

log = logging.getLogger("desktop")


def _setup_logging():
    d = os.path.join(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation), "logs")
    os.makedirs(d, exist_ok=True)
    h = RotatingFileHandler(os.path.join(d, "console.log"), maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(h)
    root.setLevel(logging.INFO)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    log_crashes()


def _windows_taskbar_id():
    """De thanh tac vu Windows hien icon cua app thay vi icon Python."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("BackupSystem.Console")
        except (AttributeError, OSError):
            pass


class Controller:
    def __init__(self, app, server=None):
        self.app, self.server, self.win = app, server, None

    def _login(self, message=None, server=None, username=None):
        from desktop.login import LoginDialog
        dlg = LoginDialog(None, message=message, server=server or self.server, username=username)
        return dlg.api if dlg.exec() else None

    def _open(self, api, page="overview"):
        from desktop.mainwindow import MainWindow
        self.win = MainWindow(api, self)
        if page != "overview":
            self.win.navigate(page)
        self.win.show()
        log.info("Đã đăng nhập %s tại %s", api.user.get("username"), api.base)

    def _retire(self, win):
        win._replacing = True
        win.close()
        win.deleteLater()

    def start(self):
        api = self._login()
        if not api:
            return False
        self._open(api)
        return True

    def logout(self, win):
        base = win.api.base
        self._retire(win)
        api = self._login(server=base)
        if api:
            self._open(api)
        else:
            self.app.quit()

    def restart(self, api):
        old = self.win
        self._open(api)
        if old is not None:
            self._retire(old)

    def set_theme(self, name):
        old = self.win
        theme.apply(self.app, name)
        icons.clear_cache()
        self.app.setWindowIcon(icons.app_icon())
        if old is not None:
            geo = old.saveGeometry()
            self._open(old.api, "settings")
            self.win.restoreGeometry(geo)
            self._retire(old)


def selftest(app, png=None, server=None):
    """Kiem tra ban dong goi: nap thu moi man hinh, ve hop dang nhap ra PNG, ping server neu co dia chi. Tra ve 0 la
    dat."""
    import importlib
    import traceback
    try:
        from desktop.mainwindow import NAV
        for _group, pages in NAV:
            for _key, mod, cls in pages:
                getattr(importlib.import_module(f"desktop.pages.{mod}"), cls)
        from desktop.login import LoginDialog
        dlg = LoginDialog(None, server=server, username="admin")
        dlg.resize(900, 540)
        if png:
            dlg.grab().save(png)
        if server:
            from desktop.api import Api
            info = Api(server).ping()
            log.info("selftest: server %s trả lời: %s", server, info)
        log.info("selftest: đạt")
        return 0
    except Exception:  # noqa: BLE001
        log.error("selftest: lỗi\n%s", traceback.format_exc())
        return 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m desktop", description=f"{APP_NAME} - ứng dụng quản trị sao lưu")
    ap.add_argument("--server", help="điền sẵn địa chỉ server, vd http://may-chu.tailnet.ts.net:5000")
    ap.add_argument("--theme", choices=("light", "dark"), help="giao diện sáng / tối")
    ap.add_argument("--selftest", nargs="?", const="", metavar="PNG",
                    help="kiểm tra bản đóng gói rồi thoát (mã 0 = đạt), ghi kết quả vào nhật ký")
    args, qt_args = ap.parse_known_args(argv if argv is not None else sys.argv[1:])

    _windows_taskbar_id()
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    app.setApplicationVersion(config.VERSION)
    app.setQuitOnLastWindowClosed(False)  # tu quan ly: dong cua so chinh la thoat, con dang xuat thi ve lai dang nhap
    _setup_logging()
    theme.apply(app, args.theme or QSettings().value("ui/theme", "light"))
    app.setWindowIcon(icons.app_icon())
    log.info("%s %s khởi động", APP_NAME, config.VERSION)
    if args.selftest is not None:
        return selftest(app, args.selftest or None, args.server)
    ctl = Controller(app, server=args.server)
    if not ctl.start():
        return 0
    return app.exec()
