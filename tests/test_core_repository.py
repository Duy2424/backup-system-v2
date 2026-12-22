"""
Test chinh cua kho v2: khoi phuc khop SHA-256, sua 1 byte bi phat hien, chay lai khong doi thi 0 mau moi,
sai mat khau khong mo duoc, file rong / ten co dau / duong dan dai.
"""
import hashlib
import json
import os
import random
import shutil

import pytest

from core.chunker import ChunkerParams
from core.crypto import Keys, make_key_file, sha256_hex
from core.errors import IntegrityError, RepoError, WrongPassword
from core.repo_local import MAX_KEYS, LocalRepo
from core.repository import SNAP_HEADER, Repository, init_repo
from tests.core_helpers import FAST_SCRYPT, PASSWORD, dirs_of, file_hashes, new_repo, reopen, write
from tests.dataset import generate


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    """Bo du lieu mau tat dinh (~12 MB: file lon, docx/xlsx, anh, van ban, nhieu file nho) + file dac biet."""
    root = tmp_path_factory.mktemp("data") / "du_lieu"
    generate(root, "12MB", seed=5)
    write(root / "dac_biet" / "rỗng.txt", b"")
    write(root / "dac_biet" / "Hợp đồng thuê nhà – bản cuối (đã ký).docx", os.urandom(70_000))
    (root / "dac_biet" / "thư mục rỗng").mkdir()
    deep = root / "dac_biet" / "/".join(f"cap_{i:02d}_ten_thu_muc_kha_dai" for i in range(10))
    write(deep / "tệp sâu.txt", "đường dẫn dài hơn 260 ký tự".encode())
    assert len(str(deep / "tệp sâu.txt")) > 260
    return root


# --- 1
def test_backup_restore_matches_exactly(tmp_path, dataset):
    repo = new_repo(tmp_path / "kho")
    res = repo.backup([str(dataset)])
    st = res["stats"]
    print(f"\n[1] {st['files']} file, {st['bytes']:,} byte -> {st['chunks_new']} mau, {st['packs_new']} pack")
    out = tmp_path / "ra"
    rst = repo.restore(res["snapshot_id"], out)
    before, after = file_hashes(dataset), file_hashes(out / "du_lieu")
    assert after == before and len(after) == st["files"]
    assert dirs_of(out / "du_lieu") == dirs_of(dataset)  # ca thu muc rong
    assert rst["files"] == st["files"]
    assert reopen(tmp_path / "kho").check()["errors"] == []


