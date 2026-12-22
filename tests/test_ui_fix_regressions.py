"""Hoi quy cho cac loi tim duoc khi chay test ap luc + soi giao dien (nhanh fix/test-ap-luc-va-ui-ux):
ten may do agent khai thanh HTML / lien ket bam duoc, so lieu rac hien "0,0x" / "None", thong bao chong kin cua so,
bang day cot trang thai ra ngoai / cat tieu de, hop thoai cao hon man hinh laptop, banner do ma tieu de xanh,
lich cua may da go van tao job, dang ky voi du lieu sai kieu, than yeu cau khong lo."""
import gc
import os
import threading
import time
import uuid
import weakref

import pytest
import requests

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QThreadPool, QTimer, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox, QWidget  # noqa: E402

from desktop import fmt, tasks, theme  # noqa: E402
from desktop.api import ApiError  # noqa: E402
from desktop.browse import BrowseDialog  # noqa: E402
from desktop.pages.agents import AddMachineDialog, SysinfoDialog  # noqa: E402
from desktop.pages.backups import RestoreDialog  # noqa: E402
from desktop.picker import RemoteFolderDialog  # noqa: E402
from desktop.widgets import (Banner, Table, Toast, _msgbox, _plain_labels, ask_text, confirm, fit_to_screen,  # noqa: E402
                             label, pill_cell, plain_tip, toast)
from shared import database  # noqa: E402
from tests.agent_helpers import enroll, make_code  # noqa: E402

EVIL = "<a href='https://example.invalid/x'>Bấm để cập nhật</a><b>KE-TOAN</b>"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _spin(app, n=6):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.01)


