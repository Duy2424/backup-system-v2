"""Cac tinh huong co the MAT DU LIEU: khoi phuc xoa nham file cua nguoi dung, ban sao tot bi de boi ban rong / thieu,
don kho hoac sao luu tren mot kho da doi ma khong biet."""
import contextlib
import ctypes
import errno
import os
import shutil
import subprocess
import sys

import pytest

from agent import file_copy
from core.errors import IntegrityError, RepoError
from core.prune import plan_prune, run_prune
from core.repo_local import LocalRepo
from core.repository import Repository
from shared import config, database
from shared.snapshot import long_path, strip_long
from tests.agent_helpers import agent_api, agent_user
from tests.core_helpers import PASSWORD, file_hashes, new_repo, reopen, write

windows_only = pytest.mark.skipif(os.name != "nt", reason="ten file khong phan biet hoa thuong chi co tren Windows")


def block_listing(monkeypatch, folder, exc=PermissionError):
    """Thu muc `folder` khong liet ke duoc (het quyen / o mang rot), cac thu muc khac binh thuong."""
    real, bad = os.scandir, os.path.normcase(str(folder))

    def fake(path="."):
        if os.path.normcase(strip_long(os.fspath(path))) == bad:
            raise exc(13, "Access is denied", os.fspath(path))
        return real(path)
    monkeypatch.setattr(os, "scandir", fake)


# --- khoi phuc tai cho + xoa file thua

@windows_only
def test_restore_delete_extra_keeps_files_renamed_only_in_case(tmp_path):
    """Doi hoa / thuong ten file hay thu muc sau lan sao luu: tren Windows van la CHINH file do, khong phai file thua."""
    src = tmp_path / "Data"
    write(src / "KeToan" / "BaoCao.xlsx", b"so lieu quy 1")
    write(src / "a.txt", b"a")
    repo = new_repo(tmp_path / "kho")
    sid = repo.backup([str(src)])["snapshot_id"]
    goc = {k.lower(): v for k, v in file_hashes(src).items()}
    os.rename(src / "KeToan" / "BaoCao.xlsx", src / "KeToan" / "baocao.XLSX")
    os.rename(src / "KeToan", src / "ketoan")
    write(src / "thua.txt", b"thua that")

    st = repo.restore(sid, in_place=True, delete_extra=True)
    assert {k.lower(): v for k, v in file_hashes(src).items()} == goc
    assert st["deleted"] == 1  # chi thua.txt

    # khoi phuc rieng thu muc do cung vay
    os.rename(src / "ketoan", src / "KETOAN")
    st = repo.restore(sid, in_place=True, delete_extra=True, include="Data/KeToan")
    assert st["deleted"] == 0 and {k.lower(): v for k, v in file_hashes(src).items()} == goc


def test_restore_copy_delete_extra_keeps_files_when_copy_is_unreadable(tmp_path, monkeypatch):
    """Ban sao co thu muc con khong doc duoc: khong biet file nao da duoc sao luu -> khong duoc xoa gi o may that."""
    src = tmp_path / "Data"
    write(src / "a.txt", b"a")
    write(src / "con" / "quan_trong.txt", b"du lieu that")
    r = file_copy.copy_to_destination([str(src)], str(tmp_path / "Dest"))
    block_listing(monkeypatch, tmp_path / "Dest" / "Data" / "con")
    s = file_copy.restore_copies(r["items"], delete_extra=True)
    assert (src / "con" / "quan_trong.txt").read_bytes() == b"du lieu that"
    assert s["to_delete"] == 0 and s.get("delete_skipped"), s


def test_restore_copy_delete_extra_keeps_files_that_were_locked_at_backup(tmp_path, monkeypatch):
    """File dang bi khoa luc sao luu KHONG co trong ban sao: khoi phuc + xoa file thua khong duoc coi no la thua."""
    src = tmp_path / "Data"
    write(src / "a.txt", b"a")
    write(src / "dang_mo.pst", b"hop thu dang mo")
    real = file_copy.copy_file

    def locked(s, d, *a, **k):
        if s.endswith("dang_mo.pst"):
            raise PermissionError(13, "file dang bi khoa", s)
        return real(s, d, *a, **k)
    monkeypatch.setattr(file_copy, "copy_file", locked)
    r = file_copy.copy_to_destination([str(src)], str(tmp_path / "Dest"))
    monkeypatch.undo()
    assert len(r["skipped"]) == 1
    write(src / "thua.txt", b"thua that")
    file_copy.restore_copies(r["items"], delete_extra=True)
    assert (src / "dang_mo.pst").read_bytes() == b"hop thu dang mo"
    assert not (src / "thua.txt").exists()


