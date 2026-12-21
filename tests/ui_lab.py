"""
Phong thi nghiem giao dien (chay tay, khong phai test pytest): server that trong tien trinh + may tram gia lap (dang ky
that bang ma dang ky, long-poll that, tra loi kenh dieu khien, chay viec gia) + app quan tri chay offscreen. Chup anh
tung man hinh va hop thoai ra PNG de soi bo cuc, chu bi cat / de nhau, trang thai rong / day du lieu, giao dien toi.

  set QT_QPA_PLATFORM=offscreen & set QT_QPA_FONTDIR=C:\\Windows\\Fonts
  .venv\\Scripts\\python -m tests.ui_lab --out D:\\shots --scenario typical --size 1366x768 --theme light

Khong dung toi cau hinh mang / tuong lua / dich vu cua may: moi thu nam trong thu muc tam va 127.0.0.1; may tram gia
lap tra loi duyet thu muc bang mot cay thu muc gia (khong doc o dia that).
"""
import argparse
import json
import logging
import os
import random
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

import requests  # noqa: E402

VN_HOSTS = ["KETOAN-01", "KE-TOAN-TRUONG", "NHANSU-PC", "GIAMDOC", "LETAN-02", "KHO-HANG", "SRV-FILE", "SRV-SQL",
            "PHONG-HOP", "MAY-IN", "IT-ADMIN", "THU-QUY", "MARKETING-03", "BAN-HANG-07", "DEV-LAPTOP"]
FOLDERS = ["Hợp đồng 2026", "Báo cáo tài chính", "Ảnh sự kiện", "Kế toán", "Dữ liệu khách hàng", "Tạm thời",
           "Hồ sơ nhân sự", "Phần mềm", "Scan", "Thư mục có tên rất dài để thử xem hộp chọn có cắt chữ đúng cách không",
           "Projects", "Sao lưu cũ", "日本語", "emoji😀"]
EXTS = [".docx", ".xlsx", ".pdf", ".jpg", ".png", ".txt", ".zip", ".bak", ".sql", ".pst", ""]
ERRORS = [
    "Lỗi: BẤT THƯỜNG - đã dừng, không chép gì ra nơi lưu: 312 file đổi cùng lúc, 287 file trông như đã bị mã hoá "
    "(đuôi .locked)",
    "Lỗi: [WinError 32] The process cannot access the file because it is being used by another process: "
    "'D:\\Kế toán\\Sổ cái 2026.xlsx'",
    "Lỗi: Không ghi được vào E:\\Backup: ổ đĩa đầy (còn 0 byte)",
    "Mất liên lạc với máy đang chạy tác vụ",
    "Agent khởi động lại khi tác vụ đang chạy",
    "Lỗi: Server từ chối (409): File backup trên kho không khớp báo cáo của agent",
    "Lỗi: Không kết nối được SSH 192.168.88.1:22 (timed out)",
]


# --- cay thu muc gia cho hop chon thu muc (fs.quick / fs.list)

