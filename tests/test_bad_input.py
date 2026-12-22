"""Du lieu xau gui toi server (ke ca khi CHUA dang nhap): phai tra 4xx co thong bao, khong bao gio 500."""
import http.client
import json

import pytest
import requests

from server import netstore
from shared import database
from tests.agent_helpers import enroll, make_code
from tests.test_overview import login

HUGE = str(2 ** 80)
SURROGATE = "\ud800x"  # nua ky tu UTF-16 le: JSON hop le ("\\ud800") nhung khong ma hoa UTF-8 duoc


def raw(env, method, path, headers, body=b""):
    """Gui thang byte tren day (requests khong cho header la)."""
    host = env.url.split("//")[1]
    c = http.client.HTTPConnection(host, timeout=20)
    c.putrequest(method, path)
    for k, v in headers.items():
        c.putheader(k, v if isinstance(v, bytes) else str(v).encode())
    c.putheader("Content-Length", str(len(body)))
    c.endheaders(body)
    r = c.getresponse()
    r.read()
    return r.status


@pytest.fixture()
def crashes(env):
    """Moi ngoai le khong duoc bat trong app (Flask bien thanh 500)."""
    from flask import got_request_exception
    out = []

    def on(_s, exception, **_k):
        out.append(repr(exception))
    got_request_exception.connect(on, env.app)
    yield out
    got_request_exception.disconnect(on, env.app)


def test_csrf_header_with_non_ascii_bytes(env, crashes):
    s = login(env)
    cookie = "; ".join(f"{c.name}={c.value}" for c in s.cookies)
    st = raw(env, "POST", "/api/ui/me/token", {"Cookie": cookie, "X-CSRF-Token": "é".encode("latin-1")})
    assert st == 403 and not crashes, (st, crashes)


@pytest.mark.parametrize("path", ["/api/ui/jobs/{}", "/api/ui/backups/{}/files", "/api/ui/net/profiles/{}",
                                  "/api/ui/net/routers/{}/backups", "/api/ui/net/router-backups/{}/rsc",
                                  "/api/ui/agents/{}/sysinfo"])
def test_huge_ids_in_the_url_are_not_found(env, crashes, path):
    s = login(env)
    for n in (HUGE, str(2 ** 63), "9" * 4000):
        r = s.get(env.url + path.format(n), timeout=20)
        assert r.status_code == 404 and not crashes, (n[:30], r.status_code, crashes[:2])


def test_huge_ids_on_write_routes(env, crashes):
    s = login(env)
    h, _aid = enroll(env.url, env.admin, "pc")
    for method, path in (("POST", "/api/ui/jobs/{}/cancel"), ("POST", "/api/ui/events/{}/ack"),
                         ("DELETE", "/api/ui/schedules/{}"), ("PATCH", "/api/ui/users/{}"),
                         ("DELETE", "/api/ui/enroll-tokens/{}")):
        r = s.request(method, env.url + path.format(HUGE), json={"verdict": "su_co"}, timeout=20)
        assert r.status_code in (400, 404), (path, r.status_code, crashes[:2])
    r = requests.post(f"{env.url}/api/jobs/{HUGE}/update", json={"progress": 1}, headers=h, timeout=20)
    assert r.status_code == 404 and not crashes


@pytest.mark.parametrize("other", ["²", HUGE, "٣", "9" * 5000])
def test_router_diff_with_strange_number(env, crashes, other):
    s = login(env)
    uid = env.admin["id"]
    rid = netstore.create_router(uid, {"name": "R1", "host": "192.168.88.1", "port": 22, "username": "admin",
                                       "password": "x"}, env.app.config["SECRET_KEY"])
    bid = netstore.save_router_backup(uid, rid, {"rsc": "/system identity set name=a", "info": {}})
    r = s.get(f"{env.url}/api/ui/net/router-backups/{bid}/diff", params={"with": other}, timeout=20)
    assert r.status_code == 404 and not crashes, (r.status_code, crashes)


def _post_raw_json(s, url, obj, **kw):
    return s.post(url, data=json.dumps(obj), headers={"Content-Type": "application/json", **kw}, timeout=20)