# --- chep file: ban sao tot khong bi thay bang ban rong / thieu

def test_two_sources_with_same_name_are_both_kept(tmp_path):
    a, b = tmp_path / "A" / "Data", tmp_path / "B" / "Data"
    write(a / "a.txt", b"tu A")
    write(b / "b.txt", b"tu B")
    goc = file_hashes(a), file_hashes(b)
    for mode in ("replace", "replace", "new", "new"):
        r = file_copy.copy_to_destination([str(a), str(b)], str(tmp_path / "Dest"), mode)
        assert len({os.path.normcase(it["target"]) for it in r["items"]}) == 2, (mode, r["items"])
        assert [file_hashes(it["target"]) for it in r["items"]] == list(goc), mode
    shutil.rmtree(a)
    shutil.rmtree(b)
    file_copy.restore_copies(r["items"])
    assert (file_hashes(a), file_hashes(b)) == goc
    file_copy.restore_copies(r["items"], target_dir=str(tmp_path / "Ra"))  # ra thu muc khac: khong tron vao nhau
    assert sorted(len(file_hashes(d)) for d in (tmp_path / "Ra").iterdir()) == [1, 1]


def test_same_source_listed_twice_is_copied_once(tmp_path):
    src = tmp_path / "Data"
    write(src / "a.txt", b"a")
    r = file_copy.copy_to_destination([str(src), str(src) + os.sep], str(tmp_path / "Dest"))
    assert len(r["items"]) == 1 and r["files"] == 1


@pytest.mark.parametrize("exc", [PermissionError, FileNotFoundError])
def test_unreadable_source_folder_keeps_previous_copy(tmp_path, monkeypatch, exc):
    """Khong liet ke duoc thu muc nguon (het quyen, o mang rot): ban sao tot truoc do phai con nguyen."""
    src, dest = tmp_path / "Data", tmp_path / "Dest"
    write(src / "a.txt", b"a")
    write(src / "con" / "b.txt", b"b")
    file_copy.copy_to_destination([str(src)], str(dest))
    good = file_hashes(dest)
    block_listing(monkeypatch, src, exc)
    try:
        r = file_copy.copy_to_destination([str(src)], str(dest))
    except (OSError, file_copy.CopyError):
        r = None
    monkeypatch.undo()
    assert file_hashes(dest) == good, r
    assert r is None or r["skipped"]
    assert not [p for p in dest.iterdir() if ".bks-" in p.name]


def test_unreadable_subfolder_keeps_its_previous_copy(tmp_path, monkeypatch):
    src, dest = tmp_path / "Data", tmp_path / "Dest"
    write(src / "a.txt", b"a cu")
    write(src / "con" / "b.txt", b"b")
    write(src / "con" / "sau" / "c.txt", b"c")
    file_copy.copy_to_destination([str(src)], str(dest))
    write(src / "a.txt", b"a moi hon")
    block_listing(monkeypatch, src / "con")
    r = file_copy.copy_to_destination([str(src)], str(dest))
    monkeypatch.undo()
    assert (dest / "Data" / "a.txt").read_bytes() == b"a moi hon"
    assert (dest / "Data" / "con" / "b.txt").read_bytes() == b"b"
    assert (dest / "Data" / "con" / "sau" / "c.txt").read_bytes() == b"c"
    assert r["skipped"]


def test_source_disappearing_midway_keeps_previous_copy(tmp_path, monkeypatch):
    """Rut USB / rot o mang khi dang chep: moi file con lai bao "khong tim thay" - khong duoc coi la nguoi dung da xoa."""
    src, dest = tmp_path / "Data", tmp_path / "Dest"
    for i in range(6):
        write(src / f"f{i}.txt", b"x" * (100 + i))
    file_copy.copy_to_destination([str(src)], str(dest))
    good = file_hashes(dest)
    real, n = file_copy.copy_file, []

    def unplug(s, d, *a, **k):
        n.append(s)
        if len(n) == 3:
            os.rename(src, tmp_path / "da_rut")
        return real(s, d, *a, **k)
    monkeypatch.setattr(file_copy, "copy_file", unplug)
    with pytest.raises((OSError, file_copy.CopyError)):
        file_copy.copy_to_destination([str(src)], str(dest))
    assert file_hashes(dest) == good
    assert not [p for p in dest.iterdir() if ".bks-" in p.name]