# --- 2
@pytest.mark.parametrize("vi_tri", ["dau", "giua", "index", "cuoi"])
def test_one_byte_change_in_pack_is_detected(tmp_path, dataset, vi_tri):
    src = tmp_path / "kho"
    repo = new_repo(src, pack_target=2 * 1024 * 1024)  # nhieu pack nho
    sid = repo.backup([str(dataset)])["snapshot_id"]
    pid = LocalRepo(src).list_packs()[1]
    p = src / "packs" / pid[:2] / pid
    raw = bytearray(p.read_bytes())
    pos = {"dau": 2, "giua": len(raw) // 2, "index": len(raw) - 16 - 200, "cuoi": len(raw) - 1}[vi_tri]
    raw[pos] ^= random.Random(pos).randrange(1, 256)
    os.chmod(p, 0o600)
    p.write_bytes(bytes(raw))

    r = reopen(src)
    rep = r.check()
    assert any(pid[:12] in e for e in rep["errors"]), rep  # check bao loi dung pack
    out = tmp_path / "ra"
    with pytest.raises(IntegrityError):
        r.restore(sid, out)
    # khong tra du lieu sai: file nao da duoc ghi ra thi phai dung y nhu goc, khong de lai file do dang
    good = file_hashes(dataset)
    got = file_hashes(out / "du_lieu") if (out / "du_lieu").exists() else {}
    assert all(good[k] == v for k, v in got.items())
    assert not any(k.endswith(".bks-part") for k in got)


# --- 3
def test_unchanged_rerun_creates_no_new_chunks(tmp_path, dataset):
    repo = new_repo(tmp_path / "kho")
    repo.backup([str(dataset)])
    s2 = repo.backup([str(dataset)])["stats"]
    print(f"\n[3] lan 2: mau moi {s2['chunks_new']}, pack moi {s2['packs_new']}, "
          f"doc lai {s2['files_read']} file, bo qua {s2['files_cached']} file khong doi")
    assert (s2["chunks_new"], s2["packs_new"], s2["files_read"]) == (0, 0, 0)
    s3 = repo.backup([str(dataset)], parent=None)["stats"]  # ep doc lai het: van khu trung
    assert (s3["chunks_new"], s3["packs_new"]) == (0, 0) and s3["files_read"] == s3["files"]


# --- 4
@pytest.mark.parametrize("kieu", ["ghi_de", "chen"])
def test_edit_inside_large_file_adds_few_chunks(tmp_path, kieu):
    src = tmp_path / "src"
    big = src / "csdl.mdf"
    data = random.Random(4).randbytes(48 * 1024 * 1024)
    write(big, data)
    repo = new_repo(tmp_path / "kho")
    s1 = repo.backup([str(src)])["stats"]
    mid = len(data) // 2
    if kieu == "ghi_de":
        data = data[:mid] + os.urandom(4096) + data[mid + 4096:]
    else:
        data = data[:mid] + b"chen them 100 byte".ljust(100, b"!") + data[mid:]
    write(big, data)
    s2 = repo.backup([str(src)])["stats"]
    print(f"\n[4] {kieu}: mau moi {s2['chunks_new']}/{s2['chunks']} "
          f"({s2['bytes_new']:,}/{s2['bytes']:,} byte du lieu goc), lan dau {s1['chunks']} mau")
    assert 1 <= s2["chunks_new"] <= 3
    assert s2["bytes_new"] < 0.25 * s2["bytes"]
    out = tmp_path / "ra"
    repo.restore("latest" and repo.resolve("latest"), out)
    assert (out / "src" / "csdl.mdf").read_bytes() == data


# --- 5
def test_wrong_password_cannot_open_repo(tmp_path):
    new_repo(tmp_path / "kho")
    with pytest.raises(WrongPassword):
        Repository.open(LocalRepo(tmp_path / "kho"), PASSWORD + "x")
    with pytest.raises(WrongPassword):
        Repository.open(LocalRepo(tmp_path / "kho"), "")
    assert reopen(tmp_path / "kho").keys is not None


# --- 6
def test_empty_files_vietnamese_names_long_paths(tmp_path):
    src = tmp_path / "Tài liệu"
    write(src / "rỗng.txt", b"")
    write(src / "0 byte.bin", b"")
    write(src / "Biên bản họp – ngày 14·10.docx", "Nội dung tiếng Việt có dấu".encode())
    (src / "thư mục trống").mkdir()
    deep = src / "/".join(f"thu_muc_long_nhau_so_{i:02d}" for i in range(12))
    write(deep / "Ổ cứng sâu.txt", b"x" * 1000)
    assert len(str(deep / "Ổ cứng sâu.txt")) > 260
    mt = 1_700_000_000_123_456_700
    os.utime(src / "rỗng.txt", ns=(mt, mt))

    repo = new_repo(tmp_path / "kho")
    res = repo.backup([str(src)])
    tree = {e["path"]: e for e in repo.load_snapshot(res["snapshot_id"])["tree"]}
    assert tree["Tài liệu/rỗng.txt"]["chunks"] == [] and tree["Tài liệu/0 byte.bin"]["size"] == 0
    out = tmp_path / "ra"
    repo.restore(res["snapshot_id"], out)
    assert file_hashes(out / "Tài liệu") == file_hashes(src)
    assert "thư mục trống" in dirs_of(out / "Tài liệu")
    assert os.stat(out / "Tài liệu" / "rỗng.txt").st_mtime_ns == mt  # tra lai mtime goc
    shutil.rmtree("\\\\?\\" + str(out) if os.name == "nt" else out)


def test_malformed_snapshot_does_not_block_the_repository(tmp_path):
    """Snapshot da xac thuc nhung ben trong sai (ban loi ghi ra). Kho chi cho them nen no nam lai mai: liet ke danh dau loi
    tung cai; may do van sao luu tiep (lay ban tot lam ban truoc), kiem tra va khoi phuc ban tot van chay."""
    src, kho = tmp_path / "src", tmp_path / "kho"
    write(src / "a.txt", b"noi dung")
    repo = new_repo(kho)
    good = repo.backup([str(src)], gate=False)["snapshot_id"]
    valid = dict(repo.load_snapshot(good), time="2099-01-01T00:00:00+07:00")  # cung may, cung nguon, moi hon ban tot

    def entry(**kw):
        return dict(valid, tree=[dict(e, **kw) if e["type"] == "file" else e for e in valid["tree"]])
    bad = [[1, 2], {"time": valid["time"]}, dict(valid, roots=[{"name": "a"}]), dict(valid, tree=["a"]),
           dict(valid, version="2"), dict(valid, time="hom qua"), dict(valid, stats=[]), dict(valid, errors=[5]),
           dict(valid, excludes=[None]), entry(path=5), entry(path=[]), entry(type="la"), entry(mtime_ns="x"),
           entry(attrs=None), entry(size=-1), entry(size=1.5), entry(sha256=[]), entry(chunks=None), entry(chunks=5),
           entry(chunks=[None]), entry(chunks=[{}]), entry(chunks=["A" * 64]), entry(chunks=["0" * 64 + "\n"])]
    bad_ids = {repo.save_snapshot(b)[0] for b in bad}
    for packed in (b"khong phai zstd", repo._zc.compress(b"khong phai JSON"), repo._zc.compress(b"[" * 20_000 + b"]" * 20_000)):
        data = SNAP_HEADER + repo.keys.seal(packed, SNAP_HEADER)
        bad_ids.add(sha256_hex(data))
        repo.backend.put_snapshot(sha256_hex(data), data)
    assert len(bad_ids) == len(bad) + 3
    listed = {s["id"]: s for s in repo.list_snapshots()}
    assert all("cấu trúc" in listed[i]["error"] for i in bad_ids)
    assert repo.resolve("latest") == good
    os.utime(kho / "snapshots" / good, (1, 1))  # ban tot la cu nhat trong kho: van phai tim ra no
    assert repo.backup([str(src)], gate=False)["parent"] == good
    assert len(repo.check()["errors"]) == len(bad_ids)
    repo.restore(good, str(tmp_path / "ra"))
    assert file_hashes(tmp_path / "ra" / "src") == file_hashes(src)
    for i in bad_ids:
        for use in (lambda: repo.restore(i, str(tmp_path / "out")), lambda: repo.index(i)):
            with pytest.raises(IntegrityError):
                use()


def test_absurd_modified_date_does_not_stop_the_restore(tmp_path):
    """Ngay sua vo ly (o dia loi ghi ra): noi dung file van phai khoi phuc du."""
    src = tmp_path / "src"
    write(src / "con" / "a.txt", b"noi dung")
    repo = new_repo(tmp_path / "kho")
    snap = repo.load_snapshot(repo.backup([str(src)], gate=False)["snapshot_id"])
    sid, _ = repo.save_snapshot(dict(snap, tree=[dict(e, mtime_ns=2 ** 90) for e in snap["tree"]]))
    assert repo.restore(sid, str(tmp_path / "ra"))["files"] == 1
    assert file_hashes(tmp_path / "ra" / "src") == file_hashes(src)


def test_junk_or_foreign_key_file_does_not_lock_repo(tmp_path, monkeypatch):
    """Key file hong (hong dia, ban cu) va key file cua kho khac cung mat khau duoc thu TRUOC key that: van mo duoc."""
    repo = new_repo(tmp_path / "kho")
    keys_dir = tmp_path / "kho" / "keys"
    bad = []
    for data in (b'{"version": 1}', b"\x00" * 50, b"[" * 20_000 + b"]" * 20_000,
                 make_key_file(Keys.generate("0" * 32), PASSWORD, scrypt=FAST_SCRYPT),  # kho khac, cung mat khau
                 json.dumps({"version": 1, "kdf": {"name": "scrypt", "n": 2 ** 30, "r": 8, "p": 1, "salt": "AA=="},
                             "wrap": {"cipher": "AES-256-GCM", "nonce": "AA==", "data": "AA=="}}).encode()):
        kid = hashlib.sha256(data).hexdigest()
        (keys_dir / kid).write_bytes(data)  # ghi thang len dia (bo qua kiem tra cua put_key)
        bad.append(kid)
    real = LocalRepo.list_keys
    monkeypatch.setattr(LocalRepo, "list_keys", lambda self: bad + [k for k in real(self) if k not in bad])
    assert reopen(tmp_path / "kho").keys.repo_id == repo.keys.repo_id
    with pytest.raises(WrongPassword, match="hỏng / lạ đã bỏ qua"):
        reopen(tmp_path / "kho", password="sai-mat-khau")


def test_added_password_opens_same_repo_and_old_one_still_works(tmp_path):
    """Them mat khau (vd giao kho cho nguoi khac): ca hai mat khau mo cung kho, doc duoc ca ban sao luu truoc va sau
    khi them; so key file co gioi han (moi lan mo kho phai thu tung file)."""
    new_pw = "mật khẩu mới cho người khác"
    src = tmp_path / "src"
    write(src / "a.txt", b"ban truoc khi them mat khau")
    repo = new_repo(tmp_path / "kho")
    before = repo.backup([str(src)])["snapshot_id"]
    kid = repo.add_password(new_pw, scrypt=FAST_SCRYPT)
    keys = LocalRepo(tmp_path / "kho").list_keys()
    assert kid in keys and len(keys) == 2
    by_new = reopen(tmp_path / "kho", password=new_pw)
    assert by_new.keys.repo_id == repo.keys.repo_id
    write(src / "b.txt", b"ban sau khi them mat khau")
    after = by_new.backup([str(src)])["snapshot_id"]
    for i, pw in enumerate((PASSWORD, new_pw)):
        r = reopen(tmp_path / "kho", password=pw)
        for sid, files in ((before, {"src/a.txt"}), (after, {"src/a.txt", "src/b.txt"})):
            out = tmp_path / f"out{i}_{sid[:8]}"
            r.restore(sid, str(out))
            assert set(file_hashes(out)) == files
    with pytest.raises(WrongPassword):
        reopen(tmp_path / "kho", password=new_pw + "x")
    with pytest.raises(RepoError, match="key file"):
        for i in range(MAX_KEYS):
            repo.add_password(f"mat-khau-{i}", scrypt=FAST_SCRYPT)
    assert len(LocalRepo(tmp_path / "kho").list_keys()) == MAX_KEYS


def test_compression_level_is_stored_in_config_and_used_after_reopen(tmp_path):
    """Muc nen zstd ghi vao config cua kho (ghi mot lan) va duoc ap khi mo lai: 0 = khong nen, 9 = nen."""
    text = b"dong van ban lap lai de nen tot. " * 4000
    src = tmp_path / "src"
    write(src / "a.txt", text)
    sizes = {}
    for lvl in (0, 9):
        kho = tmp_path / f"kho{lvl}"
        init_repo(LocalRepo(kho), PASSWORD, ChunkerParams(), scrypt=FAST_SCRYPT, zstd_level=lvl)
        assert json.loads((kho / "config").read_bytes())["compression"]["level"] == lvl
        again = reopen(kho)
        assert again.keys.compress is (lvl > 0)
        again.backup([str(src)])
        sizes[lvl] = sum(p.stat().st_size for p in (kho / "packs").rglob("*") if p.is_file())
        out = tmp_path / f"out{lvl}"
        again.restore(again.resolve("latest"), str(out))
        assert file_hashes(out / "src") == file_hashes(src)
    assert sizes[0] > len(text)  # khong nen: pack >= du lieu goc
    assert sizes[9] < len(text) // 10  # nen: nho hon han
