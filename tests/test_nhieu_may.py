"""
Nhieu may that su: moi agent co danh tinh + khoa rieng, job giao dung may, long-poll nhan viec ngay,
kenh dieu khien nguoc (duyet thu muc khong can mo cong tren agent), proxy kho qua server, khoa / go may,
nang cap CSDL cu.
"""
import json
import os
import sqlite3
import threading
import time
import uuid

import pytest
import requests
from werkzeug.serving import make_server

from shared import config, database
from tests.core_helpers import FAST_SCRYPT, PASSWORD, SMALL, file_hashes, write


def login(env, username="admin", password="admin-pass-123"):
    s = requests.Session()
    r = s.post(f"{env.url}/api/ui/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    s.headers["X-CSRF-Token"] = r.json()["csrf"]
    return s


def enroll(env, host, token=None):
    uid = str(uuid.uuid4())
    r = requests.post(f"{env.url}/api/agents/enroll", headers={"X-Auth-Token": token or env.admin["token"]},
                      json={"agent_uid": uid, "hostname": host, "version": "test", "engine": "v1"})
    assert r.status_code == 201, r.text
    d = r.json()
    return {"X-Agent-Id": uid, "X-Agent-Key": d["agent_key"]}, d["agent_id"]


def poll(env, h, **params):
    return requests.get(f"{env.url}/api/jobs/poll", headers=h, params=params, timeout=40)


def test_dang_ky_may_khoa_rieng_va_sai_khoa(env):
    ha, ida = enroll(env, "MAY-KE-TOAN")
    hb, idb = enroll(env, "MAY-KHO")
    assert ida != idb
    assert poll(env, ha).status_code == 200 and poll(env, hb).status_code == 200
    sai = dict(ha, **{"X-Agent-Key": "khong-dung"})
    r = poll(env, sai)
    assert r.status_code == 401 and r.json()["error"] == "agent_unauthorized"
    # CSDL chi giu SHA-256 cua khoa, khong giu khoa
    a = database.get_agent(ida)
    assert a["key_hash"] != ha["X-Agent-Key"] and len(a["key_hash"]) == 64
    # token sai -> khong dang ky duoc
    r = requests.post(f"{env.url}/api/agents/enroll", headers={"X-Auth-Token": "sai"},
                      json={"agent_uid": str(uuid.uuid4()), "hostname": "X"})
    assert r.status_code == 401
    s = login(env)
    agents = s.get(f"{env.url}/api/ui/agents").json()["agents"]
    assert {a["name"] for a in agents} == {"MAY-KE-TOAN", "MAY-KHO"} and all(a["enrolled"] for a in agents)


def test_job_giao_dung_may_va_khoi_dong_lai_khong_dung_viec_may_khac(env):
    ha, ida = enroll(env, "MAY-A")
    hb, idb = enroll(env, "MAY-B")
    s = login(env)
    body = {"components": ["ipv4"], "agent_id": idb}
    r = s.post(f"{env.url}/api/ui/backups", json=body)
    assert r.status_code == 201, r.text
    job = r.json()["job"]
    assert job["agent_id"] == idb and job["agent_name"] == "MAY-B"
    assert poll(env, ha).json()["job"] is None  # may A khong lay duoc viec cua may B
    got = poll(env, hb).json()["job"]
    assert got["id"] == job["id"]
    assert database.get_job(job["id"])["claimed_by"] == idb
    # may A khoi dong lai: KHONG duoc danh that bai job dang chay tren may B
    poll(env, ha, startup=1)
    assert database.get_job(job["id"])["status"] == "running"
    # may B khoi dong lai: job cua chinh no moi bi danh that bai
    poll(env, hb, startup=1)
    assert database.get_job(job["id"])["status"] == "failed"
    # chon may cua tai khoan khac / may khong ton tai -> 404
    assert s.post(f"{env.url}/api/ui/backups", json={"components": ["ipv4"], "agent_id": 99999}).status_code == 404


def test_khoi_phuc_mac_dinh_ve_may_da_sao_luu(env):
    ha, ida = enroll(env, "MAY-A")
    hb, idb = enroll(env, "MAY-B")
    s = login(env)
    jid = s.post(f"{env.url}/api/ui/backups", json={"components": ["ipv4"], "agent_id": ida}).json()["job"]["id"]
    assert poll(env, ha).json()["job"]["id"] == jid
    sid = "a" * 64
    r = requests.post(f"{env.url}/api/jobs/{jid}/backup_done", headers=ha,
                      json={"engine": "v2", "filename": f"v2-{sid}", "components": ["ipv4"], "size": 10,
                            "stats": {"files": 1}})
    assert r.status_code == 200, r.text
    bid = r.json()["backup_id"]
    assert database.get_backup(bid)["agent_id"] == ida and database.get_backup(bid)["host"] == "MAY-A"
    j = s.post(f"{env.url}/api/ui/backups/{bid}/restore", json={"dry_run": True}).json()["job"]
    assert j["agent_id"] == ida  # khong chon may -> ve chinh may da tao ban sao luu
    j2 = s.post(f"{env.url}/api/ui/backups/{bid}/restore", json={"dry_run": False, "agent_id": idb}).json()["job"]
    assert j2["agent_id"] == idb  # dung lai tren may khac (K2)


def test_long_poll_nhan_viec_ngay_khi_tao(env):
    ha, ida = enroll(env, "MAY-A")
    out = {}

    def waiter():
        t0 = time.monotonic()
        out["job"] = poll(env, ha, wait=15).json()["job"]
        out["secs"] = time.monotonic() - t0
    th = threading.Thread(target=waiter)
    th.start()
    time.sleep(0.5)
    jid = database.create_job(env.admin["id"], "check", {"full": False}, agent_id=ida)
    th.join(20)
    assert out["job"]["id"] == jid
    assert out["secs"] < 5, out  # khong phai cho het 15 giay


def test_kenh_dieu_khien_duyet_thu_muc_qua_server(env, tmp_path, monkeypatch):
    import agent.agent as A
    from agent.control import ControlChannel
    from agent.identity import Identity
    (tmp_path / "Du lieu" / "Hợp đồng").mkdir(parents=True)
    (tmp_path / "Du lieu" / "bao_cao.docx").write_bytes(b"x" * 10)
    monkeypatch.setattr(config, "AGENT_TOKEN", env.admin["token"])
    ident = Identity(str(tmp_path / "id.json"))
    api = A.ServerApi(config.SERVER_URL, env.admin["token"], ident)
    assert A.ensure_enrolled(api, ident)
    ch = ControlChannel(api, wait=2)
    ch.start()
    try:
        s = login(env)
        aid = ident.agent_id
        deadline = time.time() + 10
        while time.time() < deadline and not any(a["connected"] for a in s.get(f"{env.url}/api/ui/agents").json()["agents"]):
            time.sleep(0.2)
        r = s.get(f"{env.url}/api/ui/agents/{aid}/fs/list", params={"path": str(tmp_path / "Du lieu")})
        assert r.status_code == 200, r.text
        d = r.json()
        assert [f["name"] for f in d["folders"]] == ["Hợp đồng"] and [f["name"] for f in d["files"]] == ["bao_cao.docx"]
        info = s.get(f"{env.url}/api/ui/agents/{aid}/sysinfo").json()
        assert info["hostname"] and info["agent_version"] == config.VERSION
        # giao dien web cu (khong chon may) cung di qua kenh nguoc
        assert s.get(f"{env.url}/api/ui/fs/quick").status_code == 200
    finally:
        ch.stop()


def test_may_offline_bao_loi_ro_rang(env):
    ha, ida = enroll(env, "MAY-TAT")
    s = login(env)
    r = s.get(f"{env.url}/api/ui/agents/{ida}/fs/quick")
    assert r.status_code == 503 and r.json()["error"] == "agent_offline"


def test_khoa_may_go_may_va_dang_ky_lai(env, tmp_path, monkeypatch):
    import agent.agent as A
    from agent.identity import Identity
    monkeypatch.setattr(config, "AGENT_TOKEN", env.admin["token"])
    ident = Identity(str(tmp_path / "id.json"))
    api = A.ServerApi(config.SERVER_URL, env.admin["token"], ident)
    assert A.ensure_enrolled(api, ident) and ident.enrolled
    aid = ident.agent_id
    s = login(env)
    assert s.patch(f"{env.url}/api/ui/agents/{aid}", json={"disabled": True, "display_name": "Kế toán 01"}).ok
    with pytest.raises(A.AgentDisabled):
        api.poll()
    # job khong giao duoc cho may bi khoa
    assert s.post(f"{env.url}/api/ui/backups", json={"components": ["ipv4"], "agent_id": aid}).status_code == 409
    assert s.patch(f"{env.url}/api/ui/agents/{aid}", json={"disabled": False}).ok
    assert api.poll() is None
    assert database.get_agent(aid)["display_name"] == "Kế toán 01"
    # go may -> khoa cu het hieu luc -> agent dang ky lai, duoc ban ghi moi
    assert s.delete(f"{env.url}/api/ui/agents/{aid}").ok
    with pytest.raises(PermissionError, match="agent_unauthorized"):
        api.poll()
    ident.forget_key()
    api.apply_auth()
    assert A.ensure_enrolled(api, ident) and ident.agent_id != aid
    assert api.poll() is None
    # khoa nam trong file danh tinh, nap lai duoc
    again = Identity(str(tmp_path / "id.json"))
    assert again.agent_key == ident.agent_key and again.agent_uid == ident.agent_uid


def test_agent_cu_dung_token_van_chay_va_duoc_nhan_lai_khi_dang_ky(env):
    h = {"X-Auth-Token": env.admin["token"], "X-Agent-Host": "MAY-CU"}
    assert poll(env, h).status_code == 200
    old = [a for a in database.list_agents(env.admin["id"]) if a["hostname"] == "MAY-CU"]
    assert len(old) == 1 and old[0]["agent_uid"] is None
    hk, aid = enroll(env, "MAY-CU")
    assert aid == old[0]["id"]  # nhan lai ban ghi cu, khong thanh 2 may
    assert len([a for a in database.list_agents(env.admin["id"]) if a["hostname"] == "MAY-CU"]) == 1


@pytest.fixture()
def kho_srv(tmp_path, monkeypatch):
    from kho.app import create_app
    app = create_app(tmp_path / "kho")
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "KHO_URL", f"http://127.0.0.1:{srv.port}")
    monkeypatch.setattr(config, "KHO_DIR", "")
    yield tmp_path / "kho"
    srv.shutdown()


