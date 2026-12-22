"""
Ma dang ky may tram (thay token tai khoan tren may tram):
 - ma chi tra ve 1 lan luc tao, CSDL chi giu SHA-256; co han; dung cho so may dinh truoc (tru luot trong 1 giao dich)
 - het han / dung het / thu hoi -> tu choi; doan ma sai nhieu lan -> chan IP
 - agent: dang ky xong tu xoa ma khoi agent_config.txt (ghi tai cho, giu tung byte khac), khong dung lai ma da dung,
   bo token tai khoan cua ban cu con sot trong cau hinh
"""
import hashlib
import os
import platform
import sys
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from shared import config, database
from shared.text import os_name
from tests.agent_helpers import make_code
from tests.test_multi_machine import login


def enroll_raw(env, code, host="MAY-X", uid=None):
    return requests.post(f"{env.url}/api/agents/enroll", headers={"X-Enroll-Token": code} if code else {},
                         json={"agent_uid": uid or str(uuid.uuid4()), "hostname": host, "version": "test"}, timeout=10)


def test_code_shown_once_db_keeps_only_hash(env):
    s = login(env)
    r = s.post(f"{env.url}/api/ui/enroll-tokens", json={"hours": 48, "uses": 2, "note": "Phòng kế toán",
                                                         "server_url": "http://100.64.1.2:5000"})
    assert r.status_code == 201, r.text
    d = r.json()
    code, t = d["code"], d["token"]
    assert code.startswith("dk_") and len(code) > 30
    assert (t["max_uses"], t["uses"], t["status"], t["note"], t["created_by"]) == (2, 0, "active", "Phòng kế toán", "admin")
    assert f"SERVER_URL=http://100.64.1.2:5000\nAGENT_TOKEN={code}\n" in d["config_text"]
    assert d["install_cmd"].endswith(f"-ServerUrl http://100.64.1.2:5000 -Token {code}")
    # danh sach / CSDL khong bao gio co ma - chi co SHA-256
    listed = s.get(f"{env.url}/api/ui/enroll-tokens").json()["tokens"]
    assert [x["id"] for x in listed] == [t["id"]] and code not in str(listed)
    with database.get_db() as c:
        row = dict(c.execute("SELECT * FROM enroll_tokens WHERE id=?", (t["id"],)).fetchone())
    assert row["token_hash"] == hashlib.sha256(code.encode()).hexdigest()
    assert code not in str(row.values())
    # tham so: gioi han tren / duoi, dia chi sai, chua dang nhap
    big = s.post(f"{env.url}/api/ui/enroll-tokens", json={"hours": 10 ** 6, "uses": 10 ** 6}).json()["token"]
    assert big["max_uses"] == database.ENROLL_MAX_USES
    assert s.post(f"{env.url}/api/ui/enroll-tokens", json={"hours": "abc"}).status_code == 400
    assert s.post(f"{env.url}/api/ui/enroll-tokens", json={"server_url": "javascript:alert(1)"}).status_code == 400
    assert requests.post(f"{env.url}/api/ui/enroll-tokens", json={}).status_code == 401


def test_single_use_code_enrolls_one_machine(env):
    code = make_code(env.admin)
    r = enroll_raw(env, code, "MAY-1")
    assert r.status_code == 201, r.text
    r = enroll_raw(env, code, "MAY-2")
    assert r.status_code == 401 and r.json()["error"] == "enroll_used" and "tạo mã mới" in r.json()["message"]
    assert [a["hostname"] for a in database.list_agents(env.admin["id"])] == ["MAY-1"]
    a = database.list_agents(env.admin["id"])[0]
    t = database.list_enroll_tokens(env.admin["id"])[0]
    assert a["enroll_token_id"] == t["id"] and t["uses"] == 1 and database.enroll_token_status(t) == "used"
    ev = [e for e in database.list_events(env.admin["id"], 10) if e["kind"] == "agent"]
    assert ev and ev[0]["title"] == "Máy MAY-1 đã đăng ký" and f"#{t['id']}" in ev[0]["message"]