# --- don kho / kho doi giua chung

def test_prune_planned_on_empty_repo_does_not_delete_a_backup_made_since(tmp_path):
    """Kho chi con pack mo coi (sao luu dut giua chung) -> ke hoach don xoa het. Truoc khi bam don, mot ban sao luu moi
    ghi xong va DUNG LAI cac mau do: don theo ke hoach cu se lam mat no."""
    src = tmp_path / "Data"
    write(src / "a.bin", os.urandom(200_000))
    kho = tmp_path / "kho"
    repo = new_repo(kho)
    sid = repo.backup([str(src)])["snapshot_id"]
    p = kho / "snapshots" / sid
    os.chmod(p, 0o600)
    p.unlink()
    plan = plan_prune(reopen(kho))
    assert plan.delete_packs and not plan.snapshots
    sid2 = reopen(kho).backup([str(src)])["snapshot_id"]
    with pytest.raises(RepoError):
        run_prune(reopen(kho), plan, log=lambda m: None)
    reopen(kho).restore(sid2, tmp_path / "ra")
    assert file_hashes(tmp_path / "ra" / "Data") == file_hashes(src)


@pytest.fixture
def v2(tmp_path, monkeypatch):
    from agent.v2_engine import V2Engine
    new_repo(tmp_path / "kho")
    (tmp_path / "pw.txt").write_text(PASSWORD, encoding="utf-8")
    monkeypatch.setattr(config, "V2_REPO", str(tmp_path / "kho"))
    monkeypatch.setattr(config, "V2_PASSWORD_FILE", str(tmp_path / "pw.txt"))
    monkeypatch.setattr(config, "V2_LIMIT_SCHEDULE", "")
    monkeypatch.setattr(config, "WORK_DIR", str(tmp_path / "work"))
    return V2Engine()


def test_agent_notices_that_the_repo_was_recreated(tmp_path, v2):
    """Kho bi tao lai (cung cho, cung mat khau) khi agent dang chay: agent phai dung khoa cua kho MOI - neu khong moi ban
    sao luu bao thanh cong nhung khong ai mo duoc."""
    src = tmp_path / "Data"
    write(src / "a.txt", b"noi dung")
    v2.backup([str(src)], ["files"])
    kho = tmp_path / "kho"
    for dp, _, files in os.walk(kho):
        for f in files:
            os.chmod(os.path.join(dp, f), 0o600)
    shutil.rmtree(kho)
    new_repo(kho)
    name = v2.backup([str(src)], ["files"])["filename"]
    fresh = Repository.open(LocalRepo(kho), PASSWORD)  # nhu mot may khac / agent khoi dong lai
    fresh.restore(name[3:], tmp_path / "ra")
    assert (tmp_path / "ra" / "Data" / "a.txt").read_bytes() == b"noi dung"
    assert reopen(kho).check()["errors"] == []


def test_ransomware_gate_works_with_many_machines_in_one_repo(tmp_path, v2):
    """Hon 50 ban sao luu cua may khac chen vao giua 2 lan sao luu cua may nay: van phai tim ra ban truoc cua chinh no
    (so sanh de chan ma doc, khong doc lai moi file)."""
    from core.anomaly import AnomalyDetected
    src = tmp_path / "Data"
    for i in range(30):
        write(src / f"tl_{i:02d}.txt", (f"bao cao {i} " * 200).encode())
    v2.backup([str(src)], ["files"])
    other = tmp_path / "MayKhac"
    write(other / "x.txt", b"x")
    repo = reopen(tmp_path / "kho")
    for i in range(55):
        repo.backup([str(other)], host=f"may-{i}")
    r = v2.backup([str(src)], ["files"])
    assert r["stats"]["files_cached"] == 30, r["stats"]
    for i in range(55, 110):
        repo.backup([str(other)], host=f"may-{i}")
    for p in sorted(src.iterdir()):
        p.write_bytes(os.urandom(3000))
    with pytest.raises(AnomalyDetected):
        v2.backup([str(src)], ["files"])


# --- engine v1 (.bkup): khoi phuc

def _v1_backup(env, src):
    from agent import backup_logic
    u = agent_user(env)
    return u, backup_logic.perform_backup(u, paths=[str(src)], components=["files"])["filename"]


@contextlib.contextmanager
def open_exclusively(path, share=0):
    """Mo file kieu Outlook / Excel: share=0 khoa hoan toan; share=1 nguoi khac chi doc duoc."""
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = ctypes.c_void_p
    hnd = k32.CreateFileW(str(path), 0x80000000, share, None, 3, 0, None)
    try:
        yield
    finally:
        k32.CloseHandle(ctypes.c_void_p(hnd))


