"""
Tuan 8: agent an toan hon khi nguoi dung chon nham nguon sao luu (vd ca D:\\DemoBackup gom kho + secrets).

- Sao luu tu BO QUA thu muc co bo cuc kho v2 (keys/ + config dinh dang backup-system-v2), file mat khau kho / khoa rieng
  (exclude_paths) - va bao lai de web hien canh bao.
- Khoi phuc ve vi tri cu: KHONG ghi / xoa gi trong thu muc kho (snapshot cu lo chua kho); file dang bi
  chuong trinh khac mo -> bo qua file do, khoi phuc tiep phan con lai, bao loi o cuoi (khong that bai ca job).
"""
import os
import sys
from types import SimpleNamespace

import pytest

from agent.v2_engine import V2Engine
from core.repo_local import LocalRepo
from core.repository import Repository, init_repo
from core.scanner import looks_like_repo
from server import notify
from tests.core_helpers import FAST_SCRYPT, PASSWORD, SMALL, new_repo, write


def _demo_root(tmp_path):
    """Giong D:\\DemoBackup: DuLieu + kho (kho v2 that) + secrets\\kho.txt."""
    root = tmp_path / "DemoBackup"
    for i in range(5):
        write(root / "DuLieu" / f"f{i}.txt", f"du lieu {i}\n".encode() * 50)
    write(root / "secrets" / "kho.txt", PASSWORD.encode())
    write(root / "secrets" / "ghi_chu.txt", b"khong phai bi mat")
    return root


def test_sao_luu_tu_bo_qua_kho_va_file_mat_khau(tmp_path):
    root = _demo_root(tmp_path)
    repo = new_repo(root / "kho", SMALL)                    # kho nam TRONG thu muc duoc sao luu
    other = init_repo(LocalRepo(root / "DuLieu" / "kho_khac"), "x", SMALL, scrypt=FAST_SCRYPT)
    other.backup([str(root / "secrets" / "ghi_chu.txt")])
    assert looks_like_repo(root / "kho") and looks_like_repo(root / "DuLieu" / "kho_khac")

    res = repo.backup([str(root)], exclude_paths=[str(root / "secrets" / "kho.txt")])
    paths = {e["path"] for e in repo.load_snapshot(res["snapshot_id"])["tree"]}
    assert "DemoBackup/DuLieu/f0.txt" in paths and "DemoBackup/secrets/ghi_chu.txt" in paths
    assert not any(p.startswith(("DemoBackup/kho", "DemoBackup/DuLieu/kho_khac")) for p in paths)
    assert "DemoBackup/secrets/kho.txt" not in paths
    got = {(os.path.basename(x["path"]), x["reason"]) for x in res["auto_excluded"]}
    assert got == {("kho", "repo"), ("kho_khac", "repo"), ("kho.txt", "excluded")}
    assert repo.load_snapshot(res["snapshot_id"])["auto_excluded"] == res["auto_excluded"]

    # nguon la CHINH thu muc kho -> khong co gi de sao luu
    with pytest.raises(Exception, match="thư mục kho"):
        repo.backup([str(root / "kho")])


def test_agent_v2_bo_qua_file_mat_khau_va_bao_lai(tmp_path):
    root = _demo_root(tmp_path)
    new_repo(root / "kho", SMALL)
    cfg = SimpleNamespace(V2_REPO=str(root / "kho"), V2_PASSWORD_FILE=str(root / "secrets" / "kho.txt"), V2_KEY="",
                          V2_CERT="", V2_CA="", V2_LIMIT_SCHEDULE="", WORK_DIR=str(tmp_path / "work"))
    payload = V2Engine(cfg).backup([str(root)], ["files"])
    reasons = {os.path.basename(x["path"]): x["reason"] for x in payload["stats"]["auto_excluded"]}
    assert reasons == {"kho": "repo", "kho.txt": "excluded"}
    assert payload["stats"]["files"] == 6                    # 5 file DuLieu + ghi_chu.txt


