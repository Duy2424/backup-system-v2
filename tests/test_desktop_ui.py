"""Giao dien nhu nguoi dung thay: cua so nho, giao dien toi, mat mang, tai khoan moi, phim Enter, hop thoai."""
import errno
import os
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QDialog, QLabel,  # noqa: E402
                               QLineEdit, QMessageBox, QPushButton, QRadioButton, QScrollArea, QTabWidget, QVBoxLayout,
                               QWidget)

from desktop import fmt, theme  # noqa: E402
from desktop.api import ApiError  # noqa: E402
from desktop.widgets import EmptyState, ListDetail, Table, Toast, label, toast  # noqa: E402
from shared import database  # noqa: E402
from tests.agent_helpers import enroll  # noqa: E402
from tests.test_desktop_navigation import _until, win  # noqa: E402,F401  (fixture)

SMALL = (1100, 649)  # man hinh 1366x768, hoac laptop de zoom 150%, tru thanh tac vu va tieu de cua so


@pytest.fixture()
def look():
    """Mac dung giao dien cua app (QSS): khong co thi kich thuoc o nhap, nut, bang khac han app that."""
    app = QApplication.instance() or QApplication([])
    theme.apply(app, "light")
    yield lambda name: theme.apply(app, name)
    theme.apply(app, "light")


def _open(w, key, **kw):
    w.navigate(key, **kw)
    page = w.pages[key]
    assert _until(lambda: not page._inflight)
    QApplication.processEvents()
    return page


def _machines(env, n=6):
    """May co ten dai nhu that, moi may 1 ban sao luu va 1 tac vu."""
    uid = env.admin["id"]
    for i in range(n):
        _h, aid = enroll(env.url, env.admin, f"PC-{i:02d}")
        database.update_agent(aid, display_name=f"Máy chủ file phòng thiết kế tầng {i} (toà nhà B)")
        bid = database.create_backup_record(uid, f"v2-{i:064x}", [f"D:\\Data{i}"], "selected")
        database.update_backup(bid, status="completed", host=f"PC-{i:02d}", agent_id=aid)
        jid = database.create_job(uid, "backup", {"components": ["files"], "paths": [f"D:\\Data{i}"]}, agent_id=aid)
        database.update_job(jid, status="completed", backup_id=bid, claimed_by=aid,
                            message=f"Sao lưu v2 xong: 142.880 file, mẩu mới {i}/9.812, đã gửi 1,2 GB lên kho")


# --- cua so nho
def test_nothing_is_squashed_or_cut_off_in_a_small_window(env, look, win):  # noqa: F811
    """Tung trang o cua so nho: o nhap / nut du chieu cao, khong phai keo ngang, du 11 muc menu va nut Dang xuat."""
    _machines(env)
    win.resize(*SMALL)
    bad = []
    for key in win.buttons:
        page = _open(win, key)
        tabs = page.findChild(QTabWidget)
        for i in range(tabs.count() if tabs else 1):
            if tabs:
                tabs.setCurrentIndex(i)
            QTest.qWait(30)
            where = f"{key}/{tabs.tabText(i)}" if tabs else key
            for cls in (QLineEdit, QPushButton, QComboBox):
                for w in page.findChildren(cls):
                    if w.isVisible() and not isinstance(w.parent(), (QComboBox, QAbstractSpinBox)) \
                            and w.height() < w.sizeHint().height() - 1:
                        bad.append(f"{where}: {cls.__name__} cao {w.height()}, cần {w.sizeHint().height()}")
            for a in page.findChildren(QScrollArea):
                if a.isVisible() and a.horizontalScrollBar().maximum() > 0:
                    bad.append(f"{where}: phải kéo ngang thêm {a.horizontalScrollBar().maximum()} px")
    assert not bad, bad
    for key, b in win.buttons.items():
        assert b.visibleRegion().boundingRect().height() == b.height(), f"mục menu {key} bị khuất"
    out = next(b for b in win.findChildren(QPushButton) if b.text() == "Đăng xuất")
    assert out.visibleRegion().boundingRect().size() == out.size()


