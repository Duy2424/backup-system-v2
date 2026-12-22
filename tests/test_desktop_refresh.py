"""App quan tri tu lam moi: noi dung moi phai hien ra, thao tac dang lam (o chon dang mo) khong bi pha."""
import json
import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from server import netstore  # noqa: E402
from server.routes.serializers import job_out  # noqa: E402
from shared import database  # noqa: E402
from tests.agent_helpers import enroll  # noqa: E402
from tests.test_desktop_navigation import _until, win  # noqa: E402,F401  (fixture)


def _router(env):
    return netstore.create_router(env.admin["id"], {"name": "R1", "host": "192.168.88.1", "port": 22,
                                                    "username": "admin", "password": "x"}, env.app.config["SECRET_KEY"])


def test_new_router_backup_appears_without_reselecting(env, win):  # noqa: F811
    rid = _router(env)
    netstore.save_router_backup(env.admin["id"], rid, {"rsc": "/ip dns\nset a=1", "info": {}})
    win.navigate("network")
    page = win.pages["network"]
    assert _until(lambda: page.rtable.rowCount() == 1)
    page.rtable.selectRow(0)
    assert _until(lambda: page.btable.rowCount() == 1)
    netstore.save_router_backup(env.admin["id"], rid, {"rsc": "/ip dns\nset a=2", "info": {}})
    page.refresh()
    assert _until(lambda: page.btable.rowCount() == 2)


def test_router_backup_list_is_loaded_again_after_an_error(env, win, monkeypatch):  # noqa: F811
    rid = _router(env)
    netstore.save_router_backup(env.admin["id"], rid, {"rsc": "/ip dns\nset a=1", "info": {}})
    win.navigate("network")
    page = win.pages["network"]
    assert _until(lambda: page.rtable.rowCount() == 1)
    real, failed = win.api.get, []

    def flaky(path, *a, **k):
        if path.endswith("/backups") and not failed:
            failed.append(path)
            raise RuntimeError("mất mạng")
        return real(path, *a, **k)
    monkeypatch.setattr(win.api, "get", flaky)
    page.rtable.selectRow(0)
    assert _until(lambda: failed)
    page.refresh()
    assert _until(lambda: page.btable.rowCount() == 1)


def test_switching_router_does_not_show_the_other_ones_backups(env, win, monkeypatch):  # noqa: F811
    """Doi sang router khac khi mang cham: danh sach ban sao luu cua router cu phai bien mat ngay. De nguyen thi nut
    Khoi phuc gui cau hinh cua router nay sang router kia."""
    rid = _router(env)
    netstore.save_router_backup(env.admin["id"], rid, {"rsc": "/ip dns\nset a=1", "info": {}})
    other = netstore.create_router(env.admin["id"], {"name": "R2", "host": "192.168.88.2", "port": 22, "username": "admin",
                                                     "password": "x"}, env.app.config["SECRET_KEY"])
    win.navigate("network")
    page = win.pages["network"]
    assert _until(lambda: page.rtable.rowCount() == 2)
    page.rtable.selectRow(page.rtable._ids.index(rid))
    assert _until(lambda: page.btable.rowCount() == 1)
    page.btable.selectRow(0)
    assert page.b_rrestore.isEnabled()
    real, gate = win.api.get, threading.Event()

    def slow(path, *a, **k):
        if path.endswith(f"/{other}/backups"):
            gate.wait(10)
        return real(path, *a, **k)
    monkeypatch.setattr(win.api, "get", slow)
    try:
        page.rtable.selectRow(page.rtable._ids.index(other))
        assert page.btable.rowCount() == 0 and not page.b_rrestore.isEnabled()
    finally:
        gate.set()


@pytest.mark.parametrize("key,combo", [("network", "r_agent"), ("kho", "agent")])
def test_machine_box_is_not_rebuilt_by_a_refresh(env, win, key, combo):  # noqa: F811
    """O chon may dang mo thi khong bi dong lai moi lan trang tu lam moi (20-30 giay)."""
    for host in ("pc-1", "pc-2"):
        enroll(env.url, env.admin, host)
    win.navigate(key)
    page = win.pages[key]
    box = getattr(page, combo)
    assert _until(lambda: box.count() == 3)
    box.setCurrentIndex(2)
    fired = []
    box.model().rowsRemoved.connect(lambda *_a: fired.append(1))
    box.model().modelReset.connect(lambda *_a: fired.append(1))
    done = []
    name = "_loaded" if key == "kho" else "_psel"
    real = getattr(page, name)
    setattr(page, name, lambda *a: (real(*a), done.append(1)))
    page.refresh()
    assert _until(lambda: done)
    assert not fired and box.currentIndex() == 2


