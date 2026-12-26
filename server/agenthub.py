"""
Kenh dieu khien tu server xuong agent ma may agent khong phai mo cong.

Agent giu long-poll toi server. Khi app quan tri can hoi may do (duyet thu muc, thong tin he thong...), server dat yeu
cau vao hang doi cua may, agent nhan, xu ly roi POST ket qua ve. Ca hai chieu deu do agent mo ket noi ra nen chay duoc
qua NAT, tuong lua, Tailscale.

Wakeups danh thuc dung may can nhan. Moi long-poll dang ky nhung khoa no quan tam: yeu cau dieu khien cua may X, job
giao cho may X, job khong chi dinh may cua tai khoan U. Nho vay tao mot job khong lam tram may dang cho cung tinh day va
tranh nhau khoa CSDL.

LongPollGate gioi han so long-poll giu cung luc, vi moi cai chiem mot luong cua waitress. Luon con luong cho app quan
tri va cac yeu cau ngan; vuot nguong thi agent duoc tra loi ngay "ban, thu lai sau N giay".
"""
import itertools
import threading
import time
from contextlib import contextmanager

_NUM = (int, float)
_FILE = {"name*": str, "path*": str, "size": int, "mtime": str}
# {yeu cau: khung cua cau tra loi}, chi gom cac truong app dung toi (xem _fits)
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
    """`v` co dung khung `spec` khong. Khung la mot kieu, [khung cua moi phan tu] hoac {truong: khung}.

    Truong vang hay null thi bo qua, tru truong co dau * o cuoi. App tin cac truong nay, trong khi agent loi, khac phien
    ban hay bi chiem co the gui bat cu thu gi."""
    if isinstance(spec, dict):
        return isinstance(v, dict) and all(_fits(v.get(k.rstrip("*")), s) for k, s in spec.items()
                                           if k[-1] == "*" or v.get(k) is not None)
    if isinstance(spec, list):
        return isinstance(v, list) and all(_fits(x, spec[0]) for x in v)
    return isinstance(v, spec) and (not isinstance(v, int) or abs(v) < 2 ** 63)


# --- danh thuc theo khoa
class _Waiter:
    __slots__ = ("event", "keys")

    def __init__(self, keys):
        self.event = threading.Event()
        self.keys = keys


class Wakeups:
    """Khoa la ("rpc", agent_id), ("job", agent_id) hoac ("job-user", user_id)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._subs = {}  # {khoa: set(_Waiter)}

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
        """Danh thuc moi long-poll dang cho khoa nay. Tra ve so long-poll da danh thuc."""
        with self._lock:
            ws = list(self._subs.get(key, ()))
        for w in ws:
            w.event.set()
        return len(ws)

    def waiting(self):
        with self._lock:
            return len({w for s in self._subs.values() for w in s})


# --- gioi han so long-poll giu cung luc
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
        self._queues = {}  # {agent_id: [_Call]}
        self._pending = {}  # {call id: (agent_id, _Call)}
        self._last_poll = {}  # {agent_id: monotonic luc agent bat dau / ket thuc long-poll gan nhat}
        self._polling = {}  # {agent_id: so long-poll dang mo, nhan duoc yeu cau dieu khien}
        self._takeover = {}  # {agent_id: so lan long-poll dieu khien rieng phai tra ve som, xem end_rpc_poll}
        self._newest = {}  # {(loai long-poll, agent_id): so cua long-poll mo sau cung}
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
        """Gui yeu cau toi agent va cho ket qua. Nem AgentUnavailable neu may khong giu kenh, RpcTimeout neu het gio."""
        if method not in RPC_METHODS:
            raise ValueError(f"method không hỗ trợ: {method}")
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
        """May mo long-poll moi, kind la "job" (nhan viec) hoac "rpc" (dieu khien). Tu day long-poll cu cung loai khong
        duoc nhan gi nua, vi thuong do la ket noi da dut ma server chua biet, giao viec vao la mat.

        Long-poll cu van cho het gio chu khong tra ve ngay, neu khong hai agent chay trung tren mot may se day nhau hoi
        lien tuc."""
        n = next(self._ids)
        with self._lock:
            self._newest[kind, agent_id] = n
        return n

    def is_newest(self, kind, agent_id, n):
        with self._lock:
            return self._newest.get((kind, agent_id)) == n

    def try_next(self, agent_id):
        """Lay yeu cau ke tiep cua may, khong cho."""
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

    def end_rpc_poll(self, agent_id):
        """Cho long-poll dieu khien rieng cua may tra ve ngay: may vua mo long-poll nhan viec co mang yeu cau dieu khien nen
        khong can no nua (luc ranh moi may chi chiem mot luong), hoac may dang het cho can biet so viec cung luc vua doi."""
        with self._lock:
            self._takeover[agent_id] = self._takeover.get(agent_id, 0) + 1
        self.wake.notify(("rpc-yield", agent_id))

    def next_call(self, agent_id, wait=20.0, yield_to_job_poll=False):
        """Long-poll cua agent: tra ve yeu cau ke tiep, hoac None sau `wait` giay.

        yield_to_job_poll: tra ve None som khi co end_rpc_poll."""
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
    """Co job moi thi danh thuc may duoc giao, hoac moi may cua tai khoan neu job khong chi dinh may."""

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
