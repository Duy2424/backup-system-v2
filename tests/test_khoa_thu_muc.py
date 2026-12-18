"""
deploy/common/khoa_thu_muc.ps1 - khoa quyen thu muc cai dat truoc khi dang ky task SYSTEM / LOCAL SERVICE.

Lo hong da sua: task chay bang SYSTEM nap ma Python tu thu muc ma nguoi dung thuong GHI duoc (D:\\ mac dinh cho Users
ghi) -> ai cung chen duoc ma chay bang SYSTEM. Test chi doc quyen / chay -PrintOnly tren thu muc tam: khong can quyen
admin va khong doi quyen that (truong hop chay that thi chi test cac duong dung lai TRUOC khi doi quyen).
"""
import base64
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "deploy" / "common" / "khoa_thu_muc.ps1"
pytestmark = pytest.mark.skipif(os.name != "nt", reason="script PowerShell cho Windows")

USERS, SYSTEM, ADMINS, LOCAL_SERVICE = "S-1-5-32-545", "S-1-5-18", "S-1-5-32-544", "S-1-5-19"


def ps(code, env=None, lib=True):
    """Chay doan PowerShell sau khi nap thu vien, ErrorActionPreference = Stop nhu cac script cai."""
    script = "$ErrorActionPreference = 'Stop'\n" + (f". '{LIB}'\n" if lib else "") + f"{code}\n"
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-EncodedCommand", enc], capture_output=True, text=True, timeout=120,
                          encoding="utf-8", errors="replace", env=env)


