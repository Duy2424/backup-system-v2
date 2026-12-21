"""
Dien tap su co chay nhu test thuong tren du lieu nho:

  K1  ransomware ma hoa du lieu -> lan sao luu sau bi cong chan (khong gui gi len kho), khoi phuc ban tot cuoi
  K2  dung lai tren may moi: chi khoi phuc SQLBackup + thu muc chia se, bo qua Web, chi tai phan can
  K7  gioi han toc do gui giu dung trung binh ca lan chay (HTTP that)
  K8  lat 1 bit trong pack (du lieu / bang index) hoac snapshot -> check va restore deu bat, khong bao gio im lang

K5 (xoa / ghi de qua API kho): tests/test_kho_api.py. K6 (dut mang giua chung): tests/test_http_transport.py.
"""
import os
import random
import threading
import time
from datetime import datetime, timedelta

import pytest
from werkzeug.serving import make_server

from core import packer
from core.anomaly import AnomalyDetected
from core.errors import IntegrityError, RepoError
from core.ratelimit import RateLimiter, parse_rate
from core.repo_http import HttpRepo
from core.repo_local import LocalRepo
from core.repository import Repository, init_repo
from kho.app import create_app
from tests import dataset
from tests.core_helpers import FAST_SCRYPT, PASSWORD, file_hashes

RANSOM_TARGETS = (".txt", ".md", ".csv", ".json", ".ini", ".xml", ".docx", ".xlsx")


class Kho:
    """API kho THAT (kho/app.py) tren 127.0.0.1."""

    def __init__(self, root):
        self.app = create_app(root)
        self.srv = make_server("127.0.0.1", 0, self.app, threaded=True)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.port}"

    def close(self):
        self.srv.shutdown()
        self.app.config["kho_lock"].release()


@pytest.fixture()
def kho(tmp_path):
    k = Kho(tmp_path / "kho")
    yield k
    k.close()


def http(url, **kw):
    return HttpRepo(url, retries=0, backoff=0, **kw)


def test_k1_ransomware_is_blocked_before_upload_and_last_good_restores(kho, tmp_path):
    data = tmp_path / "du_lieu"
    dataset.generate(data, "6MB", seed=2026)
    canary = data / "~bks_canary_dung_sua.txt"
    canary.write_bytes("File mồi - không ai được sửa".encode())
    good = file_hashes(data)
    be = http(kho.url)
    sid = init_repo(be, PASSWORD, pack_target=1024 * 1024, scrypt=FAST_SCRYPT).backup([str(data)])["snapshot_id"]
    files = [p for _, p in dataset.iter_files(data)
             if p.suffix.lower() in RANSOM_TARGETS and "canary" not in p.name.lower()]
    for p in random.Random(2026).sample(files, int(len(files) * 0.7)):  # ma hoa 70% + doi duoi .locked
        p.write_bytes(os.urandom(max(p.stat().st_size, 64)))
        p.rename(p.with_name(p.name + ".locked"))
    canary.write_bytes(b"DA BI MA HOA " + os.urandom(32))
    (data / "HUONG_DAN_CHUOC.txt").write_bytes(b"Your files are encrypted. Pay 2 BTC to ...")
    snaps, packs = be.list_snapshots(), sorted(be.list_packs())
    with pytest.raises(AnomalyDetected) as ex:
        Repository.open(be, PASSWORD).backup([str(data)])
    reasons = " ".join(ex.value.report["reasons"])
    assert "file mồi" in reasons or "mã hoá" in reasons, reasons
    assert be.list_snapshots() == snaps and sorted(be.list_packs()) == packs  # khong gi len kho
    out = tmp_path / "out"
    Repository.open(be, PASSWORD).restore(sid, str(out))
    assert file_hashes(out / "du_lieu") == good


