"""Cong chan bat thuong (ransomware) truoc khi gui + khoi phuc thu hang tuan."""
import os
import random

import pytest

from tests import dataset
from core.anomaly import AnomalyDetected, entropy
from core.repo_local import LocalRepo
from tests.core_helpers import new_repo, reopen, write


@pytest.fixture()
def setup(tmp_path):
    root = tmp_path / "du_lieu"
    dataset.generate(root, "6MB", seed=61)
    write(root / "~bks_canary_dung_sua.txt", "File mồi - không ai được sửa".encode())
    repo = new_repo(tmp_path / "kho")
    repo.backup([str(root)])
    return repo, root, tmp_path


def text_files(root):
    return [p for _, p in dataset.iter_files(root) if p.suffix in (".txt", ".csv", ".md", ".json", ".ini", ".xml")
            and "canary" not in p.name]


def counts(tmp_path):
    return len(LocalRepo(tmp_path / "kho").list_packs()), len(os.listdir(tmp_path / "kho" / "snapshots"))


def test_entropy():
    assert entropy(b"a" * 1000) == 0 and entropy(os.urandom(65536)) > 7.9
    assert entropy("Báo cáo doanh thu tháng".encode() * 100) < 5


def test_normal_changes_raise_no_alarm(setup):
    repo, root, _ = setup
    dataset.mutate(root, 5, seed=61, round_no=1)
    res = repo.backup([str(root)])
    assert res["anomaly"]["alarm"] is False and res["anomaly"]["changed"] > 0


def test_ransomware_encryption_blocked_before_upload(setup):
    repo, root, tmp = setup
    files = text_files(root)
    rng = random.Random(1)
    for p in rng.sample(files, int(len(files) * 0.8)):
        p.write_bytes(os.urandom(max(p.stat().st_size, 1)))  # "ma hoa" giu nguyen ten
    before = counts(tmp)
    with pytest.raises(AnomalyDetected) as ex:
        repo.backup([str(root)])
    print(f"\n[6] {ex.value.report['reasons']}")
    assert counts(tmp) == before  # khong gui pack/snapshot nao
    assert ex.value.report["suspicious"] >= len(files) // 2
    assert repo.backup([str(root)], force=True)["anomaly"]["alarm"]  # --force van chay (co danh dau)


def test_renaming_ransomware_is_described_with_real_numbers(tmp_path):
    """Ma doc ma hoa roi doi ten a.txt -> a.txt.locked: truoc day bao "200% file thay đổi" (dem ca file mat lan moi)."""
    src = tmp_path / "Data"
    for i in range(25):
        write(src / f"f{i}.txt", b"noi dung " * 50)
    repo = new_repo(tmp_path / "kho")
    repo.backup([str(src)])
    for i in range(20):
        (src / f"f{i}.txt").write_bytes(os.urandom(500))
        (src / f"f{i}.txt").rename(src / f"f{i}.txt.locked")
    with pytest.raises(AnomalyDetected) as ex:
        repo.backup([str(src)])
    text = str(ex.value)
    assert "200%" not in text and "20 file mới, 20 file bị xoá hoặc đổi tên (bản trước có 25 file)" in text
    assert "100% file sửa / mới có dấu hiệu bị mã hoá" in text


def test_modified_canary_alarms_immediately(setup):
    repo, root, tmp = setup
    (root / "~bks_canary_dung_sua.txt").write_bytes(b"da bi ma hoa")
    with pytest.raises(AnomalyDetected, match="file mồi"):
        repo.backup([str(root)])


def test_ransomware_file_extensions(setup):
    repo, root, _ = setup
    for p in text_files(root):
        p.rename(p.with_name(p.name + ".locked"))
    with pytest.raises(AnomalyDetected):
        repo.backup([str(root)])


def test_restore_test_passes_and_detects_damaged_pack(setup):
    repo, root, tmp = setup
    rep = repo.verify_restore(sample=10, seed=3, workdir=tmp)
    assert rep["result"] == "OK" and rep["ok"] == rep["checked"] == 10
    for pid in LocalRepo(tmp / "kho").list_packs():  # lam hong moi pack
        p = tmp / "kho" / "packs" / pid[:2] / pid
        raw = bytearray(p.read_bytes())
        raw[len(raw) // 3] ^= 0xFF
        os.chmod(p, 0o600)
        p.write_bytes(bytes(raw))
    bad = reopen(tmp / "kho").verify_restore(sample=10, seed=3, workdir=tmp)
    assert bad["result"] == "LỖI" and bad["failed"]
    assert not [d for d in os.listdir(tmp) if d.startswith("bks-verify-")]  # khong de lai thu muc tam