@windows_only
def test_v1_delete_extra_keeps_files_that_were_locked_at_backup(env):
    from agent import restore_logic
    src = env.tmp / "Data"
    write(src / "a.txt", b"a")
    write(src / "dang_mo.pst", b"hop thu dang mo")
    with open_exclusively(src / "dang_mo.pst"):
        u, name = _v1_backup(env, src)
    write(src / "thua.txt", b"thua that")
    restore_logic.perform_restore(u, name, delete_extra=True, restore_system=False)
    assert (src / "dang_mo.pst").read_bytes() == b"hop thu dang mo"
    assert not (src / "thua.txt").exists()


def test_v1_delete_extra_keeps_an_unreadable_folder(env, monkeypatch):
    """Ca thu muc con khong doc duoc luc sao luu (het quyen): moi file ben trong deu khong co trong ban sao luu."""
    from agent import restore_logic
    src = env.tmp / "Data"
    write(src / "a.txt", b"a")
    write(src / "con" / "sau" / "b.txt", b"du lieu that")
    with monkeypatch.context() as m:
        block_listing(m, src / "con")
        u, name = _v1_backup(env, src)
    restore_logic.perform_restore(u, name, delete_extra=True, restore_system=False)
    assert (src / "con" / "sau" / "b.txt").read_bytes() == b"du lieu that"


@windows_only
def test_v1_delete_extra_keeps_files_renamed_only_in_case(env):
    from agent import restore_logic
    src = env.tmp / "Data"
    write(src / "BaoCao.xlsx", b"quy 1")
    u, name = _v1_backup(env, src)
    os.rename(src / "BaoCao.xlsx", src / "baocao.XLSX")
    restore_logic.perform_restore(u, name, delete_extra=True, restore_system=False)
    assert [p.read_bytes() for p in src.iterdir()] == [b"quy 1"]


@windows_only
def test_v1_restore_says_which_files_it_could_not_write(env):
    """File dang bi chuong trinh khac mo: khong ghi de duoc. Job phai bao that bai kem ten file, khong bao "xong"."""
    import agent.agent as A
    src = env.tmp / "Data"
    write(src / "bang_tinh.xlsx", b"ban tot")
    write(src / "khac.txt", b"ban tot")
    _u, name = _v1_backup(env, src)
    write(src / "bang_tinh.xlsx", b"bi hong!")
    write(src / "khac.txt", b"bi hong!")
    api = agent_api(env)
    jid = database.create_job(env.admin["id"], "restore", {"filename": name, "restore_system": False})
    with open_exclusively(src / "bang_tinh.xlsx", share=1):
        A.run_job(api, api.poll())
    j = database.get_job(jid)
    assert (src / "khac.txt").read_bytes() == b"ban tot"
    assert j["status"] == "failed" and "bang_tinh.xlsx" in j["message"], (j["status"], j["message"])


def test_v1_restore_overwrites_read_only_files(env):
    from agent import restore_logic
    src = env.tmp / "Data"
    write(src / "a.txt", b"ban tot")
    u, name = _v1_backup(env, src)
    write(src / "a.txt", b"bi hong!")
    os.chmod(src / "a.txt", 0o444)
    try:
        restore_logic.perform_restore(u, name, restore_system=False)
        assert (src / "a.txt").read_bytes() == b"ban tot"
    finally:
        os.chmod(src / "a.txt", 0o644)


# --- noi luu: khong bao gio dung toi du lieu goc cua nguoi dung

def test_source_inside_the_folder_to_be_replaced_is_refused(tmp_path):
    """Chep D:\\Project\\Project ra D:\\ : "ban cu" bi thay the lai chinh la D:\\Project that (chua ca nguon)."""
    d = tmp_path / "D"
    write(d / "Project" / "Project" / "code.py", b"code")
    write(d / "Project" / "khac.txt", b"khac")
    goc = file_hashes(d)
    with pytest.raises(file_copy.CopyError):
        file_copy.copy_to_destination([str(d / "Project" / "Project")], str(d))
    # nguon thu hai nam trong noi luu cua nguon thu nhat
    write(tmp_path / "X" / "Project" / "a.txt", b"a")
    with pytest.raises(file_copy.CopyError):
        file_copy.copy_to_destination([str(tmp_path / "X" / "Project"), str(d / "Project" / "khac.txt")], str(d))
    assert file_hashes(d) == goc