def test_proxy_kho_qua_server_bang_khoa_may(env, kho_srv, tmp_path):
    from core.repo_http import HttpRepo
    from core.repository import Repository, init_repo
    ha, ida = enroll(env, "MAY-A")
    base = f"{env.url}/api/kho"
    # khong co khoa may -> bi tu choi ngay o server, khong toi duoc kho
    assert requests.get(f"{base}/snapshots").status_code == 401
    assert requests.delete(f"{base}/config", headers=ha).status_code == 405  # khong co lenh xoa
    assert requests.get(f"{base}/../etc", headers=ha).status_code in (404, 405)
    repo = init_repo(HttpRepo(base, headers=ha, retries=1, backoff=0), PASSWORD, SMALL, 256 * 1024, scrypt=FAST_SCRYPT)
    src = tmp_path / "DuLieu"
    write(src / "a.txt", "nội dung".encode() * 1000)
    write(src / "con" / "b.bin", os.urandom(200_000))
    sid = repo.backup([str(src)])["snapshot_id"]
    again = Repository.open(HttpRepo(base, headers=ha, retries=1, backoff=0), PASSWORD)
    out = tmp_path / "out"
    again.restore(sid, str(out))
    assert file_hashes(out / "DuLieu") == file_hashes(src)
    assert (kho_srv / "snapshots" / sid).is_file()  # du lieu nam trong kho that phia sau server
    assert requests.get(f"{base}/packs", headers=ha).json()["packs"]


