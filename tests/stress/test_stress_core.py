"""Engine under pressure: concurrent clients, prune racing backups, corruption, garbage input, hostile paths,
files changing underneath the scanner, huge trees."""
import concurrent.futures as cf
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta

import pytest

import core.repository as repository_mod
from core import packer
from core.crypto import Keys, sha256_hex
from core.errors import IntegrityError, NotFound, RepoError, WrongPassword
from core.prune import plan_prune, run_prune
from core.repo_http import HttpRepo
from core.repo_local import LocalRepo
from core.repository import SNAP_HEADER, Repository, init_repo
from shared.snapshot import long_path
from tests.core_helpers import FAST_SCRYPT, PASSWORD, SMALL, file_hashes, new_repo, write
from tests.stress._util import KhoServer, mutate_tree, random_tree, spoil

EXPECTED = (IntegrityError, RepoError, NotFound, ValueError)


def test_concurrent_clients_backup_and_restore_through_kho(tmp_path, rng):
    kho = KhoServer(tmp_path / "kho")
    try:
        init_repo(HttpRepo(kho.url), PASSWORD, SMALL, 192 * 1024, scrypt=FAST_SCRYPT)
        shared = [rng.randbytes(rng.randrange(20_000, 200_000)) for _ in range(6)]
        n_clients, rounds = 8, 3
        seeds = [rng.randrange(1 << 30) for _ in range(n_clients)]
        expected, lock = {}, threading.Lock()

        def client(i):
            r = random.Random(seeds[i])
            src = tmp_path / f"src{i}" / "Data"
            random_tree(src, r, files=40, shared=shared)
            repo = Repository.open(HttpRepo(kho.url), PASSWORD)
            for _ in range(rounds):
                h = file_hashes(src)
                sid = repo.backup([str(src)], host=f"pc{i}", gate=False)["snapshot_id"]
                with lock:
                    expected[sid] = h
                mutate_tree(src, r, 8)

        with cf.ThreadPoolExecutor(n_clients) as ex:
            list(ex.map(client, range(n_clients)))
        repo = Repository.open(HttpRepo(kho.url), PASSWORD)
        rep = repo.check(read_data=True)
        assert not rep["errors"], rep["errors"][:5]
        assert len(expected) == n_clients * rounds
        for sid, h in expected.items():
            out = tmp_path / "r" / sid[:12]
            repo.restore(sid, str(out))
            assert file_hashes(out / "Data") == h, sid
    finally:
        kho.close()


def test_fresh_kho_index_build_races_with_uploads(tmp_path, rng):
    """A freshly started kho builds its chunk index on the first request. Uploads that land while the index is
    being built must not vanish from it (restores through the same server would then fail)."""
    root = tmp_path / "kho"
    seed_repo = new_repo(root, SMALL, 32 * 1024)
    random_tree(tmp_path / "seed", rng, files=150, max_size=200_000)
    seed_repo.backup([str(tmp_path / "seed")], gate=False)  # many packs -> slow index build
    for attempt in range(3):
        kho = KhoServer(root)
        try:
            srcs = []
            for i in range(6):
                s = tmp_path / f"a{attempt}" / f"n{i}" / "Data"
                random_tree(s, rng, files=15, max_size=100_000)
                srcs.append(s)

            def one(s):
                r = Repository.open(HttpRepo(kho.url), PASSWORD)
                return r.backup([str(s)], host=str(s), gate=False)["snapshot_id"], file_hashes(s)

            with cf.ThreadPoolExecutor(6) as ex:
                done = list(ex.map(one, srcs))
            r = Repository.open(HttpRepo(kho.url), PASSWORD)  # same server process, same in-memory index
            for sid, h in done:
                out = tmp_path / "out" / sid[:12]
                r.restore(sid, str(out))
                assert file_hashes(out / "Data") == h
        finally:
            kho.close()