class FakeFs:
    def __init__(self, rng, host):
        self.rng, self.host = rng, host
        self.tree = {}  # duong dan thu muc -> (thu muc con, file)
        user = "C:\\Users\\" + host.lower().replace("-", "")
        self.picks = [("Desktop", user + "\\Desktop", "desktop"), ("Documents", user + "\\Documents", "doc"),
                      ("Downloads", user + "\\Downloads", "download"), ("Pictures", user + "\\Pictures", "image"),
                      ("Thư mục người dùng", user, "user"), ("Public", "C:\\Users\\Public", "users")]
        for d in ("C:\\", "D:\\", "E:\\"):
            self._make(d, 3)
        for _n, p, _i in self.picks:
            self._ensure(p)
            self._make(p, 2)
        big = "D:\\Dữ liệu công ty\\Chứng từ"  # > 200 file: hop chon bao "chi hien 200 file dau"
        self._ensure(big)
        self.tree[big] = ([], [(f"Chứng từ {i:04d}{rng.choice(EXTS)}", rng.randrange(1, 10 ** 8)) for i in range(260)])

    def _ensure(self, path):
        parts = path.rstrip("\\").split("\\")
        cur = parts[0] + "\\"
        self.tree.setdefault(cur, ([], []))
        for p in parts[1:]:
            nxt = cur.rstrip("\\") + "\\" + p
            if p not in self.tree[cur][0]:
                self.tree[cur][0].append(p)
            self.tree.setdefault(nxt, ([], []))
            cur = nxt

    def _make(self, path, depth):
        folders, files = self.tree.setdefault(path, ([], []))
        if depth <= 0:
            return
        for name in self.rng.sample(FOLDERS, self.rng.randrange(2, 7)):
            if name not in folders:
                folders.append(name)
            self._make(path.rstrip("\\") + "\\" + name, depth - 1)
        for i in range(self.rng.randrange(0, 25)):
            files.append((f"{self.rng.choice(['Báo cáo', 'Hóa đơn', 'scan', 'IMG', 'Bảng lương'])} {i}"
                          f"{self.rng.choice(EXTS)}", self.rng.choice([0, 512, 48_000, 3_500_000, 2 ** 31 + 7])))

    def quick(self):
        return {"quick_picks": [{"name": n, "path": p, "icon": i} for n, p, i in self.picks]
                + [{"name": f"Ổ {d[0]}:", "path": d, "icon": "drive"} for d in ("C:\\", "D:\\", "E:\\")],
                "drives": ["C:\\", "D:\\", "E:\\"], "hostname": self.host}

    def list(self, path):
        if not path:
            return {"current": "", "parent": None, "files": [],
                    "folders": [{"name": d, "path": d, "is_drive": True} for d in ("C:\\", "D:\\", "E:\\")]}
        path = path.replace("/", "\\")
        if len(path) == 2 and path[1] == ":":
            path += "\\"
        key = path if path.endswith(":\\") else path.rstrip("\\")
        if key not in self.tree:
            return {"error": f"Không phải thư mục hoặc không tồn tại: {path}"}
        folders, files = self.tree[key]
        mt = "2026-11-02T09:15:00+07:00"
        base = key.rstrip("\\")
        shown = files[:200]
        parent = None if key.endswith(":\\") else (base.rsplit("\\", 1)[0] + ("\\" if base.count("\\") == 1 else ""))
        return {"current": key, "parent": parent if not key.endswith(":\\") else "",
                "folders": [{"name": f, "path": base + "\\" + f, "is_drive": False, "mtime": mt}
                            for f in sorted(folders, key=str.lower)],
                "files": [{"name": n, "path": base + "\\" + n, "size": s, "mtime": mt}
                          for n, s in sorted(shown, key=lambda x: x[0].lower())],
                "more_files": len(files) - len(shown)}


def fake_snapshot(rng, host):
    """Snapshot gia (chi danh muc) cho xem file trong ban kho v2 (v2.ls)."""
    tree = [{"path": "Data", "type": "dir"}, {"path": "Kế toán", "type": "dir"}, {"path": "_system_state", "type": "dir"}]
    for root in ("Data", "Kế toán"):
        for d in rng.sample(FOLDERS, 5):
            tree.append({"path": f"{root}/{d}", "type": "dir"})
            for i in range(rng.randrange(1, 40)):
                tree.append({"path": f"{root}/{d}/{rng.choice(['Báo cáo', 'Hóa đơn', 'IMG', 'Sổ cái'])} {i}"
                                     f"{rng.choice(EXTS)}", "type": "file", "size": rng.randrange(10 ** 7),
                             "mtime_ns": 1_760_000_000_000_000_000 + rng.randrange(10 ** 16)})
    tree.append({"path": "_system_state/system_state.json", "type": "file", "size": 48213, "mtime_ns": 1_765_000_000 * 10 ** 9})
    return {"time": "2026-12-19T02:00:11+07:00", "host": host,
            "roots": [{"name": "Data", "source": "D:\\Data"}, {"name": "Kế toán", "source": "C:\\Users\\Public\\Kế toán"},
                      {"name": "_system_state", "source": None}], "tree": tree}


# --- may tram gia lap: dang ky + long-poll + kenh dieu khien + chay viec gia

