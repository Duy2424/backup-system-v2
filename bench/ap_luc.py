"""
Test AP LUC server: nhieu may tram + nhieu app quan tri + bao tac vu, do do tre / loi / tinh dung.

Chay server that (waitress, tien trinh rieng, CSDL tam) roi gia lap:
  - N agent: dang ky bang ma dang ky (1 ma, N luot), hanh xu nhu agent that (--agent-mode new: luc ranh 1 long-poll mang ca viec + kenh
    dieu khien, ton trong "ban, thu lai sau N giay", gui lai ket qua quan trong; legacy: agent cu, luon 2 long-poll),
    nhan viec -> bao tien do -> bao sao luu xong (v2) -> hoan tat; tra loi RPC (sysinfo)
  - K app quan tri: moi 4 giay goi /api/ui/overview (nhu app desktop), xen ke may / tac vu / ban sao luu / su kien
  - bao tac vu: J tac vu sao luu giao cho tung may; bao RPC: R lenh dieu khien dong thoi
Kiem tra: moi tac vu chay DUNG 1 lan, DUNG may dich, khong mat; RPO moi may xanh sau khi sao luu.
Bao cao: do tre p50/p95/p99 tung loai yeu cau, ma loi, so ket noi TCP toi server, RAM / CPU / luong cua server, dem
loi trong log server (traceback, "database is locked", het ket noi).

  python bench/ap_luc.py --agents 200 --consoles 5 --jobs 2000 --rpc 300
  python bench/ap_luc.py --agents 50 --env BACKUP_THREADS=64      (thu cau hinh cu)
"""
import argparse
import json
import os
import random
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADMIN_PW = "admin-pass-ap-luc"


# ---------------- do dac
class Metrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.lat = defaultdict(list)     # nhom -> [giay]
        self.codes = defaultdict(lambda: defaultdict(int))  # nhom -> {ma: so lan}

    def add(self, group, seconds, code):
        with self.lock:
            self.lat[group].append(seconds)
            self.codes[group][str(code)] += 1

    def table(self):
        rows = []
        for g in sorted(self.lat):
            v = sorted(self.lat[g])
            codes = dict(self.codes[g])
            ok = sum(n for c, n in codes.items() if c.startswith("2"))
            rows.append({"nhom": g, "so_lan": len(v), "loi": len(v) - ok, "p50_ms": pct(v, 50), "p95_ms": pct(v, 95),
                         "p99_ms": pct(v, 99), "max_ms": round(v[-1] * 1000) if v else None,
                         "ma": {c: n for c, n in codes.items() if not c.startswith("2")}})
        return rows


def pct(v, p):
    if not v:
        return None
    return round(v[min(len(v) - 1, int(len(v) * p / 100))] * 1000)


M = Metrics()
STOP = threading.Event()


def timed(group, fn, *a, **kw):
    t = time.perf_counter()
    try:
        r = fn(*a, **kw)
        M.add(group, time.perf_counter() - t, r.status_code)
        return r
    except requests.RequestException as e:
        if not STOP.is_set():
            M.add(group, time.perf_counter() - t, "EXC:" + type(e).__name__)
        return None


# ---------------- server
def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start_server(work, extra_env, profile=None):
    port = free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("BACKUP_")}
    env.update({"BACKUP_DB": os.path.join(work, "server.db"), "BACKUP_INSTANCE_DIR": os.path.join(work, "instance"),
                "BACKUP_WORK_DIR": os.path.join(work, "work"), "BACKUP_STORAGE_DIR": os.path.join(work, "storage"),
                "BACKUP_ADMIN_PASSWORD": ADMIN_PW, "BACKUP_SECRET_KEY": secrets.token_hex(16),
                "PYTHONIOENCODING": "utf-8", **extra_env})
    out = open(os.path.join(work, "server.out"), "w", encoding="utf-8")
    cmd = [sys.executable, "-B", "-m", "server", "--port", str(port)]
    if profile:  # lay mau CPU cua server (bench/_server_mau.py), ghi moi 10 giay
        env["BACKUP_PROFILE_OUT"] = os.path.abspath(profile)
        cmd = [sys.executable, "-B", os.path.join(ROOT, "bench", "_server_mau.py"), "--port", str(port)]
    p = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    for _ in range(150):
        try:
            if requests.get(url + "/api/ping", timeout=1).ok:
                return p, url
        except requests.RequestException:
            time.sleep(0.2)
    p.kill()
    raise SystemExit("Server khong khoi dong duoc - xem " + os.path.join(work, "server.out"))