def sddl(path):
    r = ps(f"(Get-Acl -LiteralPath '{path}').Sddl")
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def install_dir(tmp_path, name="cai"):
    """Thu muc gia lap ban cai: du dau hieu (shared/config.py) + cac thu muc theo chinh sach."""
    d = tmp_path / name
    for sub in ("shared", "agent", "server", ".venv/Scripts", "instance", "work", "deploy/kho/certs", "deploy/kho/logs"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    (d / "shared" / "config.py").write_text("# gia lap", encoding="utf-8")
    (d / "agent" / "agent_config.txt").write_text("AGENT_TOKEN=\n", encoding="utf-8")
    (d / "deploy" / "kho" / "certs" / "ca.key").write_text("khoa", encoding="utf-8")
    (d / "backup_system.db").write_bytes(b"")
    return d


def test_phat_hien_nguoi_dung_thuong_sua_duoc_thu_muc(tmp_path):
    d = tmp_path / "x"
    d.mkdir()
    r = ps(f"Invoke-Acl '{d}' @('/grant', '*{USERS}:(OI)(CI)(M)')\n"
           f"Get-UnsafeWriter '{d}' | ForEach-Object {{ \"W $($_.Sid) $($_.Broad)\" }}")
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"W {USERS} True" in r.stdout  # nhom rong (Users) ghi duoc -> loi nghiem trong
    # chi con quyen doc -> khong con la nguoi ghi
    r = ps(f"Invoke-Acl '{d}' @('/remove:g', '*{USERS}')\nInvoke-Acl '{d}' @('/grant', '*{USERS}:(OI)(CI)(RX)')\n"
           f"Get-UnsafeWriter '{d}' | ForEach-Object {{ \"W $($_.Sid) $($_.Broad)\" }}")
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"W {USERS}" not in r.stdout


def test_icacls_loi_bao_ro_ma_thoat_va_thong_diep(tmp_path):
    """PowerShell 5.1 + Stop: stderr cua icacls khong duoc thanh NativeCommandError mat thong diep."""
    r = ps(f"try {{ Invoke-Acl '{tmp_path / 'khong-co.txt'}' @('/grant', '*{USERS}:(R)') }} "
           "catch { 'THROW ' + $_.Exception.Message }")
    assert r.returncode == 0, r.stderr
    assert "THROW icacls" in r.stdout and "that bai (ma " in r.stdout and "khong-co.txt" in r.stdout


def test_khoa_print_only_dung_chinh_sach_va_thu_tu(tmp_path):
    d = install_dir(tmp_path)
    before = sddl(d)
    r = ps(f"Lock-InstallDir -Dir '{d}' -ServiceSids @('{LOCAL_SERVICE}') -PrintOnly")
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    want = [
        f"CMD icacls.exe {d} /setowner *{ADMINS} /T /C /Q",
        # goc: bo ke thua tu o dia; Users + tai khoan dich vu chi xem chinh thu muc goc (khong ke thua xuong)
        f"CMD icacls.exe {d} /inheritance:r /grant:r *{SYSTEM}:(OI)(CI)F *{ADMINS}:(OI)(CI)F *{USERS}:(RX) "
        f"*{LOCAL_SERVICE}:(RX)",
        f"CMD icacls.exe {d}\\* /reset /T /C /Q",
        f"CMD icacls.exe {d}\\shared /grant *{USERS}:(OI)(CI)(RX) *{LOCAL_SERVICE}:(OI)(CI)(RX)",
        f"CMD icacls.exe {d}\\.venv /grant *{USERS}:(OI)(CI)(RX) *{LOCAL_SERVICE}:(OI)(CI)(RX)",
        f"CMD icacls.exe {d}\\agent\\agent_config.txt /inheritance:r /grant:r *{SYSTEM}:F *{ADMINS}:F",
        f"CMD icacls.exe {d}\\deploy\\kho\\certs /inheritance:r /grant:r *{SYSTEM}:(OI)(CI)F *{ADMINS}:(OI)(CI)F "
        f"*{LOCAL_SERVICE}:(OI)(CI)(RX)",
        f"CMD icacls.exe {d}\\deploy\\kho\\certs\\ca.key /inheritance:r /grant:r *{SYSTEM}:F *{ADMINS}:F",
        f"CMD icacls.exe {d}\\deploy\\kho\\logs /grant *{LOCAL_SERVICE}:(OI)(CI)(M)",
    ]
    pos = []
    for w in want:
        assert w in out, f"thieu: {w}\n---\n{out}"
        pos.append(out.index(w))
    assert pos == sorted(pos), "sai thu tu: reset phai truoc cap quyen doc / khoa bi mat (reset xoa ACE rieng)"
    # du lieu (instance\, work\, CSDL o goc) khong cap cho ai ngoai SYSTEM / Administrators
    assert f"{d}\\instance /grant" not in out and f"{d}\\work /grant" not in out
    assert "LOI" not in out
    assert sddl(d) == before  # -PrintOnly khong doi gi


def test_agent_khong_phai_quan_tri_duoc_ghi_du_lieu_cua_no(tmp_path):
    d = install_dir(tmp_path)
    sid = "S-1-5-21-1111111111-2222222222-3333333333-1001"
    r = ps(f"Lock-InstallDir -Dir '{d}' -DataSids @('{sid}') -PrintOnly")
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"CMD icacls.exe {d}\\instance /grant *{sid}:(OI)(CI)(M)" in r.stdout
    assert f"CMD icacls.exe {d}\\work /grant *{sid}:(OI)(CI)(M)" in r.stdout
    assert f"CMD icacls.exe {d}\\agent\\agent_config.txt /inheritance:r /grant:r *{SYSTEM}:F *{ADMINS}:F *{sid}:(M)" in r.stdout
    assert f"CMD icacls.exe {d}\\shared /grant *{USERS}:(OI)(CI)(RX) *{sid}:(OI)(CI)(RX)" in r.stdout


def test_junction_trong_thu_muc_thi_dung_lai_truoc_khi_doi_quyen(tmp_path):
    """icacls /T di theo junction va doi quyen thu muc DICH (vd junction toi C:\\Windows) -> phai dung lai."""
    d = install_dir(tmp_path)
    target = tmp_path / "noi_khac"
    target.mkdir()
    link = d / "agent" / "lien_ket"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    try:
        r = ps(f"Find-ReparsePoint '{d}'")
        assert r.returncode == 0 and str(link) in r.stdout, r.stdout + r.stderr
        r = ps(f"Lock-InstallDir -Dir '{d}' -PrintOnly")
        assert "LOI (chay that se dung lai)" in r.stdout and "lien_ket" in r.stdout
        before, before_target = sddl(d), sddl(target)
        r = ps(f"Lock-InstallDir -Dir '{d}'")  # chay that: phai dung lai TRUOC lenh icacls dau tien
        assert r.returncode != 0 and "lien ket" in r.stdout + r.stderr, r.stdout + r.stderr
        assert "== Khoa quyen" not in r.stdout
        assert sddl(d) == before and sddl(target) == before_target
    finally:
        os.rmdir(link)  # chi xoa junction, khong xoa thu muc dich


def test_kho_nam_trong_thu_muc_chuong_trinh_bi_tu_choi(tmp_path):
    d = install_dir(tmp_path)
    r = ps(f"Lock-InstallDir -Dir '{d}' -KhoDirs @('{d}\\kho-data') -PrintOnly")
    assert "LOI (chay that se dung lai): Kho" in r.stdout, r.stdout + r.stderr
    before = sddl(d)
    r = ps(f"Lock-InstallDir -Dir '{d}' -KhoDirs @('{d}\\kho-data')")
    assert r.returncode != 0 and "nam trong thu muc chuong trinh" in r.stdout + r.stderr
    assert sddl(d) == before


def test_tu_choi_khoa_goc_o_dia_thu_muc_he_thong_va_thu_muc_la(tmp_path):
    for bad in (os.environ.get("SystemDrive", "C:") + "\\", os.environ["USERPROFILE"], os.environ["windir"]):
        r = ps(f"Lock-InstallDir -Dir '{bad}' -PrintOnly")
        assert r.returncode != 0 and "thu muc he thong / goc o dia" in r.stdout + r.stderr, bad
    r = ps(f"Lock-InstallDir -Dir '{tmp_path}' -PrintOnly")  # khong co shared\config.py / BackupAgent.exe
    assert r.returncode != 0 and "khong giong thu muc chuong trinh" in r.stdout + r.stderr
    assert "CMD" not in r.stdout


def test_python_cho_task_system(tmp_path):
    cai = install_dir(tmp_path)
    # khong co python
    r = ps(f"Get-ServicePython -PythonExe '{tmp_path}\\khong\\python.exe' -InstallDir '{cai}'")
    assert r.returncode != 0 and "Khong tim thay" in r.stdout + r.stderr
    # Python cua Microsoft Store: SYSTEM khong chay duoc
    store = tmp_path / "WindowsApps" / "python.exe"
    store.parent.mkdir()
    store.write_bytes(b"")
    r = ps(f"Get-ServicePython -PythonExe '{store}' -InstallDir '{cai}'")
    assert r.returncode != 0 and "Microsoft Store" in r.stdout + r.stderr
    # .venv ngoai thu muc cai, tro toi Python goc ma Users SUA duoc -> chen ma chay bang SYSTEM: dung lai
    base = tmp_path / "PythonGoc"
    (base / "Lib").mkdir(parents=True)
    (base / "python.exe").write_bytes(b"")
    venv = tmp_path / "venv"
    (venv / "Scripts").mkdir(parents=True)
    (venv / "Scripts" / "python.exe").write_bytes(b"")
    (venv / "pyvenv.cfg").write_text(f"home = {base}\ninclude-system-site-packages = false\n", encoding="utf-8")
    exe = venv / "Scripts" / "python.exe"
    r = ps(f"Invoke-Acl '{base}' @('/grant', '*{USERS}:(OI)(CI)(M)')\n"
           f"Get-ServicePython -PythonExe '{exe}' -InstallDir '{cai}'")
    assert r.returncode != 0 and "(khong phai quan tri) sua duoc" in r.stdout + r.stderr, r.stdout + r.stderr
    r = ps(f"Get-ServicePython -PythonExe '{exe}' -InstallDir '{cai}' -PrintOnly")
    assert "LOI (chay that se dung lai)" in r.stdout and f"PYTHON {exe} (Python goc {base})" in r.stdout
    # Python that cua du an: tra ve duong dan tuyet doi (task khong tim python.exe theo PATH luc chay)
    real = ROOT / ".venv" / "Scripts" / "python.exe"
    if real.is_file():
        r = ps(f"$p = Get-ServicePython -PythonExe '{real}' -InstallDir '{ROOT}' -PrintOnly\n\"RET $p\"")
        assert r.returncode == 0 and f"RET {real}" in r.stdout, r.stdout + r.stderr


def test_windows_powershell_mo_tu_tien_trinh_con_cua_pwsh7(tmp_path):
    """GitHub Actions chay pytest trong pwsh 7: powershell.exe con thua huong PSModulePath co thu muc module cua
    PowerShell 7 dung truoc -> Get-Acl nap nham Microsoft.PowerShell.Security cua PowerShell 7 ("could not be loaded")
    va ca 3 script cai hong. Gia lap: module trung ten khong nap duoc dat o dau PSModulePath."""
    mod = tmp_path / "PowerShell" / "7" / "Modules" / "Microsoft.PowerShell.Security"
    mod.mkdir(parents=True)
    (mod / "Microsoft.PowerShell.Security.psd1").write_text(
        "@{ ModuleVersion = '7.4.0.0'; PowerShellVersion = '7.0'; CmdletsToExport = @('Get-Acl', 'Set-Acl') }",
        encoding="ascii")
    env = dict(os.environ, PSModulePath=f"{mod.parent};{os.environ.get('PSModulePath', '')}")
    probe = ("try { $null = Get-Acl -LiteralPath $env:SystemRoot; 'OK ' + (Get-Command Get-Acl).Module.ModuleBase } "
             "catch { 'LOI ' + $_.FullyQualifiedErrorId }")
    bare = ps(probe, env=env, lib=False)  # doi chung: chua nap thu vien thi phai hong dung nhu tren CI
    if "CouldNotAutoloadMatchingModule" not in bare.stdout:
        pytest.skip(f"khong gia lap duoc loi cua CI: {bare.stdout.strip()}")
    r = ps(probe, env=env)
    assert r.returncode == 0 and r.stdout.strip().startswith("OK "), r.stdout + r.stderr
    assert "\\WindowsPowerShell\\" in r.stdout  # ban cua Windows PowerShell ($PSHOME\Modules)
