"""
Kenh dieu khien nguoc server <-> agent (khong can mo cong tren may agent).

Agent giu long-poll toi server. Khi app quan tri can hoi may do (duyet thu muc, thong tin he thong...), server dat
yeu cau vao hang doi cua DUNG may; agent nhan, xu ly, POST ket qua ve. Ca hai chieu deu do AGENT mo ket noi ra ->
chay duoc qua NAT, tuong lua, Tailscale.

Danh thuc co dia chi (Wakeups): moi long-poll dang ky dung "khoa" no quan tam - yeu cau dieu khien cua may X, job
giao cho may X, job khong chi dinh may cua tai khoan U. Tao 1 job / 1 yeu cau chi danh thuc DUNG may can nhan,
khong lam tram may dang cho cung tinh day va tranh nhau khoa CSDL (thundering herd).

LongPollGate gioi han so long-poll dong thoi (moi long-poll chiem 1 luong cua waitress): luon chua lai luong cho app
quan tri va cac yeu cau ngan; vuot nguong -> agent duoc tra loi ngay "ban, thu lai sau N giay" thay vi chiem luong.
"""
import itertools
import threading
import time
from contextlib import contextmanager

_NUM = (int, float)
_FILE = {"name*": str, "path*": str, "size": int, "mtime": str}
# yeu cau -> khung cua cau tra loi: cac truong app dung toi (xem _fits)
RPC_METHODS = {
    "ping": {},
    "fs.quick": {"quick_picks": [{"name": str, "path": str, "icon": str}]},
    "fs.list": {"error": str, "current": str, "parent": str, "folders": [_FILE], "files": [_FILE], "more_files": int},
    "v2.ls": {"error": str, "message": str, "total": int,
              "entries": [{**_FILE, "type": str, "files": int, "source": str}]},
    "sysinfo": {**dict.fromkeys(("hostname", "os", "machine", "agent_version", "python", "engine", "server_url", "v2_repo",
                                 "time"), str), "cpu_count": int, "uptime_seconds": _NUM, "ips": [str],
                "memory": {"total": int, "free": int, "load": int}, "disks": [{"drive*": str, "total": int, "free": int}]},
}


class AgentUnavailable(RuntimeError):
    pass


class RpcTimeout(RuntimeError):
    pass


def _fits(v, spec):
    """`v` dung khung `spec`: kieu | [khung cua moi phan tu] | {truong: khung}. Truong vang hoac null thi bo qua, tru
    truong co dau * o cuoi. Agent loi / khac phien ban / bi chiem gui gi cung duoc, con app tin cac truong nay."""
    if isinstance(spec, dict):
        return isinstance(v, dict) and all(_fits(v.get(k.rstrip("*")), s) for k, s in spec.items()
                                           if k[-1] == "*" or v.get(k) is not None)
    if isinstance(spec, list):
        return isinstance(v, list) and all(_fits(x, spec[0]) for x in v)
    return isinstance(v, spec) and (not isinstance(v, int) or abs(v) < 2 ** 63)


# --- danh thuc co dia chi
class _Waiter:
    __slots__ = ("event", "keys")

    def __init__(self, keys):
        self.event = threading.Event()
        self.keys = keys


