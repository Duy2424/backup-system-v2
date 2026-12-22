"""Deeper pressure on the server + app: requests that race each other (double submit, remove a machine mid-job),
clients that vanish in the middle of a long-poll / control call, agents that report junk, hostile names reaching the
admin app, and a big history behind every screen. Same rules as the rest of tests/stress: temp dirs + 127.0.0.1 only."""
import concurrent.futures as cf
import json
import os
import sys
import threading
import time
import uuid

import pytest
import requests

from shared import database
from tests.agent_helpers import enroll, make_code


def _login(url):
    s = requests.Session()
    r = s.post(f"{url}/api/ui/login", json={"username": "admin", "password": "admin-pass-123"}, timeout=10)
    s.headers["X-CSRF-Token"] = r.json()["csrf"]
    return s


def _jobs(uid, job_type=None):
    with database.get_db() as c:
        sql, args = "SELECT * FROM jobs WHERE user_id=?", [uid]
        if job_type:
            sql += " AND job_type=?"
            args.append(job_type)
        return [dict(r) for r in c.execute(sql + " ORDER BY id", args)]


# --- races between requests

@pytest.mark.parametrize("round_", range(3))
def test_double_submit_creates_exactly_one_job(env, rng, round_):
    """Double-click / two admins / a retried request on a slow link: N identical "back up now" at the same instant
    must create ONE job (the rest 409 duplicate), not N backups of the same machine."""
    uid = env.admin["id"]
    _h, aid = enroll(env.url, env.admin, f"dup-pc-{round_}")
    body = {"agent_id": aid, "components": ["files"], "paths": [f"D:\\Data{round_}"], "dest": "E:\\Backup",
            "copy_mode": "replace"}
    sessions = [_login(env.url) for _ in range(4)]
    n = 24
    barrier = threading.Barrier(n)

    def go(i):
        s = sessions[i % len(sessions)]
        barrier.wait()
        return s.post(f"{env.url}/api/ui/backups", json=body, timeout=30).status_code

    with cf.ThreadPoolExecutor(n) as ex:
        codes = list(ex.map(go, range(n)))
    made = [j for j in _jobs(uid, "backup") if json.loads(j["params"]).get("paths") == body["paths"]]
    assert codes.count(201) == 1 and len(made) == 1, (sorted(codes), len(made))
    assert set(codes) <= {201, 409}, codes


def test_double_retry_creates_exactly_one_job(env):
    uid = env.admin["id"]
    _h, aid = enroll(env.url, env.admin, "retry-pc")
    failed = database.create_job(uid, "backup", {"components": ["files"], "paths": ["C:\\x"], "dest": "E:\\B",
                                                 "copy_mode": "replace"}, agent_id=aid)
    database.update_job(failed, status="failed", message="Lỗi: x")
    s = _login(env.url)
    n = 16
    barrier = threading.Barrier(n)

    def go(_i):
        barrier.wait()
        return s.post(f"{env.url}/api/ui/jobs/{failed}/retry", json={}, timeout=30).status_code

    with cf.ThreadPoolExecutor(n) as ex:
        codes = list(ex.map(go, range(n)))
    retried = [j for j in _jobs(uid, "backup") if j["id"] != failed]
    assert codes.count(201) == 1 and len(retried) == 1, (sorted(codes), len(retried))


def test_removed_machine_does_not_leave_its_job_running(env):
    """Remove a machine while it runs a job: its key is revoked at once, so it can never report again. The job must
    not sit in "Đang chạy" for 15 minutes (until the stale sweep) blocking the schedule and the app's job count."""
    uid = env.admin["id"]
    h, aid = enroll(env.url, env.admin, "gone-pc")
    jid = database.create_job(uid, "backup", {"components": ["files"], "paths": ["C:\\x"]}, agent_id=aid)
    any_jid = database.create_job(uid, "verify", {"sample": 1})  # "any machine" job this machine claimed
    s = requests.Session()
    s.headers.update(h)
    got = set()
    for _ in range(2):
        got.add(s.get(f"{env.url}/api/jobs/poll", params={"wait": 0}, timeout=10).json()["job"]["id"])
        s.post(f"{env.url}/api/jobs/{max(got)}/update", json={"message": "đang chạy"}, timeout=10)
    assert got == {jid, any_jid}
    ui = _login(env.url)
    assert ui.delete(f"{env.url}/api/ui/agents/{aid}", timeout=10).ok
    for j in (jid, any_jid):
        st = database.get_job(j)
        assert st["status"] not in ("pending", "running"), (j, st["status"], st["message"])
    assert s.post(f"{env.url}/api/jobs/{jid}/update", json={"status": "completed"}, timeout=10).status_code == 401
    active = ui.get(f"{env.url}/api/ui/overview", timeout=10).json()["active_jobs"]
    assert not [j for j in active if j["id"] in (jid, any_jid)]


