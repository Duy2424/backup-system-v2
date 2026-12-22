"""Server under pressure: fuzz every route (never 500), many agents long-polling at once, claim / cancel races,
concurrent database writers, cloud sync racing backups (moto S3)."""
import collections
import concurrent.futures as cf
import json
import random
import re
import threading
import time
import uuid

import pytest
import requests

from shared import config, database
from tests.agent_helpers import enroll, make_code
from tests.core_helpers import new_repo
from tests.stress._util import KhoServer, spoil

FUZZ_VALUES = [None, True, False, 0, -1, 1, 2 ** 31, 2 ** 63, 1e308, float("nan"), "", " ", "x" * 5000, "../../etc",
               "C:\\Windows\\System32", "<script>alert(1)</script>", "' OR 1=1 --", "\x00", "😀", [], [1, "a", None],
               {}, {"a": {"b": [None]}}, "2026-13-45T99:99:99", "-1", "0", "1", "latest", "v2-" + "0" * 64,
               "\ud800x", "²", 10 ** 30]


def _fuzz_value(rng, depth=0):
    r = rng.random()
    if depth < 2 and r < 0.15:
        return {rng.choice(["paths", "dest", "components", "agent_id", "name", "hours", "uses", "include", "target_dir",
                            "copy_mode", "storage", "x"]): _fuzz_value(rng, depth + 1) for _ in range(rng.randrange(4))}
    if depth < 2 and r < 0.25:
        return [_fuzz_value(rng, depth + 1) for _ in range(rng.randrange(4))]
    return rng.choice(FUZZ_VALUES)


