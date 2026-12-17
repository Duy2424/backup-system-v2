"""
Kenh dieu khien nguoc server <-> agent (khong can mo cong tren may agent).

Agent luon giu mot long-poll GET /api/agent/rpc?wait=20. Khi app quan tri can hoi may do (duyet thu muc,
thong tin he thong...), server dat yeu cau vao hang doi cua dung may; agent nhan, xu ly, POST ket qua ve.
Ca hai chieu deu do AGENT mo ket noi ra -> chay duoc qua NAT, tuong lua, Tailscale.

Ngoai ra JobSignal danh thuc cac agent dang cho viec ngay khi co job moi (khong phai cho chu ky poll).
"""
import itertools
import threading
import time

RPC_METHODS = ("fs.quick", "fs.list", "sysinfo", "ping")


class AgentUnavailable(RuntimeError):
    pass


class RpcTimeout(RuntimeError):
    pass


class _Call:
    __slots__ = ("id", "method", "params", "done", "result", "error", "created")

    def __init__(self, cid, method, params):
        self.id, self.method, self.params = cid, method, params
        self.done = threading.Event()
        self.result = self.error = None
        self.created = time.monotonic()


class AgentHub:
    def __init__(self, connected_ttl=45):
        self._cv = threading.Condition()
        self._queues = {}  # agent_id -> [ _Call ]
        self._pending = {}  # call id -> (agent_id, _Call)
        self._last_poll = {}  # agent_id -> monotonic luc agent bat dau / ket thuc long-poll gan nhat
        self._polling = {}  # agent_id -> so long-poll dang mo
        self._ids = itertools.count(1)
        self.connected_ttl = connected_ttl

    # --- phia app quan tri
    def is_connected(self, agent_id):
        with self._cv:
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
        with self._cv:
            self._queues.setdefault(agent_id, []).append(c)
            self._pending[c.id] = (agent_id, c)
            self._cv.notify_all()
        try:
            if not c.done.wait(timeout):
                raise RpcTimeout(f"Máy không trả lời sau {timeout:.0f} giây")
            if c.error:
                raise RuntimeError(c.error)
            return c.result
        finally:
            with self._cv:
                self._pending.pop(c.id, None)
                q = self._queues.get(agent_id) or []
                if c in q:
                    q.remove(c)

    # --- phia agent
    def next_call(self, agent_id, wait=20.0):
        """Long-poll cua agent: tra ve yeu cau ke tiep hoac None sau `wait` giay."""
        deadline = time.monotonic() + max(0.0, min(float(wait), 30.0))
        with self._cv:
            self._polling[agent_id] = self._polling.get(agent_id, 0) + 1
            self._last_poll[agent_id] = time.monotonic()
            try:
                while True:
                    q = self._queues.get(agent_id)
                    if q:
                        return q.pop(0)
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return None
                    self._cv.wait(left)
            finally:
                self._polling[agent_id] -= 1
                self._last_poll[agent_id] = time.monotonic()

    def deliver(self, agent_id, call_id, result=None, error=None):
        with self._cv:
            item = self._pending.get(str(call_id))
        if not item or item[0] != agent_id:
            return False
        c = item[1]
        c.result, c.error = result, (str(error)[:500] if error else None)
        c.done.set()
        return True

    def forget(self, agent_id):
        with self._cv:
            self._last_poll.pop(agent_id, None)
            for c in self._queues.pop(agent_id, []):
                c.error = "Máy đã bị gỡ"
                c.done.set()


class JobSignal:
    """Agent cho viec (long-poll /api/jobs/poll?wait=..) ngu tren day; tao job moi -> notify_all de nhan ngay."""

    def __init__(self):
        self._cv = threading.Condition()
        self._gen = 0

    def notify(self, *_):
        with self._cv:
            self._gen += 1
            self._cv.notify_all()

    def generation(self):
        with self._cv:
            return self._gen

    def wait(self, gen, timeout):
        """Cho toi khi co job moi (gen thay doi) hoac het `timeout`."""
        deadline = time.monotonic() + timeout
        with self._cv:
            while self._gen == gen:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._cv.wait(left)
            return True
