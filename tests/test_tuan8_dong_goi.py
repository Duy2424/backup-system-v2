"""Dong goi: moi module bien dich duoc, cac lenh `python -m ...` khoi dong duoc, script cai dat in ke hoach dung."""
import compileall
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def run(*args, timeout=120):
    return subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace")


def test_moi_module_bien_dich_duoc():
    for pkg in ("core", "kho", "server", "agent", "shared", "desktop"):
        assert compileall.compile_dir(str(ROOT / pkg), quiet=1, force=True), pkg


@pytest.mark.parametrize("mod", ["core", "kho", "server"])
def test_lenh_m_khoi_dong_duoc(mod):
    r = run("-m", mod, "--help")
    assert r.returncode == 0, r.stderr
    assert "usage" in r.stdout.lower() or "usage" in r.stderr.lower()


def test_core_init_backup_restore_bang_dong_lenh(tmp_path):
    kho, data, out = tmp_path / "kho", tmp_path / "data", tmp_path / "ra"
    data.mkdir()
    (data / "a.txt").write_text("xin chào", encoding="utf-8")
    (data / "b.bin").write_bytes(os.urandom(50_000))
    pw = tmp_path / "pw.txt"
    pw.write_text("mat-khau-demo", encoding="utf-8")
    assert run("-m", "core", "init", "--repo", str(kho), "--password-file", str(pw)).returncode == 0
    r = run("-m", "core", "backup", "--repo", str(kho), "--password-file", str(pw), "--quiet", str(data))
    assert r.returncode == 0 and "Snapshot" in r.stdout, r.stdout + r.stderr
    r = run("-m", "core", "restore", "--repo", str(kho), "--password-file", str(pw), "latest", "--target", str(out), "--quiet")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (out / "data" / "a.txt").read_text(encoding="utf-8") == "xin chào"
    assert run("-m", "core", "check", "--repo", str(kho), "--password-file", str(pw)).returncode == 0


@pytest.mark.skipif(os.name != "nt", reason="script PowerShell cho Windows")
def _ps(script, *args):
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                           str(ROOT / "deploy" / script), *args], capture_output=True, text=True, timeout=120,
                          encoding="utf-8", errors="replace")


@pytest.mark.skipif(os.name != "nt", reason="script PowerShell cho Windows")
def test_cai_dat_agent_print_only():
    # mac dinh: SYSTEM luc may khoi dong (khong can ai dang nhap)
    r = _ps("agent/cai_dat_agent.ps1", "-PrintOnly")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "TASK \\BackupSystem\\BackupAgent [AtStartup SYSTEM" in r.stdout and "RunLevel Highest" in r.stdout
    assert "-B -m agent" in r.stdout
    # task SYSTEM nap ma tu thu muc nay -> khoa quyen TRUOC (chi SYSTEM + Administrators sua duoc) va dang ky task bang
    # duong dan tuyet doi cua python da kiem tra (deploy/common/khoa_thu_muc.ps1)
    assert f"CMD icacls.exe {ROOT} /setowner *S-1-5-32-544 /T /C /Q" in r.stdout
    assert (f"CMD icacls.exe {ROOT} /inheritance:r /grant:r *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F "
            f"*S-1-5-32-545:(RX)") in r.stdout
    assert f"CMD icacls.exe {ROOT}\\agent\\agent_config.txt /inheritance:r /grant:r *S-1-5-18:F *S-1-5-32-544:F" in r.stdout
    py = [ln for ln in r.stdout.splitlines() if ln.startswith("PYTHON ")]
    assert py and os.path.isabs(py[0].split()[1]) and r.stdout.index("/setowner") < r.stdout.index("TASK ")
    # kieu cu: khi nguoi dung dang nhap
    r = _ps("agent/cai_dat_agent.ps1", "-PrintOnly", "-Mode", "User")
    assert r.returncode == 0 and "[AtLogOn" in r.stdout, r.stdout + r.stderr
    # dien cau hinh tu tham so: -Token la MA DANG KY (dk_...), khong in ma ra man hinh
    r = _ps("agent/cai_dat_agent.ps1", "-PrintOnly", "-ServerUrl", "http://100.64.1.2:5000", "-Token", "dk_bi-mat-123")
    assert r.returncode == 0 and "SERVER_URL=http://100.64.1.2:5000" in r.stdout and "bi-mat-123" not in r.stdout
    # token tai khoan (khong phai ma dk_) / dia chi loopback: tu choi TRUOC khi doi bat cu thu gi, khong in lai gia tri
    r = _ps("agent/cai_dat_agent.ps1", "-PrintOnly", "-ServerUrl", "http://100.64.1.2:5000", "-Token", "bi-mat-123")
    out = r.stdout + r.stderr
    assert r.returncode != 0 and "MA DANG KY" in out and "bi-mat-123" not in out and "CMD icacls" not in r.stdout
    r = _ps("agent/cai_dat_agent.ps1", "-PrintOnly", "-ServerUrl", "http://127.0.0.1:5000")
    assert r.returncode != 0 and "loopback" in (r.stdout + r.stderr) and "CMD icacls" not in r.stdout


