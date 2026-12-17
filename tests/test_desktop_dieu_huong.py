"""App quan tri chay that voi server: di tu trang nay sang dong cu the o trang khac (tac vu -> ban sao luu cua no,
su kien o Tong quan -> dung su kien do), khong phai tim lai bang tay."""
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from shared import database  # noqa: E402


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
    w._replacing = True  # dong cua so trong test khong thoat app
    w.resize(1280, 800)
    w.show()
    yield w
    from PySide6.QtCore import QThreadPool, QTimer
    for t in w.findChildren(QTimer):  # ngung hoi server truoc khi server / CSDL cua test bi xoa
        t.stop()
    w.close()
    QThreadPool.globalInstance().waitForDone(15000)
    QApplication.processEvents()
    w.deleteLater()


def _until(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_tac_vu_mo_dung_ban_sao_luu_cua_no(env, win):
    uid = env.admin["id"]
    bids = []
    for i in range(30):
        bid = database.create_backup_record(uid, f"v2-{i:064x}", ["D:\\Data"], "selected")
        database.update_backup(bid, status="completed", host="PC-01")
        bids.append(bid)
    jid = database.create_job(uid, "backup", {"components": ["files"]})
    database.update_job(jid, status="completed", backup_id=bids[3])  # ban cu, khong phai dong dau bang
    win.navigate("jobs", select=jid)
    jobs = win.pages["jobs"]
    assert _until(lambda: jobs.table.selected_id() == jid)
    btn = next(b for b in jobs.detail.findChildren(QPushButton) if b.text() == "Xem bản sao lưu")
    btn.click()
    backups = win.pages["backups"]
    assert _until(lambda: backups.table.selected_id() == bids[3])
    assert win.stack.currentWidget() is backups


def test_su_kien_o_tong_quan_mo_dung_su_kien(env, win):
    uid = env.admin["id"]
    ids = [database.add_event("backup", f"Sao lưu #{i}", "", "ok", uid)["id"] for i in range(5)]
    win.navigate("events")
    events = win.pages["events"]
    events.only_open.setChecked(True)  # dang loc "chua xac nhan": su kien 'ok' bi an
    win.navigate("events", select=ids[1])
    assert _until(lambda: events.table.selected_id() == ids[1])
    assert not events.only_open.isChecked()