def test_k2_rebuild_on_new_machine_restores_only_sql_and_share(kho, tmp_path):
    old = tmp_path / "may_cu"
    share, sqlb, web = old / "ChiaSe", old / "SQLBackup", old / "Web"
    dataset.generate(share, "4MB", seed=7)
    rng, now = random.Random(7), datetime.now()
    (sqlb / "ShopDB").mkdir(parents=True)
    for kind, when, ext, size in (("FULL", now - timedelta(days=5), "bak", 1_500_000),
                                  ("DIFF", now - timedelta(days=1), "bak", 600_000),
                                  ("LOG", now - timedelta(minutes=45), "trn", 150_000),
                                  ("LOG", now - timedelta(minutes=30), "trn", 150_000),
                                  ("LOG", now - timedelta(minutes=15), "trn", 150_000)):
        (sqlb / "ShopDB" / f"ShopDB_{kind}_{when:%Y%m%d_%H%M%S}.{ext}").write_bytes(rng.randbytes(size))
    web.mkdir(parents=True)
    (web / "index.html").write_bytes(b"<h1>IIS - dung lai o buoc sau</h1>\n" * 2000)
    (web / "web.config").write_bytes(b"<configuration/>")
    be = http(kho.url)
    res = init_repo(be, PASSWORD, pack_target=1024 * 1024, scrypt=FAST_SCRYPT).backup(
        [str(sqlb), str(share), str(web)])
    new = tmp_path / "may_moi"
    repo = Repository.open(be, PASSWORD)
    got_sql = repo.restore(res["snapshot_id"], str(new), include="SQLBackup")
    got_share = repo.restore(res["snapshot_id"], str(new), include="ChiaSe")
    assert got_sql["files"] == 5  # 1 FULL + 1 DIFF + 3 LOG
    assert file_hashes(new / "SQLBackup") == file_hashes(sqlb)
    assert file_hashes(new / "ChiaSe") == file_hashes(share)
    assert not (new / "Web").exists()
    # chi tai phan can (Range), khong tai ca kho
    assert got_sql["bytes_downloaded"] + got_share["bytes_downloaded"] < res["stats"]["bytes_uploaded"]


def test_k7_upload_rate_limit_holds_over_a_whole_run(kho, tmp_path):
    data = tmp_path / "du_lieu"
    dataset.generate(data, "4MB", seed=2027)
    limit = parse_rate("1MB/s")
    be = http(kho.url, limiter=RateLimiter(rate=limit))
    repo = init_repo(be, PASSWORD, pack_target=1024 * 1024, scrypt=FAST_SCRYPT)
    sent0, t0 = be.bytes_sent, time.perf_counter()
    repo.backup([str(data)])
    sent, secs = be.bytes_sent - sent0, time.perf_counter() - t0
    assert sent > limit  # du nhieu du lieu de gioi han co tac dung
    assert sent / secs <= limit * 1.05, f"{sent / secs / limit:.2f} x gioi han"


def _flip(path, offset):
    with open(path, "r+b") as f:
        f.seek(offset)
        b = f.read(1)
        f.seek(offset)
        f.write(bytes([b[0] ^ 0x01]))


def test_k8_one_flipped_bit_is_always_caught(tmp_path):
    data = tmp_path / "du_lieu"
    dataset.generate(data, "3MB", seed=2026)
    root = tmp_path / "kho"
    repo = init_repo(LocalRepo(root), PASSWORD, pack_target=1024 * 1024, scrypt=FAST_SCRYPT)
    sid = repo.backup([str(data)])["snapshot_id"]
    big = max((p for p in (root / "packs").rglob("*") if p.is_file()), key=lambda p: p.stat().st_size)
    raw = big.read_bytes()
    n, index_len, _ = packer.parse_structure(raw)
    idx_start = len(raw) - packer.tail_size(index_len, n)
    data_off = len(packer.HEADER) + (idx_start - len(packer.HEADER)) // 2
    hit = next(e for e in packer.read_index(repo.keys, raw) if e.offset <= data_off < e.offset + e.length).id.hex()
    one_file = next(t["path"] for t in repo.load_snapshot(sid)["tree"] if hit in t.get("chunks", ()))
    snap = sorted(p for p in (root / "snapshots").iterdir() if p.is_file())[-1]
    targets = [("pack data", big, data_off), ("pack index", big, idx_start + index_len // 2),
               ("snapshot", snap, snap.stat().st_size // 2)]
    for i, (where, path, off) in enumerate(targets):
        _flip(path, off)
        r = Repository.open(LocalRepo(root), PASSWORD)
        assert r.check(read_data=False)["errors"], f"quick check missed: {where}"
        assert r.check(read_data=True)["errors"], f"full check missed: {where}"
        with pytest.raises((IntegrityError, RepoError, ValueError)):
            r.restore(sid, str(tmp_path / f"out{i}"))
        if where == "pack data":  # chi doc dung mau qua Range: GCM cua chinh mau do phai bat
            with pytest.raises((IntegrityError, RepoError, ValueError)):
                r.restore(sid, str(tmp_path / "one"), include=one_file)
        _flip(path, off)  # tra lai byte goc -> kho sach
        assert Repository.open(LocalRepo(root), PASSWORD).check(read_data=True)["errors"] == [], where
