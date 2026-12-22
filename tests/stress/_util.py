"""Helpers shared by the stress tests."""
import os
import threading

from waitress import wasyncore

from shared.snapshot import long_path
from tests.core_helpers import write


class WebServer:
    """The web server used in production (waitress, same settings), in a background thread. Unlike the Flask test server
    it keeps connections open: a round does not use up the 16,384 temporary ports of Windows."""

    def __init__(self, srv):
        self.srv, self.url = srv, f"http://127.0.0.1:{srv.effective_port}"
        self.thread = threading.Thread(target=srv.run, daemon=True)
        self.thread.start()

    def close(self):
        # sockets have to be closed by the thread that is waiting on them
        self.srv.trigger.pull_trigger(lambda: wasyncore.close_all(self.srv._map, ignore_all=True))
        self.thread.join(10)
        self.srv.task_dispatcher.shutdown(timeout=1)


class KhoServer(WebServer):
    """Real kho API (kho/app.py) on 127.0.0.1. The chunk index is NOT pre-loaded, so the first requests race to build it
    (as with a freshly started server under load)."""

    def __init__(self, root):
        from kho.__main__ import web_server
        from kho.app import create_app
        self.root = root
        self.app = create_app(str(root))
        super().__init__(web_server(self.app, "127.0.0.1", 0))

    def close(self):
        super().close()
        self.app.config["kho_lock"].release()


WRONG = [None, 0, -1, 1.5, True, "", "x", [], [1], [None], [[]], [{}], {}, {"a": 1}, {"a": [1]}, 2 ** 63, float("inf"),
         float("nan"), "nan", "\ud800x", ["x" * 5000], {"name": {}}, [{"name": 1, "ip": [], "dns": 5}]]


def spoil(rng, v):
    """A copy of `v` (JSON value) where some fields, at any depth, have the wrong type."""
    if rng.random() < 0.15:
        return rng.choice(WRONG)
    if isinstance(v, dict):
        return {k: spoil(rng, x) for k, x in v.items()}
    return [spoil(rng, x) for x in v] if isinstance(v, list) else v


def _odd(name, rng):
    """Now and then a name that Windows rewrites unless opened through \\\\?\\ ("a." -> "a"), or half an emoji."""
    return name + rng.choice([".", " ", "\ud83d"]) if os.name == "nt" and rng.random() < 0.08 else name


def random_tree(root, rng, files=60, max_size=300_000, shared=None, depth=4):
    """Random files with Vietnamese / odd names. `shared` (list of bytes) is mixed in to force cross-file dedup."""
    root = long_path(str(root))
    names = ["Hợp đồng", "báo cáo", "dữ liệu", "ảnh", "Kế toán", "tạm thời", "a b", "x.y", "ñ", "日本", "emoji😀"]
    for i in range(files):
        parts = [_odd(rng.choice(names) + str(rng.randrange(3)), rng) for _ in range(rng.randrange(depth))]
        plain = f"{rng.choice(names)}_{i}{rng.choice(['.docx', '.xlsx', '.txt', '.bin', ''])}"
        name = _odd(plain, rng)
        size = rng.choice([0, 1, 100, 4096, rng.randrange(max_size)])
        data = rng.randbytes(size)
        if shared and rng.random() < 0.5:
            data = rng.choice(shared) + data
        write(os.path.join(root, *parts, name), data)
        if name != plain:  # the neighbour it would be mistaken for
            write(os.path.join(root, *parts, plain), data[::-1] + b"x")


def mutate_tree(root, rng, n=10):
    """Modify / delete / add a few files."""
    root = long_path(str(root))
    files = [os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs]
    for _ in range(n):
        op = rng.choice(["mod", "del", "add"]) if files else "add"
        if op == "mod":
            p = rng.choice(files)
            with open(p, "r+b") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(rng.randrange(size + 1))
                f.write(rng.randbytes(rng.randrange(1, 5000)))
        elif op == "del":
            p = rng.choice(files)
            files.remove(p)
            os.remove(p)
        else:
            write(os.path.join(root, f"moi_{rng.randrange(1 << 30)}.bin"), rng.randbytes(rng.randrange(50_000)))