def test_prune_never_loses_data_while_kho_is_serving(tmp_path, rng):
    """Prune racing live backups: whatever prune decides (run or refuse), every snapshot left must restore."""
    root = tmp_path / "kho"
    repo = new_repo(root, SMALL, 32 * 1024)
    src = tmp_path / "Data"
    random_tree(src, rng, files=60, max_size=120_000)
    first = tmp_path / "copy_of_first" / "Data"
    shutil.copytree(long_path(src), long_path(first))
    t0 = datetime(2026, 1, 1, 8)
    for d in range(8):  # old daily snapshots -> prune forgets most of them
        repo.backup([str(src)], when=t0 + timedelta(days=d), gate=False)
        mutate_tree(src, rng, 12)
    kho = KhoServer(root)
    stop, failures = threading.Event(), []

    def writer():  # an agent re-backing up content whose chunks live in packs prune wants to drop
        r = Repository.open(HttpRepo(kho.url), PASSWORD)
        rr = random.Random(rng.randrange(1 << 30))
        while not stop.is_set():
            try:
                r.backup([str(first)], host="agent", gate=False)
                mutate_tree(first, rr, 2)
            except Exception as e:  # noqa: BLE001
                failures.append(repr(e))
                return

    th = threading.Thread(target=writer)
    th.start()
    time.sleep(0.3)
    pruned = None
    try:
        local = Repository.open(LocalRepo(root), PASSWORD)
        plan = plan_prune(local, {"daily": 2, "hourly": 0, "weekly": 0, "monthly": 0})
        try:
            run_prune(local, plan, log=lambda *a: None)
            pruned = True
        except RepoError:
            pruned = False  # refusing because the kho is in use is fine
        time.sleep(0.5)
    finally:
        stop.set()
        th.join(60)
        kho.close()
    assert not failures, failures
    fresh = Repository.open(LocalRepo(root), PASSWORD)  # index rebuilt from disk
    rep = fresh.check(read_data=True)
    assert not rep["errors"], (pruned, rep["errors"][:5])
    for s in fresh.list_snapshots():
        fresh.restore(s["id"], str(tmp_path / "out" / s["id"][:12]))


def test_prune_refuses_or_is_consistent_with_local_writer(tmp_path, rng):
    """Same race with a writer that uses the folder directly (agent with V2_REPO = shared folder)."""
    root = tmp_path / "kho"
    repo = new_repo(root, SMALL, 32 * 1024)
    src = tmp_path / "Data"
    random_tree(src, rng, files=50, max_size=100_000)
    for d in range(6):
        repo.backup([str(src)], when=datetime(2026, 2, 1) + timedelta(days=d), gate=False)
        mutate_tree(src, rng, 10)
    stop, failures = threading.Event(), []

    def writer():
        r = Repository.open(LocalRepo(root), PASSWORD)
        while not stop.is_set():
            try:
                r.backup([str(src)], host="direct", gate=False)
            except RepoError:
                time.sleep(0.05)  # refused because prune holds the repo: retry like a scheduled job would
            except Exception as e:  # noqa: BLE001
                failures.append(repr(e))
                return

    th = threading.Thread(target=writer)
    th.start()
    try:
        for _ in range(3):
            local = Repository.open(LocalRepo(root), PASSWORD)
            try:
                run_prune(local, plan_prune(local, {"daily": 2, "hourly": 0, "weekly": 0, "monthly": 0}),
                          log=lambda *a: None)
            except RepoError:
                pass
            time.sleep(0.2)
    finally:
        stop.set()
        th.join(60)
    assert not failures, failures
    fresh = Repository.open(LocalRepo(root), PASSWORD)
    assert not fresh.check(read_data=True)["errors"]
    for s in fresh.list_snapshots():
        fresh.restore(s["id"], str(tmp_path / "out" / s["id"][:12]))