# --- clients vanishing mid-request

def test_longpoll_slots_come_back_when_agents_hang_up(env):
    """Agents whose connection drops in the middle of a long-poll (laptop lid closed, Wi-Fi gone): every slot of the
    long-poll gate, every wake-up subscription and every "connected" mark must be released when the wait ends."""
    rt = env.app.extensions["backup_server"]
    agents = [enroll(env.url, env.admin, f"lid-{i}") for i in range(40)]

    def hang_up(h):
        try:
            requests.get(f"{env.url}/api/jobs/poll", params={"wait": "2", "rpc": "1"}, headers=h, timeout=0.3)
        except requests.RequestException:
            pass
        try:
            requests.get(f"{env.url}/api/agent/rpc", params={"wait": "2"}, headers=h, timeout=0.3)
        except requests.RequestException:
            pass

    with cf.ThreadPoolExecutor(40) as ex:
        list(ex.map(hang_up, [h for h, _ in agents]))
    end = time.monotonic() + 15
    while time.monotonic() < end:
        st = rt.gate.stats()
        if st["active"] == 0 and rt.wake.waiting() == 0 and not rt.hub._polling:
            break
        time.sleep(0.2)
    assert rt.gate.stats()["active"] == 0, rt.gate.stats()
    assert rt.wake.waiting() == 0
    assert not rt.hub._polling


def test_control_call_flood_to_silent_agent_leaves_nothing_behind(env, monkeypatch):
    """App windows hammering "Duyệt thư mục" on a machine whose agent takes the call but never answers (hung): every
    request ends with a clear 504 and the server keeps no queued call / pending entry for it afterwards."""
    from server.routes import agents as agents_routes
    rt = env.app.extensions["backup_server"]
    real_rpc = agents_routes._rpc
    monkeypatch.setattr(agents_routes, "_rpc", lambda aid, method, params=None, timeout=12.0:
                        real_rpc(aid, method, params, timeout=1.5))
    h, aid = enroll(env.url, env.admin, "hung-pc")
    stop = threading.Event()

    def silent_agent():
        s = requests.Session()
        s.headers.update(h)
        while not stop.is_set():
            try:
                s.get(f"{env.url}/api/agent/rpc", params={"wait": "1"}, timeout=10)  # takes the call, never answers
            except requests.RequestException:
                pass

    th = threading.Thread(target=silent_agent, daemon=True)
    th.start()
    time.sleep(0.3)
    ui = _login(env.url)
    with cf.ThreadPoolExecutor(30) as ex:
        codes = list(ex.map(lambda i: ui.get(f"{env.url}/api/ui/agents/{aid}/fs/list",
                                             params={"path": f"C:\\{i}"}, timeout=30).status_code, range(60)))
    stop.set()
    th.join(15)
    assert set(codes) <= {504, 503}, codes
    assert not rt.hub._pending and not rt.hub._queues, (len(rt.hub._pending), rt.hub._queues)


# --- junk from agents must not break the server or the admin app

JUNK = [None, "abc", "", [], [1, 2], {}, {"a": 1}, -1, 2 ** 70, 1e308, float("inf"), True, "1e3", "١٢٣", "NaN"]


def _junk(rng):
    return rng.choice(JUNK)


