"""
Nhieu may that su: moi agent co danh tinh + khoa rieng (dang ky bang ma dang ky, khong bang token tai khoan), job giao
dung may, long-poll nhan viec ngay, kenh dieu khien nguoc (duyet thu muc khong can mo cong tren agent), proxy kho qua
server, khoa / go may (go = thu hoi, khong tu dang ky lai), nang cap CSDL cu.
"""
from pathlib import Path
import json
import hashlib
import os
import sqlite3
import threading
import time
import uuid

import pytest
import requests
from werkzeug.serving import make_server

from shared import config, database
from tests.agent_helpers import enroll as _enroll, make_code
from tests.core_helpers import FAST_SCRYPT, PASSWORD, SMALL, file_hashes, write


def login(env, username="admin", password="admin-pass-123"):
    s = requests.Session()
    r = s.post(f"{env.url}/api/ui/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    s.headers["X-CSRF-Token"] = r.json()["csrf"]
    return s


def enroll(env, host, code=None):
    """Dang ky 1 may cho admin bang ma dang ky (nhu Them may tren app) -> (header khoa may, agent_id)."""
    return _enroll(env.url, env.admin, host, code)


def poll(env, h, **params):
    return requests.get(f"{env.url}/api/jobs/poll", headers=h, params=params, timeout=40)


def test_enroll_per_machine_key_and_wrong_key(env):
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
    # ma sai / gia tri bat ky -> khong dang ky duoc
    for h in ({"X-Enroll-Token": "dk_sai"}, {"X-Enroll-Token": "sai"}, {}):
        r = requests.post(f"{env.url}/api/agents/enroll", headers=h, json={"agent_uid": str(uuid.uuid4()), "hostname": "X"})
        assert r.status_code == 401 and r.json()["error"] == "enroll_bad_code", r.text
    s = login(env)
    agents = s.get(f"{env.url}/api/ui/agents").json()["agents"]
    assert {a["name"] for a in agents} == {"MAY-KE-TOAN", "MAY-KHO"} and all(a["enrolled"] for a in agents)


def test_jobs_go_to_right_machine_and_restart_keeps_them_apart(env):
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


def test_restore_defaults_to_source_machine(env):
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


def test_longpoll_receives_job_on_creation(env):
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


def test_control_channel_browses_folders_via_server(env, tmp_path, monkeypatch):
    import agent.agent as A
    from agent.control import ControlChannel
    from agent.identity import Identity
    (tmp_path / "Du lieu" / "Hợp đồng").mkdir(parents=True)
    (tmp_path / "Du lieu" / "bao_cao.docx").write_bytes(b"x" * 10)
    monkeypatch.setattr(config, "AGENT_TOKEN", make_code(env.admin))
    ident = Identity(str(tmp_path / "id.json"))
    api = A.ServerApi(config.SERVER_URL, ident)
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
    finally:
        ch.stop()


def test_offline_machine_reports_clear_error(env):
    ha, ida = enroll(env, "MAY-TAT")
    s = login(env)
    r = s.get(f"{env.url}/api/ui/agents/{ida}/fs/quick")
    assert r.status_code == 503 and r.json()["error"] == "agent_offline"


def test_block_and_remove_machine_no_self_reenroll(env, tmp_path):
    import agent.agent as A
    from agent.identity import Identity
    cfg = Path(config.AGENT_CONFIG_FILE)
    code = make_code(env.admin)
    cfg.write_bytes(f"SERVER_URL={env.url}\r\nAGENT_TOKEN={code}\r\n# ghi chú tiếng Việt\r\nENGINE=v1\r\n".encode())
    ident = Identity(str(tmp_path / "id.json"))
    api = A.ServerApi(config.SERVER_URL, ident)
    assert A.ensure_enrolled(api, ident) and ident.enrolled
    # dang ky xong: ma bi xoa khoi agent_config.txt (moi dong khac giu nguyen tung byte), khong luu ma o dau ca
    assert cfg.read_bytes() == f"SERVER_URL={env.url}\r\nAGENT_TOKEN=\r\n# ghi chú tiếng Việt\r\nENGINE=v1\r\n".encode()
    assert code not in (tmp_path / "id.json").read_text(encoding="utf-8") and not config.AGENT_TOKEN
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
    # go may = thu hoi: khoa cu het hieu luc va agent KHONG tu dang ky lai (truoc day may bi go tu quay ve ngay)
    assert s.delete(f"{env.url}/api/ui/agents/{aid}").ok
    with pytest.raises(A.AgentUnauthorized, match="mã đăng ký mới"):
        api.poll()
    assert A.try_enroll(api, ident, set()) is False  # khong co ma moi
    # dan lai dung ma cu: agent bo qua (da dung de dang ky), server cung tu choi (ma 1 lan da dung het)
    cfg.write_text(f"AGENT_TOKEN={code}\n", encoding="utf-8")
    assert A.try_enroll(api, ident, set()) is False
    r = requests.post(f"{env.url}/api/agents/enroll", headers={"X-Enroll-Token": code},
                      json={"agent_uid": ident.agent_uid, "hostname": "MAY-GO"})
    assert r.status_code == 401 and r.json()["error"] == "enroll_used"
    assert database.get_agent(aid) is None
    # quan tri tao ma moi -> may dang ky lai duoc (ban ghi moi), ma moi cung bi xoa khoi file
    new = make_code(env.admin)
    cfg.write_text(f"SERVER_URL={env.url}\nAGENT_TOKEN={new}\n", encoding="utf-8")
    assert A.try_enroll(api, ident, set()) is True and ident.agent_id != aid
    assert api.poll() is None
    assert cfg.read_text(encoding="utf-8") == f"SERVER_URL={env.url}\nAGENT_TOKEN=\n"
    # khoa nam trong file danh tinh, nap lai duoc
    again = Identity(str(tmp_path / "id.json"))
    assert (again.agent_key, again.agent_uid, again.enrolled_with) == (ident.agent_key, ident.agent_uid,
                                                                       ident.enrolled_with)


def test_account_token_refused_for_agents_old_machine_recognized(env):
    """Token tai khoan tung nam tren moi may tram = khoa chu: nay khong mo duoc bat ky API agent nao, khong dang ky duoc
    may; may cu (tu thoi dung token) dang ky bang ma thi nhan lai ban ghi cu."""
    h = {"X-Auth-Token": env.admin["token"], "X-Agent-Host": "MAY-CU"}
    r = poll(env, h)
    assert r.status_code == 401 and r.json()["error"] == "agent_unauthorized" and "Token tài khoản" in r.json()["message"]
    for method, path in (("get", "/api/agent/rpc"), ("get", "/api/storage/backups"), ("put", "/api/storage/backups/a.bkup"),
                         ("get", "/api/kho/snapshots"), ("post", "/api/jobs/1/update")):
        r = requests.request(method, f"{env.url}{path}", headers=h, timeout=10)
        assert r.status_code == 401, (path, r.status_code)
    for kw in ({"headers": {"X-Auth-Token": env.admin["token"]}}, {"headers": {"X-Enroll-Token": env.admin["token"]}},
               {"json_code": env.admin["token"]}):
        body = {"agent_uid": str(uuid.uuid4()), "hostname": "MAY-CU"}
        if "json_code" in kw:
            body["code"] = kw["json_code"]
        r = requests.post(f"{env.url}/api/agents/enroll", headers=kw.get("headers"), json=body, timeout=10)
        assert r.status_code == 401 and r.json()["error"] == "account_token", r.text
    assert database.list_agents(env.admin["id"]) == []
    # ban ghi may cu (tao tu thoi agent dung token tai khoan): chua co danh tinh
    with database.get_db() as c:
        c.execute("INSERT INTO agents (user_id, hostname, last_seen) VALUES (?, 'MAY-CU', ?)",
                  (env.admin["id"], database.now_iso()))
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


def test_kho_proxy_via_server_with_machine_key(env, kho_srv, tmp_path):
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


def test_large_snapshot_goes_through_the_proxy(env, kho_srv, monkeypatch):
    """May co hang trieu file: danh muc snapshot lon hon gioi han cua 1 pack. Server truoc day tu choi 413 -> moi lan
    sao luu qua server deu hong o buoc cuoi, sau khi da gui het du lieu."""
    from core.repo_local import SNAP_MAGIC
    from server.routes import storage
    ha, _ = enroll(env, "MAY-A")
    monkeypatch.setattr(storage, "MAX_PACK_SIZE", 1000)
    body = SNAP_MAGIC + os.urandom(2 * 1024 * 1024)
    name = hashlib.sha256(body).hexdigest()
    r = requests.put(f"{env.url}/api/kho/snapshots/{name}", data=body, headers=ha, timeout=30)
    assert r.status_code in (200, 201), r.text
    assert (kho_srv / "snapshots" / name).read_bytes() == body
    r = requests.put(f"{env.url}/api/kho/packs/{name}", data=body, headers=ha, timeout=30)
    assert r.status_code == 413  # pack thi van gioi han


def test_v2_agent_sends_via_server_by_default(env, kho_srv, tmp_path, monkeypatch):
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
    monkeypatch.setattr(config, "AGENT_TOKEN", make_code(env.admin))
    ident = Identity(str(tmp_path / "id.json"))
    api = A.ServerApi(config.SERVER_URL, ident)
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


def test_job_stalls_when_machine_goes_silent(env):
    ha, ida = enroll(env, "MAY-A")
    jid = database.create_job(env.admin["id"], "check", {}, agent_id=ida)
    assert poll(env, ha).json()["job"]["id"] == jid
    old = "2020-01-01T00:00:00+07:00"
    with database.get_db() as c:
        c.execute("UPDATE jobs SET updated_at=? WHERE id=?", (old, jid))
        c.execute("UPDATE agents SET last_seen=? WHERE id=?", (old, ida))
    assert database.fail_stale_jobs() == [jid]
    assert database.get_job(jid)["status"] == "failed"


def test_migrates_old_db_with_unique_agent_hostname(tmp_path, monkeypatch):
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


def test_schedule_targets_right_machine(env):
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


def test_file_backup_to_kho_needs_no_destination(env):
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


def test_address_for_other_machines_is_not_localhost(env):
    from server import netinfo
    s = login(env)
    d = s.get(f"{env.url}/api/ui/enroll").json()
    assert "token" not in d and "config_text" not in d and env.admin["token"] not in json.dumps(d)  # khong lo token
    assert d["addresses"]["candidates"] and d["server_url"]
    r = s.post(f"{env.url}/api/ui/enroll-tokens", json={})
    assert r.status_code == 201 and f"SERVER_URL={d['server_url']}" in r.json()["config_text"]
    assert s.post(f"{env.url}/api/ui/settings/public-url", json={"url": "http://127.0.0.1:5000"}).status_code == 400
    assert s.post(f"{env.url}/api/ui/settings/public-url", json={"url": "http://pc-nha.tail1234.ts.net:5000"}).ok
    d = s.get(f"{env.url}/api/ui/enroll").json()
    assert d["server_url"] == "http://pc-nha.tail1234.ts.net:5000"
    d = s.post(f"{env.url}/api/ui/enroll-tokens", json={}).json()
    assert "SERVER_URL=http://pc-nha.tail1234.ts.net:5000\n" in d["config_text"]
    assert "-ServerUrl http://pc-nha.tail1234.ts.net:5000 -Token dk_" in d["install_cmd"]
    assert netinfo.is_loopback_url("http://localhost:5000") and not netinfo.is_loopback_url("http://100.64.1.2:5000")