@pytest.mark.parametrize("key,name_col,must_show", [("agents", 0, (1,)), ("jobs", 2, (3,)), ("backups", 2, (1,))])
def test_list_stays_readable_in_a_small_window(env, look, win, key, name_col, must_show):  # noqa: F811
    """Ten may truoc day con "Máy…" vi moi cot bi cat chung mot muc; trang thai / thoi gian thi luon phai hien du."""
    _machines(env)
    win.resize(*SMALL)
    t = _open(win, key).findChild(Table)
    assert _until(lambda: t.rowCount() == 6)
    QTest.qWait(60)
    hh = t.horizontalHeader()
    assert not hh.isSectionHidden(name_col) and hh.sectionSize(name_col) >= Table.SHORTEST
    for i in must_show:
        assert not hh.isSectionHidden(i) and hh.sectionSize(i) >= t.sizeHintForColumn(i)
    shown = sum(hh.sectionSize(i) for i in range(t.columnCount()) if not hh.isSectionHidden(i))
    assert shown <= t.viewport().width(), "cột cuối bị đẩy ra ngoài bảng"


def test_detail_panel_shrinks_first_and_keeps_the_width_the_user_dragged(look):
    split = ListDetail(QLabel("danh sách"))
    split.show()
    split.resize(800, 400)
    QApplication.processEvents()
    assert split.sizes()[1] == split.widget(1).minimumWidth()  # hep: the chi tiet ve muc nho nhat
    split.resize(1300, 400)
    QApplication.processEvents()
    assert split.sizes()[1] == ListDetail.BEST
    split.setSizes([1300 - 440, 440])
    split.splitterMoved.emit(860, 1)  # nguoi dung keo vach chia
    split.resize(1500, 400)
    QApplication.processEvents()
    assert split.sizes()[1] >= 440
    split.close()


def test_empty_message_is_never_clipped(look):
    e = EmptyState("network", "Chưa có profile mạng",
                   "Chụp cấu hình mạng chuẩn của một máy để áp lại khi máy bị đổi cấu hình hoặc thay máy.")
    e.show()
    for width in range(260, 900, 40):
        e.resize(width, 320)
        QApplication.processEvents()
        assert e.text.height() >= e.text.heightForWidth(e.text.width()), f"rộng {width}: mất dòng cuối"
    e.show_for(filtered=True)
    assert e.title.text() == "Không có mục nào khớp bộ lọc" and not e.text.isVisible()
    e.show_for(filtered=False)
    assert e.title.text() == "Chưa có profile mạng" and e.text.isVisible()
    e.close()


def test_revoke_button_fits_its_row(env, look, win):  # noqa: F811
    from desktop.pages.agents import AddMachineDialog
    dlg = AddMachineDialog(win, win.api, [])
    try:
        dlg._create()
        dlg.show()
        assert _until(lambda: dlg.codes.rowCount() == 1)
        b = next(b for b in dlg.codes.findChildren(QPushButton) if b.text() == "Thu hồi")
        QTest.qWait(30)
        assert b.height() >= b.sizeHint().height()
        assert b.height() <= dlg.codes.rowHeight(0) - 8, "nút chạm mép dòng: viền bị cắt"
    finally:
        dlg._watch.stop()
        dlg.reject()


# --- giao dien toi
def _contrast(a, b):
    def lum(c):
        r, g, b_ = (x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4
                    for x in (c.redF(), c.greenF(), c.blueF()))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("name", ["light", "dark"])
@pytest.mark.parametrize("cls", [QCheckBox, QRadioButton])
def test_unticked_box_can_be_seen(look, name, cls):
    """Giao dien toi: Qt ve vien o danh dau toi hon ca nen -> nhu khong co o nao. Vien can tuong phan it nhat 3:1."""
    look(name)
    holder = QWidget()
    holder.setObjectName("content")
    lay = QVBoxLayout(holder)
    lay.addWidget(cls())
    holder.resize(80, 60)
    holder.show()
    QApplication.processEvents()
    img = holder.grab().toImage()
    back = img.pixelColor(2, 2)
    best = max(_contrast(img.pixelColor(x, y), back) for x in range(img.width()) for y in range(img.height()))
    holder.close()
    assert best >= 3, f"tương phản cao nhất chỉ {best:.2f}"