class FakeAgent(threading.Thread):
    def __init__(self, url, code, host, seed, job_secs=(1.0, 4.0), fail_rate=0.2):
        super().__init__(daemon=True, name=f"fake-{host}")
        self.url, self.code, self.host = url, code, host
        self.rng = random.Random(seed)
        self.job_secs, self.fail_rate = job_secs, fail_rate
        self.stop = threading.Event()
        self.fs = FakeFs(random.Random(seed), host)
        self.uid = str(uuid.UUID(int=random.Random(seed).getrandbits(128)))
        self.aid = None
        self.jobs_done = 0

    def enroll(self):
        r = requests.post(f"{self.url}/api/agents/enroll", headers={"X-Enroll-Token": self.code},
                          json={"agent_uid": self.uid, "hostname": self.host, "version": "2.4.0", "engine": "v2",
                                "os": "Windows 11 Pro 24H2", "elevated": True,
                                "platform": "Windows-11-10.0.26100-SP0"}, timeout=20)
        r.raise_for_status()
        d = r.json()
        self.aid = d["agent_id"]
        self.headers = {"X-Agent-Id": self.uid, "X-Agent-Key": d["agent_key"], "X-Agent-Version": "2.4.0",
                        "X-Agent-Engine": "v2", "X-Agent-OS": "Windows 11 Pro 24H2", "X-Agent-Elevated": "1",
                        "X-Agent-Platform": "Windows-11-10.0.26100-SP0"}
        return self

    def answer(self, call):
        m, p = call.get("method"), call.get("params") or {}
        try:
            if m == "fs.quick":
                out = {"result": self.fs.quick()}
            elif m == "fs.list":
                out = {"result": self.fs.list(str(p.get("path") or ""))}
            elif m == "sysinfo":
                out = {"result": {"hostname": self.host, "os": "Windows 11 Pro 24H2 (26100)", "machine": "AMD64",
                                  "cpu_count": 8, "memory": {"total": 16 * 2 ** 30, "free": 5 * 2 ** 30, "load": 68},
                                  "uptime_seconds": 3 * 86400 + 4000, "ips": ["100.101.12.7", "192.168.1.27"],
                                  "disks": [{"drive": "C:\\", "total": 512 * 2 ** 30, "free": 41 * 2 ** 30},
                                            {"drive": "D:\\", "total": 2 * 2 ** 40, "free": 900 * 2 ** 30}],
                                  "agent_version": "2.4.0", "python": "3.11.9", "engine": "v2", "elevated": True,
                                  "server_url": self.url, "v2_repo": "server", "time": "2026-12-20T10:00:00+0700"}}
            elif m == "v2.ls":
                from core.repository import SnapshotIndex
                from core.errors import NotFound
                idx = SnapshotIndex(fake_snapshot(random.Random(p.get("filename")), self.host), (p.get("filename") or "")[3:])
                q = str(p.get("q") or "").strip()
                off, lim = int(p.get("offset") or 0), int(p.get("limit") or 500)
                try:
                    res = idx.search(q, p.get("path"), off, lim) if q else idx.children(p.get("path"), off, lim)
                except NotFound as e:
                    res = {"error": "not_found", "message": str(e)}
                else:
                    res.update(snapshot=idx.sid, time=idx.time, host=idx.host)
                out = {"result": res}
            elif m == "ping":
                out = {"result": {"ok": True, "hostname": self.host, "time": time.time()}}
            else:
                out = {"error": f"Không hỗ trợ yêu cầu {m}"}
        except Exception as e:  # noqa: BLE001
            out = {"error": str(e)}
        try:
            requests.post(f"{self.url}/api/agent/rpc/{call['id']}", json=out, headers=self.headers, timeout=20)
        except requests.RequestException:
            pass

    def _upd(self, s, jid, **d):
        try:
            r = s.post(f"{self.url}/api/jobs/{jid}/update", json=d, timeout=30)
            return r.json() if r.ok else {}
        except requests.RequestException:
            return {}

    def do_job(self, s, job):
        jid, jt, p = job["id"], job["job_type"], job.get("params") or {}
        steps = self.rng.randint(3, 8)
        dur = self.rng.uniform(*self.job_secs)
        for i in range(steps):
            if self.stop.is_set():
                return
            r = self._upd(s, jid, progress=int(100 * i / steps), message=f"Đang xử lý {i + 1}/{steps}…")
            if r.get("cancel"):
                self._upd(s, jid, status="cancelled", message="Đã huỷ theo yêu cầu", completed=True)
                return
            time.sleep(dur / steps)
        if jt.startswith("router") or self.rng.random() < self.fail_rate:
            self._upd(s, jid, status="failed", message=self.rng.choice(ERRORS), completed=True)
            return
        msg = "Xong"
        if jt == "backup":
            comps = p.get("components") or ["files"]
            if p.get("dest"):
                items = [{"source": src, "kind": "dir", "target": p["dest"].rstrip("\\") + "\\" + src.rsplit("\\", 1)[-1],
                          "replaced": True, "files": 120, "bytes": 5 * 2 ** 20} for src in (p.get("paths") or [])]
                payload = {"engine": "copy", "components": ["files"],
                           "copy": {"items": items, "files": 120 * len(items), "bytes": 5 * 2 ** 20 * len(items),
                                    "dest": p["dest"], "mode": p.get("copy_mode") or "replace", "skipped": []},
                           "stats": {"seconds": 3.2, "files": 120, "bytes_source": 5 * 2 ** 20, "skipped": 0}}
            else:
                n = self.rng.randrange(1, 90_000)
                payload = {"engine": "v2", "filename": "v2-" + uuid.uuid4().hex + uuid.uuid4().hex,
                           "size": self.rng.randrange(10 ** 9), "components": comps, "paths": p.get("paths") or [],
                           "snapshot_summary": {"total_files": n, "total_size": n * 70_000, "components": comps},
                           "stats": {"files": n, "chunks": n * 2, "chunks_new": self.rng.randrange(n), "seconds": 12.5,
                                     "bytes_uploaded": self.rng.randrange(10 ** 9), "skipped": 0}}
            try:
                s.post(f"{self.url}/api/jobs/{jid}/backup_done", json=payload, timeout=30)
            except requests.RequestException:
                pass
            msg = "Sao lưu v2 xong: 12.345 file, mẩu mới 87/24.690, gửi 12,3 MB, 14,2 giây"
        elif jt == "restore":
            msg = "Khôi phục v2 xong: ghi 12, giữ nguyên 3.400, xoá 0"
        elif jt == "verify":
            msg = "Khôi phục thử snapshot 3fa9c2e1b7d0 (2026-12-19T02:00): 20/20 file khớp SHA-256, 48,1 MB, 3,2 giây"
        elif jt == "check":
            msg = "Kiểm tra kho nhanh: 142 pack, 98.112 mẩu, 311 snapshot - toàn vẹn"
        elif jt == "net_capture":
            st = {"components": ["ipv4"], "adapters": [{"name": "Ethernet0", "ipv4": {"ip": "10.0.0.2"}}]}
            try:
                s.post(f"{self.url}/api/jobs/{jid}/net_profile", json={"state": st}, timeout=30)
            except requests.RequestException:
                pass
            msg = "Đã lưu profile: 1 card mạng (Ethernet0)"
        self._upd(s, jid, status="completed", progress=100, message=msg, completed=True)
        self.jobs_done += 1

    def run(self):
        s = requests.Session()
        s.headers.update(self.headers)
        while not self.stop.is_set():
            try:
                r = s.get(f"{self.url}/api/jobs/poll", params={"wait": 5, "rpc": 1}, timeout=40)
            except requests.RequestException:
                self.stop.wait(1)
                continue
            if r.status_code == 503:
                self.stop.wait(float(r.headers.get("Retry-After", "2")))
                continue
            if not r.ok:
                self.stop.wait(3)
                continue
            d = r.json()
            if d.get("call"):
                threading.Thread(target=self.answer, args=(d["call"],), daemon=True).start()
            if d.get("job"):
                self.do_job(s, d["job"])


