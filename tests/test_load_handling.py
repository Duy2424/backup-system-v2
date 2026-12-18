"""
Chiu tai nhieu may (tim ra khi do ap luc server voi hang tram may tram gia lap):
 - qua nguong long-poll -> tra loi ngay 503 + Retry-After, nhung co viec / yeu cau dang cho thi van giao
 - tao viec chi danh thuc DUNG may (khong lam tram may cung tinh day tranh khoa CSDL)
 - luc ranh 1 long-poll mang ca viec + yeu cau dieu khien (rpc=1); long-poll dieu khien rieng nhuong cho no
 - bao sao luu xong gui lai (mat tra loi) / gui trung dong thoi -> 1 ban ghi
 - app: ban sao luu phan trang + loc theo may o server; tac vu loc theo may
 - agent: ton trong "ban" (ServerBusy), gui lai trang thai cuoi khi mat ket noi
 - Telegram: bao su kien -> canh bao gui rieng, con lai gop 1 tin; 429 -> cho roi gui lai
"""
import threading
import time
import uuid

import pytest
import requests

from server import agenthub, notify
from shared import config, database
from tests.agent_helpers import enrolled_identity
from tests.test_multi_machine import enroll, login, poll


def _gate(env):
    return env.app.config["longpoll_gate"]


def test_over_longpoll_limit_answers_now_and_still_delivers_work(env):
    h, aid = enroll(env, "MAY-DONG")
    gate = _gate(env)
    gate.limit = 0
    t0 = time.monotonic()
    r = poll(env, h, wait=15, rpc=1)
    assert time.monotonic() - t0 < 3  # khong giu ket noi 15 giay
    d = r.json()
    assert r.status_code == 503 and d["error"] == "busy" and d["job"] is None and d["rpc"] is True
    ra = int(r.headers["Retry-After"])
    assert 2 <= ra <= 6 and d["retry_after"] == ra
    # ban nhung co viec cho may nay -> van giao ngay (may vuot nguong thanh hoi ngan, khong bi bo roi)
    jid = database.create_job(env.admin["id"], "check", {"full": False}, agent_id=aid)
    r = poll(env, h, wait=15, rpc=1)
    assert r.status_code == 200 and r.json()["job"]["id"] == jid
    # kenh dieu khien rieng cung tra loi ngay
    r = requests.get(f"{env.url}/api/agent/rpc", headers=h, params={"wait": 15}, timeout=10)
    assert r.status_code == 503 and r.json()["call"] is None
    st = gate.stats()
    assert st["rejected"] == 3 and st["active"] == 0
    # hoi ngan (wait=0) khong qua cong
    assert poll(env, h).status_code == 200


def test_longpoll_limit_leaves_half_the_connections(monkeypatch):
    """Do tai 300 may tren Windows: 300 long-poll / 480 ket noi -> bao cao ngan het cho, bi tu choi ket noi.
    Nguong = min(luong - phan de danh, nua so ket noi)."""
    from server.server import longpoll_limit
    monkeypatch.setattr(config, "SERVER_THREADS", 512)
    monkeypatch.setattr(config, "LONGPOLL_RESERVE", 32)
    monkeypatch.setattr(config, "CONNECTION_LIMIT", 480)  # Windows
    assert longpoll_limit() == 240
    monkeypatch.setattr(config, "CONNECTION_LIMIT", 2000)  # Linux: gioi han boi so luong
    assert longpoll_limit() == 448
    monkeypatch.setattr(config, "SERVER_THREADS", 16)  # cau hinh qua nho: van cho it nhat 1 long-poll
    assert longpoll_limit() == 1


def test_busy_signal_counts_total_connections(env, monkeypatch):
    """Luc bao viec, may dang chay viec khong giu long-poll nhung giu ket noi bao cao + kenh dieu khien: server phai
    bao 'dong may' (agent bao thua, khong giu ket noi ranh) theo TONG ket noi, khong chi theo so long-poll."""
    h, aid = enroll(env, "MAY-BAO")
    jid = database.create_job(env.admin["id"], "check", {"full": False}, agent_id=aid)
    assert poll(env, h).json()["job"]["id"] == jid
    url = f"{env.url}/api/jobs/{jid}/update"
    d = requests.post(url, headers=h, json={"status": "running", "progress": 10}, timeout=10).json()
    assert d["close"] is False and d["every"] < 2  # vang: bao tien do day, giu ket noi
    monkeypatch.setitem(env.app.config, "open_sockets", lambda: int(config.CONNECTION_LIMIT * 0.8))
    d = requests.post(url, headers=h, json={"status": "running", "progress": 20}, timeout=10).json()
    assert d["close"] is True and d["every"] >= 5
    s = login(env)
    cap = s.get(f"{env.url}/api/ui/system").json()["capacity"]
    assert cap["open_connections"] == int(config.CONNECTION_LIMIT * 0.8) and cap["longpoll"]["limit"] >= 1


