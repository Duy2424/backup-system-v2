"""Quyen cho file chua khoa hoac mat khau: chi quan tri, SYSTEM va tai khoan dang chay doc duoc."""
import ctypes
import os
import subprocess

from shared import config


def is_elevated():
    if not config.IS_WINDOWS:
        return hasattr(os, "geteuid") and os.geteuid() == 0
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def _current_sid():
    """SID cua tai khoan dang chay agent, vd khi chay tay khong nang quyen. Khong lay duoc thi tra None."""
    try:
        out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        sid = out.strip().rsplit(",", 1)[-1].strip().strip('"')
        return sid if sid.startswith("S-1-") else None
    except (OSError, subprocess.SubprocessError):
        return None


def restrict_to_owner(path):
    """Chi Administrators va SYSTEM doc duoc file, them chinh tai khoan dang chay neu no khong nang quyen.

    Phai cap rieng nhu vay vi admin chua nang quyen (UAC) thi nhom Administrators chi o dang deny-only, agent ghi duoc
    file ma khong doc lai duoc. Loi thi bo qua, agent van chay."""
    if not config.IS_WINDOWS:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return
    grants = ["*S-1-5-32-544:F", "*S-1-5-18:F"]
    if not is_elevated():
        sid = _current_sid()
        if sid and sid != "S-1-5-18":
            grants.append(f"*{sid}:F")
    try:
        subprocess.run(["icacls", path, "/inheritance:r", "/grant:r", *grants],
                       capture_output=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        pass
