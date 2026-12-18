"""Quyen file: chi quan tri + SYSTEM (+ tai khoan dang chay) doc duoc file chua khoa / mat khau."""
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
    """SID cua tai khoan dang chay agent (vd khi chay tay khong nang quyen). Khong lay duoc -> None."""
    try:
        out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        sid = out.strip().rsplit(",", 1)[-1].strip().strip('"')
        return sid if sid.startswith("S-1-") else None
    except (OSError, subprocess.SubprocessError):
        return None


def restrict_to_owner(path):
    """Chi Administrators + SYSTEM (+ chinh tai khoan dang chay, neu khong nang quyen) doc duoc file khoa.
    Admin chay khong nang quyen (UAC) thi nhom Administrators chi o dang deny-only -> phai cap rieng cho
    tai khoan do, neu khong agent ghi duoc nhung doc lai khong duoc. Loi -> bo qua (van chay)."""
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
