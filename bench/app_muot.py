"""
Do do MUOT cua app quan tri (Backup Console) voi du lieu co doanh nghiep.

Tao CSDL tam: N may, M ban sao luu + M tac vu + su kien; chay server o tien trinh rieng (nhu trien khai that) va mot
tien trinh ghi them 3 ban sao luu / 2 giay; mo app (offscreen) roi do "dung hinh" = khoang lon nhat giua 2 nhip
QTimer 5 ms (luong giao dien bi chan bao lau) khi: chuyen trang, lam moi dinh ky co du lieu moi, bam "Tai them",
loc theo may. Kem thoi gian cua tung lan ve bang (Table.fill) cham nhat.

  python bench/app_muot.py --machines 300 --backups 5000
Muc tieu: moi lan dung hinh < 150 ms (nguoi dung khong thay giat).
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
PW = "admin-pass-app-muot"


def add_backup(database, uid, ids, j):
    aid = ids[j % len(ids)]
    jid = database.create_job(uid, "backup", {"components": ["files"], "paths": [f"D:\\Data\\{j}"]}, agent_id=aid)
    database.update_job(jid, status="completed" if j % 9 else "failed", claimed_by=aid, progress=100)
    bid = database.create_backup_record(uid, "v2-" + uuid.uuid4().hex * 2, [f"D:\\Data\\{j}"], "selected")
    database.update_backup(bid, status="completed", size=1000 + j, host=f"PC-{j % len(ids):04}", agent_id=aid,
                           stats=json.dumps({"engine": "v2", "files": 3, "bytes": 10}),
                           snapshot_summary=json.dumps({"components": ["files"], "total_files": 3}))
    if j % 4 == 0:
        database.add_event("backup", f"Sao lưu #{j}", "", "warn" if j % 8 else "ok", uid)


def writer(start):
    """Tien trinh rieng: 3 ban sao luu moi moi 2 giay (nhu cac may dang sao luu)."""
    from shared import database
    uid = database.get_user_by_username("admin")["id"]
    ids = [a["id"] for a in database.list_agents(uid)]
    j = start
    while True:
        time.sleep(2)
        for _ in range(3):
            add_backup(database, uid, ids, j)
            j += 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--machines", type=int, default=300)
    ap.add_argument("--backups", type=int, default=5000)
    ap.add_argument("--writer", type=int, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.writer is not None:
        return writer(a.writer)

    work = tempfile.mkdtemp(prefix="app_muot_")
    for k in list(os.environ):
        if k.startswith("BACKUP_"):
            del os.environ[k]
    os.environ.update({"BACKUP_DB": os.path.join(work, "server.db"), "BACKUP_INSTANCE_DIR": os.path.join(work, "i"),
                       "BACKUP_WORK_DIR": os.path.join(work, "w"), "BACKUP_STORAGE_DIR": os.path.join(work, "st"),
                       "BACKUP_ADMIN_PASSWORD": PW, "BACKUP_SECRET_KEY": "app-muot"})
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from shared import database
    from server.server import create_app
    create_app()  # tao CSDL + tai khoan admin
    uid = database.get_user_by_username("admin")["id"]
    t0 = time.time()
    ids = [database.enroll_agent(uid, str(uuid.uuid4()), f"PC-{i:04}")[0] for i in range(a.machines)]
    for j in range(a.backups):
        add_backup(database, uid, ids, j)
    print(f"du lieu: {a.machines} may, {a.backups} ban sao luu + tac vu ({time.time() - t0:.0f} giay)")

    so = socket.socket()
    so.bind(("127.0.0.1", 0))
    port = so.getsockname()[1]
    so.close()
    procs = [subprocess.Popen([sys.executable, "-B", "-m", "server", "--port", str(port)], cwd=ROOT, env=dict(os.environ),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
    url = f"http://127.0.0.1:{port}"
    import requests
    for _ in range(150):
        try:
            requests.get(url + "/api/ui/me", timeout=1)
            break
        except requests.RequestException:
            time.sleep(0.2)
    try:
        run_app(url, ids, a, procs)
    finally:
        for p in procs:
            p.kill()


def run_app(url, ids, a, procs):
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication
    qapp = QApplication(["app_muot"])
    qapp.setOrganizationName("BackupSystemBench")
    qapp.setApplicationName("Backup Console Bench")
    qapp.setQuitOnLastWindowClosed(False)
    from desktop import theme, widgets
    from desktop.api import Api
    from desktop.mainwindow import MainWindow
    theme.apply(qapp, "light")

    fills = []
    orig = widgets.Table.fill

    def timed_fill(self, rows):
        t = time.perf_counter()
        n = orig(self, rows)
        fills.append((time.perf_counter() - t, len(rows), n, self.horizontalHeaderItem(1).text()))
        return n
    widgets.Table.fill = timed_fill
    ticks = []
    hb = QTimer()
    hb.timeout.connect(lambda: ticks.append(time.perf_counter()))
    hb.start(5)

    def wait(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def freeze(start):
        ts = [t for t in ticks if t >= start]
        return max((b - x for x, b in zip(ts, ts[1:])), default=0) * 1000

    api = Api(url)
    api.login("admin", PW)
    win = MainWindow(api)
    win._replacing = True
    win.resize(1440, 900)
    win.show()
    wait(3000)
    out = {}
    print(f"\n{'':44}{'dung hinh':>10}  so dong")
    for key in ("overview", "agents", "backups", "jobs", "events"):
        s = time.perf_counter()
        win.navigate(key)
        wait(4000)
        pg = win.pages[key]
        tb = getattr(pg, "table", None) or getattr(pg, "machines", None)
        out[f"mo trang {key}"] = freeze(s)
        print(f"mo trang {key:35}{out[f'mo trang {key}']:8.0f} ms  {tb.rowCount() if tb else '-'}")

    win.navigate("backups")
    wait(2000)
    procs.append(subprocess.Popen([sys.executable, "-B", os.path.abspath(__file__), "--writer", str(a.backups)],
                                  cwd=ROOT, env=dict(os.environ)))
    pg = win.pages["backups"]
    s = time.perf_counter()
    wait(35000)
    out["ban sao luu: lam moi khi co ban moi"] = freeze(s)
    print(f"{'ban sao luu: lam moi khi co ban moi (35 s)':44}{freeze(s):8.0f} ms  {pg.table.rowCount()}"
          f"  ({pg.count.text()})")
    win.navigate("jobs")
    s = time.perf_counter()
    wait(15000)
    out["tac vu: lam moi khi co viec moi"] = freeze(s)
    print(f"{'tac vu: lam moi khi co viec moi (15 s)':44}{freeze(s):8.0f} ms  {win.pages['jobs'].table.rowCount()}")
    procs.pop().kill()
    win.navigate("backups")
    wait(3000)
    s = time.perf_counter()
    pg._load_more()
    wait(5000)
    out["ban sao luu: tai them 500"] = freeze(s)
    print(f"{'ban sao luu: tai them 500':44}{freeze(s):8.0f} ms  {pg.table.rowCount()}  ({pg.count.text()})")
    s = time.perf_counter()
    pg.f_agent.setCurrentIndex(pg.f_agent.findData(ids[7]))
    wait(3000)
    out["ban sao luu: loc 1 may"] = freeze(s)
    print(f"{'ban sao luu: loc 1 may':44}{freeze(s):8.0f} ms  {pg.table.rowCount()}  ({pg.count.text()})")
    slow = sorted(fills, reverse=True)[:5]
    print("\nve bang cham nhat (ms, so dong, dong ve lai, cot 2):",
          [(round(x * 1000), r, n, h) for x, r, n, h in slow])
    worst = max(out.values())
    print(f"\nDUNG HINH LON NHAT: {worst:.0f} ms -> {'DAT' if worst < 150 else 'CHUA DAT'} (muc tieu < 150 ms)")
    win.close()


if __name__ == "__main__":
    main()