def test_multi_use_code_concurrent_enrollment_respects_limit(env):
    code = make_code(env.admin, uses=3)
    codes = []

    def go(i):
        codes.append(enroll_raw(env, code, f"MAY-{i}").status_code)
    ths = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    for th in ths:
        th.start()
    for th in ths:
        th.join(30)
    assert sorted(codes) == [201] * 3 + [401] * 5
    assert len(database.list_agents(env.admin["id"])) == 3
    assert database.list_enroll_tokens(env.admin["id"])[0]["uses"] == 3


def test_expired_revoked_codes_and_revoke_permission(env):
    s = login(env)
    old = make_code(env.admin)
    with database.get_db() as c:
        c.execute("UPDATE enroll_tokens SET expires_at='2020-01-01T00:00:00+07:00'")
    r = enroll_raw(env, old)
    assert r.status_code == 401 and r.json()["error"] == "enroll_expired"
    d = s.post(f"{env.url}/api/ui/enroll-tokens", json={"uses": 5}).json()
    assert s.delete(f"{env.url}/api/ui/enroll-tokens/{d['token']['id']}").json()["token"]["status"] == "revoked"
    r = enroll_raw(env, d["code"])
    assert r.status_code == 401 and r.json()["error"] == "enroll_revoked"
    # nguoi dung thuong: chi thay / thu hoi ma cua minh; quan tri thu hoi duoc ma cua nguoi khac
    uid = database.create_user("ke_toan", "mat-khau-ke-toan-1")
    u = login(env, "ke_toan", "mat-khau-ke-toan-1")
    mine = u.post(f"{env.url}/api/ui/enroll-tokens", json={}).json()
    assert [t["id"] for t in u.get(f"{env.url}/api/ui/enroll-tokens").json()["tokens"]] == [mine["token"]["id"]]
    assert u.delete(f"{env.url}/api/ui/enroll-tokens/{d['token']['id']}").status_code == 404
    # ma cua ke_toan dang ky may vao tai khoan ke_toan (khong phai tai khoan admin)
    r = enroll_raw(env, mine["code"], "MAY-KT")
    assert r.status_code == 201 and database.get_agent(r.json()["agent_id"])["user_id"] == uid
    other = u.post(f"{env.url}/api/ui/enroll-tokens", json={}).json()
    assert s.delete(f"{env.url}/api/ui/enroll-tokens/{other['token']['id']}").ok


def test_repeated_wrong_codes_block_ip(env):
    good = make_code(env.admin)
    for _ in range(10):
        assert enroll_raw(env, "dk_" + uuid.uuid4().hex).status_code == 401
    r = enroll_raw(env, good)
    assert r.status_code == 429 and r.json()["error"] == "rate_limited"


def test_code_removed_from_config_in_place_other_lines_kept(env):
    from agent.identity import forget_enroll_code
    p = config.AGENT_CONFIG_FILE
    body = ("﻿SERVER_URL=http://100.64.1.2:5000\r\n# Mã đăng ký: dán vào đây\r\n  agent_token = dk_abc123 \r\n"
            "# AGENT_TOKEN=dk_trong_comment\r\nAGENT_NAME=Kế toán 01").encode("utf-8")
    with open(p, "wb") as f:
        f.write(body)
    ino = os.stat(p).st_ino
    config.AGENT_TOKEN = "dk_abc123"
    forget_enroll_code()
    assert Path(p).read_bytes() == body.replace(b"  agent_token = dk_abc123 ", b"  agent_token =")
    assert os.stat(p).st_ino == ino and config.AGENT_TOKEN == ""  # cung 1 file (giu quyen NTFS), khong tao file moi
    # ma o dong dau, file co BOM
    with open(p, "wb") as f:
        f.write(b"\xef\xbb\xbfAGENT_TOKEN=dk_x\nSERVER_URL=http://a:5000\n")
    forget_enroll_code()
    assert Path(p).read_bytes() == b"\xef\xbb\xbfAGENT_TOKEN=\nSERVER_URL=http://a:5000\n"
    os.remove(p)
    forget_enroll_code()  # khong co file: khong loi


