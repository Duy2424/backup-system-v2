"""Helpers shared by the stress tests."""
import os
import threading

from werkzeug.serving import make_server

from tests.core_helpers import write


class KhoServer:
    """Real kho API (kho/app.py) on 127.0.0.1, threaded like waitress. The chunk index is NOT pre-loaded, so the
    first requests race to build it (as with a freshly started server under load)."""

    def __init__(self, root):
        from kho.app import create_app
        self.root = root
        self.app = create_app(str(root))
        self.srv = make_server("127.0.0.1", 0, self.app, threaded=True)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.srv.port}"

    def close(self):
        self.srv.shutdown()
        self.app.config["kho_lock"].release()


def random_tree(root, rng, files=60, max_size=300_000, shared=None, depth=4):
    """Random files with Vietnamese / odd names. `shared` (list of bytes) is mixed in to force cross-file dedup."""
    names = ["Hợp đồng", "báo cáo", "dữ liệu", "ảnh", "Kế toán", "tạm thời", "a b", "x.y", "ñ", "日本", "emoji😀"]
    for i in range(files):
        parts = [rng.choice(names) + str(rng.randrange(3)) for _ in range(rng.randrange(depth))]
        name = f"{rng.choice(names)}_{i}{rng.choice(['.docx', '.xlsx', '.txt', '.bin', ''])}"
        size = rng.choice([0, 1, 100, 4096, rng.randrange(max_size)])
        data = rng.randbytes(size)
        if shared and rng.random() < 0.5:
            data = rng.choice(shared) + data
        write(os.path.join(root, *parts, name), data)


def mutate_tree(root, rng, n=10):
    """Modify / delete / add a few files."""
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
