"""Copy-mode backup (plain files to a chosen folder) under failure injection."""
import os

import pytest

from agent import file_copy
from shared.fileops import COPY_BUF
from shared.snapshot import long_path
from tests.core_helpers import file_hashes, write


def test_replace_rollback_when_final_rename_fails(tmp_path, monkeypatch):
    src = tmp_path / "Data"
    write(src / "a.txt", b"new version")
    dest = tmp_path / "Dest"
    write(dest / "Data" / "a.txt", b"previous good copy")
    real_rename = os.rename
    calls = []

    def flaky_rename(a, b):
        calls.append((a, b))
        if ".bks-tmp-" in str(a):  # moving the fresh copy into place fails (AV lock, disk error...)
            raise PermissionError(13, "Access is denied", str(b))
        return real_rename(a, b)

    monkeypatch.setattr(file_copy.os, "rename", flaky_rename)
    with pytest.raises(PermissionError):
        file_copy.copy_to_destination([str(src)], str(dest), "replace")
    monkeypatch.undo()
    assert (dest / "Data" / "a.txt").read_bytes() == b"previous good copy", "previous copy lost after failed replace"
    assert not [p for p in dest.iterdir() if ".bks-" in p.name], list(dest.iterdir())


def test_file_vanishing_between_listing_and_copy_is_skipped(tmp_path, monkeypatch):
    src = tmp_path / "Data"
    for i in range(5):
        write(src / f"f{i}.txt", b"x" * 100)
    real_walk = file_copy._walk_files

    def walk_then_delete(root, errors):
        out = real_walk(root, errors)
        os.remove(src / "f2.txt")  # deleted by the user right after the listing
        return out

    monkeypatch.setattr(file_copy, "_walk_files", walk_then_delete)
    r = file_copy.copy_to_destination([str(src)], str(tmp_path / "Dest"))
    assert r["files"] == 4 and any("f2.txt" in s["path"] for s in r["skipped"]), r


def test_restore_copies_is_atomic_per_file_and_reports_errors(tmp_path):
    src = tmp_path / "Data"
    good = {i: bytes([65 + i]) * (2 * COPY_BUF + 12345) for i in range(6)}  # > 1 copy buffer each
    for i in range(6):
        write(src / f"f{i}.txt", good[i])
    r = file_copy.copy_to_destination([str(src)], str(tmp_path / "Dest"))
    for i in range(6):
        write(src / f"f{i}.txt", b"ransomware garbage")
    os.remove(src / "f3.txt")
    os.makedirs(src / "f3.txt")  # something in the way of one file

    calls = {"n": 0}

    def boom(pct, msg):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt  # cancelled in the middle of a file

    with pytest.raises(KeyboardInterrupt):
        file_copy.restore_copies(r["items"], progress_cb=boom)
    for i in range(6):  # interrupted restore must not leave truncated files behind
        if i != 3:
            assert (src / f"f{i}.txt").read_bytes() in (good[i], b"ransomware garbage"), f"f{i} truncated"
    s = file_copy.restore_copies(r["items"])
    for i in range(6):
        if i != 3:
            assert (src / f"f{i}.txt").read_bytes() == good[i]
    assert s.get("errors") and "f3.txt" in str(s["errors"]), s


def test_copy_large_tree_and_restore_roundtrip(tmp_path, rng):
    from tests.stress._util import random_tree
    src = tmp_path / "Data"
    random_tree(src, rng, files=200, max_size=200_000)
    want = file_hashes(src)
    r = file_copy.copy_to_destination([str(src)], str(tmp_path / "Dest"))
    r2 = file_copy.copy_to_destination([str(src)], str(tmp_path / "Dest"), "new")
    assert r["files"] == r2["files"] == len(want)
    for d, _, names in os.walk(long_path(str(src))):
        for n in names:
            write(os.path.join(d, n), b"encrypted")
    file_copy.restore_copies(r["items"], delete_extra=True)
    assert file_hashes(src) == want
