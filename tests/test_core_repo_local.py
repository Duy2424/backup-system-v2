"""2e repo_local: kho thu muc - chi cho them, ghi nguyen tu, index dung lai duoc."""
import hashlib
import os

import pytest

from core import packer
from core.crypto import Keys
from core.errors import IntegrityError, NotFound, RepoError
from core.repo_local import LocalRepo


def make_pack(keys, payloads):
    w = packer.PackWriter(keys)
    for p in payloads:
        cid = keys.chunk_id(p)
        w.add(cid, keys.encrypt_chunk(cid, p), len(p))
    return w.finish()


def test_pack_missing_locate_and_index_rebuild(tmp_path):
    k = Keys.generate("r")
    repo = LocalRepo(tmp_path)
    pid, data, entries = make_pack(k, [b"a" * 100, b"b" * 200])
    ids = [e.id.hex() for e in entries]
    other = "f" * 64
    assert repo.missing_chunks(ids + [other, other]) == ids + [other]
    assert repo.put_pack(pid, data) == "created"
    assert repo.put_pack(pid, data) == "exists"  # idempotent, khong ghi de
    assert repo.missing_chunks(ids + [other]) == [other]
    assert repo.locate_chunks(ids + [other]) == {ids[0]: pid, ids[1]: pid}
    assert repo.get_pack(pid) == data and repo.get_pack(pid, 0, 8) == packer.HEADER
    # mo lai (tien trinh moi): index dung lai tu footer + bang ID
    assert LocalRepo(tmp_path).missing_chunks(ids) == []
    assert not list((tmp_path / "tmp").iterdir())  # khong de lai file tam


def test_rejects_bad_data(tmp_path):
    k = Keys.generate("r")
    repo = LocalRepo(tmp_path)
    pid, data, _ = make_pack(k, [b"x" * 50])
    with pytest.raises(IntegrityError):
        repo.put_pack("0" * 64, data)  # sai SHA
    with pytest.raises(IntegrityError):
        bad = b"rac" * 30
        repo.put_pack(hashlib.sha256(bad).hexdigest(), bad)  # SHA dung nhung sai cau truc
    with pytest.raises(RepoError):
        repo.put_pack("../../x", data)
    with pytest.raises(NotFound):
        repo.get_pack("a" * 64)
    with pytest.raises(IntegrityError):
        repo.put_snapshot(hashlib.sha256(b"x").hexdigest(), b"x")


def test_config_and_keys_are_write_once(tmp_path):
    import json
    from core.crypto import Keys, make_key_file
    from tests.core_helpers import FAST_SCRYPT, new_repo
    src = new_repo(tmp_path / "mau")  # config + key file that
    cfg = (tmp_path / "mau" / "config").read_bytes()
    repo = LocalRepo(tmp_path / "kho")
    assert repo.put_config(cfg) == "created"
    assert repo.put_config(cfg) == "exists"
    with pytest.raises(RepoError):  # da co config khac noi dung: khong ghi de
        repo.put_config(json.dumps(dict(json.loads(cfg), created="khac")).encode())
    for junk in (b"{}", b'{"khac": 1}', b"[]", bytes([0xFF, 0xFE]), json.dumps(dict(json.loads(cfg), repo_id=5)).encode()):
        with pytest.raises(IntegrityError):  # khong luu rac lam config (config ghi mot lan, khong sua duoc)
            LocalRepo(tmp_path / "kho2").put_config(junk)
    kf = make_key_file(Keys.generate(src.keys.repo_id), "mat-khau", scrypt=FAST_SCRYPT)
    assert repo.put_key(hashlib.sha256(kf).hexdigest(), kf) == "created"
    with pytest.raises(IntegrityError):
        repo.put_key("1" * 64, kf)
    for junk in (b"key file", b"[]", b'{"version": 1, "kdf": {}, "wrap": {}}',
                 kf.replace(b'"n": 4096', b'"n": 1073741824')):  # scrypt n = 2^30: bat moi may mo kho can ~1 TB RAM
        with pytest.raises(IntegrityError):
            repo.put_key(hashlib.sha256(junk).hexdigest(), junk)


def test_snapshot_files_that_lost_their_date_are_still_listed(tmp_path):
    """Kho chep bang cong cu lam mat ngay gio: file mang ngay 01/01/1970, Windows khong doi duoc sang gio dia phuong. Truoc
    day ca kho khong liet ke duoc nua, tuc la khong khoi phuc duoc gi."""
    from tests.core_helpers import new_repo, write
    write(tmp_path / "src" / "a.txt", b"mot")
    repo = new_repo(tmp_path / "kho")
    old, new = (repo.backup([str(tmp_path / "src")], gate=False)["snapshot_id"] for _ in range(2))
    os.utime(tmp_path / "kho" / "snapshots" / old, (0, 0))
    assert [s["id"] for s in repo.backend.list_snapshots()] == [old, new]  # khong ro ngay: coi la cu nhat
    assert repo.backup([str(tmp_path / "src")], gate=False)["parent"] == new
    assert repo.check()["errors"] == []


def test_has_no_delete_operation():
    assert not [m for m in dir(LocalRepo) if "delete" in m or "remove" in m or "prune" in m]