def _junk_reports(env, rng, n=40):
    """An agent (old version, bug, or a compromised machine) reports results with wrong types everywhere."""
    uid = env.admin["id"]
    h, aid = enroll(env.url, env.admin, "junk-pc")
    s = requests.Session()
    s.headers.update(h)
    for i in range(n):
        engine = rng.choice(["v2", "copy"])
        params = {"components": ["files"], "paths": [f"C:\\j{i}"]}
        if engine == "copy":
            params.update(dest="E:\\B", copy_mode="replace")
        jid = database.create_job(uid, "backup", params, agent_id=aid)
        assert s.get(f"{env.url}/api/jobs/poll", params={"wait": 0}, timeout=10).json()["job"]["id"] == jid
        stats = {k: _junk(rng) for k in ("files", "bytes", "chunks", "chunks_new", "seconds", "bytes_uploaded",
                                         "skipped", "anomaly_alarm", "bytes_source")}
        ss = {k: _junk(rng) for k in ("total_files", "total_size", "copy", "components")}
        if engine == "v2":
            body = {"engine": "v2", "filename": "v2-" + uuid.uuid4().hex + uuid.uuid4().hex, "size": _junk(rng),
                    "components": rng.choice([["files"], _junk(rng)]), "paths": rng.choice([["C:\\x"], _junk(rng)]),
                    "snapshot_summary": ss, "stats": stats}
        else:
            body = {"engine": "copy", "stats": stats, "components": ["files"],
                    "copy": {"items": rng.choice([[{"source": _junk(rng), "files": _junk(rng), "bytes": _junk(rng),
                                                    "replaced": _junk(rng), "kind": _junk(rng), "target": _junk(rng)}],
                                                  _junk(rng)]),
                             "files": _junk(rng), "bytes": _junk(rng), "dest": _junk(rng), "mode": _junk(rng),
                             "skipped": _junk(rng)}}
        r = s.post(f"{env.url}/api/jobs/{jid}/backup_done", data=json.dumps(body, allow_nan=True),
                   headers={"Content-Type": "application/json"}, timeout=10)
        assert r.status_code < 500, (r.status_code, r.text[:300], body)
        upd = {"status": rng.choice(["completed", "failed"]), "progress": _junk(rng), "message": _junk(rng),
               "completed": True}
        r = s.post(f"{env.url}/api/jobs/{jid}/update", data=json.dumps(upd, allow_nan=True),
                   headers={"Content-Type": "application/json"}, timeout=10)
        assert r.status_code < 500, (r.status_code, r.text[:300])
    return aid


def test_junk_agent_reports_keep_every_screen_api_working(env, rng):
    _junk_reports(env, rng)
    ui = _login(env.url)
    for path in ("/api/ui/backups?limit=500", "/api/ui/overview", "/api/ui/kho", "/api/ui/jobs?limit=500",
                 "/api/ui/agents", "/api/ui/events"):
        r = ui.get(env.url + path, timeout=30)
        assert r.status_code == 200, (path, r.status_code, r.text[:300])
        json.dumps(r.json())  # what the app gets must be plain JSON
    for b in ui.get(f"{env.url}/api/ui/backups?limit=500", timeout=30).json()["backups"]:
        for k in ("files", "source_bytes", "size"):
            assert b.get(k) is None or (isinstance(b[k], int) and not isinstance(b[k], bool) and b[k] >= 0), (k, b[k])


# --- the admin app itself under hostile / junk data

@pytest.fixture()
def qt(env):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    app.setOrganizationName("BackupSystemTest")
    app.setApplicationName("Backup Console Stress")
    app.setQuitOnLastWindowClosed(False)
    errors = []
    old = sys.excepthook
    sys.excepthook = lambda t, v, tb: errors.append("".join(__import__("traceback").format_exception(t, v, tb)))
    yield app, errors
    sys.excepthook = old


def _pump(seconds, cond=None):
    from PySide6.QtWidgets import QApplication
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        if cond is not None and cond():
            return True
        time.sleep(0.01)
    return False


def _open(env):
    from desktop.api import Api
    from desktop.mainwindow import MainWindow
    api = Api(env.url)
    api.login("admin", "admin-pass-123")
    w = MainWindow(api)
    w._replacing = True
    w.resize(1366, 768)
    w.show()
    return w