def test_check_while_backups_land_reports_no_false_corruption(tmp_path, rng):
    """"Kiem tra kho" can minutes on a big repo; scheduled backups keep landing meanwhile. A snapshot that appears
    after the pack listing must not be reported as missing chunks (false corruption alarm)."""
    root = tmp_path / "kho"
    repo = new_repo(root, SMALL, 32 * 1024)
    src = tmp_path / "Data"
    random_tree(src, rng, files=40, max_size=120_000)
    repo.backup([str(src)], gate=False)
    other = Repository.open(LocalRepo(root), PASSWORD)
    landed = []

    def progress(n, total, _msg):
        if len(landed) < 3:  # a backup finishes while packs are being verified
            mutate_tree(src, rng, 15)
            landed.append(other.backup([str(src)], gate=False)["snapshot_id"])

    rep = Repository.open(LocalRepo(root), PASSWORD).check(read_data=True, progress=progress)
    assert landed and not rep["errors"], rep["errors"][:5]
    assert not Repository.open(LocalRepo(root), PASSWORD).check(read_data=True)["errors"]


def test_prune_does_not_pull_packs_from_under_a_running_restore(tmp_path, rng):
    """Prune deletes and repacks packs. A restore that is mid-way must either keep its packs (prune refused) or prune
    must wait - never a restore that dies half-written because its pack vanished."""
    root = tmp_path / "kho"
    repo = new_repo(root, SMALL, 16 * 1024)
    src = tmp_path / "Data"
    random_tree(src, rng, files=60, max_size=60_000)
    for d in range(5):
        repo.backup([str(src)], when=datetime(2026, 3, 1) + timedelta(days=d), gate=False)
        mutate_tree(src, rng, 20)
    oldest = repo.list_snapshots()[0]["id"]
    expected = tmp_path / "expected"
    repo.restore(oldest, str(expected))
    outcome = []

    def progress(*_a, **_k):
        if not outcome:  # restore has started reading packs: an admin runs "Don kho" right now
            local = Repository.open(LocalRepo(root), PASSWORD)
            try:
                run_prune(local, plan_prune(local, {"daily": 1, "hourly": 0, "weekly": 0, "monthly": 0}),
                          log=lambda *a: None)
                outcome.append("pruned")
            except RepoError as e:
                outcome.append(f"refused: {e}")

    out = tmp_path / "out"
    try:
        Repository.open(LocalRepo(root), PASSWORD).restore(oldest, str(out), progress=progress)
    except EXPECTED as e:
        pytest.fail(f"restore died because prune ran underneath it ({outcome}): {e!r}")
    assert outcome and outcome[0].startswith("refused"), outcome
    assert file_hashes(out) == file_hashes(expected)


def _corrupt(path, kind, rng):
    data = bytearray(path.read_bytes())
    if kind == "flip" and data:
        i = rng.randrange(len(data))
        data[i] ^= 1 << rng.randrange(8)
    elif kind == "truncate":
        data = data[:rng.randrange(len(data))] if data else data
    elif kind == "zero" and data:
        i = rng.randrange(len(data))
        data[i:i + 64] = bytes(len(data[i:i + 64]))
    else:
        data += rng.randbytes(rng.randrange(1, 100))
    os.chmod(path, 0o600)
    path.write_bytes(bytes(data))


def test_corruption_is_detected_never_silent(tmp_path, rng):
    root = tmp_path / "kho"
    repo = new_repo(root, SMALL, 96 * 1024)
    src = tmp_path / "Data"
    random_tree(src, rng, files=40, max_size=150_000)
    sid = repo.backup([str(src)], gate=False)["snapshot_id"]
    want = file_hashes(src)
    files = [p for p in root.rglob("*") if p.is_file() and "tmp" not in p.parts and "locks" not in p.parts]
    for trial in range(30):
        work = tmp_path / f"t{trial}"
        shutil.copytree(root, work)
        victim = work / rng.choice(files).relative_to(root)
        kind = rng.choice(["flip", "truncate", "zero", "append"])
        _corrupt(victim, kind, rng)
        what = f"{victim.relative_to(work)} {kind}"
        try:
            r = Repository.open(LocalRepo(work), PASSWORD)
        except EXPECTED + (WrongPassword,):  # damaged key file = indistinguishable from a wrong password (AEAD)
            continue
        rep = r.check(read_data=True)
        out = tmp_path / f"o{trial}"
        try:
            r.restore(sid, str(out))
        except EXPECTED:
            assert rep["errors"], f"restore failed but check saw nothing: {what}"
            continue
        assert file_hashes(out / "Data") == want, f"SILENT CORRUPTION after {what}"
        if victim.parent.name != "keys" and victim.name != "config":
            assert rep["errors"], f"check missed {what}"


