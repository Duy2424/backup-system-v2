"""Chay PowerShell va cac lenh cua Windows (netsh, route, reg, sqlcmd), co buoc chan chen lenh qua dau vao."""
import base64
import contextlib
import json
import logging
import platform
import re
import subprocess
import threading

from shared.text import os_reason, vn_int

log = logging.getLogger("agent.exec")
IS_WINDOWS = platform.system() == "Windows"

# \Z chu khong phai $, vi $ de lot ky tu xuong dong o cuoi. Trong nhay kep, "\" o cuoi se nuot mat dau nhay dong.
_QUOTED = re.compile(r'[^"\r\n\0]*(?<!\\)\Z')
_BARE = re.compile(r'[^"\s\0]*\Z')
_local = threading.local()


@contextlib.contextmanager
def capture():
    """Che do xem truoc: run_cmd / run_ps chi ghi lai lenh, khong chay. Dung de hien ke hoach truoc khi ap."""
    old = getattr(_local, "cmds", None)
    _local.cmds = []
    try:
        yield _local.cmds
    finally:
        _local.cmds = old


def _captured(kind, text):
    cmds = getattr(_local, "cmds", None)
    if cmds is None:
        return False
    cmds.append((kind, text))
    return True


def _why(e, program):
    """Khong dung str(e): loi het gio cua Python kem ca dong lenh, voi PowerShell la mot doan base64 dai."""
    if isinstance(e, subprocess.TimeoutExpired):
        return f"{program} chạy quá {vn_int(e.timeout)} giây nên đã bị dừng"
    if isinstance(e, FileNotFoundError):
        return f"Không tìm thấy lệnh {program}"
    return f"{program}: {os_reason(e)}"


def run_ps(script, timeout=120):
    """Chay PowerShell, script truyen qua -EncodedCommand nen khong vuong dau nhay. Tra ve (stdout, returncode)."""
    if _captured("ps", script):
        return "", 0
    if not IS_WINDOWS:
        return "", 0
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        # Khong cho chung cua so voi agent: cua so UTF-8 bi PowerShell doi ve font "Terminal", mat chu Viet co dau
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-EncodedCommand", enc], capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = r.stdout.decode("utf-8", errors="replace")
        if r.returncode != 0:
            out += r.stderr.decode("utf-8", errors="replace")
        return out, r.returncode
    except (OSError, subprocess.SubprocessError) as e:
        why = _why(e, "PowerShell")
        log.warning("%s: %.200s", why, " ".join(script.split()))
        return why, -1


def run_cmd(cmd, timeout=60):
    """Chay thang chuong trinh, khong qua cmd.exe: & | % trong gia tri chi la chu, va het gio thi dung duoc dung chuong
    trinh do. Gia tri lay tu ban sao luu phai qua safe_arg() hoac bare_arg() truoc. Tra ve (stdout + stderr,
    returncode)."""
    if _captured("cmd", cmd):
        return "", 0
    if not IS_WINDOWS:
        return "", 0
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
        return r.stdout + r.stderr, r.returncode
    except (OSError, subprocess.SubprocessError) as e:
        why = _why(e, cmd.split()[0])
        log.warning("%s: %s", why, cmd)
        return why, -1


# Nhanh registry cua nguoi dang dang nhap, rong neu khong co ai. Agent cai san chay bang SYSTEM, HKCU luc do la cua SYSTEM.
USER_HIVE = r"""
$hive = 'HKEY_CURRENT_USER'
if ([Security.Principal.WindowsIdentity]::GetCurrent().IsSystem) {
  $sid = (Get-CimInstance Win32_Process -Filter "Name='explorer.exe'" | Select-Object -First 1 | Invoke-CimMethod -MethodName GetOwnerSid).Sid
  $hive = $(if ($sid) { "HKEY_USERS\$sid" })
}
"""


class CaptureError(RuntimeError):
    """Khong doc duoc cau hinh Windows. Phai bao loi: ghi tiep mot ban sao luu rong thi luc khoi phuc no co nghia la
    "may khong co share, route nao" va muc dang co tren may bi go."""

    def __init__(self, reason):
        super().__init__(f"Không đọc được cấu hình Windows: {reason}")
        self.reason = reason


def read_json(script):
    """Chay script chup cau hinh (in ra mot doi tuong JSON). Muc nao script ghi trong 'failed' la khong doc duoc."""
    out, _ = run_ps(script)
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        data = {"failed": [" ".join(out.split())[:200] or "PowerShell không trả về gì"]}
    if data.get("failed"):
        raise CaptureError("; ".join(data["failed"]))
    return data


def ps_str(value):
    """Chuoi PowerShell trong nhay don. PowerShell coi ca nhay cong ('\u2018 \u2019 \u201a \u201b') la nhay don, nen
    phai nhan doi het, khong thi gia tri thoat ra ngoai chuoi va chay thanh lenh."""
    return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", "" if value is None else str(value)) + "'"


def safe_arg(value, allowed=_QUOTED):
    """Chan ky tu lam gia tri thoat ra khoi cap nhay kep trong dong lenh."""
    s = "" if value is None else str(value)
    if not allowed.match(s):
        raise ValueError(f"Giá trị không an toàn: {s!r}")
    return s


def bare_arg(value):
    """Cho gia tri khong nam trong nhay kep (dia chi, cong): khoang trang se tach no thanh tham so khac cua lenh."""
    return safe_arg(value, _BARE)
