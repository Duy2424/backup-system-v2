"""
Cua so chinh: thanh ben, vung noi dung, thanh trang thai (ket noi, viec dang chay) va icon khay he thong.

Dinh ky lay tong quan de cap nhat huy hieu va bao khi sao luu xong, that bai hay co canh bao moi, ke ca khi dang o man
hinh khac.
"""
import importlib
import time

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QPushButton,
                               QSizePolicy, QStackedWidget, QStatusBar, QSystemTrayIcon, QVBoxLayout, QWidget)

from desktop import APP_NAME, fmt, icons, tasks, theme
from desktop.widgets import Banner, confirm, fit_to_screen, label, plain_tip, restack_toasts, scroll, toast


# (nhom, [(khoa, module, lop)])
NAV = [
    ("GIÁM SÁT", [("overview", "overview", "OverviewPage"), ("agents", "agents", "AgentsPage"),
                  ("jobs", "jobs", "JobsPage"), ("events", "events", "EventsPage")]),
    ("SAO LƯU & KHÔI PHỤC", [("backup", "backup", "BackupPage"), ("backups", "backups", "BackupsPage"),
                             ("schedules", "schedules", "SchedulesPage")]),
    ("HẠ TẦNG", [("kho", "kho", "KhoPage"), ("cloud", "cloud", "CloudPage"), ("network", "network", "NetworkPage")]),
    ("HỆ THỐNG", [("settings", "settings", "SettingsPage")]),
]
POLL_MS = 4000


class NavButton(QPushButton):
    def __init__(self, text, icon_name):
        super().__init__(text.replace("&", "&&"))  # Qt hieu "&" la phim tat, gap doi de hien dung
        self.setObjectName("navButton")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setIcon(icons.icon(icon_name, theme.color("side-ink"), 18, active_color="#ffffff"))
        self.setIconSize(QSize(18, 18))
        self.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 10, 0)
        lay.addStretch(1)
        self.badge = QLabel("")
        self.badge.setObjectName("navBadge")
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setMinimumWidth(18)
        self.badge.setFixedHeight(18)  # tron, khong keo het chieu cao nut
        self.badge.hide()
        lay.addWidget(self.badge, 0, Qt.AlignVCenter)

    # Cao 38 px. Cua so thap (laptop zoom 150%) thi co lai toi 31 px de 11 muc van hien du, khoi phai cuon menu.
    def sizeHint(self):
        return QSize(super().sizeHint().width(), 38)

    def minimumSizeHint(self):
        return QSize(super().minimumSizeHint().width(), 31)

    def set_badge(self, n, tip=""):
        self.badge.setText(fmt.fmt_int(n) if n else "")
        self.badge.setVisible(bool(n))
        self.badge.setToolTip(plain_tip(tip))


