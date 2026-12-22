"""Agent chay job tu app bang loi v2: sao luu -> ban ghi v2 tren server -> khoi phuc tai cho."""
import os


import pytest

from core import packer
from shared import config, database
from tests.agent_helpers import agent_api
from tests.core_helpers import PASSWORD, file_hashes, new_repo, write


def test_core_in_place_restore(tmp_path):
    src = tmp_path / "Data"
    write(src / "a.txt", b"aaa")
    write(src / "con" / "b.bin", os.urandom(5000))
    repo = new_repo(tmp_path / "kho")
    sid = repo.backup([str(src)])["snapshot_id"]
    goc = file_hashes(src)
    (src / "a.txt").write_bytes(b"bi ma hoa")
    os.remove(src / "con" / "b.bin")
    write(src / "thua.txt", b"x")
    dry = repo.restore(sid, in_place=True, delete_extra=True, dry_run=True)
    assert (dry["to_write"], dry["deleted"]) == (2, 1) and (src / "thua.txt").exists()
    st = repo.restore(sid, in_place=True)
    assert st["unchanged"] == 0 and st["files"] == 2 and (src / "thua.txt").exists()  # mac dinh khong xoa
    st2 = repo.restore(sid, in_place=True, delete_extra=True)
    assert st2["files"] == 0 and st2["unchanged"] == 2 and st2["deleted"] == 1
    assert file_hashes(src) == goc


@pytest.fixture()
def v2(env, tmp_path, monkeypatch):
    """Agent chay kieu v2, kho o tmp_path/kho_v2. Tra ve danh sach cau hinh he thong da duoc "ap"."""
    import agent.agent as A
    from agent import system_state
    new_repo(tmp_path / "kho_v2")
    (tmp_path / "pw.txt").write_text(PASSWORD, encoding="utf-8")
    monkeypatch.setattr(config, "ENGINE", "v2")
    monkeypatch.setattr(config, "V2_REPO", str(tmp_path / "kho_v2"))
    monkeypatch.setattr(config, "V2_PASSWORD_FILE", str(tmp_path / "pw.txt"))
    monkeypatch.setattr(A, "_v2", None)
    applied = []
    monkeypatch.setattr(system_state, "restore_system_state", lambda st: applied.append(st))  # khong doi mang that
    return applied


def test_web_job_runs_on_v2(env, tmp_path, v2):
    import agent.agent as A
    applied, data = v2, tmp_path / "Data"
    write(data / "Hợp đồng.docx", os.urandom(300_000))
    write(data / "ghi chú.txt", "nội dung".encode())
    goc = file_hashes(data)
    uid = env.admin["id"]
    api = agent_api(env)

    jid = database.create_job(uid, "backup", {"components": ["files", "ipv4"], "paths": [str(data)]})
    A.run_job(api, api.poll())
    job = database.get_job(jid)
    assert job["status"] == "completed" and "v2" in job["message"], job["message"]
    b = database.get_backup(job["backup_id"])
    assert b["filename"].startswith("v2-") and b["size"] > 0 and '"engine": "v2"' in b["stats"]

    (data / "ghi chú.txt").write_bytes(b"bi sua")
    os.remove(data / "Hợp đồng.docx")
    rid = database.create_job(uid, "restore", {"filename": b["filename"], "dry_run": False, "delete_extra": False,
                                               "target_dir": None, "restore_system": True}, backup_id=b["id"])
    A.run_job(api, api.poll())
    rj = database.get_job(rid)
    assert rj["status"] == "completed", rj["message"]
    assert file_hashes(data) == goc
    assert applied and applied[0]["components"] == ["ipv4"]  # cau hinh mang lay tu chinh snapshot


@pytest.mark.parametrize("config_pack_too", [False, True])
def test_damaged_pack_the_rest_is_restored_and_every_lost_part_is_named(env, tmp_path, v2, config_pack_too):
    """Kho hong mot pack: file khac va cau hinh he thong van ve. Pack hong chua ca cau hinh: loi phai neu ten ca file du
    lieu lan cau hinh (truoc day chi con cau hinh, nguoi dung khong biet file nao cua minh bi mat)."""
    import agent.agent as A
    applied, data, kho = v2, tmp_path / "Data", tmp_path / "kho_v2"
    api, uid = agent_api(env), env.admin["id"]

    def run(kind, params, **kw):
        jid = database.create_job(uid, kind, params, **kw)
        A.run_job(api, api.poll())
        return database.get_job(jid)

    write(data / "cu.bin", os.urandom(50_000))
    run("backup", {"components": ["files"], "paths": [str(data)]})
    first = set(kho.glob("packs/**/*"))
    write(data / "moi.bin", os.urandom(50_000))
    job = run("backup", {"components": ["files", "ipv4"], "paths": [str(data)]})
    assert job["status"] == "completed", job["message"]
    packs = {p for p in kho.glob("packs/**/*") if p.is_file()}
    old, new = [p for p in packs if p in first], [p for p in packs if p not in first]  # new: moi.bin + cau hinh
    assert len(old) == len(new) == 1
    bad, lost, kept = (new[0], "moi.bin", "cu.bin") if config_pack_too else (old[0], "cu.bin", "moi.bin")
    os.chmod(bad, 0o666)
    raw = bytearray(bad.read_bytes())
    raw[-packer.FOOTER.size - 5] ^= 1  # trong bang chi muc: khong doc duoc mau nao cua pack nay
    bad.write_bytes(raw)
    goc = file_hashes(data)
    os.remove(data / "cu.bin")
    os.remove(data / "moi.bin")
    b = database.get_backup(job["backup_id"])
    rj = run("restore", {"filename": b["filename"], "restore_system": True}, backup_id=b["id"])
    assert rj["status"] == "failed" and lost in rj["message"] and kept not in rj["message"], rj["message"]
    assert file_hashes(data) == {k: v for k, v in goc.items() if k.endswith(kept)}
    assert ("system_state.json" in rj["message"]) == config_pack_too and len(applied) == (not config_pack_too)