# --- mat mang
def test_page_opened_while_offline_fills_itself_when_the_network_is_back(env, win, monkeypatch):  # noqa: F811
    """Trang Sao luu ngay khong tu lam moi: mo luc mat mang thi truoc day o chon may trong mai, bam sao luu la giao
    viec cho "may bat ky"."""
    enroll(env.url, env.admin, "PC-A")
    settings = _open(win, "settings")
    real, down = win.api.get, [True]

    def get(*a, **k):
        if down[0]:
            raise ApiError(0, "Không kết nối được server")
        return real(*a, **k)
    monkeypatch.setattr(win.api, "get", get)
    win.poll()
    assert _until(win.offline.isVisible)
    page = _open(win, "backup")
    page.sources.addItem("D:\\Data")
    page._preset(["files"])
    assert page.agent.count() == 0 and not page.go.isEnabled()
    down[0] = False
    win.poll()
    assert _until(lambda: page.agent.count() == 1)
    assert page.go.isEnabled() and not win.offline.isVisible()

    # trang da tai xong tu truoc thi khong tai lai: chu dang go do khong bi xoa
    win.navigate("settings")
    assert _until(lambda: not settings._inflight)
    settings.tg_chat.setText("-100123")
    down[0] = True
    win.poll()
    assert _until(win.offline.isVisible)
    down[0] = False
    win.poll()
    assert _until(lambda: not win.offline.isVisible())
    QTest.qWait(300)
    assert settings.tg_chat.text() == "-100123"


# --- tai khoan moi, chua co may nao
def test_new_account_cannot_send_work_to_nobody(env, win):  # noqa: F811
    """Chua co may tram nao: viec giao di se nam cho mai -> khoa nut, noi ro ly do."""
    pages = {"backup": ("go",), "kho": ("b_verify", "b_check", "b_full"), "network": ("b_capture",)}
    for key, names in pages.items():
        page = _open(win, key)
        if key == "backup":
            page.sources.addItem("D:\\Data")
            page._preset(["files"])
            assert page.agent.currentText() == "Chưa có máy trạm nào"
        assert not any(getattr(page, n).isEnabled() for n in names), key
    assert "Thêm máy trạm trước" in win.pages["network"].pempty.text.text()
    enroll(env.url, env.admin, "PC-A")
    for key, names in pages.items():
        page = _open(win, key)
        assert _until(lambda: all(getattr(page, n).isEnabled() for n in names)), key


def test_new_account_overview_does_not_repeat_itself(env, win, monkeypatch):  # noqa: F811
    from server import monitor
    monkeypatch.setattr(monitor, "kho_stats", lambda force=False: {"reachable": True, "snapshots": 0, "bytes_on_disk": 0})
    ov = win.pages["overview"]
    win.poll()
    assert _until(lambda: ov.t_kho.sub.text() == "snapshot · 0 B trên đĩa"), ov.t_kho.sub.text()
    assert ov.t_backups.sub.text() == "Chưa có bản hoàn tất nào"


# --- hop thoai
@pytest.mark.parametrize("which,field,press", [("router", "host", ["Lưu"]), ("user", "name", ["Lưu"]),
                                               ("capture", "name", ["Chụp"]), ("schedule", "name", ["Tạo lịch"]),
                                               ("restore", "target", ["Khôi phục"]), ("machine", "addr", [])])
def test_enter_in_a_field_presses_the_main_button(env, win, monkeypatch, which, field, press):  # noqa: F811
    """Qt coi moi nut trong hop thoai la nut mac dinh: go Enter trong o nhap truoc day bam nham "Huỷ", "Chọn…"."""
    from desktop.pages.agents import AddMachineDialog
    from desktop.pages.backups import RestoreDialog
    from desktop.pages.network import CaptureDialog, RouterDialog
    from desktop.pages.schedules import ScheduleDialog
    from desktop.pages.settings import UserDialog
    enroll(env.url, env.admin, "PC-A")
    agents = win.api.get("/api/ui/agents")["agents"]
    copy = {"id": 1, "agent_id": agents[0]["id"], "components": ["files"], "host": "PC-A"}
    dlg = {"router": lambda: RouterDialog(win, win.api), "user": lambda: UserDialog(win, win.api),
           "capture": lambda: CaptureDialog(win, win.api, agents, ["ipv4"]),
           "schedule": lambda: ScheduleDialog(win, win.api, agents),
           "restore": lambda: RestoreDialog(win, win.api, copy, agents),
           "machine": lambda: AddMachineDialog(win, win.api, [])}[which]()
    real, hit = win.api.request, []

    def request(method, path, **kw):
        if method != "GET":
            raise ApiError(400, "thử")
        return real(method, path, **kw)
    monkeypatch.setattr(win.api, "request", request)
    for b in dlg.findChildren(QPushButton):
        b.clicked.connect(lambda _c=False, b=b: hit.append(b.property("_label") or b.text()))
    dlg.show()
    box = getattr(dlg, field)
    box = box if isinstance(box, QLineEdit) else box.lineEdit()
    box.setFocus()
    box.setText("abc")
    QTest.keyClick(box, Qt.Key_Return)
    assert hit == press
    if which == "machine":
        dlg._watch.stop()
    QTest.qWait(100)
    dlg.reject()


