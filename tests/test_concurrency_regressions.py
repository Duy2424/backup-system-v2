"""Loi tim ra khi ra soat toan bo ma nguon sau dot do ap luc: tranh chap giua cac luong / lan gui lai."""
import threading
import uuid

import requests

from server import monitor
from shared import database
from tests.test_multi_machine import enroll, login, poll


def _done(env, h, jid, payload):
    r = requests.post(f"{env.url}/api/jobs/{jid}/backup_done", headers=h, json=payload, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def test_files_plus_config_job_records_both_backups(env):
    """1 job "file (chep ra noi luu) + cau hinh he thong" bao 2 lan: ban chep file roi snapshot cau hinh. Truoc khi
    sua, lan bao thu 2 bi coi la gui trung -> snapshot cau hinh khong co ban ghi, khong khoi phuc duoc tu app."""
    h, aid = enroll(env, "MAY-FILE-CAU-HINH")
    uid = env.admin["id"]
    jid = database.create_job(uid, "backup", {"components": ["files", "network"], "dest": "E:\\B"}, agent_id=aid)
    assert poll(env, h).json()["job"]["id"] == jid
    copy = {"engine": "copy", "components": ["files"],
            "copy": {"dest": "E:\\B", "mode": "replace", "files": 3, "bytes": 30,
                     "items": [{"source": "D:\\Data", "kind": "dir", "target": "E:\\B\\Data", "replaced": False}]}}
    v2 = {"engine": "v2", "filename": "v2-" + uuid.uuid4().hex * 2, "components": ["network"], "size": 10,
          "snapshot_summary": {"total_files": 1}, "stats": {"files": 1}}
    a = _done(env, h, jid, copy)
    b = _done(env, h, jid, v2)
    assert not a.get("duplicate") and not b.get("duplicate") and a["backup_id"] != b["backup_id"]
    # agent gui lai tung bao cao (mat tra loi): khong tao them ban nao
    assert _done(env, h, jid, copy) == {"ok": True, "backup_id": a["backup_id"], "duplicate": True}
    assert _done(env, h, jid, v2) == {"ok": True, "backup_id": b["backup_id"], "duplicate": True}
    files = {x["filename"] for x in database.list_backups(uid)}
    assert len(files) == 2 and v2["filename"] in files
    assert any(f.startswith("copy_") and f.endswith(f"_{jid}") for f in files)
    # "_" trong LIKE la ky tu dai dien: ban chep cua job 15 khong duoc bi nham la cua job 5
    other = database.create_user("nguoi-khac", "mat-khau-dai-8")
    database.create_backup_record(other, "copy_20260101_000000_15", [], "selected")
    assert database.find_backup(other, copy_of_job=5) is None
    assert database.find_backup(other, copy_of_job=15)["filename"] == "copy_20260101_000000_15"


def test_cancel_just_claimed_job_does_not_overwrite_status(env, monkeypatch):
    """Bam Huy dung luc may nhan job: truoc day job dang chay bi ghi 'cancelled' (bao cao cua agent bi bo qua)."""
    _, aid = enroll(env, "MAY-HUY")
    uid = env.admin["id"]
    jid = database.create_job(uid, "check", {"full": False}, agent_id=aid)
    real = database._one
    state = {"done": False}

    def race(conn, sql, args=()):  # lan doc trong cancel_job thay 'pending', ngay sau do may nhan job
        row = real(conn, sql, args)
        if not state["done"] and sql.startswith("SELECT * FROM jobs WHERE id=?"):
            state["done"] = True
            t = threading.Thread(target=lambda: database.claim_next_job(uid, aid))
            t.start()
            t.join()
        return row
    monkeypatch.setattr(database, "_one", race)
    database.cancel_job(jid)
    monkeypatch.setattr(database, "_one", real)
    j = database.get_job(jid)
    assert j["status"] == "running" and j["cancel_requested"] == 1  # agent se tu dung, bao 'cancelled' that


def test_failure_report_after_early_done_report(env):
    """Ap profile mang / khoi phuc doi IP: agent bao xong TRUOC (ket noi co the bi cat), buoc sau loi -> phai thanh
    that bai (truoc day app van hien 'Hoan tat' kem thong bao loi, khong canh bao)."""
    h, aid = enroll(env, "MAY-AP-PROFILE")
    hb, _ = enroll(env, "MAY-KHAC")
    uid = env.admin["id"]
    jid = database.create_job(uid, "check", {"full": False}, agent_id=aid)
    assert poll(env, h).json()["job"]["id"] == jid
    url = f"{env.url}/api/jobs/{jid}/update"
    requests.post(url, headers=h, json={"status": "completed", "progress": 100, "completed": True}, timeout=10)
    # may khac (cung tai khoan) khong doi duoc ket qua job khong phai cua no
    requests.post(url, headers=hb, json={"status": "failed", "message": "Lỗi: gia"}, timeout=10)
    assert database.get_job(jid)["status"] == "completed"
    requests.post(url, headers=h, json={"status": "failed", "message": "Lỗi: 1 bước lỗi"}, timeout=10)
    j = database.get_job(jid)
    assert j["status"] == "failed" and j["message"] == "Lỗi: 1 bước lỗi"
    # huy roi thi khong doi nua
    requests.post(url, headers=h, json={"status": "cancelled"}, timeout=10)
    assert database.get_job(jid)["status"] == "failed"


def test_job_error_while_assigning_frees_machine(env):
    """Router bi xoa truoc khi may nhan job sao luu router: job that bai, may khong bi ghi la dang chay job do."""
    h, aid = enroll(env, "MAY-ROUTER")
    uid = env.admin["id"]
    jid = database.create_job(uid, "router_backup", {"router_id": 999999, "router_name": "R"}, agent_id=aid)
    assert poll(env, h).json()["job"] is None
    assert database.get_job(jid)["status"] == "failed"
    assert database.get_agent(aid)["current_job"] is None
    s = login(env)
    agents = {a["id"]: a for a in s.get(f"{env.url}/api/ui/agents").json()["agents"]}
    assert agents[aid]["current_job"] is None


def test_rpo_check_from_two_threads_no_duplicate_alert(env, monkeypatch):
    sent = []
    gate = threading.Barrier(2)
    real = monitor.overview_v2

    def slow(uid, *a, **kw):
        try:
            gate.wait(timeout=0.5)  # 2 luong cung tinh xong RPO cung luc (truoc day ca 2 cung bao)
        except threading.BrokenBarrierError:
            pass
        return real(uid, *a, **kw)
    monkeypatch.setattr(monitor, "overview_v2", slow)
    database.set_setting(f"rpo_state_{env.admin['id']}", "xanh")
    ts = [threading.Thread(target=monitor.check_user, args=(env.admin, lambda *a, **k: sent.append(a)))
          for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(sent) == 1  # chua co ban sao luu nao -> doi mau 1 lan, 1 tin


def test_write_lock_timeout_once_per_transaction(env, monkeypatch):
    monkeypatch.setattr(database, "WRITE_WAIT", 0.2)
    held, release = threading.Event(), threading.Event()

    def holder():
        with database.get_db() as conn:
            conn.execute("UPDATE users SET role=role WHERE id=?", (env.admin["id"],))
            held.set()
            release.wait(5)
    t = threading.Thread(target=holder)
    t.start()
    held.wait(5)
    import time
    t0 = time.monotonic()
    calls = []
    real = database._WRITE.acquire
    monkeypatch.setattr(database, "_WRITE", type("L", (), {"acquire": lambda self, **k: (calls.append(1), real(**k))[1],
                                                           "release": database._WRITE.release})())
    try:
        with database.get_db() as conn:
            conn.execute("SELECT 1")
            conn._want_write("UPDATE x")
            conn._want_write("INSERT y")
            conn._want_write("DELETE z")
            assert len(calls) == 1 and conn._gave_up
    finally:
        release.set()
        t.join()
    assert time.monotonic() - t0 < 1.0