def test_lone_surrogates_without_login(env, crashes):
    for body in ({"username": SURROGATE, "password": "x"}, {"username": "admin", "password": SURROGATE}):
        r = _post_raw_json(requests, f"{env.url}/api/ui/login", body)
        assert r.status_code in (400, 401), (r.status_code, crashes)
    code = make_code(env.admin, uses=5)
    for body in ({"agent_uid": "a" * 20, "hostname": SURROGATE, "code": code},
                 {"agent_uid": "b" * 20, "hostname": "pc", "code": SURROGATE},
                 {"agent_uid": "c" * 20, "hostname": "pc", "os": SURROGATE, "platform": SURROGATE, "code": code}):
        r = _post_raw_json(requests, f"{env.url}/api/agents/enroll", body)
        assert r.status_code < 500, (r.status_code, crashes)
    _post_raw_json(requests, f"{env.url}/api/notify", {"title": SURROGATE, "message": SURROGATE, "token": SURROGATE})
    assert not crashes


def test_lone_surrogates_from_app_and_agent(env, crashes):
    """Ten file tren NTFS co the chua nua ky tu UTF-16 le: bao cao cua agent phai duoc ghi nhan, khong mat ban sao luu."""
    s = login(env)
    h, aid = enroll(env.url, env.admin, "pc")
    s.headers["Content-Type"] = "application/json"
    for path, body in (("/api/ui/me/password", {"current": SURROGATE, "new": SURROGATE * 9}),
                       ("/api/ui/backups", {"components": ["files"], "paths": ["C:\\" + SURROGATE], "dest": "E:\\B"}),
                       ("/api/ui/schedules", {"name": SURROGATE, "schedule_type": "daily", "components": ["ipv4"]}),
                       ("/api/ui/net/profiles", {"name": SURROGATE, "mode": "manual", "adapters": []})):
        r = s.post(env.url + path, data=json.dumps(body), timeout=20)
        assert r.status_code < 500, (path, r.status_code, crashes)
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]}, agent_id=aid)
    database.update_job(jid, status="running", claimed_by=aid)
    r = _post_raw_json(requests, f"{env.url}/api/jobs/{jid}/update", {"message": SURROGATE, "result": SURROGATE}, **h)
    assert r.status_code == 200, (r.status_code, crashes)
    r = _post_raw_json(requests, f"{env.url}/api/jobs/{jid}/backup_done", {
        "engine": "copy", "stats": {"files": 1},
        "copy": {"dest": "E:\\B", "mode": "replace", "files": 1, "bytes": 5, "skipped": [],
                 "items": [{"source": "C:\\" + SURROGATE, "target": "E:\\B\\" + SURROGATE, "kind": "folder"}]}}, **h)
    assert r.status_code == 200, (r.status_code, crashes)
    assert database.count_backups(env.admin["id"]) == 1 and not crashes
    assert s.get(f"{env.url}/api/ui/backups", timeout=20).status_code == 200


WRONG = [None, 0, 5, -1, 1.5, True, "", "abc", [], [1], [None], [[]], [{}], {}, {"a": 1}, 2 ** 63]


