"""Giu theo chinh sach (24 gio / 7 ngay / 4 tuan / 3 thang) + don kho, chay thu truoc."""
import os
from datetime import datetime, timedelta, timezone

import pytest

from core.errors import RepoError
from core.prune import plan_prune, run_prune, select_keep
from tests.core_helpers import file_hashes, new_repo, reopen, write


def snap(i, t, host="PC"):
    return {"id": f"{i:064x}", "time": t.isoformat(), "host": host, "sources": [r"D:\Data"]}


def test_select_keep_like_restic():
    base = datetime(2026, 10, 20, 23, 0)
    snaps = [snap(i, base - timedelta(hours=6 * i)) for i in range(40)]  # 6 gio/ban, ~10 ngay
    keep, forget = select_keep(snaps, {"hourly": 0, "daily": 3, "weekly": 0, "monthly": 0})
    days = sorted({datetime.fromisoformat(s["time"]).date() for s in snaps if s["id"] in keep})
    assert len(keep) == 3 and len(days) == 3 and days[-1] == base.date()  # ban moi nhat cua 3 ngay gan nhat
    assert len(forget) == 37
    keep2, _ = select_keep(snaps + [{"id": "e" * 64, "error": "hong", "time": ""}], {})
    assert "e" * 64 in keep2 and snaps[0]["id"] in keep2  # khong xoa ban hong; luon giu ban moi nhat


def test_backup_from_a_machine_with_a_wrong_clock_is_not_pruned_as_the_oldest():
    """May tram het pin CMOS, dong ho lui ve 2020: ban vua sao luu trong nhu cu nhat va tung bi don mat."""
    base = datetime(2026, 12, 10, 8, 0).astimezone()
    snaps = [dict(snap(i, base - timedelta(days=i)), received=(base - timedelta(days=i)).isoformat()) for i in range(1, 100)]
    newest = dict(snap(0, datetime(2020, 1, 1, tzinfo=timezone.utc)), received=base.isoformat())
    keep, forget = select_keep(snaps + [newest])
    assert keep[newest["id"]] == ["kho nhận sau cùng"] and "mới nhất" in keep[snaps[0]["id"]] and len(forget) > 70
    # doi mui gio: so moc thoi gian, khong so chuoi (20:00 -08:00 la 11:00 +07:00 hom sau, sau ban 10:00 +07:00)
    east, west = ({**snap(i, base), "time": t} for i, t in ((1, "2026-12-10T10:00:00+07:00"), (2, "2026-12-09T20:00:00-08:00")))
    assert list(select_keep([west, east], {})[0]) == [west["id"]]


def test_latest_is_not_stuck_on_a_backup_dated_in_the_future(tmp_path):
    repo, src = new_repo(tmp_path / "kho"), tmp_path / "Data"
    write(src / "a.txt", b"dong ho sai: nam 2099")
    repo.backup([str(src)], when=datetime(2099, 1, 1))
    write(src / "a.txt", b"da chinh lai gio")
    assert repo.backup([str(src)])["snapshot_id"] == repo.resolve("latest")


def test_dry_run_changes_nothing_then_apply(tmp_path):
    repo = new_repo(tmp_path / "kho", pack_target=512 * 1024)
    src = tmp_path / "Data"
    start = datetime(2026, 9, 1, 8, 0)
    for d in range(12):  # 12 ngay, moi ngay du lieu moi
        write(src / f"ngay_{d:02d}.bin", os.urandom(300_000))
        if d >= 3:
            (src / f"ngay_{d - 3:02d}.bin").unlink()  # chi giu 3 file gan nhat
        repo.backup([str(src)], when=start + timedelta(days=d))
    latest_hashes = file_hashes(src)
    before = sorted(os.listdir(tmp_path / "kho" / "snapshots"))
    plan = plan_prune(repo, {"hourly": 0, "daily": 4, "weekly": 0, "monthly": 0})
    assert len(plan.forget) == 8 and plan.delete_packs
    assert sorted(os.listdir(tmp_path / "kho" / "snapshots")) == before  # chay thu: chua xoa gi
    freed = run_prune(repo, plan, log=lambda *_: None)
    r = reopen(tmp_path / "kho")
    assert len(r.list_snapshots()) == 4 and freed > 0
    assert r.check()["errors"] == []
    r.restore(r.resolve("latest"), tmp_path / "ra")
    assert file_hashes(tmp_path / "ra" / "Data") == latest_hashes
    assert not (tmp_path / "kho" / "locks" / "prune.lock").exists()


def test_repack_partially_used_packs(tmp_path):
    repo = new_repo(tmp_path / "kho")  # pack 16 MiB: ca 2 lan vao 1-2 pack
    src = tmp_path / "Data"
    write(src / "giu.bin", os.urandom(200_000))
    write(src / "bo.bin", os.urandom(800_000))
    repo.backup([str(src)], when=datetime(2026, 1, 1))
    (src / "bo.bin").unlink()
    repo.backup([str(src)], when=datetime(2026, 3, 1), parent=None)
    plan = plan_prune(repo, {"hourly": 0, "daily": 0, "weekly": 0, "monthly": 1})
    assert len(plan.forget) == 1 and len(plan.repack) == 1  # pack con 1 mau dung/2 -> chep lai
    run_prune(repo, plan, log=lambda *_: None)
    r = reopen(tmp_path / "kho")
    assert r.check()["errors"] == []
    r.restore(r.resolve("latest"), tmp_path / "ra")
    assert (tmp_path / "ra" / "Data" / "giu.bin").read_bytes() == (src / "giu.bin").read_bytes()


def test_no_prune_over_api(tmp_path):
    from core.repo_http import HttpRepo
    from core.repository import Repository
    r = Repository.__new__(Repository)
    r.backend = HttpRepo("http://127.0.0.1:1")
    with pytest.raises(RepoError):
        plan_prune(r)


def test_unreadable_snapshot_blocks_prune_and_keeps_its_data(tmp_path):
    """Agent da nang cap ghi snapshot dinh dang MOI hon; cong cu don kho ban cu khong doc duoc no. Snapshot do duoc
    giu - nhung neu khong biet no dung mau nao thi don kho se xoa / gom lai pack cua no = mat ban sao luu hop le."""
    from core import FORMAT_VERSION
    repo = new_repo(tmp_path / "kho", pack_target=256 * 1024)
    a, b = tmp_path / "A", tmp_path / "B"
    write(a / "a.bin", os.urandom(400_000))
    write(b / "b.bin", os.urandom(400_000))  # du lieu rieng cua snapshot B: pack chi B dung
    repo.backup([str(a)], when=datetime(2026, 9, 1, 8, 0))
    sid_b = repo.backup([str(b)], when=datetime(2026, 9, 2, 8, 0))["snapshot_id"]
    newer = dict(repo.load_snapshot(sid_b), version=FORMAT_VERSION + 1)
    sid_new, _ = repo.save_snapshot(newer)
    os.chmod(tmp_path / "kho" / "snapshots" / sid_b, 0o600)
    os.remove(tmp_path / "kho" / "snapshots" / sid_b)
    packs_before = sorted(repo.backend.list_packs())
    with pytest.raises(RepoError, match="không đọc được"):
        plan_prune(repo, {"hourly": 0, "daily": 10, "weekly": 0, "monthly": 0})
    assert sorted(repo.backend.list_packs()) == packs_before
