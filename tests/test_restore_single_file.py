"""Khoi phuc tung file - duyet snapshot, chi tai dung mau cua file (Range), so SHA-256."""
import hashlib
import os
import random
import threading

import pytest
from werkzeug.serving import make_server

import core.repository as repository_mod
from tests import dataset
from core import packer
from core.errors import IntegrityError
from core.repo_http import HttpRepo
from core.repo_local import LocalRepo
from core.repository import Repository, init_repo
from tests.core_helpers import FAST_SCRYPT, PASSWORD, file_hashes, new_repo, reopen, write
from tests.stub_repo_server import create_stub_app


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    root = tmp_path_factory.mktemp("d") / "du_lieu"
    dataset.generate(root, "40MB", seed=41)
    return root


def pick_file(repo, sid, min_size=200_000):
    files = [e for e in repo.ls(sid) if e["type"] == "file" and e["size"] >= min_size and "tai_lieu" in e["path"]]
    return files[0]


def test_ls_and_per_file_sha256(tmp_path, data):
    repo = new_repo(tmp_path / "kho")
    sid = repo.backup([str(data)])["snapshot_id"]
    items = repo.ls(sid, "du_lieu/tai_lieu")
    assert items and all(i["path"].startswith("du_lieu/tai_lieu") for i in items)
    f = next(i for i in items if i["type"] == "file")
    real = data / f["path"].split("/", 1)[1]
    assert f["sha256"] == hashlib.sha256(real.read_bytes()).hexdigest()
    sid2 = repo.backup([str(data)])["snapshot_id"]  # lan 2 lay tu cache: van co sha256
    assert all(e.get("sha256") for e in repo.ls(sid2) if e["type"] == "file")


def test_single_file_restore_downloads_only_its_chunks(tmp_path, data):
    repo = new_repo(tmp_path / "kho")
    sid = repo.backup([str(data)])["snapshot_id"]
    f = pick_file(repo, sid)
    total_packs = sum(os.path.getsize(tmp_path / "kho" / "packs" / p[:2] / p) for p in LocalRepo(tmp_path / "kho").list_packs())
    st = repo.restore(sid, tmp_path / "ra", include=f["path"])
    out = tmp_path / "ra" / f["path"]
    assert hashlib.sha256(out.read_bytes()).hexdigest() == f["sha256"] and st["verified"] == 1
    print(f"\n[4] khoi phuc 1 file {f['size']:,} byte: tai {st['bytes_downloaded']:,} / {total_packs:,} byte pack")
    assert st["bytes_downloaded"] < f["size"] + 200_000 < total_packs
    full = repo.restore(sid, tmp_path / "ra_full")
    assert full["bytes_downloaded"] == total_packs  # khoi phuc het: tai ca pack


def test_single_file_restore_over_http_range(tmp_path, data):
    app = create_stub_app(tmp_path / "kho")
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.port}"
        repo = init_repo(HttpRepo(url, backoff=0), PASSWORD, scrypt=FAST_SCRYPT)
        sid = repo.backup([str(data)])["snapshot_id"]
        f = pick_file(repo, sid)
        r = Repository.open(HttpRepo(url, backoff=0), PASSWORD)
        st = r.restore(sid, tmp_path / "ra", include=f["path"])
        assert hashlib.sha256((tmp_path / "ra" / f["path"]).read_bytes()).hexdigest() == f["sha256"]
        assert app.config["stub_state"]["range_bytes"] == st["bytes_downloaded"] < f["size"] + 200_000
    finally:
        srv.shutdown()