def _until(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


# --- chu thuan, khong HTML

def test_plain_tip_escapes_only_rich_looking_text(qapp):
    path = "C:\\Users\\Public\\Kế toán\nD:\\Data"
    assert plain_tip(path) == path  # chu thuong giu nguyen (khong boc <p>)
    t = plain_tip(EVIL)
    assert "<a " not in t and "&lt;a href=" in t and "&lt;b&gt;" in t
    assert plain_tip(None) == "" and plain_tip("") == ""


def test_labels_and_message_boxes_show_agent_names_as_text(qapp):
    assert label(EVIL).textFormat() == Qt.PlainText
    assert label("<b>x</b>", rich=True).textFormat() == Qt.RichText  # chi noi dung app tu dung (da escape)
    box = _msgbox(None, "Gỡ máy?", QMessageBox.Warning)
    box.setText(EVIL)
    box.setInformativeText(EVIL)
    _plain_labels(box)
    assert box.textFormat() == Qt.PlainText
    info = [lb for lb in box.findChildren(QLabel) if lb.objectName() == "qt_msgbox_informativelabel"]
    assert info and all(lb.textFormat() == Qt.PlainText and not lb.openExternalLinks() for lb in info)
    box.deleteLater()


# --- so lieu rac

@pytest.mark.parametrize("iso", ["1969-12-31T00:00:00+00:00", "1601-01-01T00:00:00Z", "0001-01-01T00:00:00+07:00",
                                 "3500-01-01T00:00:00+07:00", "9999-12-31T23:59:59-12:00", "2026-02-30T00:00:00", "x", 5])
def test_dates_windows_cannot_convert_do_not_break_the_screens(iso):
    """Ngay sua cua file la do may khac gui: truoc 1970 hoac sau nam 3000 thi Windows bao loi khi doi gio."""
    assert fmt.fmt_date(iso) == iso and fmt.fmt_time(iso) == "–" and fmt.fmt_relative(iso) == "–"


@pytest.mark.parametrize("junk", ["abc", float("inf"), float("-inf"), float("nan"), None, True, [1], {"a": 1}])
def test_number_formats_show_dash_for_junk(junk):
    for f in (fmt.fmt_int, fmt.fmt_bytes, fmt.fmt_duration, fmt.fmt_hours, fmt.fmt_ratio):
        assert f(junk) == "–", (f.__name__, junk)


def test_ratio_without_data_is_dash_not_zero():
    assert fmt.fmt_ratio(0) == "–" and fmt.fmt_ratio(0.0) == "–" and fmt.fmt_ratio(-1) == "–"
    assert fmt.fmt_ratio(2.64) == "2,6×"
    assert fmt.fmt_bytes(2 ** 70).endswith("PB")  # so rat lon: khong loi


def test_job_titles_have_no_empty_quotes():
    for j in ({"type": "net_capture", "params": {}}, {"type": "net_apply", "params": {"profile_name": ""}},
              {"type": "net_apply", "params": {"dry_run": True}}, {"type": "router_backup", "params": {}}):
        t = fmt.job_title(j)
        assert "“”" not in t and not t.endswith(" "), t
    assert fmt.job_title({"type": "net_capture", "params": {"name": "Tầng 1"}}) == "Chụp profile mạng “Tầng 1”"


# --- kich thuoc / bo cuc

def test_windows_and_dialogs_fit_the_work_area(qapp):
    geo = QApplication.primaryScreen().availableGeometry()
    for size, minimum in (((1360, 860), (1100, 680)), ((5000, 4000), None), ((720, 720), None)):
        w = QWidget()
        fit_to_screen(w, *size, minimum=minimum)
        assert w.width() <= geo.width() and w.height() <= geo.height(), (size, w.size(), geo)
        assert w.minimumWidth() <= geo.width() and w.minimumHeight() <= geo.height()
        w.deleteLater()


def _rows(k=0):
    return [(i, [f"Máy kế toán trưởng (tầng 3, phòng 30{i}) - chi nhánh Hà Nội", pill_cell("Trực tuyến", "ok"),
                 pill_cell("Quá hạn", "err"), f"2{k % 2}/11/2026 17:44", "–"]) for i in range(1, 9)]


def _table(narrow):
    t = Table(["Máy", "Trạng thái", "RPO", "Sao lưu thành công gần nhất", "Đang làm"], stretch=3,
              optional=(4,), min_stretch=130)
    t.fill(_rows())
    t.resize(narrow, 320)
    t.show()
    return t


def _layout(t):
    hh = t.horizontalHeader()
    return [0 if hh.isSectionHidden(i) else hh.sectionSize(i) for i in range(t.columnCount())]


def _true_hints(hh):
    """sectionSizeHint bi Qt kep theo maximumSectionSize (tran ma bang tu dat) -> doc khi da go tran."""
    cap = hh.maximumSectionSize()
    hh.setMaximumSectionSize(1048575)
    try:
        return [hh.sectionSizeHint(i) for i in range(hh.count())]
    finally:
        hh.setMaximumSectionSize(cap)


@pytest.mark.parametrize("width", [420, 480, 560, 640, 900])
def test_table_keeps_stretch_header_and_status_columns_visible(qapp, width):
    t = _table(width)
    _spin(qapp)
    hh = t.horizontalHeader()
    shown = [i for i in range(t.columnCount()) if not hh.isSectionHidden(i)]
    assert {1, 2, 3} <= set(shown)  # trang thai / RPO / ngay khong bao gio bi an
    avail, size = t.viewport().width(), _layout(t)
    assert sum(size) <= avail + 1  # khong day cot ra ngoai khung
    head = _true_hints(hh)
    nat = {i: max(head[i], t.sizeHintForColumn(i)) for i in shown if i != 3}
    narrow = [i for i in nat if nat[i] <= 130]
    wide = [i for i in nat if i not in narrow]
    for i in narrow:  # cot hep (trang thai, RPO...) giu du, khong bi cat
        assert size[i] >= nat[i] - 1, (i, size, nat)
    # cot gian du tieu de khi con cho (cot chu dai cat toi 96px); het cho thi lay tron phan con lai
    floor = max([96] + [nat[i] for i in narrow])
    room = avail - sum(nat[i] for i in narrow) - floor * len(wide)
    assert size[3] >= min(head[3], room) - len(wide) - 1, (size, head[3], room)
    # tinh lai (doi kich thuoc roi tra ve, du lieu lam moi) ra dung bo cuc cu - truoc day tran / goi y kep nhau
    t.resize(width + 37, 320)
    _spin(qapp)
    t.resize(width, 320)
    t.fill(_rows(1))
    _spin(qapp)
    assert _layout(t) == size
    t.deleteLater()


def test_table_optional_column_does_not_flicker_on_refresh(qapp):
    """Truoc day cot phu dang an do ra tieu de rong 0 -> lan lam moi sau tuong 'vua' -> hien -> chat -> an...: o mot
    khoang be rong (Tong quan tren laptop), moi lan du lieu doi cot 'Đang làm' bat / tat, tieu de cot gian bi cat."""
    t = _table(600)
    try:
        for width in range(600, 1400, 20):
            t.resize(width, 320)
            _spin(qapp, 3)
            seen = set()
            for k in range(4):
                t.fill(_rows(k))
                _spin(qapp, 3)
                seen.add(tuple(_layout(t)))
            assert len(seen) == 1, (width, seen)
    finally:
        t.deleteLater()


def test_banner_title_colour_follows_its_kind(qapp):
    old_sheet, old_pal = qapp.styleSheet(), qapp.palette()
    try:
        theme.apply(qapp, "light")
        b = Banner()
        b.set("info", "Đang tải")
        b.show()
        _spin(qapp)
        b.set("err", "Chưa an toàn - bản sao lưu đã quá hạn")
        _spin(qapp)
        got = b.title.palette().color(b.title.foregroundRole())
        assert got == QColor(theme.color("err")), (got.name(), theme.color("err"))
        b.deleteLater()
    finally:
        qapp.setStyleSheet(old_sheet)
        qapp.setPalette(old_pal)


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("danger, colour", [(True, "badge"), (False, "primary")])
def test_confirm_button_is_painted_in_its_colour(qapp, mode, danger, colour):
    """Nut "Gỡ máy" / "Khôi phục" cua hop xac nhan tung trang nhu nut Huy: thuoc tinh dat sau khi Qt da ve kieu."""
    old_sheet, old_pal, seen = qapp.styleSheet(), qapp.palette(), {}

    def look():
        box = QApplication.activeModalWidget()
        for b in box.buttons():
            im = b.grab().toImage()
            seen[b.text()] = im.pixelColor(im.width() // 2, 4).name()
        box.reject()
    try:
        theme.apply(qapp, mode)
        QTimer.singleShot(100, look)
        assert confirm(None, "Gỡ máy", "Gỡ máy khỏi hệ thống?", ["Khoá bị thu hồi"], "Gỡ máy", danger=danger) is False
        assert seen == {"Gỡ máy": theme.color(colour), "Huỷ": theme.color("surface")}
    finally:
        theme.apply(qapp, "light")
        qapp.setStyleSheet(old_sheet)
        qapp.setPalette(old_pal)


def test_enroll_config_keeps_the_server_address_when_the_address_box_is_empty(qapp):
    """Lan tai dia chi dau bi loi (server ban) roi tao ma thanh cong: cau hinh tung ra "SERVER_URL=" rong -> agent khong
    biet noi vao dau."""
    class Api:
        is_admin = True

        def get(self, *_a, **_k):
            raise ApiError(503, "Server đang bận", "busy")

        def post(self, _path, body):
            assert not body["server_url"]
            return {"code": "MA-1", "server_url": "http://may-chu:5000", "token": {"id": 1, "max_uses": 1},
                    "config_text": "SERVER_URL=http://may-chu:5000\nENROLL_CODE=MA-1\n"}
    d = AddMachineDialog(None, Api(), [])
    try:
        assert _until(lambda: "✗" in d.live.text())
        d.gen_btn.click()
        assert _until(lambda: d.created)
        for _ in range(2):  # lan sau: nguoi dung go dia chi khac roi xoa trong o
            assert "SERVER_URL=http://may-chu:5000" in d.cfg.toPlainText() and "-ServerUrl http://may-chu:5000 " in d.cmd.text()
            assert not d.save_addr.isEnabled()  # luu o trong = xoa dia chi mac dinh cua moi may
            d.addr.setEditText("http://khac:5000")
            assert "SERVER_URL=http://khac:5000" in d.cfg.toPlainText() and d.save_addr.isEnabled()
            d.addr.setEditText("")
    finally:
        d.done(0)
        d.deleteLater()


def test_add_machine_does_not_call_old_machines_new(qapp):
    """Mo "Thêm máy" khi danh sach may chua tai xong (hoac tai loi): tung bao moi may cu la "Máy mới đã kết nối"."""
    answers = [ApiError(503, "bận", "busy"), ["CU-1", "CU-2"], ["CU-1", "CU-2"], ["CU-1", "CU-2", "MOI"]]
    asked = []

    class Api:
        is_admin = False

        def get(self, path, **_k):
            if path != "/api/ui/agents":
                return {}
            asked.append(path)
            a = answers[min(len(asked), len(answers)) - 1]
            if isinstance(a, Exception):
                raise a
            return {"agents": [{"id": n, "name": n} for n in a]}
    d = AddMachineDialog(None, Api(), [])
    d._watch.stop()  # nhip 3 giay: goi tay cho nhanh
    try:
        for n in range(1, 4):
            assert _until(lambda: len(asked) == n and not QThreadPool.globalInstance().activeThreadCount())
            _spin(qapp)
            assert "Máy mới" not in d.live.text()
            d._check_new()
        assert _until(lambda: "Máy mới đã kết nối: MOI" in d.live.text())
    finally:
        d.done(0)
        d.deleteLater()


class _Junk:
    """Vat de theo doi: con ai giu no khong."""


def test_background_calls_and_closed_dialogs_leave_nothing_in_memory(qapp):
    """App mo nhieu ngay, tu hoi server vai giay mot lan: moi lan goi tung de lai ham nhan ket qua va moi thu no cam; moi
    hop thoai da dong nam lai toi khi tat app (mo hop chon thu muc 40 lan = 187 MB)."""
    class Api:
        is_admin = True

        def get(self, path, *_a, **_k):
            if "fs/list" in path:
                return {"current": "D:\\", "parent": "", "folders": [{"name": "a", "path": "D:\\a"}] * 30, "files": []}
            return {}
    held, done = [], []
    for ok in (True, False) * 10:
        x = _Junk()
        held.append(weakref.ref(x))
        tasks.run((lambda: 1) if ok else (lambda: 1 / 0), lambda _r, x=x: done.append(x and 1), lambda _e, x=x: done.append(x and 1))
    x = None
    page, api = QWidget(), Api()
    a = {"id": 1, "name": "KETOAN-01", "online": True, "connected": True}
    b = {"id": 5, "kind": "v2", "agent_id": 1, "files": 9, "components": ["files"]}
    for make in (lambda: RemoteFolderDialog(page, api, 1, "A"), lambda: BrowseDialog(page, api, b, [a]),
                 lambda: RestoreDialog(page, api, b, [a]), lambda: AddMachineDialog(page, api, [1]),
                 lambda: SysinfoDialog(page, api, a)):
        d = make()
        held.append(weakref.ref(d))
        QTimer.singleShot(30, d.reject)
        d.exec()
        d = None
    QTimer.singleShot(30, lambda: QApplication.activeModalWidget().accept())
    assert ask_text(page, "Tiêu đề", "Câu hỏi", "chữ") == "chữ"  # doc duoc ket qua truoc khi hop bi huy
    assert _until(lambda: len(done) == 20) and QThreadPool.globalInstance().waitForDone(10000)
    _spin(qapp)
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()
    assert not page.findChildren(QDialog)
    assert [r() for r in held if r() is not None] == []


def test_dialog_stays_open_while_its_request_is_on_the_way(qapp):
    """Bam Khôi phục roi Huỷ / Esc / X trong luc dang gui: hop tung dong nhu da huy, trong khi server van tao tac vu ghi de
    du lieu. Nut gui thu hai (Chạy thử) cung khong duoc gui chen vao."""
    sent, go = [], threading.Event()

    class Api:
        def post(self, _path, body):
            sent.append(body["dry_run"])
            if len(sent) == 1:
                raise ApiError(503, "Server đang bận", "busy")
            go.wait(10)
            return {"job": {"id": 7}}
    a = {"id": 1, "name": "KETOAN-01", "online": True, "connected": True}
    page = QWidget()
    d = RestoreDialog(page, Api(), {"id": 5, "kind": "v2", "agent_id": 1, "files": 9, "components": ["files"]}, [a])
    d.target.setText("D:\\Ra")
    d.show()
    try:
        d.ok.click()
        assert _until(lambda: sent and d.ok.isEnabled()) and d.isVisible()  # loi: giu nguyen de sua / bam lai
        d.ok.click()
        assert _until(lambda: len(sent) == 2)
        d.dry.click()
        for leave in (d.reject, d.close, lambda: QTest.keyClick(d, Qt.Key_Escape)):
            leave()
            assert d.isVisible() and not d.ok.isEnabled()
        go.set()
        assert _until(lambda: not d.isVisible())
        assert d.result() == QDialog.Accepted and d.job == {"id": 7} and sent == [False, False]
    finally:
        go.set()
        d.done(0)


def test_dialogs_that_wait_for_a_machine_look_right_when_it_fails(qapp):
    """Luc may tram bao loi: ten may va thong bao nam tren cung (tung troi giua khoang trong), khong con nut "Tải thêm"."""
    class Api:
        def get(self, *_a, **_k):
            raise ApiError(502, "Máy trả lời không đúng định dạng", "agent_error")
    a = {"id": 1, "name": "KETOAN-01", "online": True, "connected": True}
    info = SysinfoDialog(None, Api(), a)
    files = BrowseDialog(None, Api(), {"id": 5, "kind": "v2", "agent_id": 1, "files": 9}, [a])
    try:
        for d in (info, files):
            d.show()
        assert _until(lambda: "✗" in info.state.text() and "không đúng" in files.tree.topLevelItem(0).text(0))
        assert info.state.geometry().bottom() < 120 and files.more_btn.isHidden()
    finally:
        for d in (info, files):
            d.done(0)
            d.deleteLater()


# --- chay voi server that

@pytest.fixture()
def win(env):
    app = QApplication.instance() or QApplication([])
    app.setOrganizationName("BackupSystemTest")
    app.setApplicationName("Backup Console Test")
    app.setQuitOnLastWindowClosed(False)
    from desktop.api import Api
    from desktop.mainwindow import MainWindow
    api = Api(env.url)
    api.login("admin", "admin-pass-123")
    w = MainWindow(api)
    w._replacing = True
    w.resize(1280, 800)
    w.show()
    yield w
    for t in w.findChildren(QTimer):
        t.stop()
    w.close()
    QThreadPool.globalInstance().waitForDone(15000)
    QApplication.processEvents()
    w.deleteLater()


def _toasts(w):
    return [c for c in w.children() if isinstance(c, Toast) and c.isVisible()]


def test_same_toast_is_not_stacked_and_count_is_capped(env, win):
    for _ in range(6):
        toast("Không tải được dữ liệu: mất kết nối", "err")
    QApplication.processEvents()
    assert len([t for t in _toasts(win) if t.message.startswith("Không tải được")]) == 1
    for i in range(12):
        toast(f"Sao lưu xong #{i}", "ok")
        QApplication.processEvents()
    assert _until(lambda: len(_toasts(win)) <= Toast.MAX_VISIBLE, 3)


def test_toast_is_fully_opaque_until_it_fades_out(env, win):
    toast("Đã tạo tác vụ sao lưu #221 cho GIAMDOC", "ok")
    QApplication.processEvents()
    t = next(t for t in _toasts(win) if t.message.startswith("Đã tạo tác vụ"))
    assert t.eff.opacity() == 1.0  # truoc day 0,7 (mac dinh cua QGraphicsOpacityEffect)


def test_offline_strip_shows_and_hides(env, win):
    win._set_online(False, "Không kết nối được server 127.0.0.1:1. Kiểm tra mạng.")
    assert win.offline.isVisible()
    assert ". ·" not in win.offline.text.text()  # khong lap dau cham truoc dau ngan cach
    win._set_online(True)
    assert not win.offline.isVisible()


def test_overview_shows_empty_state_when_there_are_no_events(env, win):
    ov = win.pages["overview"]
    win.navigate("overview")
    assert not database.list_events(env.admin["id"], limit=5)  # CSDL test moi: chua co su kien
    assert _until(lambda: ov.events_empty.isVisible())
    assert not ov.events.isVisible()


def test_backup_page_preselects_a_specific_machine(env, win):
    enroll(env.url, env.admin, "PC-A")
    enroll(env.url, env.admin, "PC-B")
    win.navigate("backup")
    page = win.pages["backup"]
    assert _until(lambda: page.agent.count() >= 3)
    assert page.agent.currentData() is not None, page.agent.currentText()  # khong mac dinh "May bat ky"


def test_failed_backup_detail_says_why_restore_is_off(env, win):
    uid = env.admin["id"]
    _h, aid = enroll(env.url, env.admin, "PC-LOI")
    bid = database.create_backup_record(uid, f"v2-{1:064x}", ["D:\\Data"], "selected")
    database.update_backup(bid, status="failed", host="PC-LOI", agent_id=aid)
    win.navigate("backups", select=bid)
    page = win.pages["backups"]
    assert _until(lambda: page.table.selected_id() == bid)

    def texts():  # nhan moi them vao panel dang hien chi hien sau 1 vong su kien
        return [lb.text() for lb in page.findChildren(QLabel) if lb.isVisible()]
    assert _until(lambda: any("không dùng để khôi phục" in t for t in texts())), texts()
    assert "Lỗi" in texts()  # trang thai hien ngay o panel chi tiet


def test_schedule_of_removed_machine_is_labelled_and_refused(env, win):
    from server import scheduler
    uid = env.admin["id"]
    _h, gone = enroll(env.url, env.admin, "PC-DA-GO")
    enroll(env.url, env.admin, "PC-CON-LAI")
    sid = scheduler.create_schedule(uid, "Lịch cũ", "daily", 24, "02:00", 0, ["D:\\Data"], ["files"], agent_id=gone)
    database.delete_agent(gone)
    win.navigate("schedules")
    page = win.pages["schedules"]
    assert _until(lambda: page.table.rowCount() >= 1)
    cells = [page.table.item(r, 1).text() for r in range(page.table.rowCount()) if page.table.item(r, 1)]
    assert any(c.startswith("Máy đã gỡ") for c in cells), cells
    s = requests.Session()
    login = s.post(f"{env.url}/api/ui/login", json={"username": "admin", "password": "admin-pass-123"}, timeout=10)
    s.headers["X-CSRF-Token"] = login.json()["csrf"]
    r = s.post(f"{env.url}/api/ui/schedules/{sid}/run", json={}, timeout=10)
    assert r.status_code == 409 and r.json()["error"] == "agent_gone"


# --- server: du lieu vao

def test_enroll_sanitizes_info_and_hostname(env):
    code = make_code(env.admin, uses=2)
    r = requests.post(f"{env.url}/api/agents/enroll", headers={"X-Enroll-Token": code},
                      json={"agent_uid": str(uuid.uuid4()), "hostname": "PC\n01\u202eexe.txt\x00",
                            "engine": ["v2"], "os": {"x": 1}, "elevated": "yes"}, timeout=10)
    assert r.status_code == 201, r.text
    a = database.get_agent(r.json()["agent_id"])
    assert a["hostname"] == "PC 01 exe.txt"
    assert not a.get("info") or a["info"] in ("{}", "null")


def test_oversized_json_is_refused_before_parsing(env):
    big = b'{"x": "' + b"a" * (2 * 1024 ** 2) + b'"}'
    for path in ("/api/agents/enroll", "/api/ui/login", "/api/notify"):
        r = requests.post(env.url + path, data=big, headers={"Content-Type": "application/json"}, timeout=30)
        assert r.status_code == 413 and r.json()["error"] == "too_large", (path, r.status_code)
    ok = requests.post(f"{env.url}/api/ui/login", json={"username": "admin", "password": "admin-pass-123"},
                       timeout=10)
    assert ok.status_code == 200


# --- app tro nham dia chi

@pytest.fixture()
def html_site():
    """1 web KHAC (dang nhap Wi-Fi / trang quan tri router): moi yeu cau tra 200 + HTML."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def _page(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(n)
            body = b"<!doctype html><html><body><h1>Wi-Fi login</h1></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = _page

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_app_refuses_a_web_page_that_is_not_the_backup_server(html_site):
    from desktop.api import Api, ApiError
    api = Api(html_site)
    for call in (lambda: api.login("admin", "x"), api.ping, lambda: api.get("/api/ui/overview")):
        with pytest.raises(ApiError) as ei:
            call()
        assert ei.value.status == 0 and ei.value.code == "not_api"
        assert "không phải server sao lưu" in str(ei.value) or "không trả lời như server" in str(ei.value)
    assert api.csrf == ""  # khong coi la da dang nhap


def test_restore_and_browse_dialogs_name_the_machine_like_the_table(env, win):
    """Truoc day hop thoai Khoi phuc / Xem file ghi hostname luc sao luu (KETOAN-01) trong khi bang va panel chi tiet
    ghi ten hien thi -> nguoi dung thay 2 ten khac nhau cho cung 1 may."""
    from desktop.browse import BrowseDialog
    from desktop.pages.backups import RestoreDialog
    uid = env.admin["id"]
    _h, aid = enroll(env.url, env.admin, "KETOAN-01")
    database.update_agent(aid, display_name="Kế toán trưởng")
    bid = database.create_backup_record(uid, f"v2-{2:064x}", ["D:\\Data"], "selected")
    database.update_backup(bid, status="completed", host="KETOAN-01", agent_id=aid)
    win.navigate("backups", select=bid)
    page = win.pages["backups"]
    assert _until(lambda: page.table.selected_id() == bid and any(a["id"] == aid for a in page.agents))
    b = page._current()
    assert b["kind"] == "v2", b
    for dlg in (RestoreDialog(page, page.api, b, page.agents), BrowseDialog(page, page.api, b, page.agents)):
        subs = [lb.text() for lb in dlg.findChildren(QLabel) if lb.text().startswith(f"Bản #{bid} ·")]
        assert subs and "máy Kế toán trưởng ·" in subs[0] and "KETOAN-01" not in subs[0], subs
        dlg.deleteLater()
    assert fmt.backup_machine({"agent_id": 999, "host": "PC-DA-GO"}, page.agents) == "PC-DA-GO"  # may da go


@pytest.mark.parametrize("n, out", [(0, "0 B"), (1023, "1.023 B"), (1024, "1,0 KB"), (2631, "2,6 KB"),
                                    (78 * 1024 ** 2, "78,0 MB"), (int(6.8 * 1024 ** 3), "6,8 GB"),
                                    (722 * 1024 ** 3, "722 GB"), (None, "?"), (float("nan"), "?"), ("x", "?")])
def test_server_and_agent_messages_pick_a_readable_size_unit(n, out):
    from shared.text import vn_bytes
    assert vn_bytes(n) == out


# --- vong 4: Tong quan khong cho kho, ten sap nhu nguoi doc
def test_names_sort_like_a_person_reads_them():
    from shared.text import natural
    names = ["Tầng 10", "tầng 2", "Tầng 1", "Đà Nẵng", "Da Lat", "Zeta", "Ánh sáng", "x" + "9" * 5000]
    got = sorted(names, key=lambda s: (natural(s), s))
    assert got == ["Ánh sáng", "Da Lat", "Đà Nẵng", "Tầng 1", "tầng 2", "Tầng 10", "x" + "9" * 5000, "Zeta"]


def test_network_profiles_and_routers_are_listed_in_natural_order(env):
    from server import netstore
    uid = env.admin["id"]
    state = {"components": ["ipv4"], "adapters": [{"name": "Ethernet0", "ipv4": {"ip": "10.0.0.2", "prefix": 24}}]}
    names = ["Tầng 10", "Tầng 2", "Đà Nẵng", "Tầng 1", "Ánh sáng", "Da Lat"]
    want = ["Ánh sáng", "Da Lat", "Đà Nẵng", "Tầng 1", "Tầng 2", "Tầng 10"]
    for n in names:
        netstore.save_profile(uid, n, state, "manual", rename=False)
        netstore.create_router(uid, {"name": n, "host": "10.0.0.1", "port": 22, "username": "admin",
                                     "password": "x"}, "test-secret")
    assert [p["name"] for p in netstore.list_profiles(uid)] == want
    assert [r["name"] for r, _last in netstore.list_routers(uid)] == want


def test_backup_page_lists_machines_in_natural_order(env, win):
    for n in ("PC-2", "PC-10", "PC-1"):
        enroll(env.url, env.admin, n)
    win.navigate("backup")
    page = win.pages["backup"]
    assert _until(lambda: page.agent.count() >= 4)
    by_id = {a["id"]: a["name"] for a in page.agents}
    assert [by_id[page.agent.itemData(i)] for i in range(1, page.agent.count())] == ["PC-1", "PC-2", "PC-10"]


def test_overview_and_kho_page_say_checking_then_show_the_result(env, win, monkeypatch):
    from server import monitor
    state = {"kho": {"source": "url", "where": "http://100.64.0.9:8800", "checking": True}}
    monkeypatch.setattr(monitor, "kho_stats", lambda force=False: state["kho"])
    ov = win.pages["overview"]
    win.navigate("overview")
    win.poll()
    assert _until(lambda: ov.t_kho.sub.text() == "Đang kiểm tra kho…"), ov.t_kho.sub.text()
    assert not ov.t_kho.badge.isVisible()
    win.navigate("kho")
    kp = win.pages["kho"]
    assert _until(lambda: kp.t_state.value.text() == "Đang kiểm tra"), kp.t_state.value.text()
    assert kp._recheck.isActive() and "100.64.0.9" in kp.t_state.sub.text()
    state["kho"] = {"source": "url", "where": "http://100.64.0.9:8800", "reachable": False,
                    "error": "Kho không trả lời kịp (quá 2 giây)", "detail": "ConnectTimeout"}
    assert _until(lambda: kp.t_state.value.text() == "Lỗi", timeout=5)  # hoi lai sau 1,5 giay, khong doi 30 giay
    assert "ConnectTimeout" in kp.t_state.toolTip()
    state["kho"] = {"source": "url", "where": "http://100.64.0.9:8800", "reachable": True, "initialized": True,
                    "packs": 3, "keys": 1, "snapshots": 2, "bytes_on_disk": 4096}
    kp.refresh(force=True)
    assert _until(lambda: kp.t_state.value.text() == "Hoạt động")
    assert kp.t_state.toolTip() == ""  # khong con loi cu khi re chuot


def test_kho_page_note_uses_the_server_cache_time(env, win):
    """Truoc day ghi cung "luu dem 30 giay" trong khi server luu so lieu kho 20 giay."""
    from server import monitor
    win.navigate("kho")
    kp = win.pages["kho"]
    assert _until(lambda: "lưu đệm" in kp.disk_text.text())
    assert f"lưu đệm {monitor.KHO_TTL} giây, bấm Làm mới để đọc ngay." in kp.disk_text.text(), kp.disk_text.text()
