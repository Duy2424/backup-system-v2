"""
Kenh dieu khien cua agent: tra loi yeu cau cua app quan tri nhu duyet thu muc, xem thong tin may, xem danh sach file
trong ban sao luu kho v2. Ket noi do agent mo ra nen may tram khong phai mo cong nao.

Server moi tra "rpc": true. Khi do long-poll nhan viec mang luon yeu cau dieu khien, moi may chi giu mot ket noi cho nen
server phuc vu duoc gap doi so may. Luc may het cho nhan viec, kenh nay tu giu long-poll GET /api/agent/rpc, nho vay dang
sao luu van duyet thu muc duoc. Voi server cu thi kenh nay luon giu long-poll rieng.
"""
import ctypes
import logging
import os
import platform
import random
import shutil
import socket
import sys
import threading
import time

import requests

from shared import config
from shared.text import os_name

log = logging.getLogger("agent.control")
PRESSURE_POLL = 5.0  # giay (cong ngau nhien 0-1), nhip hoi khi server dong va may het cho nhan viec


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
    from shared.fsacl import is_elevated
    disks = []
    for d in folder_browser.get_drives():
        try:
            u = shutil.disk_usage(d)
            disks.append({"drive": d, "total": u.total, "free": u.free})
        except OSError:
            continue
    return {"hostname": platform.node(), "os": os_name(), "machine": platform.machine(),
            "cpu_count": os.cpu_count(), "memory": _memory(), "uptime_seconds": _uptime(), "ips": _ips(),
            "disks": disks, "system_drive": os.environ.get("SystemDrive"), "agent_version": config.VERSION,
            "python": sys.version.split()[0],
            "engine": config.ENGINE, "elevated": is_elevated(), "server_url": config.SERVER_URL,
            "v2_repo": ("server" if config.ENGINE == "v2" and (config.V2_REPO in ("", "server")) else config.V2_REPO) or None,
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")}


def retry_after(r, default=5):
    """So giay server xin cho (503 + Retry-After). Chi tinh khi server bao 'busy', loi khac thi tra None."""
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code != 503 or (d or {}).get("error") != "busy":
        return None
    try:
        return max(1.0, min(float(r.headers.get("Retry-After") or d.get("retry_after") or default), 60.0))
    except (TypeError, ValueError):
        return float(default)


def answer(call):
    try:
        return {"result": handle(call.get("method"), call.get("params"))}
    except Exception as e:  # noqa: BLE001 - loi tra ve cho app, khong lam chet kenh
        log.warning("Yêu cầu %s lỗi: %s", call.get("method"), e)
        return {"error": str(e)[:400]}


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
    if method == "v2.ls":
        # Xem trong ban sao luu kho v2 co file gi. Chi giai ma danh sach ten, khong doc noi dung file.
        from agent.agent import v2_engine
        return v2_engine().browse(params)
    raise ValueError(f"Không hỗ trợ yêu cầu {method}")


class ControlChannel(threading.Thread):
    def __init__(self, api, wait=20):
        super().__init__(name="agent-control", daemon=True)
        self.api, self.wait = api, wait
        self._halt = threading.Event()

    def start(self):
        # Long-poll nhan viec (agent.ServerApi.poll) nhan duoc yeu cau dieu khien thi giao cho kenh nay xu ly
        if hasattr(self.api, "on_call"):
            self.api.on_call = self.dispatch
        super().start()

    def stop(self):
        self._halt.set()
        if getattr(self.api, "on_call", None) == self.dispatch:
            self.api.on_call = None

    def dispatch(self, call):
        """Yeu cau den qua long-poll nhan viec: tra loi o luong rieng de vong nhan viec hoi tiep ngay."""
        threading.Thread(target=self._reply, args=(call,), daemon=True, name="agent-rpc").start()

    def _reply(self, call, s=None):
        out = answer(call)
        try:
            if s is None:
                requests.post(f"{self.api.url}/api/agent/rpc/{call['id']}", json=out, timeout=20,
                              headers=dict(self.api.s.headers), verify=self.api.s.verify)
            else:
                s.post(f"{self.api.url}/api/agent/rpc/{call['id']}", json=out, timeout=20)
        except requests.RequestException as e:
            log.debug("Gửi kết quả %s lỗi: %s", call.get("method"), e)

    def _idle_covered(self):
        """Con cho nhan viec thi long-poll nhan viec mang luon yeu cau dieu khien nen khong can giu them ket noi."""
        busy = getattr(self.api, "busy", None)
        return bool(getattr(self.api, "rpc_in_poll", False)) and busy is not None and not busy.is_set()

    def run(self):
        backoff = 2
        s = requests.Session()
        known = getattr(self.api, "rpc_known", None)
        if getattr(self.api, "polling_jobs", False) and known is not None:
            known.wait(30)  # vua khoi dong: cho xem server co ho tro long-poll chung khong
        while not self._halt.is_set():
            if self._idle_covered():
                s.close()  # luc ranh moi may chi giu mot ket noi, la long-poll nhan viec
                self.api.busy.wait(5)  # cho may bat dau chay viec, toi da 5 giay roi xem lai
                continue
            try:
                s.headers.clear()
                s.headers.update(self.api.s.headers)  # cung header xac thuc voi vong nhan viec (co the vua dang ky lai)
                s.verify = self.api.s.verify
                # Server dong may (biet qua lan bao tien do) thi hoi nhanh moi PRESSURE_POLL giay, khong giu ket noi.
                # Nhu vay may dang chay viec khong chiem them socket nao cua server.
                pressured = bool(getattr(self.api, "pressure", False))
                r = s.get(f"{self.api.url}/api/agent/rpc", params={"wait": 0 if pressured else self.wait},
                          timeout=self.wait + 15, headers={"Connection": "close"} if pressured else None)
                self.api.last_ok = time.monotonic()
                if r.status_code in (401, 403, 404):
                    # Chua dang ky xong, may bi khoa hoac server ban cu: doi, vong nhan viec se bao loi ro hon
                    self._halt.wait(15)
                    continue
                ra = retry_after(r)
                if ra is not None:  # server dang phuc vu nhieu may: quay lai sau, khong coi la loi
                    s.close()  # tra ket noi trong luc cho
                    self._halt.wait(ra)
                    continue
                r.raise_for_status()
                backoff = 2
                d = r.json() or {}
                self.api.heard(d)
                if d.get("call"):
                    self._reply(d["call"], s)
                if pressured:
                    s.close()
                    self._halt.wait(PRESSURE_POLL + random.random())
            except Exception as e:  # noqa: BLE001 - kenh nay chet thi app khong hoi duoc may dang ban viec
                offline = isinstance(e, (requests.RequestException, ValueError))  # vong nhan viec da bao roi
                log.log(logging.DEBUG if offline else logging.WARNING, "Kênh điều khiển: %s", e, exc_info=not offline)
                self._halt.wait(backoff)
                backoff = min(backoff * 2, 30)
