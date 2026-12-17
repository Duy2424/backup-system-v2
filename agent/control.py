"""
Kenh dieu khien cua agent: giu long-poll GET /api/agent/rpc, tra loi yeu cau cua app quan tri
(duyet thu muc, thong tin may). Ket noi do agent mo ra -> khong can mo cong nao tren may agent.
Chay song song voi vong nhan viec, nen van duyet thu muc duoc khi may dang sao luu.
"""
import ctypes
import logging
import os
import platform
import shutil
import socket
import sys
import threading
import time

import requests

from shared import config

log = logging.getLogger("agent.control")


def _memory():
    if not config.IS_WINDOWS:
        return None

    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    m = MS()
    m.dwLength = ctypes.sizeof(MS)
    try:
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return {"total": m.ullTotalPhys, "free": m.ullAvailPhys, "load": m.dwMemoryLoad}
    except (AttributeError, OSError):
        pass
    return None


def _uptime():
    try:
        if config.IS_WINDOWS:
            return ctypes.windll.kernel32.GetTickCount64() / 1000.0
        with open("/proc/uptime", encoding="ascii") as f:
            return float(f.read().split()[0])
    except (AttributeError, OSError, ValueError):
        return None


def _ips():
    out = set()
    try:
        for _, _, _, _, a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            if not a[0].startswith(("127.", "169.254.")):
                out.add(a[0])
    except OSError:
        pass
    return sorted(out)


def sysinfo():
    from agent import folder_browser
    from agent.identity import is_elevated, os_name
    disks = []
    for d in folder_browser.get_drives():
        try:
            u = shutil.disk_usage(d)
            disks.append({"drive": d, "total": u.total, "free": u.free})
        except OSError:
            continue
    return {"hostname": platform.node(), "os": os_name(), "machine": platform.machine(),
            "cpu_count": os.cpu_count(), "memory": _memory(), "uptime_seconds": _uptime(), "ips": _ips(),
            "disks": disks, "agent_version": config.VERSION, "python": sys.version.split()[0],
            "engine": config.ENGINE, "elevated": is_elevated(), "server_url": config.SERVER_URL,
            "v2_repo": ("server" if config.ENGINE == "v2" and (config.V2_REPO in ("", "server")) else config.V2_REPO) or None,
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")}


def handle(method, params):
    from agent import folder_browser
    if method == "ping":
        return {"ok": True, "hostname": platform.node(), "time": time.time()}
    if method == "fs.quick":
        return {"quick_picks": folder_browser.get_quick_picks(), "drives": folder_browser.get_drives(),
                "hostname": platform.node()}
    if method == "fs.list":
        return folder_browser.list_directory(str((params or {}).get("path") or ""))
    if method == "sysinfo":
        return sysinfo()
    raise ValueError(f"Không hỗ trợ yêu cầu {method}")


class ControlChannel(threading.Thread):
    def __init__(self, api, wait=20):
        super().__init__(name="agent-control", daemon=True)
        self.api, self.wait = api, wait
        self._halt = threading.Event()

    def stop(self):
        self._halt.set()

    def run(self):
        backoff = 2
        s = requests.Session()
        while not self._halt.is_set():
            try:
                s.headers.clear()
                s.headers.update(self.api.s.headers)  # cung header xac thuc voi vong nhan viec (co the vua dang ky lai)
                s.verify = self.api.s.verify
                r = s.get(f"{self.api.url}/api/agent/rpc", params={"wait": self.wait}, timeout=self.wait + 15)
                if r.status_code in (401, 403, 404):
                    # chua dang ky xong / may bi khoa / server ban cu -> doi, vong nhan viec se bao loi ro hon
                    self._halt.wait(15)
                    continue
                r.raise_for_status()
                backoff = 2
                call = (r.json() or {}).get("call")
                if not call:
                    continue
                try:
                    out = {"result": handle(call.get("method"), call.get("params"))}
                except Exception as e:  # noqa: BLE001 - loi tra ve cho app, khong lam chet kenh
                    log.warning("Yêu cầu %s lỗi: %s", call.get("method"), e)
                    out = {"error": str(e)[:400]}
                s.post(f"{self.api.url}/api/agent/rpc/{call['id']}", json=out, timeout=20)
            except (requests.RequestException, ValueError) as e:
                log.debug("Kênh điều khiển: %s", e)
                self._halt.wait(backoff)
                backoff = min(backoff * 2, 30)
