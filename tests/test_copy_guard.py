"""Cong chan bat thuong cho sao luu kieu sao chep: nut "Sao luu ngay" tren web cung phai bi chan khi bi ransomware."""
import os
import random

import pytest
import requests

from agent import copy_guard
from core.anomaly import AnomalyDetected
from shared import config, database
from tests.agent_helpers import agent_api


def make_data(root, n=40):
    rnd = random.Random(1)
    for i in range(n):
        p = root / f"thu_muc_{i % 4}" / f"tai_lieu_{i:03d}.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(("Báo cáo doanh thu quý %d, ghi chú nội bộ. " % i) * rnd.randint(20, 60), encoding="utf-8")
    (root / "~bks_canary_dung_sua.txt").write_text("File mồi - không ai được sửa.", encoding="utf-8")


def ransomware(root, ratio=0.7, canary=True):
    files = sorted(p for p in root.rglob("*.txt") if not p.name.startswith("~bks_canary"))
    for p in files[: int(len(files) * ratio)]:
        p.write_bytes(os.urandom(max(p.stat().st_size, 64)))
        p.rename(p.with_name(p.name + ".locked"))
    if canary:
        (root / "~bks_canary_dung_sua.txt").write_text("DA BI MA HOA", encoding="utf-8")


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WORK_DIR", str(tmp_path / "work"))
    return tmp_path


def test_lan_dau_du_lieu_sach_thi_cho_qua_va_luu_moc(work):
    src = work / "DuLieu"
    make_data(src)
    report, entries = copy_guard.check([str(src)])
    assert report["alarm"] is False and report["baseline"] is False
    copy_guard.save_baseline([str(src)], entries)
    assert copy_guard.load_baseline([str(src)])["tree"]


def test_chua_co_moc_nhung_nhieu_file_locked_thi_chan(work):
    src = work / "DuLieu"
    make_data(src)
    ransomware(src)
    with pytest.raises(AnomalyDetected) as e:
        copy_guard.check([str(src)])
    assert "đuôi" in "; ".join(e.value.report["reasons"])


def test_co_moc_sua_file_moi_thi_chan(work):
    src = work / "DuLieu"
    make_data(src)
    _, entries = copy_guard.check([str(src)])
    copy_guard.save_baseline([str(src)], entries)
    (src / "~bks_canary_dung_sua.txt").write_text("bi sua", encoding="utf-8")
    with pytest.raises(AnomalyDetected) as e:
        copy_guard.check([str(src)])
    assert any("file mồi" in r for r in e.value.report["reasons"])


def test_co_moc_ma_hoa_hang_loat_khong_dung_file_moi_thi_chan(work):
    src = work / "DuLieu"
    make_data(src)
    _, entries = copy_guard.check([str(src)])
    copy_guard.save_baseline([str(src)], entries)
    ransomware(src, canary=False)
    with pytest.raises(AnomalyDetected):
        copy_guard.check([str(src)])


def test_sua_vai_file_binh_thuong_khong_bi_chan(work):
    src = work / "DuLieu"
    make_data(src)
    _, entries = copy_guard.check([str(src)])
    copy_guard.save_baseline([str(src)], entries)
    for p in sorted(src.rglob("tai_lieu_00*.txt"))[:3]:
        p.write_text(p.read_text(encoding="utf-8") + " Đã duyệt.", encoding="utf-8")
    report, _ = copy_guard.check([str(src)])
    assert report["alarm"] is False and report["changed"] == 3


def test_web_sao_luu_ngay_sau_ransomware_bi_chan_ban_sao_tot_con_nguyen(env, tmp_path):
    import agent.agent as A
    s = requests.Session()
    r = s.post(f"{env.url}/api/ui/login", json={"username": "admin", "password": "admin-pass-123"})
    s.headers["X-CSRF-Token"] = r.json()["csrf"]
    api = agent_api(env)
    src, dest = tmp_path / "DuLieu", tmp_path / "Kho"
    make_data(src)
    body = {"components": ["files"], "paths": [str(src)], "dest": str(dest), "copy_mode": "replace"}

    r = s.post(f"{env.url}/api/ui/backups", json=body)
    A.run_job(api, api.poll())
    assert database.get_job(r.json()["job"]["id"])["status"] == "completed"
    good = sorted(p.name for p in (dest / "DuLieu").rglob("*"))

    ransomware(src)
    r = s.post(f"{env.url}/api/ui/backups", json=body)  # = bam "Sao luu ngay"
    A.run_job(api, api.poll())
    job = database.get_job(r.json()["job"]["id"])
    assert job["status"] == "failed" and "BẤT THƯỜNG" in job["message"]
    assert sorted(p.name for p in (dest / "DuLieu").rglob("*")) == good  # ban sao tot khong bi de
    assert not list(dest.rglob("*.locked"))
    ev = s.get(f"{env.url}/api/ui/events").json()
    assert any("CỔNG CHẶN BẤT THƯỜNG" in (e.get("title") or "") for e in ev.get("events", []))


def test_chay_lai_va_bo_qua_cong_chan_co_ghi_nhat_ky(env, tmp_path):
    """Thay doi hang loat CO CHU DICH (doi duoi file hang loat): quan tri kiem tra roi bam "Bo qua cong chan lan nay".
    Chi tac vu sao luu that bai/bi huy moi chay lai duoc; viec bo qua duoc ghi su kien kem ten nguoi bam."""
    import agent.agent as A
    s = requests.Session()
    r = s.post(f"{env.url}/api/ui/login", json={"username": "admin", "password": "admin-pass-123"})
    s.headers["X-CSRF-Token"] = r.json()["csrf"]
    api = agent_api(env)
    src, dest = tmp_path / "DuLieu", tmp_path / "Kho"
    make_data(src)
    body = {"components": ["files"], "paths": [str(src)], "dest": str(dest), "copy_mode": "replace"}
    ok = s.post(f"{env.url}/api/ui/backups", json=body).json()["job"]["id"]
    A.run_job(api, api.poll())
    assert s.post(f"{env.url}/api/ui/jobs/{ok}/retry", json={}).status_code == 409  # job thanh cong: khong chay lai

    ransomware(src, canary=False)
    blocked = s.post(f"{env.url}/api/ui/backups", json=body).json()["job"]["id"]
    A.run_job(api, api.poll())
    assert "BẤT THƯỜNG" in database.get_job(blocked)["message"]

    r = s.post(f"{env.url}/api/ui/jobs/{blocked}/retry", json={})  # chay lai thuong: van bi chan
    assert r.status_code == 201
    A.run_job(api, api.poll())
    assert database.get_job(r.json()["job"]["id"])["status"] == "failed"

    r = s.post(f"{env.url}/api/ui/jobs/{blocked}/retry", json={"force": True})
    assert r.status_code == 201
    A.run_job(api, api.poll())
    job = database.get_job(r.json()["job"]["id"])
    assert job["status"] == "completed", job["message"]
    assert list((dest / "DuLieu").rglob("*.locked"))
    ev = s.get(f"{env.url}/api/ui/events").json().get("events", [])
    assert any("Bỏ qua cổng chặn" in (e.get("title") or "") and "admin" in (e.get("message") or "") for e in ev)
    assert s.post(f"{env.url}/api/ui/jobs/{blocked}/retry", json=[1]).status_code == 400
    assert s.post(f"{env.url}/api/ui/jobs/999999/retry", json={}).status_code == 404