class Wakeups:
    """Khoa: ("rpc", agent_id) | ("job", agent_id) | ("job-user", user_id)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._subs = {}  # khoa -> set(_Waiter)

    def subscribe(self, *keys):
        w = _Waiter(keys)
        with self._lock:
            for k in keys:
                self._subs.setdefault(k, set()).add(w)
        return w

    def unsubscribe(self, w):
        with self._lock:
            for k in w.keys:
                s = self._subs.get(k)
                if s is not None:
                    s.discard(w)
                    if not s:
                        del self._subs[k]

    def notify(self, key):
        """Danh thuc moi long-poll dang cho khoa nay. Tra ve so long-poll duoc danh thuc."""
        with self._lock:
            ws = list(self._subs.get(key, ()))
        for w in ws:
            w.event.set()
        return len(ws)

    def waiting(self):
        with self._lock:
            return len({w for s in self._subs.values() for w in s})


# --- gioi han long-poll dong thoi
class LongPollGate:
    def __init__(self, limit):
        self.limit = max(0, int(limit))
        self._lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.rejected = 0

    def try_enter(self):
        with self._lock:
            if self.active >= self.limit:
                self.rejected += 1
                return False
            self.active += 1
            self.peak = max(self.peak, self.active)
            return True

    def leave(self):
        with self._lock:
            self.active = max(0, self.active - 1)

    def stats(self):
        with self._lock:
            return {"limit": self.limit, "active": self.active, "peak": self.peak, "rejected": self.rejected}


# --- kenh dieu khien
class _Call:
    __slots__ = ("id", "method", "params", "done", "result", "error", "created")

    def __init__(self, cid, method, params):
        self.id, self.method, self.params = cid, method, params
        self.done = threading.Event()
        self.result = self.error = None
        self.created = time.monotonic()


class AgentHub:
    def __init__(self, connected_ttl=45, wakeups=None):
        self.wake = wakeups or Wakeups()
        self._lock = threading.Lock()
        self._queues = {}  # agent_id -> [ _Call ]
        self._pending = {}  # call id -> (agent_id, _Call)
        self._last_poll = {}  # agent_id -> monotonic luc agent bat dau / ket thuc long-poll gan nhat
        self._polling = {}  # agent_id -> so long-poll dang mo (nhan duoc yeu cau dieu khien)
        self._takeover = {}  # agent_id -> dem so lan long-poll nhan viec (rpc=1) bat dau
        self._newest = {}  # (loai long-poll, agent_id) -> so cua long-poll mo sau cung
        self._ids = itertools.count(1)
        self.connected_ttl = connected_ttl

    # --- phia app quan tri
    def is_connected(self, agent_id):
        with self._lock:
            if self._polling.get(agent_id):
                return True
            t = self._last_poll.get(agent_id)
            return t is not None and time.monotonic() - t < self.connected_ttl

    def call(self, agent_id, method, params=None, timeout=12.0):
        """Gui yeu cau toi agent va cho ket qua. Loi: AgentUnavailable (may khong giu kenh), RpcTimeout."""
        if method not in RPC_METHODS:
            raise ValueError(f"method khong ho tro: {method}")
        if not self.is_connected(agent_id):
            raise AgentUnavailable("Máy chưa mở kênh điều khiển (agent chưa chạy hoặc bản agent cũ)")
        c = _Call(str(next(self._ids)), method, params or {})
        with self._lock:
            self._queues.setdefault(agent_id, []).append(c)
            self._pending[c.id] = (agent_id, c)
        self.wake.notify(("rpc", agent_id))
        try:
            if not c.done.wait(timeout):
                raise RpcTimeout(f"Máy không trả lời sau {timeout:.0f} giây")
            if c.error:
                raise RuntimeError(c.error)
            if not _fits(c.result, RPC_METHODS[method]):
                raise RuntimeError("Máy trả lời không đúng định dạng - cập nhật agent lên cùng phiên bản với server")
            return c.result
        finally:
            with self._lock:
                self._pending.pop(c.id, None)
                q = self._queues.get(agent_id)
                if q and c in q:
                    q.remove(c)
                if q is not None and not q:
                    self._queues.pop(agent_id, None)

    # --- phia agent
    def open_poll(self, kind, agent_id):
        """May mo long-poll moi ("job" = nhan viec, "rpc" = dieu khien): long-poll cu cung loai khong duoc nhan gi nua -
        thuong la ket noi da dut ma server chua biet, viec giao vao do la mat. Long-poll cu van cho het gio chu khong tra
        ve ngay, de 2 agent chay trung tren 1 may khong day nhau hoi lien tuc."""
        n = next(self._ids)
        with self._lock:
            self._newest[kind, agent_id] = n
        return n

    def is_newest(self, kind, agent_id, n):
        with self._lock:
            return self._newest.get((kind, agent_id)) == n

    def try_next(self, agent_id):
        """Lay yeu cau ke tiep cua may (khong cho)."""
        with self._lock:
            q = self._queues.get(agent_id)
            return q.pop(0) if q else None

    @contextmanager
    def polling(self, agent_id):
        """Danh dau may dang giu kenh (is_connected) trong suot mot long-poll."""
        with self._lock:
            self._polling[agent_id] = self._polling.get(agent_id, 0) + 1
            self._last_poll[agent_id] = time.monotonic()
        try:
            yield
        finally:
            with self._lock:
                n = self._polling.get(agent_id, 1) - 1
                if n > 0:
                    self._polling[agent_id] = n
                else:
                    self._polling.pop(agent_id, None)
                self._last_poll[agent_id] = time.monotonic()

    def job_poll_took_over(self, agent_id):
        """May vua mo long-poll nhan viec co mang yeu cau dieu khien (agent xong viec, ranh lai): long-poll dieu khien
        rieng cua no khong con can -> tra ve ngay, moi may chi chiem 1 luong luc ranh."""
        with self._lock:
            self._takeover[agent_id] = self._takeover.get(agent_id, 0) + 1
        self.wake.notify(("rpc-yield", agent_id))

    def next_call(self, agent_id, wait=20.0, yield_to_job_poll=False):
        """Long-poll cua agent: tra ve yeu cau ke tiep hoac None sau `wait` giay.
        yield_to_job_poll: tra ve None som khi may mo long-poll nhan viec co mang yeu cau dieu khien."""
        deadline = time.monotonic() + max(0.0, min(float(wait), 30.0))
        w = self.wake.subscribe(("rpc", agent_id), *((("rpc-yield", agent_id),) if yield_to_job_poll else ()))
        me = self.open_poll("rpc", agent_id)
        with self._lock:
            gen = self._takeover.get(agent_id, 0)
        try:
            with self.polling(agent_id):
                while True:
                    w.event.clear()
                    c = self.try_next(agent_id) if self.is_newest("rpc", agent_id, me) else None
                    if c:
                        return c
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return None
                    if yield_to_job_poll:
                        with self._lock:
                            if self._takeover.get(agent_id, 0) != gen:
                                return None
                    w.event.wait(left)
        finally:
            self.wake.unsubscribe(w)

    def deliver(self, agent_id, call_id, result=None, error=None):
        with self._lock:
            item = self._pending.get(str(call_id))
        if not item or item[0] != agent_id:
            return False
        c = item[1]
        c.result, c.error = result, (str(error)[:500] if error else None)
        c.done.set()
        return True

    def forget(self, agent_id):
        with self._lock:
            self._last_poll.pop(agent_id, None)
            self._takeover.pop(agent_id, None)
            for kind in ("job", "rpc"):
                self._newest.pop((kind, agent_id), None)
            calls = self._queues.pop(agent_id, [])
        for c in calls:
            c.error = "Máy đã bị gỡ"
            c.done.set()
        self.wake.notify(("rpc", agent_id))


class JobSignal:
    """Tao job moi -> danh thuc DUNG may duoc giao (hoac moi may cua tai khoan neu job khong chi dinh may)."""

    def __init__(self, wakeups=None):
        self.wake = wakeups or Wakeups()

    def notify(self, user_id=None, agent_id=None):
        if agent_id is not None:
            return self.wake.notify(("job", agent_id))
        return self.wake.notify(("job-user", user_id))

    @staticmethod
    def keys(user_id, agent_id):
        """Cac khoa ma long-poll nhan viec cua may `agent_id` (tai khoan `user_id`) phai nghe."""
        return ("job", agent_id), ("job-user", user_id)