def test_enter_on_the_login_form_moves_to_the_empty_field_first(env, look, monkeypatch):
    from desktop.login import LoginDialog
    dlg = LoginDialog(server=env.url, username="")
    sent = []
    monkeypatch.setattr(dlg, "_submit", lambda: sent.append(1))
    dlg.user.setText("")
    dlg.show()
    dlg.activateWindow()
    dlg.server.setFocus()
    QTest.keyClick(dlg.server.lineEdit(), Qt.Key_Return)
    assert not sent and dlg.focusWidget() is dlg.user  # truoc day Enter o o Server khong lam gi
    dlg.user.setText("admin")
    QTest.keyClick(dlg.user, Qt.Key_Return)
    assert not sent and dlg.focusWidget() is dlg.pw and not dlg.err.isVisible()
    dlg.pw.setText("abc")
    QTest.keyClick(dlg.pw, Qt.Key_Return)
    assert sent == [1]
    dlg.reject()


def test_message_appears_in_the_open_dialog(env, win):  # noqa: F811
    """Thong bao loi tung hien o cua so chinh, nam duoi hop thoai: bam nut ma nhu khong co gi xay ra."""
    dlg = QDialog(win)
    dlg.resize(500, 400)
    dlg.setModal(True)
    dlg.show()
    QApplication.processEvents()
    toast("Hãy đặt tên cho lịch", "err")
    shown = [t for t in dlg.findChildren(Toast) if t.isVisible()]
    assert len(shown) == 1 and dlg.rect().contains(shown[0].geometry())
    dlg.reject()


def test_cancel_question_has_two_different_answers(env, win, monkeypatch):  # noqa: F811
    """Hoi "Huỷ tác vụ?" ma hai nut la "Huỷ tác vụ" / "Huỷ": khong biet nut nao la thoi."""
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]})
    page = _open(win, "jobs", select=jid)
    assert _until(lambda: page._current() is not None)
    seen = {}

    def answer(box):
        seen.update(buttons=sorted(b.text() for b in box.buttons()), text=box.text())
        return 0
    monkeypatch.setattr(QMessageBox, "exec", answer)
    page.cancel(page._current())
    assert seen["buttons"] == ["Huỷ tác vụ", "Không huỷ"]
    assert "huỷ ngay" in seen["text"] and "Đang chạy" not in seen["text"]  # chi noi truong hop cua chinh tac vu nay
    assert database.get_job(jid)["status"] == "pending"


def test_restore_without_any_machine_says_why(env, win):  # noqa: F811
    from desktop.pages.backups import RestoreDialog
    dlg = RestoreDialog(win, win.api, {"id": 1, "components": ["files"]}, [])
    assert not dlg.ok.isEnabled() and not dlg.dry.isEnabled()
    assert "Chưa có máy trạm nào" in dlg.note.text()
    dlg.reject()


def test_users_tab_buttons_need_a_selection(env, win):  # noqa: F811
    database.create_user("duy", "mat-khau-123", "user")
    page = _open(win, "settings")
    assert _until(lambda: page.utable.rowCount() == 2)
    page.utable.clearSelection()
    page._usel()
    assert not page.b_uedit.isEnabled() and not page.b_udel.isEnabled()
    for u in page.users:
        page.utable.selectRow(page.utable._ids.index(u["id"]))
        assert page.b_uedit.isEnabled()
        assert page.b_udel.isEnabled() == (u["username"] != "admin")  # server khong cho tu xoa minh


def test_browse_only_folder_window_has_nothing_to_choose(env, win):  # noqa: F811
    from desktop.picker import RemoteFolderDialog
    _h, aid = enroll(env.url, env.admin, "PC-A")
    look_only = RemoteFolderDialog(win, win.api, aid, "PC-A", pick=False)
    choose = RemoteFolderDialog(win, win.api, aid, "PC-A")

    def names(d):
        return [b.text() for b in d.findChildren(QPushButton)]
    assert "Đóng" in names(look_only) and not any(t.startswith("Chọn") for t in names(look_only))
    assert "Huỷ" in names(choose) and any(t.startswith("Chọn") for t in names(choose))
    for d in (look_only, choose):
        d.reject()