def test_wakeups_are_addressed():
    wk = agenthub.Wakeups()
    a = wk.subscribe(*agenthub.JobSignal.keys(9, 1))
    b = wk.subscribe(*agenthub.JobSignal.keys(9, 2))
    sig = agenthub.JobSignal(wk)
    assert sig.notify(9, 1) == 1 and a.event.is_set() and not b.event.is_set()  # job giao may 1: chi may 1 day
    a.event.clear()
    assert sig.notify(9) == 2 and a.event.is_set() and b.event.is_set()  # job khong chi dinh may: moi may cua tk 9
    wk.unsubscribe(a)
    wk.unsubscribe(b)
    assert wk.waiting() == 0 and sig.notify(9) == 0


def test_job_created_in_app_reaches_agent_immediately(env):
    ha, ida = enroll(env, "MAY-A")
    hb, _idb = enroll(env, "MAY-B")
    s = login(env)
    out = {}

    def waiter(name, h, wait):
        t0 = time.monotonic()
        out[name] = (poll(env, h, wait=wait).json()["job"], time.monotonic() - t0)
    ths = [threading.Thread(target=waiter, args=("a", ha, 15)), threading.Thread(target=waiter, args=("b", hb, 3))]
    for t in ths:
        t.start()
    time.sleep(0.5)
    r = s.post(f"{env.url}/api/ui/backups", json={"components": ["ipv4"], "agent_id": ida})
    assert r.status_code == 201, r.text
    for t in ths:
        t.join(20)
    job, secs = out["a"]
    assert job["id"] == r.json()["job"]["id"]
    assert secs < 2.5, secs  # danh thuc ngay, khong phai cho lan quet lai CSDL (5 giay)
    assert out["b"][0] is None  # may B khong lay duoc viec cua may A


def test_longpoll_carries_pending_control_requests(env):
    h, aid = enroll(env, "MAY-RPC")
    s = login(env)
    got = {}

    def agent():
        r = poll(env, h, wait=15, rpc=1)
        got["poll"] = r.json()
        c = r.json()["call"]
        requests.post(f"{env.url}/api/agent/rpc/{c['id']}", headers=h, timeout=10,
                      json={"result": {"hostname": "MAY-RPC", "agent_version": "test"}})
    th = threading.Thread(target=agent)
    th.start()
    deadline = time.time() + 10
    while time.time() < deadline and not any(a["connected"] for a in s.get(f"{env.url}/api/ui/agents").json()["agents"]):
        time.sleep(0.1)
    t0 = time.monotonic()
    r = s.get(f"{env.url}/api/ui/agents/{aid}/sysinfo")
    assert r.status_code == 200, r.text
    assert r.json()["hostname"] == "MAY-RPC" and time.monotonic() - t0 < 3
    th.join(10)
    d = got["poll"]
    assert d["job"] is None and d["rpc"] is True and d["call"]["method"] == "sysinfo"


def test_idle_agent_holds_a_single_longpoll(env):
    """Agent xong viec mo long-poll nhan viec (rpc=1) -> long-poll dieu khien rieng dang giu tra ve ngay."""
    h, _aid = enroll(env, "MAY-1KENH")
    out = {}

    def rpc_poll():
        t0 = time.monotonic()
        r = requests.get(f"{env.url}/api/agent/rpc", headers=h, params={"wait": 20}, timeout=30)
        out["rpc"] = (r.status_code, r.json()["call"], time.monotonic() - t0)
    th = threading.Thread(target=rpc_poll)
    th.start()
    time.sleep(0.5)
    assert poll(env, h, wait=1, rpc=1).status_code == 200
    th.join(10)
    code, call, secs = out["rpc"]
    assert code == 200 and call is None and secs < 5, out
    assert _gate(env).stats()["active"] == 0


def _v2_payload():
    return {"engine": "v2", "filename": "v2-" + uuid.uuid4().hex * 2, "components": ["files"], "paths": ["D:\\Data"],
            "size": 1234, "snapshot_summary": {"total_files": 3, "total_size": 99}, "stats": {"files": 3, "bytes": 99}}