def test_missing_source_does_not_give_its_name_to_another_source(tmp_path):
    """Hai nguon trung ten, nguon dau vang mat (o USB chua cam): ban sao cua no khong duoc bi nguon kia de len."""
    a, b, dest = tmp_path / "A" / "Data", tmp_path / "B" / "Data", tmp_path / "Dest"
    write(a / "a.txt", b"tu A")
    write(b / "b.txt", b"tu B")
    r = file_copy.copy_to_destination([str(a), str(b)], str(dest))
    before = file_hashes(dest)
    os.rename(tmp_path / "A", tmp_path / "A_rut_ra")
    r = file_copy.copy_to_destination([str(a), str(b)], str(dest))
    assert file_hashes(dest) == before and len(r["items"]) == 1 and len(r["skipped"]) == 1


def test_two_schedules_do_not_replace_each_others_copy(env, tmp_path):
    """Lich 1 chep C:\\Data, lich 2 chep D:\\Data vao cung noi luu: truoc day moi dem ban nay xoa mat ban kia."""
    import agent.agent as A
    a, b, dest = tmp_path / "A" / "Data", tmp_path / "B" / "Data", tmp_path / "Dest"
    write(a / "a.txt", b"tu A")
    write(b / "b.txt", b"tu B")
    api = agent_api(env)

    def run(src):
        jid = database.create_job(env.admin["id"], "backup", {"components": ["files"], "paths": [str(src)],
                                                              "dest": str(dest), "copy_mode": "replace"})
        A.run_job(api, api.poll())
        return database.get_job(jid)
    assert run(a)["status"] == "completed"
    good = file_hashes(dest)
    j = run(b)
    assert j["status"] == "failed" and str(a) in j["message"], j["message"]
    assert file_hashes(dest) == good
    assert run(a)["status"] == "completed"  # chinh nguon do thi van thay ban cu binh thuong
    os.rename(dest / "Data", dest / "Data_cu")  # nguoi dung da cat ban kia di: duoc chep vao cho trong
    assert run(b)["status"] == "completed"


def test_emptied_source_does_not_wipe_the_only_copy(env, tmp_path):
    """Lo tay xoa sach thu muc (hoac o ma hoa chua mo): lich dem do khong duoc thay ban sao tot bang thu muc rong."""
    import agent.agent as A
    src, dest = tmp_path / "Data", tmp_path / "Dest"
    for i in range(3):
        write(src / f"f{i}.txt", b"quan trong")
    api = agent_api(env)

    def run(**kw):
        jid = database.create_job(env.admin["id"], "backup", {"components": ["files"], "paths": [str(src)],
                                                              "dest": str(dest), "copy_mode": "replace", **kw})
        A.run_job(api, api.poll())
        return database.get_job(jid)
    assert run()["status"] == "completed"
    good = file_hashes(dest)
    for p in src.iterdir():
        p.unlink()
    j = run()
    assert j["status"] == "failed" and "trống" in j["message"], j["message"]
    assert file_hashes(dest) == good
    assert run(force=True)["status"] == "completed" and not file_hashes(dest)  # quan tri xac nhan: van chep


# --- file doc duoc nua chung (vung bi khoa), ten file dai toi da

@contextlib.contextmanager
def lock_region(path, offset):
    """Khoa 1 vung cua file nhu Outlook / CSDL: mo file duoc nhung doc toi vung do thi loi."""
    import msvcrt
    with open(path, "r+b") as f:
        f.seek(offset)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            f.seek(offset)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


@windows_only
@pytest.mark.parametrize("engine", ["copy", "v1", "v2"])
def test_file_that_fails_halfway_is_never_stored_half(env, tmp_path, engine):
    src = tmp_path / "Data"
    write(src / "a.txt", b"a")
    write(src / "hop_thu.pst", os.urandom(3 * 1024 * 1024))
    write(src / "z.txt", b"z")
    out = tmp_path / "Ra"
    with lock_region(src / "hop_thu.pst", 2 * 1024 * 1024 + 5):
        if engine == "copy":
            file_copy.copy_to_destination([str(src)], str(out))
        elif engine == "v1":
            u, name = _v1_backup(env, src)
        else:
            repo = new_repo(tmp_path / "kho")
            sid = repo.backup([str(src)])["snapshot_id"]
    if engine == "v1":
        from agent import restore_logic
        restore_logic.perform_restore(u, name, target_dir=str(out), restore_system=False)
    elif engine == "v2":
        repo.restore(sid, str(out))
    assert set(file_hashes(out / "Data")) == {"a.txt", "z.txt"}