@pytest.mark.parametrize("part", ["item", "copy", "report"])
def test_copy_report_with_one_field_of_the_wrong_type(env, crashes, part):
    """Bao cao sao chep co 1 truong sai kieu (agent loi / ban khac): ban sao luu van phai duoc ghi nhan hoac 4xx, khong
    500. Khong hieu het danh sach muc khong doc duoc thi phai danh dau, de khoi phuc khong xoa nham file thua."""
    h, aid = enroll(env.url, env.admin, "pc")
    good_item = {"source": "C:\\a", "target": "E:\\B\\a", "kind": "folder", "replaced": True, "files": 1, "bytes": 2,
                 "skipped": ["x.txt"], "skipped_more": False}
    agent = requests.Session()
    agent.headers.update(h)
    fields = {"item": list(good_item), "copy": ["items", "files", "bytes", "dest", "mode", "skipped"],
              "report": ["engine", "stats", "copy", "size", "components", "paths", "filename", "snapshot_summary"]}
    for field in fields[part]:
        for bad in WRONG:
            item = dict(good_item, **({field: bad} if part == "item" else {}))
            copy = {"items": [item], "files": 1, "bytes": 2, "dest": "E:\\B", "mode": "replace", "skipped": []}
            copy.update({field: bad} if part == "copy" else {})
            body = {"engine": "copy", "stats": {"files": 1}, "copy": copy, **({field: bad} if part == "report" else {})}
            jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]}, agent_id=aid)
            database.update_job(jid, status="running", claimed_by=aid)
            r = agent.post(f"{env.url}/api/jobs/{jid}/backup_done", json=body, timeout=20)
            assert r.status_code < 500 and not crashes, (field, bad, r.status_code, crashes)
            if part == "item":
                assert r.status_code == 200, (field, bad, r.text)
                saved = json.loads(database.get_backup(r.json()["backup_id"])["snapshot_summary"])["copy"]["items"][0]
                unknown = field == "skipped" and bool(bad) and bad != ["x.txt"]
                assert bool(saved.get("skipped_more")) == (unknown or (field == "skipped_more" and bad is True)), (
                    field, bad, saved)


@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan"), 10 ** 400, "x", [], {}])
def test_number_fields_refuse_what_is_not_a_number(env, crashes, bad):
    """JSON cua Python nhan ca Infinity va NaN: o nhap so phai bao 400 hoac dung gia tri mac dinh, khong 500."""
    s = login(env)
    router = {"name": "R1", "host": "192.168.88.1", "port": 22, "username": "admin", "password": "x"}
    rid = netstore.create_router(env.admin["id"], router, env.app.secret_key)
    card = {"name": "Ethernet0", "ip": "192.168.1.10", "mask": 24, "gateway": "192.168.1.1", "dns": ["8.8.8.8"]}
    route = {"destination": "10.0.0.0", "mask": 8, "gateway": "192.168.1.1", "metric": 5}
    for method, path, body in (
            ("POST", "cloud", {"retention_days": bad}), ("POST", "cloud", {"workers": bad}),
            ("POST", "net/routers", dict(router, port=bad)), ("PATCH", f"net/routers/{rid}", dict(router, port=bad)),
            ("POST", "net/profiles", {"mode": "manual", "name": "p", "adapters": [dict(card, mask=bad)]}),
            ("POST", "net/profiles", {"mode": "manual", "name": "p", "adapters": [card], "routes": [dict(route, metric=bad)]}),
            ("POST", "net/profiles", {"mode": "manual", "name": "p", "adapters": [card], "routes": [dict(route, mask=bad)]}),
            ("POST", "schedules", {"name": "L", "schedule_type": "hourly", "interval_hours": bad, "components": ["ipv4"]}),
            ("POST", "enroll-tokens", {"uses": bad, "hours": bad})):
        r = s.request(method, f"{env.url}/api/ui/{path}", data=json.dumps(body), timeout=20,
                      headers={"Content-Type": "application/json"})
        assert r.status_code < 500 and not crashes, (method, path, body, r.status_code, crashes)


def test_file_name_ending_in_a_newline_is_refused(env, crashes):
    h, _aid = enroll(env.url, env.admin, "pc")
    for method in ("PUT", "GET"):
        r = requests.request(method, f"{env.url}/api/storage/backups/x.bkup%0A", data=b"abc", headers=h, timeout=20)
        assert r.status_code == 400 and not crashes, (method, r.status_code, crashes)


def test_deeply_nested_json_is_refused(env, crashes):
    """20.000 ngoac long nhau: Python het ngan xep khi doc JSON. Phai la 400, khong phai 500."""
    deep = b"[" * 20_000 + b"]" * 20_000
    r = requests.post(f"{env.url}/api/ui/login", data=deep, headers={"Content-Type": "application/json"}, timeout=20)
    assert r.status_code == 400
    s = login(env)
    r = s.post(f"{env.url}/api/ui/backups", data=deep, headers={"Content-Type": "application/json"}, timeout=20)
    assert r.status_code == 400 and not crashes, (r.status_code, crashes)