def test_enroll_code_expiry_shows_the_day(env, win):  # noqa: F811
    from datetime import datetime, timedelta

    from desktop.pages.agents import AddMachineDialog
    dlg = AddMachineDialog(win, win.api, [])
    try:
        dlg.expiry.setCurrentIndex(3)  # 7 ngay
        dlg._create()
        assert _until(lambda: dlg.code.text())
        day = (datetime.now() + timedelta(days=7)).strftime("%d/%m/%Y")
        assert day in dlg.code_note.text(), dlg.code_note.text()
        assert _until(lambda: dlg.codes.rowCount() == 1)
        assert day in dlg.codes.item(0, 2).text()
    finally:
        dlg._watch.stop()
        dlg.reject()


def test_cancelled_job_is_not_shown_as_an_error(env, win, monkeypatch):  # noqa: F811
    seen = []
    monkeypatch.setattr(win, "notify_tray", lambda title, text, kind="info": seen.append(kind))
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]})
    win._detect_changes({"jobs": [job_out(database.get_job(jid))]})
    database.cancel_job(jid)
    win._detect_changes({"jobs": [job_out(database.get_job(jid))]})
    assert seen == ["info"]


def test_job_memory_does_not_grow_forever(env, win):  # noqa: F811
    """App chay nhieu tuan o may quan tri: chi nho trang thai cac job con trong lan tai gan nhat."""
    for i in range(0, 3000, 10):
        win._detect_changes({"jobs": [{"id": i + k, "status": "completed", "params": json.dumps({})} for k in range(10)]})
    assert len(win._job_states) <= 200


def test_settings_forms_cannot_be_saved_before_they_are_loaded(env, win, monkeypatch):  # noqa: F811
    """Cau hinh S3 / Telegram / dia chi server tai loi (hoac mang cham, chua tai xong) thi form con trong. Bam Lưu luc do
    tung xoa sach cau hinh dang co tren server, tat lich day cloud va tat canh bao."""
    from desktop.api import ApiError
    from desktop.pages import cloud as cloud_page
    from server import cloud
    cloud.save_settings({"bucket": "cong-ty", "access_key": "AK", "secret_key": "SK", "enabled": True,
                         "retention_days": 90}, env.app.config["SECRET_KEY"])
    for k, v in (("telegram_chat_id", "-100123"), ("telegram_enabled", "1"), ("public_url", "http://may-chu:5000")):
        database.set_setting(k, v)
    before, real, down, asked = database.all_settings(), win.api.get, [True], []

    def flaky(path, *a, **k):
        if down and path in ("/api/ui/cloud", "/api/ui/settings/telegram"):
            asked.append(path)
            raise ApiError(503, "Server đang bận", "busy")
        return real(path, *a, **k)
    monkeypatch.setattr(win.api, "get", flaky)
    monkeypatch.setattr(cloud_page, "confirm", lambda *_a, **_k: True)
    for key, names in (("cloud", ("b_save", "b_create")), ("settings", ("b_tg", "b_pub"))):
        asked.clear()
        win.navigate(key)
        page = win.pages[key]
        assert _until(lambda: asked and not page._inflight)
        for n in names:
            getattr(page, n).click()
        _until(lambda: False, 0.5)
        assert database.all_settings() == before, key
    down.clear()
    for key, names in (("cloud", ("b_save",)), ("settings", ("b_tg", "b_pub"))):  # tai duoc roi: luu lai dung nhu cu
        win.navigate(key)
        page = win.pages[key]
        for n in names:
            b = getattr(page, n)
            assert _until(b.isEnabled)
            b.click()
            assert not b.isEnabled() and _until(b.isEnabled)
    after = database.all_settings()
    assert {k: after.get(k) for k in before} == before