def test_damaged_chunk_detected_other_files_unaffected(tmp_path, data):
    repo = new_repo(tmp_path / "kho")
    sid = repo.backup([str(data)])["snapshot_id"]
    f = pick_file(repo, sid)
    snap_entry = next(e for e in repo.load_snapshot(sid)["tree"] if e["path"] == f["path"])
    cid = snap_entry["chunks"][0]
    pid = LocalRepo(tmp_path / "kho").locate_chunks([cid])[cid]
    p = tmp_path / "kho" / "packs" / pid[:2] / pid
    raw = bytearray(p.read_bytes())
    e = next(x for x in packer.read_index(repo.keys, bytes(raw)) if x.id.hex() == cid)
    raw[e.offset + e.length // 2] ^= 0x40  # sua 1 byte trong blob cua file
    os.chmod(p, 0o600)
    p.write_bytes(bytes(raw))
    r = reopen(tmp_path / "kho")
    with pytest.raises(IntegrityError):
        r.restore(sid, tmp_path / "ra", include=f["path"])
    assert not (tmp_path / "ra" / f["path"]).exists()  # khong ghi du lieu sai
    other = next(x for x in r.ls(sid) if x["type"] == "file" and x["path"] != f["path"]
                 and pid not in r.backend.locate_chunks(next(e["chunks"] for e in r.load_snapshot(sid)["tree"]
                                                              if e["path"] == x["path"])).values())
    r.restore(sid, tmp_path / "ra2", include=other["path"])  # file khac van lay duoc
    assert r.check()["errors"]  # check toan kho van bao loi


class CountingRepo(LocalRepo):
    """Dem so lan doc pack va so byte doc ra."""

    calls = got = 0

    def get_pack(self, pack_id, start=None, end=None):
        data = super().get_pack(pack_id, start, end)
        self.calls, self.got = self.calls + 1, self.got + len(data)
        return data


@pytest.fixture
def many_small(tmp_path):
    """600 file nho nam lien nhau trong pack + 1 thu muc khac khong duoc chon."""
    src = tmp_path / "Data"
    for i in range(600):
        write(src / "nho" / f"f{i:03d}.txt", os.urandom(2000 + i))
    write(src / "khac" / "to.bin", os.urandom(3_000_000))
    new_repo(tmp_path / "kho", pack_target=1024 * 1024).backup([str(src)])
    return src


def _open(tmp_path):
    be = CountingRepo(tmp_path / "kho")
    return be, Repository.open(be, PASSWORD)


def test_folder_of_small_files_is_not_fetched_one_file_at_a_time(tmp_path, many_small):
    """Truoc day moi file nho 1 lan goi kho: thu muc 3.000 file qua mang mat gap doi thoi gian khoi phuc tat ca."""
    be, repo = _open(tmp_path)
    repo.restore(repo.resolve("latest"), tmp_path / "ra", include=["Data/nho"])
    assert file_hashes(tmp_path / "ra" / "Data" / "nho") == file_hashes(many_small / "nho")
    assert be.calls <= 5 and be.got < 1_700_000  # 600 file ~ 1,4 MB trong 2-3 pack; khong keo theo to.bin


@pytest.mark.parametrize("cache", [None, 20_000])
def test_scattered_files_are_fetched_only_once(tmp_path, many_small, monkeypatch, cache):
    """File doi ten nen thu tu trong snapshot khac han thu tu trong pack: doc truoc khong duoc tai lai cung du lieu.
    Bo nho dem nho hon 1 lan tai (20 KB): van dung, moi mau tai nhieu nhat 2 lan."""
    if cache:
        monkeypatch.setattr(repository_mod, "BLOB_CACHE", cache)
    names = sorted(os.listdir(many_small / "nho"))
    random.Random(3).shuffle(names)
    for i, n in enumerate(names):
        os.rename(many_small / "nho" / n, many_small / "nho" / f"g{i:03d}.txt")
    write(many_small / "nho" / "g_lap.txt", (many_small / "nho" / "g000.txt").read_bytes())  # cung noi dung
    be, repo = _open(tmp_path)
    sid = repo.backup([str(many_small)], gate=False)["snapshot_id"]
    be.calls = be.got = 0
    st = repo.restore(sid, tmp_path / "ra", include=["Data/nho"])
    assert file_hashes(tmp_path / "ra" / "Data" / "nho") == file_hashes(many_small / "nho")
    blobs = st["bytes"] + 600 * 60  # moi blob them vai chuc byte ma hoa
    assert be.got < blobs * (2.1 if cache else 1.01), (be.calls, be.got, blobs)


def test_one_bad_chunk_in_a_shared_fetch_only_hurts_its_own_file(tmp_path, many_small):
    be, repo = _open(tmp_path)
    sid = repo.resolve("latest")
    entry = next(e for e in repo.load_snapshot(sid)["tree"] if e["path"] == "Data/nho/f300.txt")
    pid = be.locate_chunks(entry["chunks"])[entry["chunks"][0]]
    path = be._pack_path(pid)
    data = bytearray(path.read_bytes())
    at = next(e.offset for e in packer.read_index(repo.keys, bytes(data)) if e.id.hex() == entry["chunks"][0])
    data[at + 40] ^= 0xFF
    os.chmod(path, 0o600)
    path.write_bytes(data)
    with pytest.raises(IntegrityError, match="f300.txt"):
        repo.restore(sid, tmp_path / "ra", include=["Data/nho"])
    want = file_hashes(many_small / "nho")
    del want["f300.txt"]
    assert file_hashes(tmp_path / "ra" / "Data" / "nho") == want