def proc_stats(pid):
    """RAM / so luong / CPU cua tien trinh server. python.exe cua venv tren Windows chi la trinh khoi chay:
    tien trinh that la con cua no."""
    try:
        ps = (f"$id={pid}; $c=Get-CimInstance Win32_Process -Filter \"ParentProcessId=$id AND Name='python.exe'\" | "
              f"Select-Object -First 1; if ($c) {{ $id=$c.ProcessId }}; $p=Get-Process -Id $id; "
              f"'{{0}} {{1}} {{2}}' -f $p.WorkingSet64, $p.Threads.Count, $p.TotalProcessorTime.TotalSeconds")
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                             timeout=30).stdout
        ws, th, cpu = out.split()
        return {"ram_mb": round(int(ws) / 2 ** 20), "luong": int(th), "cpu_giay": round(float(cpu.replace(",", ".")), 1)}
    except Exception:  # noqa: BLE001
        return {}


def sample_connections(port, out, every=3.0):
    """Dem ket noi TCP dang mo toi cong server (phia server) - xem co cham tran CONNECTION_LIMIT khong."""
    ps = (f"(Get-NetTCPConnection -LocalPort {port} -State Established -ErrorAction SilentlyContinue | "
          f"Measure-Object).Count")
    while not STOP.is_set():
        try:
            n = int(subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                                   timeout=30).stdout.strip() or 0)
            out.append(n)
        except (ValueError, subprocess.SubprocessError):
            pass
        STOP.wait(every)


def sample_capacity(url, out, every=3.0):
    """Ket noi theo goc nhin cua waitress: dang co yeu cau / keep-alive ranh (tim ai giu socket)."""
    s = None
    while not STOP.is_set():
        try:
            s = s or login(url)
            c = s.get(url + "/api/ui/system", timeout=30).json().get("capacity") or {}
            if c.get("connections"):
                out.append(dict(c["connections"], open=c.get("open_connections"), lp=c["longpoll"]["active"]))
        except (requests.RequestException, ValueError):
            pass
        STOP.wait(every)


def login(url):
    s = requests.Session()
    r = s.post(url + "/api/ui/login", json={"username": "admin", "password": ADMIN_PW}, timeout=30)
    r.raise_for_status()
    s.headers["X-CSRF-Token"] = r.json()["csrf"]
    return s


# ---------------- may tram gia lap
CLAIMS = {}          # job_id -> [agent_id, ...]  (phat hien giao trung)
CLAIM_AT = {}        # job_id -> thoi diem agent nhan
CLAIMS_LOCK = threading.Lock()


def retry_after(r):
    """503 busy cua server -> so giay phai cho; None neu khong phai."""
    if r is None or r.status_code != 503:
        return None
    try:
        return float(r.headers.get("Retry-After") or r.json().get("retry_after") or 5)
    except (TypeError, ValueError):
        return 5.0