def test_resent_backup_done_report_creates_no_duplicate(env):
    h, aid = enroll(env, "MAY-V2")
    uid = env.admin["id"]
    jid = database.create_job(uid, "backup", {"components": ["files"], "paths": ["D:\\Data"]}, agent_id=aid)
    assert poll(env, h).json()["job"]["id"] == jid
    url = f"{env.url}/api/jobs/{jid}/backup_done"
    payload = _v2_payload()
    res = []

    def send():
        r = requests.post(url, headers=h, json=payload, timeout=30)
        res.append((r.status_code, r.json()))
    ths = [threading.Thread(target=send) for _ in range(6)]  # gui trung dong thoi (het thoi gian cho roi gui lai)
    for t in ths:
        t.start()
    for t in ths:
        t.join(30)
    send()  # gui lai sau do
    assert all(code == 200 for code, _ in res), res
    ids = {d["backup_id"] for _, d in res}
    assert len(ids) == 1 and sum(1 for _, d in res if d.get("duplicate")) == len(res) - 1
    assert database.count_backups(uid) == 1
    assert database.get_job(jid)["backup_id"] == ids.pop()


def test_backups_paginate_and_filter_by_machine(env):
    _ha, ida = enroll(env, "MAY-A")
    _hb, idb = enroll(env, "MAY-B")
    uid = env.admin["id"]

    def rec(host, agent_id, status="completed"):
        bid = database.create_backup_record(uid, "v2-" + uuid.uuid4().hex * 2, ["D:\\x"], "selected")
        database.update_backup(bid, status=status, host=host, agent_id=agent_id)
        return bid
    a_ids = [rec("MAY-A", ida) for _ in range(5)]
    old = rec("MAY-A", None)  # ban cu chua gan agent_id: nhan theo ten may
    b_ids = [rec("MAY-B", idb) for _ in range(3)]
    failed = rec("MAY-B", idb, "failed")
    every = sorted(a_ids + [old] + b_ids + [failed], reverse=True)
    s = login(env)
    p1 = s.get(f"{env.url}/api/ui/backups", params={"limit": 4}).json()
    p2 = s.get(f"{env.url}/api/ui/backups", params={"limit": 4, "offset": 4}).json()
    assert p1["total"] == 10 and p1["limit"] == 4 and p2["offset"] == 4
    assert [b["id"] for b in p1["backups"] + p2["backups"]] == every[:8]  # moi nhat truoc, khong trung / sot
    d = s.get(f"{env.url}/api/ui/backups", params={"agent_id": ida}).json()
    assert d["total"] == 6 and [b["id"] for b in d["backups"]] == sorted(a_ids + [old], reverse=True)
    d = s.get(f"{env.url}/api/ui/backups", params={"agent_id": idb, "status": "completed"}).json()
    assert d["total"] == 3 and {b["id"] for b in d["backups"]} == set(b_ids)
    assert s.get(f"{env.url}/api/ui/backups", params={"agent_id": 99999}).status_code == 404
    assert s.get(f"{env.url}/api/ui/backups", params={"limit": 10 ** 9}).json()["limit"] == 5000  # chan tren
    # tac vu: loc theo may trong CSDL - ca viec giao cho may va viec "may bat ky" ma may do da nhan
    j1 = database.create_job(uid, "check", {}, agent_id=ida)
    j2 = database.create_job(uid, "check", {}, agent_id=idb)
    j3 = database.create_job(uid, "check", {})
    database.update_job(j3, claimed_by=ida)
    got = [j["id"] for j in s.get(f"{env.url}/api/ui/jobs", params={"agent_id": ida}).json()["jobs"]]
    assert got == [j3, j1] and j2 not in got


def test_per_machine_rpo_ignores_other_busy_machines(env):
    """Loi tim ra khi do tai 200 may: RPO tung may lay tu N ban moi nhat cua CA tai khoan -> may sao luu thua (hang
    tuan) canh may sao luu day (hang gio) roi khoi cua so, bi bao do du vua sao luu."""
    _ha, ida = enroll(env, "MAY-HANG-TUAN")
    _hb, idb = enroll(env, "MAY-CHU-FILE")
    uid = env.admin["id"]

    def rec(host, agent_id):
        bid = database.create_backup_record(uid, "v2-" + uuid.uuid4().hex * 2, ["D:\\x"], "selected")
        database.update_backup(bid, status="completed", host=host, agent_id=agent_id)
    rec("MAY-HANG-TUAN", ida)
    rec("MAY-CU", None)  # ban cu chua gan agent_id: khop theo ten may
    for _ in range(320):  # nhieu hon cua so 300 ban gan nhat
        rec("MAY-CHU-FILE", idb)
    s = login(env)
    agents = {a["name"]: a for a in s.get(f"{env.url}/api/ui/agents").json()["agents"]}
    assert agents["MAY-HANG-TUAN"]["rpo"]["status"] == "xanh", agents["MAY-HANG-TUAN"]
    assert agents["MAY-HANG-TUAN"]["last_backup"] and agents["MAY-CHU-FILE"]["rpo"]["status"] == "xanh"
    by_agent, by_host = database.latest_backups(uid)
    assert set(by_agent) == {ida, idb} and set(by_host) == {"MAY-CU"}