class MainWindow(QMainWindow):
    overview_changed = Signal(dict)
    auth_lost = Signal()

    def __init__(self, api, controller=None):
        super().__init__()
        self.api = api
        self.controller = controller
        self.overview = None
        self.pages, self.buttons, self.page_cls = {}, {}, {}
        self._job_states, self._last_event_id, self._first_poll = {}, None, True
        self._online = None
        self.setWindowTitle(f"{APP_NAME} - {api.host}")
        self.setWindowIcon(icons.app_icon())
        fit_to_screen(self, 1360, 860, margin=0.96, minimum=(1100, 680))
        api.on_auth_lost = self.auth_lost.emit  # goi tu luong nen nen phai qua signal ve luong giao dien
        self.auth_lost.connect(self._on_auth_lost, Qt.QueuedConnection)

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_sidebar())
        main = QVBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        # Mat ket noi thi trang van hien du lieu lan cuoi, vd may "Truc tuyen", nen phai noi ro day la du lieu cu
        self.offline = Banner()
        self.offline.setObjectName("offlineStrip")
        self.offline.set("err", "Mất kết nối tới server - dữ liệu bên dưới có thể đã cũ")
        self.offline.hide()
        main.addWidget(self.offline)
        self.stack = QStackedWidget()
        main.addWidget(self.stack, 1)
        root.addLayout(main, 1)
        self.setCentralWidget(central)
        self._build_statusbar()
        self._build_tray()

        for i, key in enumerate([k for _, items in NAV for k, _, _ in items if k in self.buttons][:9], 1):
            QShortcut(QKeySequence(f"Ctrl+{i}"), self, activated=lambda k=key: self.navigate(k))
            self.buttons[key].setToolTip(f"Ctrl+{i}")
        QShortcut(QKeySequence("F5"), self, activated=self.refresh_current)
        # Ctrl+N: sao luu ngay, viec hay lam nhat. Ctrl+F: o tim / loc cua trang dang mo, neu co.
        if "backup" in self.buttons:
            QShortcut(QKeySequence.New, self, activated=lambda: self.navigate("backup"))
        QShortcut(QKeySequence.Find, self, activated=self._focus_filter)

        self._poll_timer = QTimer(self, timeout=self.poll, interval=POLL_MS)
        self._poll_timer.start()
        self._clock = QTimer(self, timeout=self._update_age, interval=1000)
        self._clock.start()
        self._last_ok = None
        self.poll()
        self.navigate("overview")

    # --- thanh ben
    def _build_sidebar(self):
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(240)
        v = QVBoxLayout(side)
        v.setContentsMargins(10, 16, 10, 12)
        v.setSpacing(2)
        brand = QHBoxLayout()
        brand.setContentsMargins(8, 0, 0, 0)
        logo = QLabel()
        logo.setPixmap(icons.app_icon().pixmap(34, 34))
        brand.addWidget(logo)
        bt = QVBoxLayout()
        bt.setSpacing(0)
        bt.addWidget(label(APP_NAME, "brandTitle"))
        srv = (self.api.session_info or {}).get("server") or {}
        self.brand_sub = label(srv.get("hostname") or self.api.host, "brandSub")
        self.brand_sub.setToolTip(plain_tip(f"Server: {self.api.base}"))
        bt.addWidget(self.brand_sub)
        brand.addLayout(bt, 1)
        v.addLayout(brand)
        v.addSpacing(10)

        # Menu cuon duoc, de man hinh qua thap khong du cho 11 muc va chan trang van bam duoc nut Dang xuat
        navw = QWidget()
        navw.setObjectName("sideNav")
        nv = QVBoxLayout(navw)
        nv.setContentsMargins(0, 0, 0, 0)
        nv.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for gname, items in NAV:
            visible = []
            for key, mod, cls in items:
                pc = getattr(importlib.import_module(f"desktop.pages.{mod}"), cls)
                if pc.admin_only and not self.api.is_admin:
                    continue
                visible.append((key, pc))
            if not visible:
                continue
            nv.addWidget(label(gname, "navGroup"))
            for key, pc in visible:
                b = NavButton(pc.title, pc.icon)
                b.clicked.connect(lambda _c=False, k=key: self.navigate(k))
                self.group.addButton(b)
                nv.addWidget(b)
                self.buttons[key], self.page_cls[key] = b, pc
        nv.addStretch(1)
        sc = scroll(navw)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        v.addWidget(sc, 1)

        foot = QWidget()
        foot.setObjectName("sideFoot")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(8, 10, 4, 0)
        who = QVBoxLayout()
        who.setSpacing(2)
        u = self.api.user
        name = u.get("username", "?")
        lb = label(name, "sideUser")
        lb.setText(lb.fontMetrics().elidedText(name, Qt.ElideRight, 88))  # ten dai khong day nut ra ngoai thanh ben
        lb.setToolTip(plain_tip(name))
        who.addWidget(lb)
        who.addWidget(label("Quản trị viên" if u.get("role") == "admin" else "Người dùng", "sideRole"))
        fl.addLayout(who, 1)
        out = QPushButton("Đăng xuất")
        out.setIcon(icons.icon("logout", theme.color("side-ink"), 16))
        out.setCursor(Qt.PointingHandCursor)
        out.clicked.connect(self.logout)
        fl.addWidget(out, 0, Qt.AlignVCenter)
        v.addWidget(foot)
        return side

    def _build_statusbar(self):
        sb = QStatusBar()
        sb.setSizeGripEnabled(False)
        self.setStatusBar(sb)
        self.conn_icon = QLabel()
        self.conn_text = label("Đang kết nối…")  # hien nguyen van loi mang / loi server, khong doan HTML
        sb.addWidget(self.conn_icon)
        sb.addWidget(self.conn_text)
        self.jobs_text = label("")
        sb.addWidget(self.jobs_text)
        self.age_text = label("")
        self.age_text.setMinimumWidth(self.age_text.fontMetrics().horizontalAdvance("Cập nhật 9999 giây trước") + 16)
        self.age_text.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        sb.addPermanentWidget(self.age_text)
        srv = (self.api.session_info or {}).get("server") or {}
        sb.addPermanentWidget(label(f"{self.api.base}  ·  server {srv.get('version') or (self.api.session_info or {}).get('version', '?')}"))

    def _build_tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(icons.app_icon(), self)
        self.tray.setToolTip(f"{APP_NAME} - {self.api.host}")
        m = QMenu()
        m.addAction(QAction("Mở cửa sổ", self, triggered=self._show_from_tray))
        m.addSeparator()
        m.addAction(QAction("Thoát", self, triggered=self.close))
        self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda r: self._show_from_tray() if r == QSystemTrayIcon.Trigger else None)
        self.tray.messageClicked.connect(self._show_from_tray)
        self.tray.show()

    def _show_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def notify_tray(self, title, text, kind="info"):
        if self.tray and not self.isActiveWindow():
            ic = {"err": QSystemTrayIcon.Critical, "warn": QSystemTrayIcon.Warning}.get(kind, QSystemTrayIcon.Information)
            self.tray.showMessage(title, text, ic, 8000)

    # --- dieu huong
    def navigate(self, key, **kw):
        if key not in self.page_cls:
            return
        cur = self.stack.currentWidget()
        page = self.pages.get(key)
        if page is None:
            page = self.page_cls[key](self)
            self.pages[key] = page
            self.stack.addWidget(page)
            self.overview_changed.connect(page.on_overview)
            if self.overview:
                page.on_overview(self.overview)
        if cur is not None and cur is not page and hasattr(cur, "deactivate"):
            cur.deactivate()
        self.stack.setCurrentWidget(page)
        restack_toasts(self)
        self.buttons[key].setChecked(True)
        if kw:
            page.open_with(**kw)
        page.activate()

    def _focus_filter(self):
        box = getattr(self.stack.currentWidget(), "f_text", None)
        if box is not None:
            box.setFocus()
            box.selectAll()

    def refresh_current(self):
        p = self.stack.currentWidget()
        if p is not None:
            p.refresh()
        self.poll()

    # --- lay tong quan dinh ky
    def poll(self):
        if getattr(self, "_polling", False):
            return
        self._polling = True
        tasks.run(lambda: self.api.get("/api/ui/overview", timeout=12), self._on_overview, self._on_poll_err, owner=self)

    def _on_poll_err(self, e):
        self._polling = False
        if getattr(e, "status", None) == 401:
            return
        self._set_online(False, str(e))

    def _on_overview(self, d):
        self._polling = False
        self._set_online(True)
        self.overview = d
        self._last_ok = time.monotonic()
        active = d.get("active_jobs") or []
        n_wait = sum(j["status"] == "pending" for j in active)
        counts = [f"{n} tác vụ {what}" for n, what in ((len(active) - n_wait, "đang chạy"), (n_wait, "đang chờ")) if n]
        self.jobs_text.setText("·  " + (", ".join(counts) or "Không có tác vụ đang chạy"))
        if "jobs" in self.buttons:
            self.buttons["jobs"].set_badge(len(active), "Tác vụ đang chờ / đang chạy")
        if "events" in self.buttons:
            self.buttons["events"].set_badge(d.get("alerts_open") or 0, "Cảnh báo chưa xác nhận")
        self._detect_changes(d)
        self.overview_changed.emit(d)

    def _detect_changes(self, d):
        jobs = {j["id"]: j for j in (d.get("jobs") or []) + (d.get("active_jobs") or [])}
        if not self._first_poll:
            ended = [j for jid, j in sorted(jobs.items()) if self._job_states.get(jid) in ("pending", "running")
                     and j["status"] in ("completed", "failed", "cancelled")]
            if len(ended) > 3:  # lich chay nhieu may cung luc: gop mot thong bao, khong chong 30 cai
                n_ok = sum(j["status"] == "completed" for j in ended)
                n_bad = sum(j["status"] == "failed" for j in ended)
                parts = [f"{n_ok} thành công"] + ([f"{n_bad} thất bại"] if n_bad else []) + (
                    [f"{len(ended) - n_ok - n_bad} đã huỷ"] if len(ended) - n_ok - n_bad else [])
                title = f"{len(ended)} tác vụ vừa kết thúc"
                text = ", ".join(parts) + (" - xem trang Tác vụ" if n_bad else "")
                toast(f"{title}\n{text}", "err" if n_bad else "ok", 7000, host=self)
                self.notify_tray(title, text, "err" if n_bad else "info")
                ended = []
            for j in ended:
                title = f"{fmt.job_title(j)} - {fmt.JOB_STATUS.get(j['status'], (j['status'],))[0]}"
                text = f"{fmt.job_machine(j)}: {j.get('message') or ''}"[:240]
                toast(f"{title}\n{text}", {"completed": "ok", "failed": "err"}.get(j["status"], "info"), 7000,
                      host=self)
                self.notify_tray(title, text, "err" if j["status"] == "failed" else "info")
        self._job_states = {jid: j["status"] for jid, j in jobs.items()}
        evs = d.get("events") or []
        top = max((e["id"] for e in evs), default=None)
        if not self._first_poll and top and self._last_event_id and top > self._last_event_id:
            for e in sorted((e for e in evs if e["id"] > self._last_event_id), key=lambda e: e["id"]):
                if e.get("level") in ("err", "warn"):
                    self.notify_tray(e.get("title", "Cảnh báo"), (e.get("message") or "")[:240], e["level"])
        if top:
            self._last_event_id = max(top, self._last_event_id or 0)
        self._first_poll = False

    def _set_online(self, ok, why=""):
        if ok == self._online and ok:
            return
        self._online = ok
        col = theme.color("ok" if ok else "err")
        self.conn_icon.setPixmap(icons.pixmap("ok" if ok else "err", col, 14))
        self.conn_text.setText(f"{'Đã' if ok else 'Mất'} kết nối {self.api.host}")  # ly do nam o dai bao phia tren
        self.conn_text.setToolTip(plain_tip(why))
        if ok:
            self.offline.hide()
            page = self.stack.currentWidget()
            if page is not None:
                page.back_online()
        else:
            self.age_text.setText("")
            seen = (f"lần cập nhật cuối {time.strftime('%H:%M:%S', time.localtime(time.time() - (time.monotonic() - self._last_ok)))}"
                    if self._last_ok else "chưa tải được dữ liệu nào")
            self.offline.set("err", "Mất kết nối tới server - dữ liệu bên dưới có thể đã cũ",
                             f"{why.rstrip('. ')} · {seen} · app tự thử lại mỗi {POLL_MS // 1000} giây.")
            self.offline.show()

    def _update_age(self):
        if self._online and self._last_ok:
            s = int(time.monotonic() - self._last_ok)
            self.age_text.setText("Cập nhật vừa xong" if s < 3 else f"Cập nhật {s} giây trước")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        restack_toasts(self)

    # --- phien
    def _on_auth_lost(self):
        if getattr(self, "_relogin", False):
            return
        self._relogin = True
        self._poll_timer.stop()
        from desktop.login import LoginDialog
        dlg = LoginDialog(self, message="Phiên đăng nhập đã hết hạn - đăng nhập lại để tiếp tục.",
                          server=self.api.base, username=self.api.user.get("username"))
        if dlg.exec() and dlg.api:
            # Tai khoan dau tien cua server nao cung mang so 1, nen phai so ca dia chi server
            same = dlg.api.base == self.api.base and dlg.api.user.get("id") == self.api.user.get("id")
            if not same and self.controller:
                self._relogin = False
                self.controller.restart(dlg.api)
                return
            self.api.jar.clear()
            self.api.jar.update(dlg.api.jar)
            self.api.csrf, self.api.session_info = dlg.api.csrf, dlg.api.session_info
            self._relogin = False
            self._poll_timer.start()
            self.refresh_current()
        else:
            self._relogin = False
            self.close()

    def logout(self):
        if not confirm(self, "Đăng xuất", f"Đăng xuất khỏi {self.api.host}?", confirm_label="Đăng xuất"):
            return
        self._poll_timer.stop()
        api = self.api
        tasks.run(api.logout)
        if self.controller:
            self.controller.logout(self)
        else:
            self.close()

    def closeEvent(self, e):
        self._poll_timer.stop()
        for p in self.pages.values():
            p.deactivate()
        if self.tray:
            self.tray.hide()
        super().closeEvent(e)
        if not getattr(self, "_replacing", False):  # nguoi dung dong cua so la thoat app
            from PySide6.QtWidgets import QApplication
            QApplication.quit()