def _close(w):
    from PySide6.QtCore import QThreadPool, QTimer
    from PySide6.QtWidgets import QApplication
    for t in w.findChildren(QTimer):
        t.stop()
    w.close()
    QThreadPool.globalInstance().waitForDone(15000)
    QApplication.processEvents()
    w.deleteLater()


def _visit_everything(w, errors):
    """Every page, every row of every table selected (detail panels render), back and forth."""
    from desktop.widgets import Table
    from desktop.mainwindow import NAV
    keys = [k for _g, items in NAV for k, _m, _c in items if k in w.page_cls]
    for key in keys:
        w.navigate(key)
        page = w.pages[key]
        _pump(4, lambda: not page._inflight)
        _pump(0.3)
        for t in page.findChildren(Table):
            for r in range(min(t.rowCount(), 60)):
                t.selectRow(r)
                _pump(0.01)
        _pump(0.2)
    return keys


HOSTILE_NAMES = ["<b>ĐẬM</b><i>nghiêng</i>", "<img src='C:/Windows/Web/Wallpaper/Windows/img0.jpg' width=4000>",
                 "<h1 style='font-size:200px'>TO</h1>", "<a href='https://example.invalid'>Bấm để cập nhật</a>",
                 "&lt;script&gt;", "x" * 100, "日本語🙂 <u>gạch</u>"]


def test_app_survives_junk_reports_and_hostile_names(env, rng, qt):
    _app, errors = qt
    _junk_reports(env, rng, n=30)
    uid = env.admin["id"]
    code = make_code(env.admin, uses=len(HOSTILE_NAMES))
    for name in HOSTILE_NAMES:
        _h, aid = enroll(env.url, env.admin, name, code=code)
        jid = database.create_job(uid, "backup", {"components": ["files"]}, agent_id=aid)
        database.update_job(jid, status="failed", message=f"Lỗi: {name}", completed_at=database.now_iso())
        database.add_event("agent", f"Máy {name} đã đăng ký", name, "warn", uid)
    w = _open(env)
    try:
        _visit_everything(w, errors)
        from PySide6.QtCore import Qt
        from PySide6.QtGui import Qt as GuiQt
        from PySide6.QtWidgets import QLabel
        rich = []
        for lb in w.findChildren(QLabel):
            txt = lb.text()
            if not any(n in txt for n in HOSTILE_NAMES):
                continue
            fmt = lb.textFormat()
            if fmt == Qt.RichText or (fmt == Qt.AutoText and GuiQt.mightBeRichText(txt)):
                rich.append(f"{type(lb.parent()).__name__}: {txt[:100]}")
        assert not errors, errors[0][-3000:]
        assert not rich, f"agent-supplied text rendered as HTML in {len(rich)} labels: {rich[:5]}"
    finally:
        _close(w)


# --- big history behind every screen

def _seed_history(env, rng, n_agents=300, n_jobs=20_000, n_backups=20_000, n_events=20_000):
    uid = env.admin["id"]
    code = make_code(env.admin, uses=n_agents)
    ids = []
    for i in range(n_agents):
        ids.append(database.enroll_with_code(code, str(uuid.uuid4()), f"pc-{i:04d}")[0])
    now = database.now_iso()
    with database.get_db() as c:
        c.executemany("INSERT INTO jobs (user_id, job_type, params, status, progress, message, created_at, updated_at, "
                      "completed_at, agent_id, claimed_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      [(uid, "backup", json.dumps({"components": ["files"], "paths": ["D:\\x"]}),
                        rng.choice(["completed", "failed", "cancelled"]), 100, "x" * 80, now, now, now,
                        rng.choice(ids), None) for _ in range(n_jobs)])
        c.executemany("INSERT INTO backups (user_id, filename, size, paths, snapshot_summary, status, created_at, "
                      "stats, host, agent_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      [(uid, "v2-%064x" % rng.getrandbits(256), 123, '["D:\\\\x"]',
                        '{"total_files": 10, "total_size": 1000, "components": ["files"]}', "completed", now,
                        '{"engine": "v2", "bytes": 1000, "bytes_uploaded": 10}', "pc", rng.choice(ids))
                       for _ in range(n_backups)])
        c.executemany("INSERT INTO events (user_id, level, kind, title, message, created_at) VALUES (?,?,?,?,?,?)",
                      [(uid, rng.choice(["info", "ok", "warn", "err"]), "backup", "t" * 60, "m" * 200, now)
                       for _ in range(n_events)])
        for k in range(200):  # many queued jobs too (machines offline for days)
            c.execute("INSERT INTO jobs (user_id, job_type, params, status, created_at, updated_at, agent_id) "
                      "VALUES (?,?,?,?,?,?,?)", (uid, "backup", json.dumps({"k": k}), "pending", now, now,
                                                 rng.choice(ids)))
    return ids