# --- chu
def test_copied_path_has_no_hidden_characters(look):
    path = "C:\\Users\\Admin\\Documents\\CongTrinhXayDungNhaMayBinhDuong2026\\BanVeThietKe\\KC-1204-rev7.dwg"
    lb = label(path, wrap=True, select=True)
    lb.resize(180, 200)
    lb.show()
    assert QLabel.text(lb) != path  # co diem ngat an de xuong dong duoc...
    assert lb.text() == path        # ...nhung chu that van la chu goc
    lb.setSelection(0, len(QLabel.text(lb)))
    QTest.keyClick(lb, Qt.Key_C, Qt.ControlModifier)
    assert QApplication.clipboard().text() == path
    lb.close()


def test_times_read_like_a_calendar():
    now = datetime(2026, 12, 21, 20, 0).astimezone()  # thu Hai, 20:00

    def rel(**kw):
        return fmt.fmt_relative((now + timedelta(**kw)).isoformat(), now)
    assert rel(hours=31, minutes=30) == "sau 2 ngày"      # 03:30 thu Tu, truoc day ghi "ngày mai, 03:30"
    assert rel(hours=25) == "ngày mai, 21:00"
    assert rel(hours=-26) == "hôm qua, 18:00"
    assert rel(minutes=-59, seconds=-50) == "59 phút trước"  # khong phai "60 phút trước"
    assert rel(hours=-23, minutes=-50) == "23 giờ trước"
    assert rel(seconds=-10) == "vừa xong"
    assert [fmt.fmt_duration(s) for s in (0, 59.6, 3600, 90000, 172800)] == \
        ["0 giây", "1 phút", "1 giờ", "1 ngày 1 giờ", "2 ngày"]
    assert [fmt.fmt_hours(h) for h in (0.5, 24, 5.3, 53)] == ["30 phút", "24 giờ", "5,3 giờ", "2,2 ngày"]


def test_relative_times_follow_the_server_clock(env, win, monkeypatch):  # noqa: F811
    """May mo app cham hon server 5 phut: ban sao luu vua xong tung hien "sau 5 phút"."""
    now = datetime.now(timezone.utc)
    server = now + timedelta(minutes=5)
    monkeypatch.setattr(fmt, "_skew", timedelta())
    assert fmt.fmt_relative(server.isoformat()) == "sau 5 phút"
    for date in (format_datetime(server, usegmt=True), None, "rác"):  # khong co / sai dang: giu do lech da biet
        fmt.sync_clock(date, now)
        assert fmt.fmt_relative(server.isoformat()) == "vừa xong"
        assert fmt.fmt_relative((server - timedelta(minutes=10)).isoformat()) == "10 phút trước"
    win.api.get("/api/ui/session")  # moi cau tra loi cua server that dat lai do lech
    assert timedelta(0) <= fmt._skew < timedelta(seconds=5)


def test_next_run_is_never_shown_as_already_done():
    """Toi gio ma server chua kip giao viec (vai chuc giay): "Lần tới" tung hien "vừa xong" / "2 phút trước"."""
    now = datetime.now(timezone.utc) + fmt._skew
    for sec, want in ((-120, "sắp chạy"), (-1, "sắp chạy"), (20, "trong giây lát"), (300, "sau 5 phút")):
        assert fmt.fmt_next((now + timedelta(seconds=sec)).isoformat()) == want
    assert fmt.fmt_next(None) == "–"


def test_file_errors_are_in_vietnamese():
    for no, want in ((errno.EACCES, "không có quyền"), (errno.ENOSPC, "ổ đĩa đầy"), (errno.ENOENT, "không thấy file")):
        text = fmt.file_error(OSError(no, os.strerror(no)), "D:\\a.json")
        assert text.startswith("D:\\a.json: ") and want in text and "Errno" not in text


def test_agent_network_errors_are_in_vietnamese():
    import requests

    from agent.agent import _error_text
    raw = "HTTPConnectionPool(host='100.64.0.9', port=5000): Max retries exceeded with url: /api/upload"
    assert _error_text(requests.ConnectionError(raw)) == "mất kết nối tới server giữa chừng"
    assert "không trả lời kịp" in _error_text(requests.ReadTimeout(raw))
    assert _error_text(ValueError("Sai mật khẩu kho")) == "Sai mật khẩu kho"
    assert _error_text(MemoryError()) == "MemoryError"  # loi khong kem chu: truoc day bao "Lỗi: " trong khong