def test_parsers_reject_garbage(tmp_path, rng):
    keys = Keys.generate(os.urandom(16).hex())
    w = packer.PackWriter(keys, 1 << 20)
    for _ in range(5):
        d = rng.randbytes(rng.randrange(1, 5000))
        cid = keys.chunk_id(d)
        w.add(cid, keys.encrypt_chunk(cid, d), len(d))
    pid, good, _ = w.finish()
    repo = new_repo(tmp_path / "kho")
    sid, _ = repo.save_snapshot({"version": 1, "time": "2026-01-01T00:00:00+07:00", "host": "h", "roots": [],
                                 "tree": [], "stats": {}})
    snap = (tmp_path / "kho" / "snapshots" / sid).read_bytes()
    for i in range(3000):
        base = rng.choice([good, snap, b""])
        data = bytearray(base or rng.randbytes(rng.randrange(0, 400)))
        for _ in range(rng.randrange(1, 4)):
            if data and rng.random() < 0.7:
                data[rng.randrange(len(data))] = rng.randrange(256)
            else:
                cut = rng.randrange(len(data) + 1)
                data = data[:cut] if rng.random() < 0.5 else data + rng.randbytes(rng.randrange(1, 64))
        data = bytes(data)
        for fn in (lambda: packer.parse_structure(data),
                   lambda: packer.verify_pack(data, pid, keys, read_data=True),
                   lambda: packer.read_index(keys, data),
                   lambda: packer.parse_footer(data[-packer.FOOTER.size:], len(data))):
            try:
                fn()
            except EXPECTED:
                pass
        # snapshot file replaced on disk under its own name
        p = tmp_path / "kho" / "snapshots" / sid
        os.chmod(p, 0o600)
        p.write_bytes(data)
        try:
            repo.load_snapshot(sid)
        except EXPECTED:
            pass
        repo.list_snapshots()  # must never raise: broken snapshots are listed with "error"


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS junction")
def test_sealed_but_malformed_snapshots_never_block_the_repository(tmp_path, rng):
    """A buggy (or hijacked) machine that holds the password can write a snapshot whose content is nonsense, and an
    append-only repository keeps it forever. Everything else must go on as if it were not there, and opening the bad
    snapshot itself must end in one of our own errors."""
    src = tmp_path / "Data"
    random_tree(src, rng, files=6, max_size=20_000)
    repo = new_repo(tmp_path / "kho")
    good = repo.backup([str(src)], gate=False)["snapshot_id"]
    valid, expected = repo.load_snapshot(good), file_hashes(src)
    folder = tmp_path / "kho" / "snapshots"
    unreadable = 0
    for n in range(300):
        packed = rng.choice([
            rng.randbytes(40), repo._zc.compress(rng.choice([b"[" * 20_000 + b"]" * 20_000, b"", b"abc", b"\xff\xfe\xfa"])),
            *[repo._zc.compress(json.dumps(spoil(rng, valid)).encode()) for _ in range(12)]])
        data = SNAP_HEADER + repo.keys.seal(packed, SNAP_HEADER)
        bad = sha256_hex(data)
        repo.backend.put_snapshot(bad, data)
        listed = {s["id"]: s for s in repo.list_snapshots()}
        assert "error" not in listed[good]
        unreadable += "error" in listed[bad]
        repo.backup([str(src)], gate=False)
        repo.check()
        repo.verify_restore(good, sample=2, workdir=str(tmp_path), seed=n)
        out = tmp_path / f"out{n}"
        for use in (lambda: plan_prune(repo), lambda: repo.index(bad).children(), lambda: repo.ls(bad),
                    lambda: repo.restore(bad, str(out)), lambda: repo.verify_restore(bad, sample=3, workdir=str(tmp_path))):
            try:
                use()
            except (IntegrityError, RepoError):
                pass
        shutil.rmtree(out, ignore_errors=True)
        for p in folder.iterdir():
            if p.name != good:
                p.unlink()
    assert unreadable > 100
    repo.restore(good, str(tmp_path / "out"))
    assert file_hashes(tmp_path / "out" / "Data") == expected