def test_every_screen_api_stays_fast_with_big_history(env, rng):
    _seed_history(env, rng)
    ui = _login(env.url)
    slow = {}
    for path in ("/api/ui/overview", "/api/ui/agents", "/api/ui/backups?limit=500", "/api/ui/jobs?limit=500",
                 "/api/ui/events", "/api/ui/kho", "/api/ui/schedules"):
        ui.get(env.url + path, timeout=60)  # warm up
        t0 = time.perf_counter()
        for _ in range(3):
            r = ui.get(env.url + path, timeout=60)
            assert r.ok, (path, r.status_code)
        dt = (time.perf_counter() - t0) / 3
        if dt > 0.75:
            slow[path] = round(dt, 2)
    assert not slow, f"slow screens (seconds per request): {slow}"


# --- round 2: enrollment junk, oversized bodies, schedules of removed / locked machines

def test_enroll_junk_info_and_hostile_hostnames_keep_app_working(env, qt):
    _app, errors = qt
    code = make_code(env.admin, uses=4)
    bodies = [{"engine": ["v2"], "os": {"x": 1}, "elevated": "yes", "hostname": "PC\n01\u202eexe.txt"},
              {"engine": 12, "os": ["a"] * 1000, "elevated": None, "hostname": ["a", "b"]},
              {"engine": "v2" * 1000, "os": "W" * 10000, "hostname": "\x00\x01\u200b"},
              {"engine": None, "os": 3.5, "elevated": 1, "hostname": "KẾ-TOÁN\t日本 " * 20}]
    for body in bodies:
        r = requests.post(f"{env.url}/api/agents/enroll", headers={"X-Enroll-Token": code},
                          json={"agent_uid": str(uuid.uuid4()), **body}, timeout=10)
        assert r.status_code == 201, r.text
    ui = _login(env.url)
    agents = ui.get(f"{env.url}/api/ui/agents", timeout=10).json()["agents"]
    assert len(agents) == len(bodies)
    for a in agents:
        assert a["engine"] is None or (isinstance(a["engine"], str) and len(a["engine"]) <= 10), a["engine"]
        assert a["os"] is None or (isinstance(a["os"], str) and len(a["os"]) <= 120), a["os"]
        assert a["elevated"] in (None, True, False), a["elevated"]
        assert a["hostname"] and len(a["hostname"]) <= 100
        assert not any(ord(c) < 32 or 0x202a <= ord(c) <= 0x202e or 0x200b <= ord(c) <= 0x200f
                       for c in a["hostname"]), repr(a["hostname"])
    w = _open(env)
    try:
        _visit_everything(w, errors)
        assert not errors, errors[0][-3000:]
    finally:
        _close(w)


def test_oversized_bodies_are_refused_before_parsing(env):
    big = b'{"agent_uid": "' + b"a" * (3 * 1024 ** 2) + b'"}'
    for path in ("/api/agents/enroll", "/api/ui/login", "/api/notify"):
        t0 = time.perf_counter()
        r = requests.post(env.url + path, data=big, headers={"Content-Type": "application/json"}, timeout=30)
        assert r.status_code == 413, (path, r.status_code, r.text[:200])
        assert time.perf_counter() - t0 < 5
    ok = requests.post(f"{env.url}/api/ui/login", json={"username": "admin", "password": "admin-pass-123"}, timeout=10)
    assert ok.status_code == 200