# --- server that trong tien trinh, du lieu trong thu muc tam

class Lab:
    def __init__(self, tmp=None):
        from shared import config
        self.tmp = tmp or tempfile.mkdtemp(prefix="bks_uilab_")
        work = os.path.join(self.tmp, "work")
        for name, path in {"WORK_DIR": work, "BACKUP_TEMP_DIR": os.path.join(work, "backup_temp"),
                           "RESTORE_TEMP_DIR": os.path.join(work, "restore_temp"),
                           "SNAPSHOTS_DIR": os.path.join(work, "snapshots"), "LOGS_DIR": os.path.join(work, "logs"),
                           "SQL_BACKUP_TEMP": os.path.join(work, "sql"), "INSTANCE_DIR": os.path.join(self.tmp, "instance"),
                           "STORAGE_DIR": os.path.join(self.tmp, "storage"), "DB_PATH": os.path.join(self.tmp, "lab.db"),
                           "AGENT_CONFIG_FILE": os.path.join(self.tmp, "agent_config.txt")}.items():
            setattr(config, name, path)
        config.AGENT_IDENTITY_FILE = None
        config.SECRET_KEY = "ui-lab-secret"
        config.ADMIN_PASSWORD = "admin-pass-123"
        config.AGENT_TOKEN = ""
        config.KHO_URL = "http://127.0.0.1:9"  # khong co kho that: trang Kho bao khong toi duoc (trang thai loi)
        config.KHO_DIR = ""
        from server import cloud, notify
        notify.telegram = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("ui lab: khong gui Telegram"))
        cloud._client = lambda *a, **k: (_ for _ in ()).throw(cloud.CloudError("ui lab: khong co cloud"))
        from server import monitor
        monitor.kho_stats(force=True)  # so lieu kho san nhu server da chay mot luc: anh chup khong ket "Dang kiem tra"
        logging.getLogger("werkzeug").setLevel(logging.ERROR)  # khong in tung yeu cau
        from werkzeug.serving import make_server
        from server.server import create_app
        from shared import database
        self.app = create_app()
        self.srv = make_server("127.0.0.1", 0, self.app, threaded=True)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.port}"
        config.SERVER_URL = self.url
        self.admin = database.get_user_by_username("admin")
        self.agents = []

    def close(self):
        for a in self.agents:
            a.stop.set()
        self.srv.shutdown()

    def code(self, uses):
        from shared import database
        return database.create_enroll_token(self.admin["id"], 24, uses, "ui-lab", "admin")[1]

    def add_agents(self, n_live, n_offline=0, n_disabled=0, seed=1, **kw):
        from shared import database
        code = self.code(n_live + n_offline + n_disabled)
        hosts = [VN_HOSTS[i % len(VN_HOSTS)] + ("" if i < len(VN_HOSTS) else f"-{i:03d}")
                 for i in range(n_live + n_offline + n_disabled)]
        made = []
        for i, h in enumerate(hosts):
            a = FakeAgent(self.url, code, h, seed * 1000 + i, **kw).enroll()
            made.append(a)
        live, rest = made[:n_live], made[n_live:]
        old = (datetime.now().astimezone() - timedelta(days=3)).isoformat(timespec="seconds")
        with database.get_db() as c:
            for a in rest:
                c.execute("UPDATE agents SET last_seen=? WHERE id=?", (old, a.aid))
        for a in rest[n_offline:]:
            database.update_agent(a.aid, disabled=True)
        if made:
            database.update_agent(made[0].aid, display_name="Máy kế toán trưởng (tầng 3, phòng 302)")
        for a in live:
            a.start()
        self.agents += live
        return made

    def seed(self, rng, n_backups, n_jobs, n_events, agents, schedules=8, profiles=4, routers=2, users=3, tokens=6):
        """Du lieu lich su ghi thang vao CSDL (nhanh): ban sao luu, tac vu moi trang thai, su kien, lich..."""
        from server import netstore, scheduler
        from shared import database
        uid = self.admin["id"]
        now = datetime.now().astimezone()
        hosts = {a.aid: a.host for a in agents}
        agent_ids = list(hosts)
        with database.get_db() as c:
            for i in range(n_backups):
                aid = rng.choice(agent_ids) if agent_ids else None
                t = (now - timedelta(minutes=rng.randrange(60 * 24 * 60))).isoformat(timespec="seconds")
                kind = rng.random()
                if kind < 0.6:
                    fn = "v2-" + "%064x" % rng.getrandbits(256)
                    total = rng.randrange(10 ** 11)  # engine v2 that bao ca "bytes" (du lieu goc) trong stats
                    stats = {"engine": "v2", "files": rng.randrange(1, 90_000), "bytes": total,
                             "bytes_uploaded": rng.randrange(10 ** 9)}
                    ss = {"total_files": stats["files"], "total_size": total,
                          "components": rng.choice([["files"], ["files", "ipv4", "firewall"], ["ipv4", "routes"]])}
                elif kind < 0.9:
                    fn = f"copy_20261{rng.randrange(10)}01_020000_{100000 + i}"
                    stats = {"engine": "copy", "files": rng.randrange(1, 5000)}
                    ss = {"components": ["files"], "total_files": stats["files"], "total_size": rng.randrange(10 ** 10),
                          "copy": {"dest": rng.choice(["E:\\Backup", "\\\\NAS-01\\sao-luu\\Kế toán", "D:\\Bản sao"]),
                                   "mode": rng.choice(["replace", "new"]),
                                   "items": [{"source": "D:\\" + rng.choice(FOLDERS), "kind": "dir", "files": 12,
                                              "bytes": 1234, "replaced": True, "target": "E:\\Backup\\x"}],
                                   "skipped": rng.choice([0, 0, 3])}}
                else:
                    fn = f"backup_{i:06d}_{rng.randrange(10 ** 6)}.bkup"
                    stats, ss = {}, {"components": ["files"], "total_files": 10}
                status = rng.choice(["completed"] * 9 + ["failed"])
                c.execute("INSERT INTO backups (user_id, filename, size, backup_type, paths, snapshot_summary, status, "
                          "created_at, stats, host, agent_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (uid, fn, rng.randrange(10 ** 10), rng.choice(["full", "selected"]),
                           json.dumps(["D:\\Data", "C:\\Users\\Public\\Kế toán"][:rng.randrange(1, 3)], ensure_ascii=False),
                           json.dumps(ss, ensure_ascii=False), status, t, json.dumps(stats),
                           hosts.get(aid) or rng.choice(VN_HOSTS), aid))
            types = ["backup"] * 6 + ["restore", "verify", "check", "net_capture", "net_apply", "router_backup"]
            for i in range(n_jobs):
                aid = rng.choice(agent_ids) if agent_ids else None
                st = rng.choice(["completed"] * 6 + ["failed"] * 2 + ["cancelled"])
                t0 = now - timedelta(minutes=rng.randrange(60 * 24 * 30))
                jt = rng.choice(types)
                params = {"backup": {"components": ["files"], "paths": ["D:\\Data"], "dest": "E:\\Backup",
                                     "copy_mode": "replace"},
                          "restore": {"filename": "v2-" + "0" * 64, "target_dir": None},
                          "verify": {"sample": 20}, "check": {"full": rng.random() < 0.3},
                          "net_capture": {"name": "Văn phòng tầng 2", "components": ["ipv4"]},
                          "net_apply": {"profile_id": 1, "profile_name": "Văn phòng tầng 1", "dry_run": True},
                          "router_backup": {"router_id": 1, "router_name": "MikroTik chi nhánh 1"}}[jt]
                msg = rng.choice(ERRORS) if st == "failed" else ("Đã huỷ" if st == "cancelled" else
                                                                  "Sao lưu xong: Chép 1.204 file (5,3 GB) vào E:\\Backup")
                c.execute("INSERT INTO jobs (user_id, job_type, params, status, progress, message, created_at, "
                          "started_at, completed_at, updated_at, agent_id, claimed_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                          (uid, jt, json.dumps(params, ensure_ascii=False), st, 100 if st == "completed" else 40, msg,
                           t0.isoformat(timespec="seconds"), t0.isoformat(timespec="seconds"),
                           (t0 + timedelta(seconds=rng.randrange(5, 4000))).isoformat(timespec="seconds"),
                           t0.isoformat(timespec="seconds"), aid, aid))
            for i in range(n_events):
                lvl = rng.choice(["info", "ok", "ok", "warn", "err"])
                title = rng.choice(["Sao lưu xong trên KETOAN-01", "Sao lưu THẤT BẠI trên SRV-FILE",
                                    "RPO trễ: GIAMDOC chưa có bản sao lưu mới trong 26 giờ",
                                    "CỔNG CHẶN BẤT THƯỜNG: 312 file đổi cùng lúc trên KETOAN-01 (nghi ransomware)",
                                    "Máy NHANSU-PC đã đăng ký", "Đẩy cloud xong: 12 pack mới (1,2 GB)"])
                t = (now - timedelta(minutes=rng.randrange(60 * 24 * 30))).isoformat(timespec="seconds")
                ack = rng.choice([None, None, "binh_thuong", "su_co"]) if lvl in ("warn", "err") else None
                c.execute("INSERT INTO events (user_id, level, kind, title, message, created_at, ack, ack_by, ack_at) "
                          "VALUES (?,?,?,?,?,?,?,?,?)",
                          (uid, lvl, rng.choice(["backup", "rpo", "anomaly", "agent", "cloud"]), title,
                           rng.choice(["", "Chi tiết: " + rng.choice(ERRORS)]), t, ack, "admin" if ack else None,
                           t if ack else None))
        for i in range(schedules):
            sid = scheduler.create_schedule(uid, rng.choice(["Sao lưu tối hằng ngày", "Kế toán mỗi 4 giờ",
                                                             "Khôi phục thử hằng tuần", "Cấu hình mạng chủ nhật"]) + f" #{i + 1}",
                                            rng.choice(["daily", "interval", "weekly"]), rng.choice([1, 4, 24]),
                                            rng.choice(["02:00", "23:30", "12:15"]), rng.randrange(7),
                                            ["D:\\Data", "C:\\Users\\Public\\Kế toán"], ["files"],
                                            options={"dest": "E:\\Backup", "copy_mode": "replace"},
                                            agent_id=rng.choice(agent_ids) if agent_ids and rng.random() < 0.7 else None)
            if rng.random() < 0.3:
                scheduler.toggle_schedule(sid)
        state = {"components": ["ipv4", "routes"], "adapters": [{"name": "Ethernet0", "ipv4": {"ip": "10.0.0.2"}}]}
        for i in range(profiles):
            netstore.save_profile(uid, f"Văn phòng tầng {i + 1}", state, rng.choice(["manual", "capture"]),
                                  "Cấu hình IP tĩnh + route tới chi nhánh", host=rng.choice(VN_HOSTS))
        for i in range(routers):
            rid = netstore.create_router(uid, {"name": f"MikroTik chi nhánh {i + 1}", "host": f"192.168.{88 + i}.1",
                                               "port": 22, "username": "admin", "password": "x"},
                                         self.app.config["SECRET_KEY"])
            for k in range(3):
                netstore.save_router_backup(uid, rid, {"rsc": "/system identity set name=R1\n" * (k + 1),
                                                       "info": {"identity": f"R{i + 1}", "version": "7.16.2"}})
        for i in range(users):
            database.create_user(f"nhanvien{i + 1}", "nhanvien-pass-123", "user")
        for i in range(tokens):
            t, _code = database.create_enroll_token(uid, rng.choice([1, 24, 168]), rng.choice([1, 5, 50]),
                                                    rng.choice([None, "Cài hàng loạt phòng kế toán"]), "admin")
            if rng.random() < 0.3:
                database.revoke_enroll_token(t["id"])