def test_junction_loop_is_not_followed(tmp_path):
    src = tmp_path / "Data"
    write(src / "a" / "f.txt", b"x")
    write(tmp_path / "Outside" / "secret.txt", b"y")
    for link, target in ((src / "a" / "loop", src), (src / "out", tmp_path / "Outside")):
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    repo = new_repo(tmp_path / "kho", SMALL)
    box = {}
    th = threading.Thread(target=lambda: box.update(r=repo.backup([str(src)], gate=False)), daemon=True)
    th.start()
    th.join(60)
    assert not th.is_alive(), "backup hangs on a junction loop"
    tree = repo.load_snapshot(box["r"]["snapshot_id"])["tree"]
    assert len(tree) < 10, [e["path"] for e in tree][:20]
    from agent import file_copy
    r = file_copy.copy_to_destination([str(src)], str(tmp_path / "Dest"))
    assert r["files"] == 1, r


def test_inplace_restore_keeps_unreadable_and_excluded_files(tmp_path, monkeypatch):
    src = tmp_path / "Data"
    write(src / "a.txt", b"aaa")
    write(src / "settings.cfg", b"excluded by --exclude")
    write(src / "locked.db", b"could not be read during backup")
    write(src / "sub" / "b.txt", b"bbb")
    repo = new_repo(tmp_path / "kho", SMALL)
    real_open = open

    def flaky_open(path, *a, **k):
        if str(path).endswith("locked.db"):
            raise PermissionError(13, "The process cannot access the file", str(path))
        return real_open(path, *a, **k)

    monkeypatch.setattr(repository_mod, "open", flaky_open, raising=False)
    res = repo.backup([str(src)], excludes=["*.cfg"], gate=False)
    monkeypatch.undo()
    assert res["errors"]
    (src / "a.txt").write_bytes(b"changed")
    write(src / "extra.txt", b"not in backup -> deleted")
    held = real_open(src / "sub" / "b.txt", "rb")  # nothing to delete there; extra file below is held open
    write(src / "busy.tmp2", b"in use")
    busy = real_open(src / "busy.tmp2", "rb")
    try:
        st = repo.restore(res["snapshot_id"], in_place=True, delete_extra=True)
    finally:
        held.close()
        busy.close()
    assert (src / "a.txt").read_bytes() == b"aaa"
    assert not (src / "extra.txt").exists()
    assert (src / "settings.cfg").exists(), "file excluded at backup time was deleted"
    assert (src / "locked.db").exists(), "file that could not be read at backup time was deleted"
    if sys.platform == "win32":
        assert st.get("delete_errors"), st  # locked extra file is reported, restore still finishes


HOSTILE = ["Data/../evil.txt", "Data//evil.txt", "Data/C:evil.txt", "Data/./evil.txt"]
if sys.platform == "win32":  # only relative traversal: a rooted / UNC path would write outside pytest's tmp dir
    HOSTILE += ["Data/..\\..\\evil.txt", "Data/sub\\..\\..\\..\\evil.txt"]


@pytest.mark.parametrize("bad", HOSTILE)
def test_restore_rejects_hostile_paths_before_writing(tmp_path, bad):
    """A snapshot written by a compromised agent (all agents share the kho key) must not escape the target."""
    repo = new_repo(tmp_path / "kho", SMALL)
    src = tmp_path / "Data"
    write(src / "ok.txt", b"ok")
    snap = repo.load_snapshot(repo.backup([str(src)], gate=False)["snapshot_id"])
    snap["tree"].append({"path": bad, "type": "file", "size": 0, "mtime_ns": 0, "attrs": 0, "chunks": []})
    sid, _ = repo.save_snapshot(snap)
    target = tmp_path / "deep" / "er" / "target"
    with pytest.raises(IntegrityError):
        repo.restore(sid, str(target))
    assert not list(tmp_path.rglob("evil.txt")), "hostile path escaped the restore target"
    assert not any(target.rglob("*.txt")), "wrote files before rejecting the snapshot"