@pytest.fixture()
def offline(env, tmp_path, monkeypatch):
    """No outbound calls while fuzzing: Telegram and S3 are stubbed, the kho is a real one in the temp folder."""
    from server import cloud, notify
    monkeypatch.setattr(notify, "telegram", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline test")))
    monkeypatch.setattr(cloud, "_client", lambda *a, **k: (_ for _ in ()).throw(cloud.CloudError("offline test")))
    new_repo(tmp_path / "fuzz-kho")
    kho = KhoServer(tmp_path / "fuzz-kho")
    monkeypatch.setattr(config, "KHO_URL", kho.url)
    monkeypatch.setattr(config, "KHO_DIR", "")
    yield env
    kho.close()


class ServerExceptions:
    """Unhandled exceptions inside the Flask app (what Flask turns into a 500). 502/503/504 are deliberate ApiErrors
    (agent offline, Telegram / S3 unreachable, long-poll busy) and do not count."""

    def __init__(self, app):
        from flask import got_request_exception
        self.app, self.sig, self.items = app, got_request_exception, []
        self.sig.connect(self._on, app)

    def _on(self, _sender, exception, **_extra):
        from flask import request
        rule = request.url_rule.rule if request.url_rule else request.path
        self.items.append(f"{request.method} {rule}: {exception!r}"[:300])

    def close(self):
        self.sig.disconnect(self._on, self.app)

    def report(self):
        return "\n".join(f"{n}x {e}" for e, n in collections.Counter(self.items).most_common(25))


def _real_failure(status):
    return status == 500 or status > 504


def _login(url):
    s = requests.Session()
    r = s.post(f"{url}/api/ui/login", json={"username": "admin", "password": "admin-pass-123"}, timeout=10)
    s.headers["X-CSRF-Token"] = r.json()["csrf"]
    return s


def test_fuzz_every_route_never_500(offline, rng):
    env = offline
    ui = _login(env.url)
    agent_h, aid = enroll(env.url, env.admin, "fuzz-pc")
    raw = requests.Session()
    rules = [(r.rule, sorted(m for m in r.methods if m not in ("HEAD", "OPTIONS"))) for r in env.app.url_map.iter_rules()
             if not r.rule.startswith("/static")]
    skip = {"/api/ui/logout", "/api/ui/me/password"}
    errors, count = [], 0
    exc = ServerExceptions(env.app)
    for rule, methods in rules:
        if rule in skip:
            continue
        for method in methods:
            for _ in range(25):
                path = re.sub(r"<(?:int:)?(\w+)>", lambda m: str(rng.choice([1, 2, 0, 999999, 2 ** 63, 10 ** 30, aid])), rule)
                path = re.sub(r"<path:\w+>", lambda m: _kho_path(rng), path)
                path = re.sub(r"<[^>]+>", lambda m: rng.choice(["x", "a" * 300, "..", "%2e%2e"]), path)
                who = rng.choice(["ui", "agent", "anon"])
                sess = ui if who == "ui" else raw
                headers = agent_h if who == "agent" else {}
                kw = {"params": {k: str(_fuzz_value(rng))[:200].encode("utf-8", "replace") for k in rng.sample(
                    ["limit", "path", "q", "offset", "agent_id", "wait", "refresh", "startup", "rpc"], rng.randrange(4))}}
                if method in ("POST", "PUT", "DELETE"):
                    body = _fuzz_value(rng)
                    if rng.random() < 0.2:
                        kw["data"] = rng.randbytes(rng.randrange(0, 2000))
                        headers = {**headers, "Content-Type": rng.choice(["application/json", "text/plain"])}
                    else:
                        kw["data"] = json.dumps(body, allow_nan=True)
                        headers = {**headers, "Content-Type": "application/json"}
                if "wait" in kw["params"] or rule == "/api/agent/rpc":  # this one waits 20 s by default
                    kw["params"]["wait"] = "0"
                try:
                    r = sess.request(method, env.url + path, headers=headers, timeout=30, **kw)
                except requests.RequestException as e:
                    errors.append(f"{method} {path}: {e!r}")
                    continue
                count += 1
                if _real_failure(r.status_code):
                    errors.append(f"{method} {path} ({who}) -> {r.status_code}: {r.text[:200]}")
            if ui.get(f"{env.url}/api/ui/session", timeout=10).status_code == 401:
                ui = _login(env.url)  # a fuzzed call deleted / changed the session: keep going
            if raw.get(f"{env.url}/api/storage/backups", headers=agent_h, timeout=10).status_code != 200:
                agent_h, aid = enroll(env.url, env.admin, "fuzz-pc")  # ... or removed / locked the machine
    exc.close()
    assert requests.get(f"{env.url}/api/ping", timeout=10).ok
    assert not errors and not exc.items, (f"{len(errors)}/{count} requests failed:\n" + exc.report() + "\n"
                                          + "\n".join(errors[:10]))


# --- structured fuzz: real objects behind every <id>, plausible bodies with a few fields of the wrong type, so the
# request gets past the 404 / first-field checks and reaches the deep validators (agent reports, profiles, routers...)
_ADAPTER = {"name": "Ethernet0", "ip": "192.168.1.10", "mask": "255.255.255.0", "gateway": "192.168.1.1",
            "dns": ["8.8.8.8"], "dhcp": False}
VALID = {
    "components": ["files"], "paths": ["C:\\Data"], "name": "pc-01", "status": "running", "message": "x",
    "job_type": "backup", "engine": "v2", "adapters": [_ADAPTER], "version": "7.1", "stats": {"files": 1, "seconds": 0.5},
    "state": {"components": ["ipv4"], "adapters": [{"name": "Ethernet0", "ipv4": {"ip": "10.0.0.2"}}]},
    "role": "user", "mode": "manual", "include": ["Data/a.txt"], "host": "192.168.88.1", "description": "x",
    "workers": 2, "snapshot_summary": {"total_files": 1}, "size": 10, "prefix": "kho", "password": "Passw0rd-long",
    "routes": [{"destination": "10.0.0.0", "mask": "255.0.0.0", "gateway": "192.168.1.1", "metric": 5}],
    "items": [], "ip": "10.0.0.2", "identity": "R1", "gateway": "10.0.0.1", "dry_run": True, "dest": "E:\\Backup",
    "copy": {"items": [{"source": "C:\\a", "target": "E:\\B\\a", "kind": "folder", "replaced": True, "files": 1, "bytes": 2,
                        "skipped": ["x.txt"], "skipped_more": False}],
             "files": 1, "bytes": 2, "dest": "E:\\B", "mode": "replace", "skipped": []},
    "username": "user_fuzz", "target_dir": "C:\\Restore", "secret_key": "s", "router": {}, "progress": 50,
    "info": {"identity": "R1"}, "mask": "255.255.255.0", "interval_hours": 24, "enabled": True, "dns": ["8.8.8.8"],
    "dhcp": False, "day_of_week": 1, "copy_mode": "replace", "chat_id": "123456", "uses": 2, "hours": 24,
    "url": "http://127.0.0.1:9", "token": "123456789:" + "A" * 35, "storage": "kho", "schedule_type": "daily",
    "server_url": "http://127.0.0.1:5000", "time_of_day": "02:00", "sample": 3, "rsc": "/system identity set name=R1",
    "retention_days": 1, "region": "us-east-1", "port": 22, "path_style": True, "metric": 5,
    "map": {"Ethernet0": "Ethernet1"}, "lock_mode": "NONE", "full": False, "force": False, "delete_extra": False,
    "endpoint": "http://127.0.0.1:9", "destination": "10.0.0.0", "completed": False, "bucket": "kho-fuzz",
    "access_key": "AKIA", "restore_system": False, "binary_b64": "AAAA", "result": {"ok": True}, "error": None,
    "filename": "v2-" + "0" * 64, "ids": ["0" * 64], "note": "x", "public_url": "http://127.0.0.1:5000", "level": "warn",
    "title": "x", "kind": "backup", "verdict": "su_co", "agent_uid": "fuzz-uid", "hostname": "pc-01",
}


def _kho_path(rng):
    h = f"{rng.getrandbits(256):064x}"
    return rng.choice(["health", "stats", "config", "keys", "packs", "snapshots", "chunks/missing", "chunks/locate",
                       f"packs/{h}", f"snapshots/{h}", f"keys/{h}", "packs/zz", "../../x"])


def _fixtures(env, aid, victim_aid):
    from server import netstore, scheduler
    uid = env.admin["id"]
    bk = database.create_backup_record(uid, "v2-" + "1" * 64, ["C:\\Data"], "selected")
    database.update_backup(bk, status="completed", agent_id=aid)
    rid = netstore.create_router(uid, {"name": "R1", "host": "192.168.88.1", "port": 22, "username": "admin",
                                       "password": "x"}, env.app.config["SECRET_KEY"])
    failed = database.create_job(uid, "backup", {"components": ["files"], "paths": ["C:\\x"]}, agent_id=aid)
    database.update_job(failed, status="failed", message="CỔNG CHẶN BẤT THƯỜNG")
    pid = netstore.save_profile(uid, "P1", VALID["state"], "manual")
    return {
        "backup_id": bk, "aid": victim_aid, "tid": database.create_enroll_token(uid, 24, 5, "fuzz", "t")[0]["id"],
        "eid": database.add_event("backup", "x", "", "info", uid)["id"],
        "sid": scheduler.create_schedule(uid, "S1", "daily", 24, "02:00", 0, ["C:\\x"], ["files"]),
        "pid": pid, "rid": rid, "bid": netstore.save_router_backup(uid, rid, {"rsc": "/x", "info": {}}),
        "uid": database.create_user("victim_fuzz", "victim-pass-123", "user"), "failed_job": failed, "agent": aid,
        "owner": uid,
    }


def _job_for(rule, fx):
    """A job this route accepts. A fresh one for every agent report: a second report of the same job stops at the
    "already recorded" check and never reaches the validators."""
    if rule.startswith("/api/ui/jobs/"):
        return fx["failed_job"]
    jt = next((jt for suffix, jt in (("/net_profile", "net_capture"), ("/router_done", "router_backup"),
                                     ("/router_info", "router_test")) if rule.endswith(suffix)), "backup")
    params = {"backup": {"components": ["files"]}, "net_capture": {"name": "P-cap"}}.get(jt, {"router_id": fx["rid"]})
    jid = database.create_job(fx["owner"], jt, params, agent_id=fx["agent"])
    database.update_job(jid, status="running", claimed_by=fx["agent"])
    return jid


def test_fuzz_structured_bodies_reach_deep_validators(offline, rng):
    env = offline
    ui = _login(env.url)
    agent_h, aid = enroll(env.url, env.admin, "fuzz-pc")
    _vh, victim_aid = enroll(env.url, env.admin, "victim-pc")
    fx = _fixtures(env, aid, victim_aid)
    code = make_code(env.admin, uses=10_000)
    skip = {"/api/ui/logout", "/api/ui/me/password"}
    exc = ServerExceptions(env.app)
    rules = sorted(((r.rule, m) for r in env.app.url_map.iter_rules() for m in r.methods
                    if m in ("POST", "PUT", "PATCH", "DELETE") and r.rule not in skip),
                   key=lambda x: (x[1] == "DELETE", x[0]))  # deletions last: keep the objects alive for the rest
    errors, count = [], 0
    for rule, method in rules:
        for _ in range(60):
            path = rule.replace("<int:job_id>", str(_job_for(rule, fx))) if "<int:job_id>" in rule else rule
            path = re.sub(r"<int:(\w+)>", lambda m: str(fx.get(m.group(1), 1)), path)
            path = re.sub(r"<path:\w+>", lambda m: _kho_path(rng), path)
            path = re.sub(r"<\w+>", lambda m: rng.choice(["x", "x.bkup", "x.bkup%0A", uuid.uuid4().hex, "v2-" + "0" * 64]), path)
            body = {k: spoil(rng, v) for k, v in VALID.items()}
            if body["engine"] == "v2":
                body.update(engine=rng.choice(["v2", "copy"]))
            if body["filename"] == VALID["filename"]:
                body.update(filename="v2-" + uuid.uuid4().hex * 2)
            for k in rng.sample(sorted(body), rng.randrange(3)):
                del body[k]  # missing fields too
            agent_side = rule.startswith(("/api/jobs/", "/api/agent/", "/api/storage/", "/api/kho"))
            headers = {"Content-Type": "application/json"}
            if agent_side:
                headers.update(agent_h)
            elif rule == "/api/agents/enroll":
                headers["X-Enroll-Token"] = code
                body["agent_uid"] = rng.choice([str(uuid.uuid4()), body.get("agent_uid")])
            sess = ui if not agent_side and rule != "/api/agents/enroll" else requests
            try:
                r = sess.request(method, env.url + path, data=json.dumps(body, allow_nan=True), headers=headers,
                                 timeout=30)
            except requests.RequestException as e:
                errors.append(f"{method} {path}: {e!r}")
                continue
            count += 1
            if _real_failure(r.status_code):
                errors.append(f"{method} {path} -> {r.status_code}; body={json.dumps(body, allow_nan=True)[:600]}")
        if ui.get(f"{env.url}/api/ui/session", timeout=10).status_code == 401:
            ui = _login(env.url)
    exc.close()
    assert requests.get(f"{env.url}/api/ping", timeout=10).ok
    assert not errors and not exc.items, (f"{len(errors)}/{count} requests failed:\n" + exc.report()
                                          + ("\nexample: " + errors[0] if errors else ""))


def test_many_agents_long_poll_each_job_exactly_once(env, rng):
    n_agents, n_jobs = 60, 900
    uid = env.admin["id"]
    code = make_code(env.admin, uses=n_agents)
    agents = []
    for i in range(n_agents):
        h, aid = enroll(env.url, env.admin, f"pc-{i:03d}", code=code)
        agents.append((h, aid))
    ids = {a[1] for a in agents}
    jobs = []
    for i in range(n_jobs):
        target = rng.choice([None] + [a[1] for a in agents])
        jobs.append(database.create_job(uid, "verify", {"sample": 1, "n": i}, agent_id=target))
    seen, lock, errors = {}, threading.Lock(), []
    stop = threading.Event()

    def agent(h, aid):
        s = requests.Session()
        s.headers.update(h)
        while not stop.is_set():
            try:
                r = s.get(f"{env.url}/api/jobs/poll", params={"wait": "2", "rpc": "1"}, timeout=30)
            except requests.RequestException as e:
                errors.append(repr(e))
                continue
            if r.status_code == 503:
                time.sleep(float(r.headers.get("Retry-After", "1")))
                continue
            if r.status_code != 200:
                errors.append(f"poll {r.status_code} {r.text[:100]}")
                continue
            j = r.json().get("job")
            if not j:
                continue
            with lock:
                seen.setdefault(j["id"], []).append(aid)
            for p in (30, 60):
                s.post(f"{env.url}/api/jobs/{j['id']}/update", json={"progress": p, "message": "…"}, timeout=30)
            r = s.post(f"{env.url}/api/jobs/{j['id']}/update",
                       json={"status": "completed", "progress": 100, "message": "ok", "completed": True}, timeout=30)
            if r.status_code != 200:
                errors.append(f"update {r.status_code}")

    threads = [threading.Thread(target=agent, args=a, daemon=True) for a in agents]
    t0 = time.monotonic()
    for t in threads:
        t.start()
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        with database.get_db() as c:
            left = c.execute("SELECT COUNT(*) FROM jobs WHERE status NOT IN ('completed','failed','cancelled')"
                             ).fetchone()[0]
        if not left:
            break
        time.sleep(0.5)
    stop.set()
    for t in threads:
        t.join(40)
    took = time.monotonic() - t0
    dup = {j: a for j, a in seen.items() if len(a) > 1}
    assert not dup, f"jobs handed out more than once: {list(dup.items())[:5]}"
    assert set(seen) == set(jobs), f"{len(set(jobs) - set(seen))} jobs never delivered"
    for jid in jobs:
        j = database.get_job(jid)
        assert j["status"] == "completed", (jid, j["status"])
        if j["agent_id"] is not None:
            assert seen[jid] == [j["agent_id"]] or j["agent_id"] in ids
    assert not errors, errors[:10]
    print(f"{n_jobs} jobs / {n_agents} agents in {took:.1f}s")


def test_cancel_racing_completion_is_consistent(env, rng):
    uid = env.admin["id"]
    h, aid = enroll(env.url, env.admin, "race-pc")
    jobs = [database.create_job(uid, "verify", {"sample": 1, "i": i}, agent_id=aid) for i in range(120)]
    s = requests.Session()
    s.headers.update(h)
    ui = _login(env.url)
    stop = threading.Event()

    def canceller():
        while not stop.is_set():
            ui.post(f"{env.url}/api/ui/jobs/{rng.choice(jobs)}/cancel", timeout=30)

    th = threading.Thread(target=canceller, daemon=True)
    th.start()
    try:
        for _ in range(400):
            r = s.get(f"{env.url}/api/jobs/poll", params={"wait": "0"}, timeout=30)
            j = r.json().get("job")
            if not j:
                with database.get_db() as c:
                    if not c.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('pending','running')").fetchone()[0]:
                        break
                continue
            r = s.post(f"{env.url}/api/jobs/{j['id']}/update", json={"progress": 50}, timeout=30).json()
            final = "cancelled" if r.get("cancel") else "completed"
            s.post(f"{env.url}/api/jobs/{j['id']}/update", json={"status": final, "completed": True}, timeout=30)
    finally:
        stop.set()
        th.join(30)
    for jid in jobs:
        st = database.get_job(jid)["status"]
        assert st in ("completed", "cancelled"), (jid, st)


def test_concurrent_database_writers(env, rng):
    uid = env.admin["id"]
    h, aid = enroll(env.url, env.admin, "db-pc")
    errors = []

    def worker(i):
        r = random.Random(i)
        try:
            for k in range(150):
                op = r.randrange(5)
                if op == 0:
                    database.add_event("test", f"e{i}-{k}", "x" * r.randrange(200), "info", uid)
                elif op == 1:
                    jid = database.create_job(uid, "verify", {"w": i, "k": k}, agent_id=aid)
                    database.update_job(jid, status="running", progress=10)
                    database.update_job(jid, status="completed", progress=100, completed_at=database.now_iso())
                elif op == 2:
                    database.list_jobs(uid, 50)
                elif op == 3:
                    bid = database.create_backup_record(uid, f"v2-{uuid.uuid4().hex}{uuid.uuid4().hex}", ["D:\\x"],
                                                        "selected")
                    database.update_backup(bid, status="completed", host="h")
                else:
                    database.claim_next_job(uid, aid)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{i}: {e!r}")

    with cf.ThreadPoolExecutor(24) as ex:
        list(ex.map(worker, range(24)))
    assert not errors, errors[:10]


def test_cloud_sync_backup_between_listings_is_consistent(env, tmp_path, monkeypatch, rng):
    """Deterministic version of the race below: a backup finishes exactly while sync is building its inventory."""
    moto = pytest.importorskip("moto")
    from core.repo_local import LocalRepo
    from server import cloud
    from tests.core_helpers import SMALL, new_repo
    from tests.stress._util import mutate_tree, random_tree
    for k, v in {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing",
                 "AWS_DEFAULT_REGION": "us-east-1"}.items():
        monkeypatch.setenv(k, v)
    kho = tmp_path / "kho"
    repo = new_repo(kho, SMALL, 48 * 1024)
    src = tmp_path / "Data"
    random_tree(src, rng, files=30, max_size=80_000)
    repo.backup([str(src)], gate=False)
    monkeypatch.setattr(config, "KHO_DIR", str(kho))
    monkeypatch.setattr(config, "KHO_URL", "")
    fired = []
    real_list_snapshots, real_list_packs = LocalRepo.list_snapshots, LocalRepo.list_packs

    def backup_now():
        if not fired:
            fired.append(1)
            mutate_tree(src, rng, 10)
            repo.backup([str(src)], gate=False)

    for name, real in (("list_snapshots", real_list_snapshots), ("list_packs", real_list_packs)):
        monkeypatch.setattr(LocalRepo, name, lambda self, _r=real: (backup_now(), _r(self))[1])
    with moto.mock_aws():
        cloud.save_settings({"bucket": "kho-det", "access_key": "AKIATEST", "secret_key": "s", "prefix": "kho",
                             "lock_mode": "NONE", "retention_days": 1, "workers": 2}, "test-secret")
        cloud._set(running=False)
        cli = cloud._client(cloud.load_settings(), "test-secret")
        cli.create_bucket(Bucket="kho-det")
        cloud.sync("test-secret", by="stress")
        remote = {o["Key"][4:] for o in cli.list_objects_v2(Bucket="kho-det", Prefix="kho/").get("Contents", [])}
    monkeypatch.undo()
    packs_remote = {k.rsplit("/", 1)[1] for k in remote if k.startswith("packs/")}
    local = LocalRepo(kho)
    for k in remote:
        if k.startswith("snapshots/"):
            snap = repo.load_snapshot(k.split("/", 1)[1])
            need = {h for e in snap["tree"] for h in e.get("chunks", ())}
            assert set(local.locate_chunks(list(need)).values()) <= packs_remote, f"orphan snapshot {k}"


def test_cloud_sync_racing_backups_never_uploads_orphan_snapshot(env, tmp_path, monkeypatch, rng):
    moto = pytest.importorskip("moto")
    from core.repo_local import LocalRepo
    from server import cloud
    from tests.core_helpers import SMALL, new_repo
    from tests.stress._util import mutate_tree, random_tree
    for k, v in {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing",
                 "AWS_DEFAULT_REGION": "us-east-1"}.items():
        monkeypatch.setenv(k, v)
    kho = tmp_path / "kho"
    repo = new_repo(kho, SMALL, 48 * 1024)
    src = tmp_path / "Data"
    random_tree(src, rng, files=40, max_size=100_000)
    repo.backup([str(src)], gate=False)
    monkeypatch.setattr(config, "KHO_DIR", str(kho))
    monkeypatch.setattr(config, "KHO_URL", "")
    secret = "test-secret"
    with moto.mock_aws():
        cloud.save_settings({"bucket": "kho-race", "access_key": "AKIATEST", "secret_key": "s", "prefix": "kho",
                             "lock_mode": "NONE", "retention_days": 1, "workers": 4}, secret)
        cloud._set(running=False)
        cli = cloud._client(cloud.load_settings(), secret)
        try:
            cloud.create_bucket(secret)
        except Exception:  # noqa: BLE001 - some versions create on first sync
            cli.create_bucket(Bucket="kho-race")
        stop = threading.Event()

        def writer():
            # own Repository: Repository / Keys are documented as one-per-thread (zstd contexts are not thread-safe)
            from core.repository import Repository
            from tests.core_helpers import PASSWORD
            own = Repository.open(LocalRepo(kho), PASSWORD)
            rr = random.Random(rng.randrange(1 << 30))
            while not stop.is_set():
                mutate_tree(src, rr, 6)
                own.backup([str(src)], gate=False)

        th = threading.Thread(target=writer)
        th.start()
        orphans = []
        try:
            for _ in range(12):
                res = cloud.sync(secret, by="stress")
                assert res.get("status") != "error" or "lỗi" in str(res).lower(), res
                remote = {o["Key"][4:] for page in cli.get_paginator("list_objects_v2").paginate(
                    Bucket="kho-race", Prefix="kho/") for o in page.get("Contents", [])}
                packs_remote = {k.rsplit("/", 1)[1] for k in remote if k.startswith("packs/")}
                local = LocalRepo(kho)
                for k in remote:
                    if not k.startswith("snapshots/"):
                        continue
                    snap = repo.load_snapshot(k.split("/", 1)[1])
                    need = {h for e in snap["tree"] for h in e.get("chunks", ())}
                    where = set(local.locate_chunks(list(need)).values())
                    if not where <= packs_remote:
                        orphans.append(k)
        finally:
            stop.set()
            th.join(60)
        assert not orphans, f"snapshot uploaded before its packs: {orphans[:3]}"