@windows_only
@pytest.mark.parametrize("engine", ["copy", "v1", "v2"])
def test_longest_file_names_survive_backup_and_restore(env, tmp_path, engine):
    """NTFS cho ten file toi 255 ky tu (trang web luu ve, ten bao cao dai): ten tam luc ghi khong duoc dai hon."""
    src = tmp_path / "D"
    write(src / "a.txt", b"a")
    name = "t" * 251 + ".txt"
    with open(long_path(src / name), "wb") as f:
        f.write(b"ten dai")
    goc = {n: open(long_path(src / n), "rb").read() for n in os.listdir(src)}
    single = tmp_path / "S"
    if engine == "copy":
        r = file_copy.copy_to_destination([str(src), str(src / name)], str(single))
        assert not r["skipped"], r["skipped"]
    elif engine == "v1":
        u, bk = _v1_backup(env, src)
    else:
        repo = new_repo(tmp_path / "kho")
        sid = repo.backup([str(src)])["snapshot_id"]
    for n in goc:
        with open(long_path(src / n), "wb") as f:
            f.write(b"file nay da bi hong")
    if engine == "copy":
        st = file_copy.restore_copies(r["items"])
    elif engine == "v1":
        from agent import restore_logic
        st = restore_logic.perform_restore(u, bk, restore_system=False)
    else:
        st = repo.restore(sid, in_place=True)
    assert not st.get("errors"), st["errors"]
    assert {n: open(long_path(src / n), "rb").read() for n in os.listdir(src)} == goc


# --- kho v2: ban sao luu "thanh cong" phai khoi phuc duoc

def _all_restorable(repo, tmp_path, src):
    out = tmp_path / f"out{len(list(tmp_path.iterdir()))}"
    repo.restore(repo.resolve("latest"), str(out))
    assert file_hashes(out / src.name) == file_hashes(src)
    assert repo.check(read_data=True)["errors"] == []


def test_backup_after_a_pack_was_lost_stores_the_data_again(tmp_path):
    """Mot pack bi mat (o dia loi, trinh diet virus cach ly): file khong doi van phai duoc gui lai phan da mat, khong
    chi ghi "dung lai mau cu" - truoc day moi ban sao luu sau do deu bao xong ma khong khoi phuc duoc."""
    src = tmp_path / "Data"
    for i in range(6):
        write(src / f"f{i}.bin", os.urandom(200_000))
    repo = new_repo(tmp_path / "kho")
    repo.backup([str(src)])
    be = LocalRepo(tmp_path / "kho")
    be._pack_path(be.list_packs()[0]).unlink()
    repo = reopen(tmp_path / "kho")
    r = repo.backup([str(src)])
    assert r["stats"]["chunks_new"] > 0
    _all_restorable(repo, tmp_path, src)


def test_long_running_agent_notices_packs_removed_by_prune(tmp_path, v2):
    """Agent ghi thang vao thu muc kho, chay nhieu ngay: don kho xoa pack giua 2 lan sao luu. Danh sach mau nho trong
    bo nho da cu -> truoc day bao "mau da co" trong khi pack da bi xoa."""
    src = tmp_path / "Data"
    old, new = os.urandom(300_000), os.urandom(300_000)
    write(src / "a.bin", old)
    v2.backup([str(src)], ["files"])
    write(src / "a.bin", new)
    v2.backup([str(src)], ["files"])
    admin = Repository.open(LocalRepo(v2.cfg.V2_REPO), PASSWORD)
    run_prune(admin, plan_prune(admin, {"hourly": 0, "daily": 0, "weekly": 0, "monthly": 0}, repack_threshold=0.01),
              log=lambda *_a: None)
    write(src / "a.bin", old)  # noi dung cu quay lai: mau cua no da bi don khoi kho
    v2.backup([str(src)], ["files"])
    _all_restorable(Repository.open(LocalRepo(v2.cfg.V2_REPO), PASSWORD), tmp_path, src)