def test_files_changing_during_backup(tmp_path, rng):
    src = tmp_path / "Data"
    random_tree(src, rng, files=300, max_size=60_000)
    repo = new_repo(tmp_path / "kho", SMALL, 64 * 1024)
    stop = threading.Event()
    rr = random.Random(rng.randrange(1 << 30))

    def chaos():
        while not stop.is_set():
            try:
                mutate_tree(src, rr, 5)
            except OSError:
                pass

    th = threading.Thread(target=chaos)
    th.start()
    try:
        results = [repo.backup([str(src)], gate=False) for _ in range(4)]
        from agent import file_copy
        for i in range(4):
            file_copy.copy_to_destination([str(src)], str(tmp_path / "Copy"), "replace")
    finally:
        stop.set()
        th.join()
    assert not repo.check(read_data=True)["errors"]
    for r in results:
        repo.restore(r["snapshot_id"], str(tmp_path / "out" / r["snapshot_id"][:12]))


def test_many_small_files(tmp_path):
    src = tmp_path / "Data"
    n = 20_000
    for i in range(n):
        write(src / f"d{i % 200:03d}" / f"f{i}.txt", f"tệp {i}".encode() * (1 + i % 7))
    repo = new_repo(tmp_path / "kho", SMALL)
    t = time.perf_counter()
    r1 = repo.backup([str(src)], gate=False)
    t_full = time.perf_counter() - t
    t = time.perf_counter()
    r2 = repo.backup([str(src)], gate=False)
    t_incr = time.perf_counter() - t
    assert r1["stats"]["files"] == n and r2["stats"]["files_cached"] == n
    idx = repo.index(r2["snapshot_id"])
    assert idx.children("Data", 0, 500)["total"] == 200
    t = time.perf_counter()
    st = repo.restore(r2["snapshot_id"], in_place=True, delete_extra=True)
    t_noop = time.perf_counter() - t
    assert st["unchanged"] == n and st["deleted"] == 0
    print(f"full {t_full:.1f}s, incremental {t_incr:.1f}s, no-op in-place restore {t_noop:.1f}s")
    assert t_incr < max(10.0, t_full) and t_noop < 60


def test_unicode_and_long_paths_roundtrip(tmp_path, rng):
    src = tmp_path / "Dữ liệu gốc"
    alphabet = "aăâbcdđeêghiklmnoôơpqrstuưvxyÁÀẢÃẠỳỹ漢字😀 -_.()[]{}#&'+,;=@"
    want = 0
    for i in range(60):
        depth = rng.randrange(1, 12)
        parts = ["".join(rng.choice(alphabet) for _ in range(rng.randrange(1, 40))).strip(" .") or "x"
                 for _ in range(depth)]
        write(os.path.join(str(src), *parts, f"t{i}.bin"), rng.randbytes(rng.randrange(0, 20_000)))
        want += 1
    write(os.path.join(str(src), *(["thư_mục_rất_dài_" + "đ" * 50] * 6), "cuối.txt"), b"> 260 chars")
    repo = new_repo(tmp_path / "kho", SMALL)
    sid = repo.backup([str(src)], gate=False)["snapshot_id"]
    out = tmp_path / ("đích_" + "x" * 80)
    repo.restore(sid, str(out))
    assert file_hashes(out / "Dữ liệu gốc") == file_hashes(src)
    from agent import file_copy
    file_copy.copy_to_destination([str(src)], str(tmp_path / "Bản sao"))
    assert file_hashes(tmp_path / "Bản sao" / "Dữ liệu gốc") == file_hashes(src)