@pytest.mark.skipif(os.name != "nt", reason="script PowerShell cho Windows")
def test_cai_dat_server_print_only():
    r = _ps("server/cai_dat_server.ps1", "-PrintOnly", "-PublicUrl", "http://may-chu.tailnet.ts.net:5000")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "TASK \\BackupSystem\\BackupServer [AtStartup SYSTEM" in r.stdout and "-B -m server" in r.stdout
    assert "100.64.0.0/10" in r.stdout and "TCP 5000" in r.stdout
    # CSDL + ma chay bang SYSTEM o day: khoa quyen truoc khi mo tuong lua / dang ky task
    assert f"CMD icacls.exe {ROOT} /setowner *S-1-5-32-544 /T /C /Q" in r.stdout
    assert r.stdout.index("/setowner") < r.stdout.index("RULE ") < r.stdout.index("TASK ") and "\nPYTHON " in r.stdout
    r = _ps("server/cai_dat_server.ps1", "-PrintOnly", "-PublicUrl", "http://localhost:5000")
    assert r.returncode != 0 and "loopback" in (r.stdout + r.stderr) and "CMD icacls" not in r.stdout


def test_server_set_public_url(tmp_path):
    """python -m server --set-public-url: luu dia chi cho may tram (dung trong script cai server), chan loopback."""
    env = {**os.environ, "BACKUP_DB": str(tmp_path / "s.db"), "BACKUP_INSTANCE_DIR": str(tmp_path / "inst"),
           "BACKUP_WORK_DIR": str(tmp_path / "work"), "BACKUP_STORAGE_DIR": str(tmp_path / "st"),
           "BACKUP_ADMIN_PASSWORD": "admin-pass-123", "BACKUP_SECRET_KEY": "k"}

    def go(*a):
        return subprocess.run([sys.executable, *a], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120,
                              encoding="utf-8", errors="replace")
    r = go("-m", "server", "--set-public-url", "http://may-chu.tailnet.ts.net:5000/")
    assert r.returncode == 0, r.stdout + r.stderr
    r = go("-c", "from shared import database; print(database.get_setting('public_url'))")
    assert r.stdout.strip() == "http://may-chu.tailnet.ts.net:5000", r.stdout + r.stderr
    r = go("-m", "server", "--set-public-url", "http://127.0.0.1:5000")
    assert r.returncode != 0 and "loopback" in r.stderr


def test_dong_goi_app_print_only():
    """Script dong goi exe: in dung lenh PyInstaller cho app quan tri + agent (khong build that)."""
    if os.name != "nt":
        pytest.skip("script PowerShell cho Windows")
    r = _ps("build_desktop.ps1", "-PrintOnly", "-Agent")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "BackupConsole" in r.stdout and "BackupAgent" in r.stdout and "--windowed" in r.stdout