def test_schedule_of_removed_or_locked_machine_queues_no_orphan_job(env):
    from server import scheduler
    uid = env.admin["id"]
    _h, gone = enroll(env.url, env.admin, "gone-sched")
    _h2, locked = enroll(env.url, env.admin, "locked-sched")
    _h3, _keep = enroll(env.url, env.admin, "keep-sched")  # 3 may: "khong chon may" khong tu giao cho may con lai
    s_gone = scheduler.create_schedule(uid, "Lịch máy đã gỡ", "hourly", 1, "02:00", 0, ["C:\\x"], ["files"],
                                       agent_id=gone)
    s_locked = scheduler.create_schedule(uid, "Lịch máy bị khoá", "hourly", 1, "02:00", 0, ["C:\\y"], ["files"],
                                         agent_id=locked)
    ui = _login(env.url)
    assert ui.delete(f"{env.url}/api/ui/agents/{gone}", timeout=10).ok
    assert ui.patch(f"{env.url}/api/ui/agents/{locked}", json={"disabled": True}, timeout=10).ok
    # bat lai / chay ngay lich cua may da go: phai bao loi ro rang, khong tao job khong ai nhan
    r = ui.post(f"{env.url}/api/ui/schedules/{s_gone}/toggle", json={}, timeout=10)
    assert r.status_code == 409, (r.status_code, r.text)
    for sid in (s_gone, s_locked):
        r = ui.post(f"{env.url}/api/ui/schedules/{sid}/run", json={}, timeout=10)
        assert r.status_code == 409, (sid, r.status_code, r.text)
    # lich da bat san ma may bi khoa / bi go (du lieu cu): den gio cung khong tao job mo coi
    with database.get_db() as c:
        c.execute("UPDATE schedules SET enabled=1, next_run='2000-01-01T00:00:00' WHERE id IN (?, ?)",
                  (s_gone, s_locked))
    scheduler.check_due()
    orphans = [j for j in _jobs(uid) if j["status"] in ("pending", "running") and j["agent_id"] in (gone, locked)]
    assert not orphans, orphans
    assert not scheduler.get_schedule(s_gone)["enabled"]  # may da go: lich tu tat


# --- round 3: concurrent "check then insert" on names with a UNIQUE constraint

def _burst(n, fn):
    """n luong goi fn cung luc (barrier), tra ve danh sach ket qua / ngoai le."""
    gate = threading.Barrier(n)

    def run(i):
        gate.wait()
        try:
            return fn(i)
        except Exception as e:  # noqa: BLE001
            return e
    with cf.ThreadPoolExecutor(n) as ex:
        return list(ex.map(run, range(n)))


STATE = {"components": ["ipv4"], "adapters": [{"name": "Ethernet0", "ipv4": {"ip": "10.0.0.2", "prefix": 24}}]}


@pytest.mark.parametrize("trial", range(3))
def test_same_profile_name_submitted_at_once_gives_one_profile_and_409s(env, trial):
    s = _login(env.url)
    name = f"Tầng {trial} - phòng máy"
    res = _burst(8, lambda i: s.post(f"{env.url}/api/ui/net/profiles",
                                     json={"mode": "import", "name": name, "state": STATE}, timeout=30))
    codes = sorted(r.status_code if hasattr(r, "status_code") else repr(r) for r in res)
    assert codes.count(201) == 1 and codes.count(409) == 7, codes


def test_same_username_created_at_once_gives_one_user_and_409s(env):
    s = _login(env.url)
    res = _burst(8, lambda i: s.post(f"{env.url}/api/ui/users", json={"username": "ketoan.moi",
                                                                      "password": "Mat-khau-123"}, timeout=30))
    codes = sorted(r.status_code if hasattr(r, "status_code") else repr(r) for r in res)
    assert codes.count(201) == 1 and codes.count(409) == 7, codes


def test_profiles_captured_at_once_with_same_name_all_saved(env):
    from server import netstore
    uid = env.admin["id"]
    res = _burst(8, lambda i: netstore.save_profile(uid, "Văn phòng", STATE, "capture", host=f"PC-{i}"))
    errs = [r for r in res if isinstance(r, Exception)]
    assert not errs, errs[:2]
    names = sorted(netstore.get_profile(pid)["name"] for pid in res)
    assert len(set(names)) == 8 and "Văn phòng" in names, names