def test_startup_drops_account_token_and_used_code_keeps_new_code(env, tmp_path, monkeypatch):
    from agent.identity import Identity, code_fingerprint, current_enroll_code, scrub_enroll_code
    p = config.AGENT_CONFIG_FILE
    ident = Identity(str(tmp_path / "id.json"))
    # ban cu: AGENT_TOKEN la token tai khoan -> xoa (agent khong con dung, token do nen doi)
    Path(p).write_text(f"SERVER_URL=http://a:5000\nAGENT_TOKEN={env.admin['token']}\n", encoding="utf-8")
    scrub_enroll_code(ident)
    assert Path(p).read_text(encoding="utf-8") == "SERVER_URL=http://a:5000\nAGENT_TOKEN=\n"
    # ma da dung de dang ky chinh may nay -> xoa; ma moi (quan tri vua dan de them lai may) -> giu
    ident.enrolled_with = code_fingerprint("dk_da_dung")
    Path(p).write_text("AGENT_TOKEN=dk_da_dung\n", encoding="utf-8")
    scrub_enroll_code(ident)
    assert Path(p).read_text(encoding="utf-8") == "AGENT_TOKEN=\n"
    Path(p).write_text("AGENT_TOKEN=dk_moi\n", encoding="utf-8")
    scrub_enroll_code(ident)
    assert current_enroll_code() == "dk_moi"
    # bien moi truong uu tien hon file
    monkeypatch.setenv("BACKUP_AGENT_TOKEN", "dk_env")
    assert current_enroll_code() == "dk_env"


def test_agent_does_not_retry_refused_code_but_retries_network_errors(env, tmp_path, monkeypatch):
    import agent.agent as A
    from agent.identity import EnrollError, Identity
    ident = Identity(str(tmp_path / "id.json"))
    api = A.ServerApi(config.SERVER_URL, ident)
    Path(config.AGENT_CONFIG_FILE).write_text("AGENT_TOKEN=dk_sai\n", encoding="utf-8")
    refused = set()
    assert A.try_enroll(api, ident, refused) is False and len(refused) == 1
    calls = []
    real = ident.enroll
    monkeypatch.setattr(ident, "enroll", lambda *a, **kw: calls.append(1) or real(*a, **kw))
    assert A.try_enroll(api, ident, refused) is False and calls == []  # khong go cua server bang ma da bi tu choi
    # server khong toi duoc: loi tam thoi -> thu lai sau, KHONG danh dau ma la sai
    dead = Identity(str(tmp_path / "id2.json"))
    with pytest.raises(EnrollError) as ei:
        dead.enroll("http://127.0.0.1:9", "dk_bat_ky")
    assert ei.value.retry is True and not dead.enrolled
    # ma dung (quan tri dan ma moi vao file, khong can khoi dong lai agent)
    code = make_code(env.admin)
    Path(config.AGENT_CONFIG_FILE).write_text(f"AGENT_TOKEN={code}\n", encoding="utf-8")
    assert A.try_enroll(api, ident, refused) is True and ident.enrolled and api.poll() is None
    assert Path(config.AGENT_CONFIG_FILE).read_text(encoding="utf-8") == "AGENT_TOKEN=\n"


@pytest.mark.parametrize("build, kind, name", [
    (19045, 1, "Windows 10"), (22000, 1, "Windows 11"), (26100, 1, "Windows 11"),
    (14393, 2, "Windows Server 2016"), (20348, 3, "Windows Server 2022"), (26100, 3, "Windows Server 2025")])
def test_machines_report_their_real_windows_name(monkeypatch, build, kind, name):
    """Python 3.11 goi tat ca la "10": may Windows 11 va Windows Server tung hien tren app la Windows 10."""
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(platform, "release", lambda: "10")
    monkeypatch.setattr(platform, "version", lambda: f"10.0.{build}")
    monkeypatch.setattr(sys, "getwindowsversion", lambda: SimpleNamespace(product_type=kind))
    assert os_name() == f"{name} (10.0.{build})"