# --- app quan tri offscreen

def qt_app(theme_name="light"):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setOrganizationName("BackupSystemUiLab")
    app.setApplicationName("Backup Console UI Lab")
    app.setQuitOnLastWindowClosed(False)
    from desktop import icons, theme
    theme.apply(app, theme_name)
    icons.clear_cache()
    return app


def pump(seconds, cond=None):
    from PySide6.QtWidgets import QApplication
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        if cond is not None and cond():
            return True
        time.sleep(0.01)
    return cond() if cond is not None else True


def settle(page, seconds=6.0):
    """Cho trang tai xong (khong con yeu cau dang chay) roi them chut cho bang ve lai."""
    pump(0.3)
    pump(seconds, lambda: not getattr(page, "_inflight", set()))
    pump(0.6)


def open_window(url, size):
    from desktop.api import Api
    from desktop.mainwindow import MainWindow
    api = Api(url)
    api.login("admin", "admin-pass-123")
    w = MainWindow(api)
    w._replacing = True
    w.resize(*size)
    w.show()
    pump(1.0)
    return w


def shot(widget, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    widget.grab().save(path)
    return path


def close_window(w):
    from PySide6.QtCore import QThreadPool, QTimer
    from PySide6.QtWidgets import QApplication
    for t in w.findChildren(QTimer):
        t.stop()
    w.close()
    QThreadPool.globalInstance().waitForDone(15000)
    QApplication.processEvents()
    w.deleteLater()
    QApplication.processEvents()


PAGES = ["overview", "agents", "jobs", "events", "backup", "backups", "schedules", "kho", "cloud", "network", "settings"]


def screen_config(spec, dpr=1.0):
    """Man hinh offscreen gia lap: kich thuoc LOGIC vung lam viec (da tru thanh tac vu) + ti le DPI. Vd laptop
    1920x1080 dat 150%: 1280x672 dpr 1.5. Phai goi truoc khi tao QApplication."""
    w, h = (int(x) for x in spec.lower().split("x"))
    cfg = os.path.join(tempfile.gettempdir(), f"bks_qpa_{w}x{h}_{dpr}.json")
    with open(cfg, "w", encoding="utf-8") as f:
        json.dump({"screens": [{"name": "Lab", "x": 0, "y": 0, "width": w, "height": h, "logicalDpi": 96,
                                "dpr": dpr}]}, f)
    # tham so nen tang tach bang ':' -> duong dan khong duoc co "C:"
    os.environ["QT_QPA_PLATFORM"] = "offscreen:configfile=" + os.path.splitdrive(cfg)[1].replace(os.sep, "/")
    return w, h


def settle_overview(w, seconds=8.0):
    pump(seconds, lambda: w.overview is not None and not getattr(w, "_polling", False))
    pump(0.6)


def dialog_shots(w, out, tag):
    """Mo tung hop thoai (khong modal) voi du lieu that cua trang, chup roi dong."""
    from desktop import fmt
    from desktop.browse import BrowseDialog
    from desktop.login import LoginDialog
    from desktop.pages.agents import AddMachineDialog, SysinfoDialog
    from desktop.pages.backups import RestoreDialog
    from desktop.pages.network import ApplyDialog, CaptureDialog, RouterDialog
    from desktop.pages.schedules import ScheduleDialog
    from desktop.pages.settings import UserDialog
    from desktop.picker import RemoteFolderDialog
    shots = []

    def page(key):
        w.navigate(key)
        settle(w.pages[key])
        return w.pages[key]

    def take(name, make, wait=2.5):
        try:
            dlg = make()
        except Exception as e:  # noqa: BLE001
            print(f"!! {name}: {type(e).__name__}: {e}", flush=True)
            return
        if dlg is None:
            print(f"-- {name}: khong co du lieu de mo", flush=True)
            return
        dlg.show()
        pump(wait)
        shots.append(shot(dlg, os.path.join(out, f"{tag}_dlg_{name}.png")))
        print(shots[-1], f"{dlg.width()}x{dlg.height()}", flush=True)
        dlg.reject()
        dlg.deleteLater()
        pump(0.2)

    ag = page("agents")
    live = [a for a in ag.agents if a.get("connected")] or ag.agents
    take("add_machine", lambda: AddMachineDialog(ag, ag.api, [a["id"] for a in ag.agents]))
    if live:
        take("sysinfo", lambda: SysinfoDialog(ag, ag.api, live[0]), 3.0)
        take("folder_picker", lambda: RemoteFolderDialog(ag, ag.api, live[0]["id"], live[0]["name"], "Duyệt thư mục",
                                                          allow_files=True), 3.0)
        take("folder_picker_big", lambda: RemoteFolderDialog(ag, ag.api, live[0]["id"], live[0]["name"],
                                                              "Chọn thư mục nguồn", "D:\\Dữ liệu công ty\\Chứng từ",
                                                              allow_files=True), 3.0)
    bk = page("backups")
    done = [b for b in bk.items if b.get("status") == "completed"]
    v2 = [b for b in done if b.get("kind") == "v2"]
    cp = [b for b in done if b.get("kind") == "copy"]
    take("restore_v2", lambda: RestoreDialog(bk, bk.api, v2[0], bk.agents, False) if v2 else None)
    take("restore_copy", lambda: RestoreDialog(bk, bk.api, cp[0], bk.agents, False) if cp else None)
    take("browse_v2", lambda: BrowseDialog(bk, bk.api, v2[0], bk.agents) if v2 else None, 4.0)
    sc = page("schedules")
    take("schedule", lambda: ScheduleDialog(sc, sc.api, sc.agents))
    nw = page("network")
    take("net_capture", lambda: CaptureDialog(nw, nw.api, nw.agents, nw.comps or fmt.COMPONENTS))
    take("net_apply", lambda: ApplyDialog(nw, nw.api, nw.agents, nw.profiles[0]) if nw.profiles else None)
    take("router", lambda: RouterDialog(nw, nw.api))
    st = page("settings")
    take("user", lambda: UserDialog(st, st.api))
    take("login", lambda: LoginDialog(None, message="Phiên đăng nhập đã hết hạn - đăng nhập lại để tiếp tục.",
                                      server=w.api.base, username="admin"))
    return shots


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--scenario", default="typical", choices=["empty", "typical", "heavy"])
    ap.add_argument("--screen", default="1366x720", help="vung lam viec LOGIC cua man hinh (da tru thanh tac vu)")
    ap.add_argument("--dpr", type=float, default=1.0)
    ap.add_argument("--size", default="", help="kich thuoc cua so; bo trong = phong to vua man hinh")
    ap.add_argument("--theme", default="light")
    ap.add_argument("--pages", default=",".join(PAGES))
    ap.add_argument("--dialogs", action="store_true")
    ap.add_argument("--down", action="store_true", help="tat server sau khi mo app: chup trang thai mat ket noi")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args(argv)
    sw, sh = screen_config(args.screen, args.dpr)
    size = tuple(int(x) for x in args.size.lower().split("x")) if args.size else (sw, sh)
    rng = random.Random(args.seed)
    lab = Lab()
    try:
        if args.scenario == "typical":
            made = lab.add_agents(6, n_offline=2, n_disabled=1, seed=args.seed)
            lab.seed(rng, 180, 220, 90, made)
        elif args.scenario == "heavy":
            made = lab.add_agents(40, n_offline=250, n_disabled=10, seed=args.seed)
            lab.seed(rng, 5000, 3000, 2000, made, schedules=40, profiles=25, routers=8, users=30, tokens=60)
        qt_app(args.theme)
        w = open_window(lab.url, size)
        print(f"window {w.width()}x{w.height()} (min {w.minimumWidth()}x{w.minimumHeight()}), "
              f"screen {sw}x{sh} dpr {args.dpr}", flush=True)
        tag = f"{args.scenario}_{args.theme}_{sw}x{sh}" + (f"@{int(args.dpr * 100)}" if args.dpr != 1 else "")
        for key in [k for k in args.pages.split(",") if k]:
            w.navigate(key)
            settle(w.pages[key])
            if key == "overview":
                settle_overview(w)
            print(shot(w, os.path.join(args.out, f"{tag}_{key}.png")), flush=True)
        if args.dialogs:
            dialog_shots(w, args.out, tag)
        if args.down:
            lab.srv.shutdown()
            w.navigate("overview")
            pump(14)
            print(shot(w, os.path.join(args.out, f"{tag}_down_overview.png")), flush=True)
            w.navigate("agents")
            pump(6)
            print(shot(w, os.path.join(args.out, f"{tag}_down_agents.png")), flush=True)
        close_window(w)
    finally:
        try:
            lab.close()
        except Exception:  # noqa: BLE001
            pass
        import shutil
        shutil.rmtree(lab.tmp, ignore_errors=True)  # CSDL + thu muc lam viec tam cua lan chay nay


if __name__ == "__main__":
    main()
