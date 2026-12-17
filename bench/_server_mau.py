"""
Chay server kem bo lay mau CPU (dung cho bench/ap_luc.py --profile FILE): moi 5 ms chup ngan xep moi luong dang chay
ma Python (bo qua luong dang ngu cho long-poll / socket), dem ham ton thoi gian nhat (tinh ca ham con) va ham dang
chay truc tiep. Ghi FILE moi 10 giay (server bi tat bat ky luc nao).
"""
import collections
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = os.environ["BACKUP_PROFILE_OUT"]
IDLE = {"wait", "select", "poll", "accept", "recv_into", "readinto", "sleep", "_wait_for_tstate_lock", "get",
        "handler_thread", "run", "_bootstrap_inner", "_bootstrap", "loop", "serve_forever"}
inclusive, self_t = collections.Counter(), collections.Counter()
samples = [0]


def _key(f):
    c = f.f_code
    return f"{os.path.relpath(c.co_filename, ROOT) if c.co_filename.startswith(ROOT) else os.path.basename(c.co_filename)}:{c.co_name}"


def sampler():
    me = threading.get_ident()
    last = time.monotonic()
    while True:
        time.sleep(0.005)
        for tid, f in sys._current_frames().items():
            if tid == me or f.f_code.co_name in IDLE:
                continue
            samples[0] += 1
            self_t[_key(f)] += 1
            seen = set()
            while f is not None:
                k = _key(f)
                if k not in seen:
                    inclusive[k] += 1
                    seen.add(k)
                f = f.f_back
        if time.monotonic() - last > 10:
            last = time.monotonic()
            dump()


def dump():
    n = max(1, samples[0])
    lines = [f"mau dang chay ma Python: {samples[0]}", "", "TU THAN (ham dang chay truc tiep):"]
    lines += [f"{c * 100 / n:6.1f}%  {k}" for k, c in self_t.most_common(30)]
    lines += ["", "GOM CA HAM CON:"]
    lines += [f"{c * 100 / n:6.1f}%  {k}" for k, c in inclusive.most_common(60)]
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


threading.Thread(target=sampler, daemon=True, name="lay-mau").start()
sys.argv = ["server"] + sys.argv[1:]
from server.__main__ import main  # noqa: E402

main()