def test_agent_v2_mac_dinh_gui_qua_server(env, kho_srv, tmp_path, monkeypatch):
    import agent.agent as A
    from agent.identity import Identity
    from core.repo_http import HttpRepo
    from core.repository import init_repo
    ha, _ = enroll(env, "PC-KHOI-TAO")
    init_repo(HttpRepo(f"{env.url}/api/kho", headers=ha, retries=1, backoff=0), PASSWORD, SMALL, 256 * 1024,
              scrypt=FAST_SCRYPT)
    (tmp_path / "pw.txt").write_text(PASSWORD, encoding="utf-8")
    monkeypatch.setattr(config, "ENGINE", "v2")
    monkeypatch.setattr(config, "V2_REPO", "server")
    monkeypatch.setattr(config, "V2_PASSWORD_FILE", str(tmp_path / "pw.txt"))
    monkeypatch.setattr(config, "AGENT_TOKEN", env.admin["token"])
    ident = Identity(str(tmp_path / "id.json"))
    api = A.ServerApi(config.SERVER_URL, env.admin["token"], ident)
    monkeypatch.setattr(A, "_api", api)
    monkeypatch.setattr(A, "_v2", None)
    assert A.ensure_enrolled(api, ident)
    data = tmp_path / "Data"
    write(data / "x.txt", b"hello" * 500)
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"], "paths": [str(data)]},
                              agent_id=ident.agent_id)
    A.run_job(api, api.poll())
    j = database.get_job(jid)
    assert j["status"] == "completed", j["message"]
    b = database.get_backup(j["backup_id"])
    assert b["filename"].startswith("v2-") and b["agent_id"] == ident.agent_id