def _admin_session(url, username, password):
    s = requests.Session()
    r = s.post(f"{url}/api/ui/login", json={"username": username, "password": password}, timeout=10)
    assert r.ok, r.text
    s.headers["X-CSRF-Token"] = r.json()["csrf"]
    return s


@pytest.mark.parametrize("action", ["demote", "delete"])
@pytest.mark.parametrize("trial", range(4))
def test_two_admins_acting_on_each_other_at_once_keep_one_admin(env, action, trial):
    a = _login(env.url)
    r = a.post(f"{env.url}/api/ui/users", json={"username": f"admin2x{trial}", "password": "Mat-khau-123",
                                                "role": "admin"}, timeout=10)
    assert r.status_code == 201, r.text
    other = r.json()["user"]["id"]
    b = _admin_session(env.url, f"admin2x{trial}", "Mat-khau-123")
    me = env.admin["id"]
    if action == "demote":
        calls = [lambda: a.patch(f"{env.url}/api/ui/users/{other}", json={"role": "user"}, timeout=30),
                 lambda: b.patch(f"{env.url}/api/ui/users/{me}", json={"role": "user"}, timeout=30)]
    else:
        calls = [lambda: a.delete(f"{env.url}/api/ui/users/{other}", timeout=30),
                 lambda: b.delete(f"{env.url}/api/ui/users/{me}", timeout=30)]
    res = _burst(2, lambda i: calls[i]())
    codes = sorted(getattr(r, "status_code", repr(r)) for r in res)
    assert all(c in (200, 401, 403, 409) for c in codes), codes  # 401/403: nguoi di sau da bi xoa / mat quyen
    assert database.count_admins() >= 1, (action, codes)  # khong bao gio mat het quan tri vien


# --- round 3: app left open for a long time must not pile up widgets

def test_app_left_running_does_not_pile_up_widgets(env, qt):
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    _app, errors = qt
    uid = env.admin["id"]
    for i in range(4):
        enroll(env.url, env.admin, f"SOAK-{i}")
    for i in range(40):
        bid = database.create_backup_record(uid, f"v2-{i:064x}", ["D:\\Data"], "selected")
        database.update_backup(bid, status="completed" if i % 3 else "failed", host="SOAK-0")
        jid = database.create_job(uid, "backup", {"components": ["files"], "n": i})
        database.update_job(jid, status="completed" if i % 4 else "failed", backup_id=bid, message=f"#{i}")
        database.add_event("backup", f"Sao lưu #{i}", "chi tiết", "ok" if i % 2 else "err", uid)

    def flush():
        for _ in range(3):
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QApplication.processEvents()

    w = _open(env)
    try:
        def cycle():
            _visit_everything(w, errors)
            for page in list(w.pages.values()):
                page.refresh()
                _pump(4, lambda: not page._inflight)
            w.poll()
            _pump(0.6)
            flush()

        cycle()
        cycle()
        base = len(QApplication.allWidgets())
        for _ in range(8):
            cycle()
        grown = len(QApplication.allWidgets()) - base
        assert not errors, errors[0][-3000:]
        assert grown < 40, f"so widget tang {grown} sau 8 vong (bat dau {base}) - ro ri widget"
    finally:
        _close(w)


def test_two_profiles_renamed_to_same_name_at_once_one_409(env):
    s = _login(env.url)
    ids = []
    for n in ("Phòng A", "Phòng B"):
        r = s.post(f"{env.url}/api/ui/net/profiles", json={"mode": "import", "name": n, "state": STATE}, timeout=30)
        assert r.status_code == 201, r.text
        ids.append(r.json()["profile"]["id"])
    for trial in range(6):
        target = f"Chung {trial}"
        res = _burst(2, lambda i: s.patch(f"{env.url}/api/ui/net/profiles/{ids[i]}", timeout=30,
                                          json={"name": target.upper() if (i and trial % 2) else target}))
        codes = sorted(getattr(r, "status_code", repr(r)) for r in res)
        assert codes == [200, 409], (trial, codes)