class SimAgent:
    """mode 'new': nhu agent ban nay (luc ranh 1 long-poll mang ca viec + dieu khien, ton trong Retry-After).
    mode 'legacy': nhu agent cu (luon 2 long-poll, gap loi thi lui dan 3 -> 60 giay)."""

    def __init__(self, url, code, i, mode="new"):
        self.url, self.code, self.i, self.mode = url, code, i, mode
        self.host = f"STRESS-{i:04}"
        self.uid = str(uuid.uuid4())
        self.id = None
        self.h = None
        self.jobs_done = 0
        self.busy = threading.Event()
        self.rpc_in_poll = False
        self.rpc_known = threading.Event()
        self.pressure = False

    def enroll(self):
        r = timed("agent: dang ky", requests.post, self.url + "/api/agents/enroll", headers={"X-Enroll-Token": self.code},
                  json={"agent_uid": self.uid, "hostname": self.host, "version": "stress", "engine": "v2",
                        "elevated": True, "os": "Windows (gia lap)"}, timeout=60)
        if r is None or r.status_code != 201:
            return False
        d = r.json()
        self.id = d["agent_id"]
        self.h = {"X-Agent-Id": self.uid, "X-Agent-Key": d["agent_key"], "X-Agent-Version": "stress",
                  "X-Agent-Engine": "v2", "X-Agent-Elevated": "1"}
        return True

    def send_final(self, group, s, url, payload, headers=None):
        """Bao ket qua quan trong: agent moi gui lai khi server qua tai (2, 4, 8, 15, 30, 30 giay)."""
        waits = (2, 4, 8, 15, 30, 30) if self.mode == "new" else ()
        r = None
        for i in range(len(waits) + 1):
            r = timed(group, s.post, url, headers=headers or self.h, json=payload, timeout=60)
            if r is not None and r.status_code not in (502, 503, 504):
                return r
            if i < len(waits):
                s.close()
                if STOP.wait(waits[i]):
                    return r
        return r

    def reply(self, s, c):
        timed("agent: tra loi RPC", s.post, f"{self.url}/api/agent/rpc/{c['id']}", headers=self.h,
              json={"result": {"hostname": self.host, "cpu_count": 8, "elevated": True}}, timeout=60)

    def job_loop(self):
        s = requests.Session()
        first, backoff, rejected = True, 3, False
        while not STOP.is_set():
            params = {"wait": 20, **({"startup": 1} if first else {}), **({"rpc": 1} if self.mode == "new" else {})}
            r = timed("agent: long-poll viec", s.get, self.url + "/api/jobs/poll", params=params, timeout=60,
                      headers={**self.h, "Connection": "close"} if rejected else self.h)  # nhu agent
            ra = retry_after(r)
            rejected = ra is not None and self.mode == "new"
            if rejected:
                self.rpc_in_poll = bool(r.json().get("rpc"))
                self.rpc_known.set()
                s.close()
                STOP.wait(ra)
                continue
            if r is None or not r.ok:
                STOP.wait(backoff)
                backoff = min(backoff * 2, 60)
                continue
            first, backoff = False, 3
            d = r.json()
            if self.mode == "new":
                self.rpc_in_poll = bool(d.get("rpc"))
                self.rpc_known.set()
            if d.get("call"):
                self.reply(s, d["call"])
            job = d.get("job")
            if not job:
                continue
            with CLAIMS_LOCK:
                CLAIMS.setdefault(job["id"], []).append(self.id)
                CLAIM_AT.setdefault(job["id"], time.time())
            self.busy.set()
            try:
                self.run_job(s, job)
            finally:
                self.busy.clear()

    def hdr(self):
        """Nhu agent: server dang dong may -> yeu cau server dong ket noi ngay sau khi tra loi."""
        return {**self.h, "Connection": "close"} if self.mode == "new" and self.pressure else self.h

    def run_job(self, s, job):
        jid = job["id"]
        r = timed("agent: bao tien do", s.post, f"{self.url}/api/jobs/{jid}/update", headers=self.hdr(),
                  json={"status": "running", "progress": 50, "message": "Đang sao lưu (giả lập)"}, timeout=60)
        if self.mode == "new" and r is not None and r.ok:
            self.pressure = bool(r.json().get("close"))
            if self.pressure:
                s.close()
        time.sleep(random.uniform(0.05, 0.3))
        if job.get("job_type") == "backup":
            self.send_final("agent: bao sao luu xong", s, f"{self.url}/api/jobs/{jid}/backup_done",
                  {"engine": "v2", "filename": "v2-" + secrets.token_hex(32), "components": ["files"],
                        "paths": (job.get("params") or {}).get("paths") or [], "size": random.randint(1, 10 ** 7),
                        "snapshot_summary": {"total_files": 10, "total_size": 12345},
                        "stats": {"files": 10, "bytes": 12345, "bytes_uploaded": 345, "seconds": 0.2}})
        r = self.send_final("agent: hoan tat", s, f"{self.url}/api/jobs/{jid}/update",
                            {"status": "completed", "progress": 100, "message": "Xong (giả lập)", "completed": True},
                            headers=self.hdr())
        if self.mode == "new" and r is not None and r.ok:
            self.pressure = bool(r.json().get("close"))
            if self.pressure:
                s.close()
        self.jobs_done += 1

    def rpc_loop(self):
        s = requests.Session()
        backoff = 2
        if self.mode == "new":
            self.rpc_known.wait(30)
        while not STOP.is_set():
            if self.mode == "new" and self.rpc_in_poll and not self.busy.is_set():
                s.close()
                self.busy.wait(5)  # luc ranh: long-poll nhan viec da mang yeu cau dieu khien
                continue
            pressured = self.mode == "new" and self.pressure
            r = timed("agent: long-poll dieu khien" if not pressured else "agent: hoi nhanh dieu khien", s.get,
                      self.url + "/api/agent/rpc", headers={**self.h, "Connection": "close"} if pressured else self.h,
                      params={"wait": 0 if pressured else 20}, timeout=60)
            ra = retry_after(r)
            if ra is not None and self.mode == "new":
                s.close()
                STOP.wait(ra)
                continue
            if r is None or not r.ok:
                STOP.wait(backoff)
                backoff = min(backoff * 2, 30)
                continue
            backoff = 2
            c = r.json().get("call")
            if c:
                self.reply(s, c)
            if pressured:
                s.close()
                STOP.wait(5 + random.random())  # nhu agent: PRESSURE_POLL