def test_prune_in_the_middle_of_an_interrupted_backup_is_noticed(tmp_path):
    """Quan tri dung API kho, don kho, bat lai trong luc 1 may dang gui do: pack vua gui (chua co snapshot nao dung)
    bi don mat. Ban sao luu do phai bao loi, lan sau gui lai du - khong duoc ghi snapshot thieu du lieu."""
    src = tmp_path / "Data"
    for i in range(8):
        write(src / f"f{i}.bin", os.urandom(300_000))
    repo = new_repo(tmp_path / "kho", pack_target=400_000)
    be, real, sent = repo.backend, repo.backend.put_pack, []

    def put(pid, data):
        r = real(pid, data)
        sent.append(pid)
        if len(sent) == 3:
            for p in sent[:2]:
                be._pack_path(p).unlink()
            be._index = None  # API kho vua khoi dong lai: danh sach mau doc lai tu dia
        return r
    be.put_pack = put
    with pytest.raises(RepoError):
        repo.backup([str(src)])
    assert LocalRepo(tmp_path / "kho").list_snapshots() == []
    repo = reopen(tmp_path / "kho")
    repo.backup([str(src)])
    _all_restorable(repo, tmp_path, src)


@pytest.mark.parametrize("damage", ["flip", "delete"])
def test_one_damaged_pack_does_not_take_the_other_files_with_it(tmp_path, damage):
    """1 pack trong kho hong / mat: khoi phuc phai tra lai moi file con lanh, noi ro ten file mat, khong bao gio ghi ra
    file sai noi dung. Truoc day dung ngay o file hong dau tien, cac file sau no khong duoc khoi phuc."""
    src = tmp_path / "Data"
    for i in range(10):
        write(src / f"f{i}.bin", os.urandom(150_000))
    new_repo(tmp_path / "kho", pack_target=300_000).backup([str(src)])
    be = LocalRepo(tmp_path / "kho")
    packs = be.list_packs()
    assert len(packs) >= 4
    p = be._pack_path(packs[1])
    os.chmod(p, 0o600)
    if damage == "flip":
        data = bytearray(p.read_bytes())
        data[len(data) // 3] ^= 0xFF
        p.write_bytes(data)
    else:
        p.unlink()
    repo, out = reopen(tmp_path / "kho"), tmp_path / "ra"
    with pytest.raises(IntegrityError) as e:
        repo.restore(repo.resolve("latest"), str(out))
    want, got = file_hashes(src), file_hashes(out / "Data")
    lost = set(want) - set(got)
    assert lost and len(got) >= 5
    assert all(got[n] == want[n] for n in got), "có file sai nội dung được ghi ra"
    assert any(n in str(e.value) for n in lost), str(e.value)


KILLED = """
import os, sys
sys.path.insert(0, {root!r})
from agent import file_copy
real, n = os.rename, []
def rename(*a, **k):
    n.append(1)
    if len(n) == {at}:
        os._exit(9)  # mat dien dung luc nay
    return real(*a, **k)
file_copy.os.rename = rename
file_copy.copy_to_destination([{src!r}], {dest!r})
"""


@pytest.mark.parametrize("at", [1, 2])
def test_power_cut_while_replacing_never_loses_the_old_copy(tmp_path, monkeypatch, at):
    """Mat dien dung luc thay ban cu (at=2: ban cu da doi ten, ban moi chua vao cho). Lan sau du nguon khong doc duoc
    thi ban cu phai ve dung cho; nguon doc duoc thi chep xong va don sach phan do dang."""
    src, dest = tmp_path / "Data", tmp_path / "Dest"
    write(src / "a.txt", b"ban 1")
    file_copy.copy_to_destination([str(src)], str(dest))
    old = file_hashes(dest)
    write(src / "a.txt", b"ban 2, dai hon")
    code = KILLED.format(root=os.getcwd(), at=at, src=str(src), dest=str(dest))
    assert subprocess.run([sys.executable, "-c", code], timeout=60).returncode == 9
    left = [n for n in os.listdir(dest) if ".bks-" in n]
    assert left and (dest / "Data").exists() == (at == 1)
    with monkeypatch.context() as m:
        block_listing(m, src)
        with pytest.raises(file_copy.CopyError):
            file_copy.copy_to_destination([str(src)], str(dest))
    assert (dest / "Data" / "a.txt").read_bytes() == b"ban 1" and old
    for n in os.listdir(dest):  # hom sau: ban chep do cua lan bi ngat khong con ai dung
        os.utime(dest / n, (0, 0))
    file_copy.copy_to_destination([str(src)], str(dest))
    assert os.listdir(dest) == ["Data"] and file_hashes(dest / "Data") == file_hashes(src)


def test_full_destination_keeps_the_old_copy(tmp_path, monkeypatch):
    """O dich day giua chung: dung va bao loi - khong coi la "bỏ qua 1 file" roi thay ban cu bang ban thieu."""
    src, dest = tmp_path / "Data", tmp_path / "Dest"
    for i in range(4):
        write(src / f"f{i}.txt", b"ban 1")
    file_copy.copy_to_destination([str(src)], str(dest))
    old = file_hashes(dest)
    for i in range(4):
        write(src / f"f{i}.txt", b"ban 2, dai hon")
    real, n = file_copy.copy_file, []

    def full(s, d, on_bytes=None):
        n.append(1)
        if len(n) == 3:
            raise OSError(errno.ENOSPC, "No space left on device", str(d))
        return real(s, d, on_bytes)
    monkeypatch.setattr(file_copy, "copy_file", full)
    with pytest.raises(OSError):
        file_copy.copy_to_destination([str(src)], str(dest))
    assert file_hashes(dest) == old and os.listdir(dest) == ["Data"]


# --- ten file ma Windows hieu thanh ten khac (NAS, WSL, may Mac, Git Bash tao duoc), ten bi cat ngang emoji

ODD_NAMES = ["ten", "ten.", "cach", "cach ", "nul", "thu.\\ten.txt", "thu\\ten.txt", "trang \ud83d.html", "\udc4d\\trong.txt"]


@pytest.fixture()
def odd(tmp_path):
    """Thu muc nguon co cac ten la; don bang duong dan \\\\?\\ vi Explorer va `rm` khong xoa duoc chung."""
    src = tmp_path / "la" / "Data"
    for n in ODD_NAMES:
        _write_odd(src, n)
    yield src
    shutil.rmtree(long_path(str(tmp_path / "la")))


def _write_odd(root, name):
    p = long_path(str(root)) + "\\" + name
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", errors="surrogatepass") as f:
        f.write("noi dung cua " + name)


def _read_odd(root):
    out, top = {}, long_path(str(root))
    for d, _, names in os.walk(top):
        for n in names:
            p = d + "\\" + n
            with open(p, encoding="utf-8", errors="surrogatepass") as f:
                out[p[len(top) + 1:]] = f.read()
    return out


def _backup_and_restore(env, engine, src, work, target=None):
    """Sao luu `src`, them file thua, khoi phuc: ra `target`, hoac tai cho + xoa file thua."""
    kw = {"target_dir": target} if target else {"delete_extra": True}
    if engine == "copy":
        items = file_copy.copy_to_destination([str(src)], str(work / "sao"))["items"]
        yield
        yield file_copy.restore_copies(items, **kw)
    elif engine == "v1":
        from agent import restore_logic
        u, name = _v1_backup(env, src)
        yield
        yield restore_logic.perform_restore(u, name, restore_system=False, **kw)
    else:
        sid = new_repo(work / "kho").backup([str(src)])["snapshot_id"]
        yield
        kw = {"target": target} if target else {"in_place": True, "delete_extra": True}
        yield reopen(work / "kho").restore(sid, **kw)


@windows_only
@pytest.mark.parametrize("engine", ["copy", "v1", "v2"])
def test_names_that_windows_would_change_are_kept_exactly(env, odd, engine):
    """Truoc day: "ten." duoc doc thanh "ten" roi khoi phuc DE LEN file "ten" lanh (sai noi dung, khong bao loi); 1 file
    "nul" (go `> nul` trong Git Bash) hoac 1 ten bi cat ngang emoji lam hong ca ban sao luu."""
    want = _read_odd(odd)
    assert set(want) == set(ODD_NAMES)
    steps = _backup_and_restore(env, engine, odd, odd.parent, target=str(odd.parent / "ra"))
    next(steps)
    r = next(steps)
    assert not r.get("errors"), r["errors"]
    assert _read_odd(odd.parent / "ra" / "Data") == want


@windows_only
@pytest.mark.parametrize("engine", ["copy", "v1", "v2"])
def test_delete_extra_never_removes_the_neighbour_file(env, tmp_path, engine):
    """File thua "ten." (tao sau khi sao luu) bi xoa: khong duoc xoa nham file "ten" vua khoi phuc."""
    src = tmp_path / "la" / "Data"
    _write_odd(src, "ten")
    _write_odd(src, "b.txt")
    want = _read_odd(src)
    steps = _backup_and_restore(env, engine, src, tmp_path / "la")
    next(steps)
    _write_odd(src, "ten.")
    _write_odd(src, "nul")
    r = next(steps)
    try:
        assert not r.get("errors") and not r.get("delete_errors"), r
        assert _read_odd(src) == want
    finally:
        shutil.rmtree(long_path(str(tmp_path / "la")))
