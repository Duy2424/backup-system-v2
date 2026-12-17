"""Cac loi da sua: luong nen dung, giu file bi khoa khi thay the ban cu, bang Tong quan."""
import json

from agent import file_copy
from server import monitor, notify
from shared import config, database
from tests.test_tuan4_tong_quan import login, v2_backup


def test_thread_nen_is_alive_va_join_khong_loi():
    # Event khong duoc dat ten _stop: trung ham noi bo cua threading.Thread
    for t in (monitor.RpoMonitor(lambda *a, **k: None, interval=0.01), notify.TelegramPoller(idle=0.01)):
        t.stop()
        t.start()
        t.join(5)
        assert not t.is_alive()


def test_thay_the_ban_cu_giu_file_khong_doc_duoc(tmp_path, monkeypatch):
    src, dest = tmp_path / "DuLieu", tmp_path / "BanSao"
    src.mkdir()
    (src / "a.txt").write_text("a cu", encoding="utf-8")
    (src / "khoa.txt").write_text("ban tot", encoding="utf-8")
    file_copy.copy_to_destination([str(src)], str(dest), "replace")

    (src / "a.txt").write_text("a moi", encoding="utf-8")
    (src / "khoa.txt").write_text("dang bi khoa", encoding="utf-8")
    real = file_copy._copy_file
    locked = str(src / "khoa.txt")

    def fake(s, d, on_bytes):
        if s == locked:
            raise PermissionError(13, "file dang bi khoa", s)
        return real(s, d, on_bytes)
    monkeypatch.setattr(file_copy, "_copy_file", fake)
    r = file_copy.copy_to_destination([str(src)], str(dest), "replace")

    assert len(r["skipped"]) == 1
    assert (dest / "DuLieu" / "a.txt").read_text(encoding="utf-8") == "a moi"
    assert (dest / "DuLieu" / "khoa.txt").read_text(encoding="utf-8") == "ban tot"


def test_tong_quan_hien_ca_ban_chep_file_va_an_rpo_da_tu_het(env, monkeypatch):
    monkeypatch.setattr(config, "KHO_DIR", "")
    monkeypatch.setattr(config, "KHO_URL", "")
    uid = env.admin["id"]
    v2_backup(uid, "PC", hours_ago=3)
    bid = database.create_backup_record(uid, "copy_20261215_090000_1", [r"D:\DuLieu"], "selected")
    database.update_backup(bid, size=1000, status="completed", host="PC",
                           snapshot_summary=json.dumps({"components": ["files"], "total_files": 5, "total_size": 1000}),
                           stats=json.dumps({"engine": "copy", "files": 5, "bytes_source": 1000}))
    s = login(env)
    ov = s.get(f"{env.url}/api/ui/overview").json()
    snaps = ov["v2"]["snapshots"]
    assert [x["kind"] for x in snaps] == ["copy", "v2"]
    assert snaps[0]["files"] == 5 and snaps[0]["bytes"] == 1000 and snaps[0]["uploaded"] is None

    r = s.get(f"{env.url}/api/ui/jobs?limit=abc")
    assert r.status_code == 400 and r.json()["error"] == "bad_number"