def test_tac_vu_treo_khi_may_mat_lien_lac(env):
    ha, ida = enroll(env, "MAY-A")
    jid = database.create_job(env.admin["id"], "check", {}, agent_id=ida)
    assert poll(env, ha).json()["job"]["id"] == jid
    old = "2020-01-01T00:00:00+07:00"
    with database.get_db() as c:
        c.execute("UPDATE jobs SET updated_at=? WHERE id=?", (old, jid))
        c.execute("UPDATE agents SET last_seen=? WHERE id=?", (old, ida))
    assert database.fail_stale_jobs() == [jid]
    assert database.get_job(jid)["status"] == "failed"


def test_nang_cap_csdl_cu_bang_agents_unique_hostname(tmp_path, monkeypatch):
    db = tmp_path / "cu.db"
    c = sqlite3.connect(db)
    c.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user', token TEXT UNIQUE NOT NULL, encryption_key TEXT NOT NULL, created_at TIMESTAMP);
        INSERT INTO users (username, password, role, token, encryption_key) VALUES ('admin', 'x$y', 'admin', 'tok', 'k');
        CREATE TABLE agents (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, hostname TEXT NOT NULL,
            ip TEXT, version TEXT, platform TEXT, browser_port INTEGER, current_job INTEGER, last_seen TIMESTAMP,
            UNIQUE (user_id, hostname));
        INSERT INTO agents (user_id, hostname, ip, last_seen) VALUES (1, 'PC-CU', '10.0.0.5', '2026-12-01T00:00:00+07:00');
    """)
    c.commit()
    c.close()
    monkeypatch.setattr(config, "DB_PATH", str(db))
    database.init_db()
    database.init_db()  # chay lai khong loi
    a = database.list_agents(1)
    assert len(a) == 1 and a[0]["hostname"] == "PC-CU" and a[0]["ip"] == "10.0.0.5" and a[0]["agent_uid"] is None
    # 2 may trung ten nhung khac danh tinh cung ton tai duoc (may nhan ban)
    database.enroll_agent(1, str(uuid.uuid4()), "PC-CU")
    database.enroll_agent(1, str(uuid.uuid4()), "PC-CU")
    assert len(database.list_agents(1)) == 2
    with database.get_db() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
    assert {"agent_id", "claimed_by"} <= cols


def test_lich_giao_cho_dung_may(env):
    from server import scheduler
    ha, ida = enroll(env, "MAY-A")
    hb, idb = enroll(env, "MAY-B")
    s = login(env)
    r = s.post(f"{env.url}/api/ui/schedules", json={"name": "Đêm", "schedule_type": "daily", "time_of_day": "02:00",
                                                     "components": ["ipv4"], "agent_id": idb})
    assert r.status_code == 201, r.text
    sc = r.json()["schedule"]
    assert sc["agent_id"] == idb and sc["agent_name"] == "MAY-B"
    with database.get_db() as c:
        c.execute("UPDATE schedules SET next_run='2020-01-01T00:00:00' WHERE id=?", (sc["id"],))
    assert scheduler.check_due() == 1
    assert poll(env, ha).json()["job"] is None
    assert json.loads(json.dumps(poll(env, hb).json()["job"]["params"]))["schedule_id"] == sc["id"]


def test_sao_luu_file_vao_kho_khong_can_noi_luu(env):
    """storage=kho (app desktop): file vao kho tap trung (ma hoa, khu trung lap, len cloud duoc) - chi can nguon."""
    from server import scheduler
    h, aid = enroll(env, "MAY-KT")
    s = login(env)
    base = {"components": ["files"], "agent_id": aid, "storage": "kho"}
    r = s.post(f"{env.url}/api/ui/backups", json={**base, "paths": []})
    assert r.status_code == 400 and r.json()["error"] == "no_paths"
    r = s.post(f"{env.url}/api/ui/backups", json={**base, "paths": [r"D:\KeToan"]})
    assert r.status_code == 201, r.text
    p = poll(env, h).json()["job"]["params"]
    assert p["paths"] == [r"D:\KeToan"] and "dest" not in p and "copy_mode" not in p
    # che do chep file van bat buoc noi luu
    r = s.post(f"{env.url}/api/ui/backups", json={"components": ["files"], "agent_id": aid, "paths": [r"D:\KeToan"]})
    assert r.status_code == 400 and r.json()["error"] == "no_dest"
    # lich vao kho: khong luu dest / copy_mode
    r = s.post(f"{env.url}/api/ui/schedules", json={**base, "name": "Kho đêm", "schedule_type": "daily",
                                                     "time_of_day": "01:00", "paths": [r"D:\KeToan"]})
    assert r.status_code == 201, r.text
    sc = r.json()["schedule"]
    assert sc["dest"] is None and sc["copy_mode"] is None
    with database.get_db() as c:
        c.execute("UPDATE schedules SET next_run='2020-01-01T00:00:00' WHERE id=?", (sc["id"],))
    assert scheduler.check_due() == 1
    p = poll(env, h).json()["job"]["params"]
    assert p["paths"] == [r"D:\KeToan"] and not p.get("dest")


def test_dia_chi_cho_may_khac_khong_phai_localhost(env):
    from server import netinfo
    s = login(env)
    d = s.get(f"{env.url}/api/ui/enroll").json()
    assert d["token"] == env.admin["token"] and "SERVER_URL=" in d["config_text"]
    assert d["addresses"]["candidates"]
    assert s.post(f"{env.url}/api/ui/settings/public-url", json={"url": "http://127.0.0.1:5000"}).status_code == 400
    assert s.post(f"{env.url}/api/ui/settings/public-url", json={"url": "http://pc-nha.tail1234.ts.net:5000"}).ok
    d = s.get(f"{env.url}/api/ui/enroll").json()
    assert d["server_url"] == "http://pc-nha.tail1234.ts.net:5000"
    assert netinfo.is_loopback_url("http://localhost:5000") and not netinfo.is_loopback_url("http://100.64.1.2:5000")