def test_kho_api_fuzz_never_500_and_real_data_survives(tmp_path, rng):
    """Random / hostile requests straight at the kho API (port 8080 service): never an unhandled error, never a
    write that breaks the repository for the legitimate client."""
    import hashlib
    import requests
    from flask import got_request_exception, request
    kho = KhoServer(tmp_path / "kho")
    crashes = []

    def on_crash(_s, exception, **_k):  # signals keep only a weak reference: a lambda here would never be called
        crashes.append(f"{request.method} {request.path[:12]}: {exception!r}")
    got_request_exception.connect(on_crash, kho.app)
    try:
        init_repo(HttpRepo(kho.url), PASSWORD, SMALL, 64 * 1024, scrypt=FAST_SCRYPT)
        src = tmp_path / "Data"
        random_tree(src, rng, files=30, max_size=80_000)
        repo = Repository.open(HttpRepo(kho.url), PASSWORD)
        good = repo.backup([str(src)], gate=False)["snapshot_id"]
        expected = file_hashes(src)
        real_pack = (tmp_path / "kho" / "packs")
        sample_pack = next(p for p in real_pack.rglob("*") if p.is_file()).read_bytes()
        valid = {"config": json.loads((tmp_path / "kho" / "config").read_bytes()),
                 "keys": json.loads(next((tmp_path / "kho" / "keys").iterdir()).read_bytes())}
        statuses = {}
        for _ in range(2500):
            kind = rng.choice(["packs", "snapshots", "keys", "config", "chunks/missing", "chunks/locate", "junk"])
            body = rng.choice([
                b"", rng.randbytes(rng.randrange(1, 3000)), b"BSV2SN\x01" + rng.randbytes(rng.randrange(200)),
                sample_pack[:rng.randrange(len(sample_pack))], sample_pack[:-8] + rng.randbytes(8),
                b'{"ids": ["' + rng.choice([b"0" * 64, b"Z" * 64, b"../x", b""]) + b'"]}', b'{"ids": 5}', b"[]",
                b'{"ids": [' + b",".join([b'"' + b"a" * 64 + b'"'] * rng.randrange(20)) + b"]}",
                json.dumps(spoil(rng, {"ids": ["0" * 64] * 3})).encode(), b"[" * 20_000 + b"]" * 20_000])
            if kind in valid and rng.random() < 0.6:
                body = json.dumps(spoil(rng, valid[kind])).encode()
            ident = rng.choice([hashlib.sha256(body).hexdigest(), "0" * 64, "A" * 64, "abc", "..", "%2e%2e",
                                hashlib.sha256(body).hexdigest().upper()])
            path = {"packs": f"/packs/{ident}", "snapshots": f"/snapshots/{ident}", "keys": f"/keys/{ident}",
                    "config": "/config", "chunks/missing": "/chunks/missing", "chunks/locate": "/chunks/locate",
                    "junk": rng.choice(["/", "/packs", "/snapshots", "/keys", "/stats", "/health", "/x/../config"])}[kind]
            method = rng.choice(["GET", "PUT", "POST", "DELETE", "PATCH"])
            headers = {"Content-Type": rng.choice(["application/json", "application/octet-stream"])}
            if method == "GET" and rng.random() < 0.3:
                headers["Range"] = rng.choice(["bytes=0-10", "bytes=-5", "bytes=99999999-", "bytes=a-b", "x"])
            r = requests.request(method, kho.url + path, data=body, headers=headers, timeout=30)
            statuses[r.status_code] = statuses.get(r.status_code, 0) + 1
        assert not crashes and 500 not in statuses, (statuses, crashes[:5])
        # the legitimate client still works: latest is still its snapshot, data restores bit-exact, check only
        # flags the junk objects the fuzzer was allowed to store (valid hash, magic header) - never real data
        fresh = Repository.open(HttpRepo(kho.url), PASSWORD)
        assert fresh.resolve("latest") == good
        out = tmp_path / "out"
        fresh.restore(good, str(out))
        assert file_hashes(out / "Data") == expected
        rep = fresh.check(read_data=True)
        assert all(good[:12] not in e for e in rep["errors"]), rep["errors"][:5]
    finally:
        kho.close()
