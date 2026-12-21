"""Bo du lieu mau (tests/dataset.py) phai tat dinh: cung seed -> cung file, cung noi dung, cung mtime. Nhieu test va
viec chay lai mot lan test ap luc bang seed dua vao dieu nay."""
import shutil
import zipfile

import pytest

from tests import dataset
from tests.core_helpers import file_hashes

SIZE = "3MB"


@pytest.fixture(scope="module")
def ds(tmp_path_factory):
    root = tmp_path_factory.mktemp("ds") / "a"
    dataset.generate(root, SIZE, seed=11)
    return root


def _mtimes(root):
    return {rel: p.stat().st_mtime_ns for rel, p in dataset.iter_files(root)}


def test_same_seed_gives_same_files_contents_and_mtimes(ds, tmp_path):
    dataset.generate(tmp_path / "b", SIZE, seed=11)
    assert file_hashes(tmp_path / "b") == file_hashes(ds)
    assert _mtimes(tmp_path / "b") == _mtimes(ds)  # cache theo mtime cua v2 cho ket qua lap lai


def test_different_seed_gives_different_data(ds, tmp_path):
    dataset.generate(tmp_path / "c", SIZE, seed=12)
    assert file_hashes(tmp_path / "c") != file_hashes(ds)


def test_size_and_mix_of_files(ds):
    target = dataset.parse_size(SIZE)
    files = dataset.iter_files(ds)
    rels = [rel for rel, _ in files]
    assert 0.95 * target <= sum(p.stat().st_size for _, p in files) <= 1.15 * target
    assert (ds / dataset.BIG_REL).stat().st_size >= 0.39 * target
    assert any(r.endswith(".docx") for r in rels) and any(r.endswith(".xlsx") for r in rels)
    assert any(r.endswith((".jpg", ".png", ".zip", ".mp4")) for r in rels)
    assert sum(r.startswith("cau_hinh/") for r in rels) >= 10  # nhieu file nho
    assert any(any(ord(ch) > 127 for ch in r) for r in rels)  # ten tieng Viet co dau
    for rel, p in files:
        if rel.endswith((".docx", ".xlsx")):
            with zipfile.ZipFile(p) as z:
                assert z.testzip() is None  # file van phong that, mo duoc


def test_mutate_is_deterministic_and_changes_exactly_what_it_reports(ds, tmp_path):
    x, y = tmp_path / "x", tmp_path / "y"
    shutil.copytree(ds, x)
    shutil.copytree(ds, y)
    st = dataset.mutate(x, 10, seed=11, round_no=1)
    assert dataset.mutate(y, 10, seed=11, round_no=1) == st
    assert st["sua"] > 0 and st["xoa"] > 0 and st["them"] > 0 and st["vung_file_lon"] > 0
    before, after = file_hashes(ds), file_hashes(x)
    assert file_hashes(y) == after != before
    changed = [r for r in before if r in after and before[r] != after[r]]
    assert len(changed) == st["sua"] + 1  # +1: file lon
    assert len(set(before) - set(after)) == st["xoa"]
    assert len(set(after) - set(before)) == st["them"]
    old, new = _mtimes(ds), _mtimes(x)
    assert all(new[r] > old[r] for r in changed)  # file doi thi mtime moi hon: sao luu khong bo sot vi cache
    dataset.mutate(y, 10, seed=11, round_no=2)  # vong khac -> thay doi khac
    assert file_hashes(y) != after


def test_refuses_to_write_into_a_non_empty_folder(tmp_path):
    (tmp_path / "co_file.txt").write_text("x")
    with pytest.raises(FileExistsError):
        dataset.generate(tmp_path, "1MB", seed=1)