def test_agent_respects_busy_server_and_resends_final_status(env, tmp_path, monkeypatch):
    import agent.agent as A
    ident = enrolled_identity(env, path=tmp_path / "id.json")
    api = A.ServerApi(config.SERVER_URL, ident)
    assert A.ensure_enrolled(api, ident)
    api.on_call = lambda c: None
    gate = _gate(env)
    gate.limit = 0
    with pytest.raises(A.ServerBusy) as ei:
        api.poll(wait=10)
    assert 2 <= ei.value.retry_after <= 6
    assert api.pressure and api.rpc_known.is_set() and api.rpc_in_poll  # ke ca khi ban: biet server mang rpc
    gate.limit = 10

    jid = database.create_job(env.admin["id"], "check", {"full": False}, agent_id=ident.agent_id)
    assert api.poll()["id"] == jid
    monkeypatch.setattr(A, "RETRY_WAITS", (0, 0, 0))
    calls, real = [], api.s.post

    def flaky(url, **kw):
        calls.append(url)
        if len(calls) == 1:
            raise requests.ConnectionError("server het cho, tu choi ket noi")
        if len(calls) == 2:
            r = requests.Response()
            r.status_code, r._content = 503, b'{"error": "busy"}'
            return r
        return real(url, **kw)
    monkeypatch.setattr(api.s, "post", flaky)
    api.update(jid, status="completed", progress=100, message="Xong", completed=True)
    assert len(calls) == 3 and database.get_job(jid)["status"] == "completed"
    # bao tien do (khong phai trang thai cuoi): mat 1 lan thi bo, khong gui lai
    calls.clear()

    def down(url, **kw):
        calls.append(url)
        raise requests.ConnectionError("mat ket noi")
    monkeypatch.setattr(api.s, "post", down)
    assert api.update(jid, progress=50) == {} and len(calls) == 1

    # server dong may: agent yeu cau server dong ket noi ngay sau khi tra loi (server go socket khoi danh sach ngay,
    # khong doi luong I/O cua no nhan ra agent da dong)
    sent = []

    def spy(url, **kw):
        sent.append((kw.get("headers") or {}).get("Connection"))
        return real(url, **kw)
    monkeypatch.setattr(api.s, "post", spy)
    monkeypatch.setitem(env.app.config, "open_sockets", lambda: config.CONNECTION_LIMIT)
    api.pressure = False
    assert api.update(jid, progress=60)["close"] is True and api.pressure
    api.update(jid, progress=70)
    monkeypatch.setitem(env.app.config, "open_sockets", lambda: 0)
    api.update(jid, progress=80)
    api.update(jid, progress=90)
    assert sent == [None, "close", "close", None] and not api.pressure


def test_telegram_batches_event_messages():
    sent, digests = [], []
    snd = notify.Sender(send=lambda ev, b: sent.append(ev["id"]),
                        digest=lambda evs: digests.append([e["id"] for e in evs]))
    snd.GAP = 0
    snd.flush([({"id": i, "level": "ok"}, True) for i in range(3)])
    assert sent == [0, 1, 2] and digests == []  # it su kien: tung tin co nut
    sent.clear()
    evs = [({"id": i, "level": "err" if i % 3 == 0 else "ok"}, True) for i in range(40)]
    snd.flush(evs)
    errs = [i for i in range(40) if i % 3 == 0]
    assert sent == errs[:snd.MAX_EACH]  # canh bao / loi gui rieng (toi da MAX_EACH)
    assert digests == [[i for i in range(40) if i not in errs[:snd.MAX_EACH]]]  # con lai: 1 tin tom tat


def test_telegram_429_waits_then_resends(monkeypatch):
    calls = []

    class R:
        def __init__(self, code, body):
            self.status_code, self._b = code, body

        def json(self):
            return self._b
    answers = [R(429, {"ok": False, "parameters": {"retry_after": 0.01}}), R(200, {"ok": True, "result": {"message_id": 7}})]
    monkeypatch.setattr(notify.requests, "post", lambda *a, **k: (calls.append(1), answers[len(calls) - 1])[1])
    assert notify.telegram("sendMessage", "t", chat_id=1, text="x") == {"message_id": 7}
    assert len(calls) == 2