# ---------------- app quan tri gia lap
def console_loop(url, k):
    s = login(url)
    n = 0
    time.sleep(random.uniform(0, 4))
    while not STOP.is_set():
        timed("app: tong quan", s.get, url + "/api/ui/overview", timeout=60)
        if n % 3 == k % 3:
            timed("app: may tram", s.get, url + "/api/ui/agents", timeout=60)
            timed("app: tac vu", s.get, url + "/api/ui/jobs", params={"limit": 200}, timeout=60)
        if n % 5 == k % 5:
            r = timed("app: ban sao luu", s.get, url + "/api/ui/backups", timeout=60)
            if r is not None and r.ok:
                M.add("app: ban sao luu (KB tra ve)", len(r.content) / 1024 / 1000, 200)
            timed("app: su kien", s.get, url + "/api/ui/events", timeout=60)
        n += 1
        STOP.wait(4)


# ---------------- kich ban
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agents", type=int, default=100)
    ap.add_argument("--consoles", type=int, default=5)
    ap.add_argument("--jobs", type=int, default=1000)
    ap.add_argument("--rpc", type=int, default=200)
    ap.add_argument("--steady", type=float, default=20, help="giay chay on dinh cuoi bai (chi long-poll + app)")
    ap.add_argument("--agent-mode", choices=("new", "legacy"), default="new",
                    help="new: agent ban nay (1 long-poll luc ranh); legacy: agent cu (2 long-poll)")
    ap.add_argument("--env", action="append", default=[], help="bien moi truong cho server, vd BACKUP_THREADS=64")
    ap.add_argument("--out", help="ghi ket qua JSON")
    ap.add_argument("--profile", help="lay mau CPU cua server, ghi ham ton thoi gian nhat vao file nay")
    ap.add_argument("--keep", action="store_true", help="giu thu muc tam (CSDL, log server)")
    a = ap.parse_args()

    work = tempfile.mkdtemp(prefix="ap_luc_")
    extra = dict(e.split("=", 1) for e in a.env)
    srv, url = start_server(work, extra, a.profile)
    report = {"cau_hinh": vars(a), "server_env": extra, "pha": {}}
    print(f"server {url} (pid {srv.pid}), thu muc {work}")
    threads = []
    conns = []
    threading.Thread(target=sample_connections, args=(int(url.rsplit(":", 1)[1]), conns), daemon=True).start()
    caps = []
    threading.Thread(target=sample_capacity, args=(url, caps), daemon=True).start()
    try:
        adm = login(url)
        # 1. dang ky: ma dang ky nhieu luot (nhu cai hang loat that; moi ma toi da 1000 may)
        codes, left = [], a.agents
        while left > 0:
            n = min(left, 1000)
            r = adm.post(url + "/api/ui/enroll-tokens", json={"hours": 24, "uses": n, "note": "ap_luc"}, timeout=60)
            r.raise_for_status()
            codes += [r.json()["code"]] * n
            left -= n
        t = time.time()
        agents = [SimAgent(url, codes[i], i, a.agent_mode) for i in range(a.agents)]
        with ThreadPoolExecutor(32) as ex:
            ok = sum(ex.map(lambda x: x.enroll(), agents))
        agents = [x for x in agents if x.id]
        report["pha"]["dang_ky"] = {"may": a.agents, "thanh_cong": ok, "giay": round(time.time() - t, 1)}
        print("dang ky:", report["pha"]["dang_ky"])

        # 2. moi may mo 2 long-poll + app quan tri
        for ag in agents:
            for fn in (ag.job_loop, ag.rpc_loop):
                th = threading.Thread(target=fn, daemon=True)
                th.start()
                threads.append(th)
        for k in range(a.consoles):
            th = threading.Thread(target=console_loop, args=(url, k), daemon=True)
            th.start()
            threads.append(th)
        t = time.time()
        connected = 0
        while time.time() - t < 90:
            r = timed("app: may tram", adm.get, url + "/api/ui/agents", timeout=60)
            if r is not None and r.ok:
                connected = sum(1 for x in r.json()["agents"] if x.get("connected"))
                if connected >= len(agents):
                    break
            time.sleep(1)
        report["pha"]["ket_noi"] = {"da_noi": connected, "tong": len(agents), "giay": round(time.time() - t, 1)}
        print("ket noi kenh dieu khien:", report["pha"]["ket_noi"])

        # 3. bao tac vu: J sao luu, moi tac vu giao dung 1 may
        target = {}
        created_at = {}

        local = threading.local()
        opened = []  # phien cua cac luong tao tac vu / goi RPC: dong sau moi pha (app that chi vai phien)

        def make(i):
            ag = agents[i % len(agents)]
            s = getattr(local, "s", None)
            if s is None:  # moi luong 1 phien (requests.Session khong an toan khi dung chung nhieu luong)
                s = local.s = requests.Session()
                s.cookies.update(adm.cookies)
                s.headers.update(adm.headers)
                opened.append(s)
            sent = time.time()  # do tre giao viec tinh tu luc bam "tao" (agent co the nhan truoc khi app nhan phan hoi)
            r = timed("app: tao tac vu", s.post, url + "/api/ui/backups",
                      json={"components": ["files"], "storage": "kho", "paths": [f"D:\\ApLuc\\{i}"], "agent_id": ag.id},
                      timeout=60)
            if r is not None and r.status_code == 201:
                jid = r.json()["job"]["id"]
                target[jid] = ag.id
                created_at[jid] = sent
        t = time.time()
        with ThreadPoolExecutor(16) as ex:
            list(ex.map(make, range(a.jobs)))
        t_created = time.time() - t
        for x in opened:
            x.close()
        opened.clear()
        local = threading.local()
        while time.time() - t < 300:
            done = sum(x.jobs_done for x in agents)
            if done >= len(target):
                break
            time.sleep(0.5)
        t_all = time.time() - t
        lat = sorted(CLAIM_AT[j] - created_at[j] for j in target if j in CLAIM_AT)
        dup = {j: v for j, v in CLAIMS.items() if len(v) > 1}
        wrong = {j: CLAIMS[j] for j in target if j in CLAIMS and CLAIMS[j][0] != target[j]}
        lost = [j for j in target if j not in CLAIMS]
        report["pha"]["bao_tac_vu"] = {
            "yeu_cau": a.jobs, "tao_duoc": len(target), "giay_tao": round(t_created, 1), "giay_xong_het": round(t_all, 1),
            "tac_vu_moi_giay": round(len(target) / t_all, 1) if t_all else None,
            "do_tre_giao_viec_ms": {"p50": pct(lat, 50), "p95": pct(lat, 95), "p99": pct(lat, 99), "max": pct(lat, 100)},
            "giao_trung": len(dup), "giao_nham_may": len(wrong), "mat_viec": len(lost)}
        print("bao tac vu:", report["pha"]["bao_tac_vu"])

        # 4. bao RPC
        def rpc(i):
            ag = agents[i % len(agents)]
            s = getattr(local, "s", None)
            if s is None:
                s = local.s = requests.Session()
                s.cookies.update(adm.cookies)
                s.headers.update(adm.headers)
                opened.append(s)
            timed("app: RPC sysinfo", s.get, f"{url}/api/ui/agents/{ag.id}/sysinfo", timeout=60)
        t = time.time()
        with ThreadPoolExecutor(32) as ex:
            list(ex.map(rpc, range(a.rpc)))
        for x in opened:
            x.close()
        report["pha"]["bao_rpc"] = {"so_lenh": a.rpc, "giay": round(time.time() - t, 1)}

        # 5. on dinh
        time.sleep(a.steady)

        # 6. tinh dung RPO: moi may da sao luu -> xanh
        r = login(url).get(url + "/api/ui/agents", timeout=60).json()["agents"]
        not_green = [x["name"] for x in r if (x.get("rpo") or {}).get("status") != "xanh"]
        ov = adm.get(url + "/api/ui/overview", timeout=60)
        report["pha"]["rpo"] = {"may": len(r), "khong_xanh": len(not_green), "vi_du": not_green[:5],
                                "tong_quan_KB": round(len(ov.content) / 1024)}
        print("RPO:", report["pha"]["rpo"])
        report["server"] = proc_stats(srv.pid)
        try:
            report["server"]["suc_chua"] = login(url).get(url + "/api/ui/system", timeout=30).json().get("capacity")
        except Exception:  # noqa: BLE001 - server cu khong co
            pass
    except Exception as e:  # noqa: BLE001 - van in so lieu da do duoc
        report["loi_kich_ban"] = f"{type(e).__name__}: {e}"[:300]
        print("LOI KICH BAN:", report["loi_kich_ban"])
        report["server"] = proc_stats(srv.pid)
    finally:
        STOP.set()
        srv.kill()
    txt = open(os.path.join(work, "server.out"), encoding="utf-8", errors="replace").read()
    depth = [int(x) for x in re.findall(r"Task queue depth is (\d+)", txt)]
    report["server_log"] = {"traceback": txt.count("Traceback"), "database_locked": txt.count("database is locked"),
                            "het_ket_noi": txt.count("reached the connection limit"),
                            "hang_doi_max": max(depth) if depth else 0,
                            "loi": [ln for ln in txt.splitlines() if "ERROR" in ln or "Exception" in ln][:8]}
    report["ket_noi"] = {"max": max(conns) if conns else None, "tb": round(sum(conns) / len(conns)) if conns else None}
    if caps:  # goc nhin waitress: luc dong nhat, ai giu socket
        top = max(caps, key=lambda c: c["open"] or 0)
        report["ket_noi"]["waitress_dong_nhat"] = top
        report["ket_noi"]["ranh_tb"] = round(sum(c["idle"] for c in caps) / len(caps))
    report["do_tre"] = M.table()
    print()
    print(f"{'nhom':32} {'so lan':>7} {'loi':>5} {'p50':>7} {'p95':>7} {'p99':>7} {'max':>7}  ma loi")
    for row in report["do_tre"]:
        if "KB tra ve" in row["nhom"]:
            print(f"{row['nhom']:32} {row['so_lan']:>7}       {'(KB)':>7} {row['p50_ms']:>7} {row['p95_ms']:>7} {row['p99_ms']:>7} {row['max_ms']:>7}")
            continue
        print(f"{row['nhom']:32} {row['so_lan']:>7} {row['loi']:>5} {row['p50_ms']:>7} {row['p95_ms']:>7} "
              f"{row['p99_ms']:>7} {row['max_ms']:>7}  {row['ma'] or ''}")
    print("server:", report.get("server"), "| ket noi:", report["ket_noi"], "| log:", report["server_log"])
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    if not a.keep:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