def test_khoi_phuc_tai_cho_khong_dung_vao_thu_muc_kho(tmp_path):
    """Snapshot CU (truoc ban sua) lo chua thu muc kho: khoi phuc + xoa file thua khong duoc pha kho dang chay."""
    root = tmp_path / "DemoBackup"
    write(root / "DuLieu" / "a.txt", b"goc")
    write(root / "kho" / "packs" / "p1", b"pack cu")         # chua co config -> luc sao luu chua la kho
    write(root / "kho" / "keys" / "k1", b"key")
    repo = new_repo(tmp_path / "repo", SMALL)
    sid = repo.backup([str(root)])["snapshot_id"]
    assert any(e["path"] == "DemoBackup/kho/packs/p1" for e in repo.load_snapshot(sid)["tree"])

    write(root / "kho" / "config", b'{\n "format": "backup-system-v2",\n "version": 1\n}')   # gio la kho that
    write(root / "kho" / "packs" / "p1", b"pack da doi")
    write(root / "kho" / "packs" / "p2", b"pack moi hon snapshot")
    write(root / "DuLieu" / "a.txt", b"bi ma hoa")
    write(root / "DuLieu" / "a.txt.locked", b"rac")

    st = repo.restore(sid, in_place=True, delete_extra=True)
    assert (root / "DuLieu" / "a.txt").read_bytes() == b"goc" and not (root / "DuLieu" / "a.txt.locked").exists()
    assert (root / "kho" / "packs" / "p2").read_bytes() == b"pack moi hon snapshot"   # khong bi xoa
    assert (root / "kho" / "packs" / "p1").read_bytes() == b"pack da doi"             # khong bi ghi de
    assert st["protected"] == [os.path.normcase(str(root / "kho"))] and st["errors"] == []


@pytest.mark.skipif(sys.platform != "win32", reason="khoa file kieu Windows (WinError 5/32)")
def test_khoi_phuc_bo_qua_file_dang_bi_khoa_va_lam_tiep(tmp_path):
    data = tmp_path / "du_lieu"
    for n in ("a.txt", "b.txt", "c.txt"):
        write(data / n, f"goc {n}".encode())
    repo = new_repo(tmp_path / "repo", SMALL)
    sid = repo.backup([str(data)])["snapshot_id"]
    for n in ("a.txt", "b.txt", "c.txt"):
        write(data / n, b"bi sua")

    with open(data / "b.txt", "rb"):                       # giong kho.log dang bi kho mo -> khong thay duoc
        st = Repository.open(LocalRepo(tmp_path / "repo"), PASSWORD).restore(sid, in_place=True)
    assert (data / "a.txt").read_bytes() == b"goc a.txt" and (data / "c.txt").read_bytes() == b"goc c.txt"
    assert (data / "b.txt").read_bytes() == b"bi sua"
    assert len(st["errors"]) == 1 and st["errors"][0]["path"].endswith("b.txt")
    assert "chương trình khác" in st["errors"][0]["error"] and st["files"] == 2
    assert not list(data.glob("*.bks-part"))


def test_thong_bao_canh_bao_vang(env):
    uid = env.admin["id"]
    ev = notify.job_finished({"job_type": "backup", "status": "completed",
                              "message": "Sao lưu v2 xong: 10 file. TỰ BỎ QUA 1 mục: D:\\DemoBackup\\kho"}, "PC", uid)
    assert ev["level"] == "warn" and ev["title"] == "Sao lưu xong, có cảnh báo · PC"
    ev = notify.job_finished({"job_type": "restore", "status": "completed",
                              "message": "Khôi phục v2 xong: ghi 9. KHÔNG GHI ĐƯỢC 1 file"}, "PC", uid)
    assert ev["level"] == "warn" and ev["title"] == "Khôi phục xong, có file lỗi · PC"
