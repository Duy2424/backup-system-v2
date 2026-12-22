"""Mang chap chon, may ban, file dang khoa, o dia loi: viec phai chay tiep hoac bao loi ro - khong treo, khong bao nham."""
import ctypes
import json
import os
import socket
import threading
import time
from datetime import datetime, timedelta

import pytest
import requests

from agent import backup_logic, file_copy
from core.errors import CoreError, RepoError
from core.ratelimit import RateLimiter, Schedule
from core.repo_http import HttpRepo
from core.repo_local import LocalRepo
from shared import config, database
from shared.snapshot import long_path
from tests.agent_helpers import agent_api, agent_user, enroll
from tests.core_helpers import PASSWORD, file_hashes, new_repo, reopen, write

windows_only = pytest.mark.skipif(os.name != "nt", reason="khoa file kieu Windows")


def poll(env, h, wait=0, **params):
    return requests.get(f"{env.url}/api/jobs/poll", params={"wait": wait, **params}, headers=h, timeout=40).json()


# --- job khong duoc treo "dang chay" mai khi mang rot

def test_job_lost_on_the_way_to_the_agent_is_delivered_again(env):
    """Server giao viec nhung cau tra loi khong toi noi (rot Wi-Fi dung luc do). Agent van song va hoi viec tiep: phai
    nhan lai viec do. Truoc day job "dang chay" mai mai va chan luon moi lan sau cua lich."""
    h, aid = enroll(env.url, env.admin, "pc")
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]}, agent_id=aid)
    assert poll(env, h)["job"]["id"] == jid  # cau tra loi nay coi nhu bi mat
    again = poll(env, h)
    assert again["job"] and again["job"]["id"] == jid, again
    requests.post(f"{env.url}/api/jobs/{jid}/update", json={"progress": 5, "message": "đang chạy"}, headers=h, timeout=10)
    assert poll(env, h)["job"] is None  # agent da bat dau lam: khong giao lai lan nua
    assert database.get_job(jid)["status"] == "running"


def test_job_lost_on_the_way_and_then_cancelled_does_not_hang(env):
    h, aid = enroll(env.url, env.admin, "pc")
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]}, agent_id=aid)
    assert poll(env, h)["job"]["id"] == jid
    database.cancel_job(jid)
    assert poll(env, h)["job"] is None
    assert database.get_job(jid)["status"] == "cancelled"


def test_malformed_report_still_counts_as_contact(env):
    """Bao cao dau tien bi hong giua duong (400): may van dang lam viec do, khong duoc giao lai cho no lan nua."""
    h, aid = enroll(env.url, env.admin, "pc")
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]}, agent_id=aid)
    assert poll(env, h)["job"]["id"] == jid
    r = requests.post(f"{env.url}/api/jobs/{jid}/update", json={"progress": "hỏng"}, headers=h, timeout=10)
    assert r.status_code == 400
    assert poll(env, h)["job"] is None and database.get_job(jid)["status"] == "running"


def _last_event(env):
    return database.list_events(env.admin["id"], 1)[0]


def test_restart_in_the_middle_of_a_job_is_announced(env):
    """May khoi dong lai giua luc sao luu: ban sao luu do hong ma truoc day khong co canh bao nao."""
    h, aid = enroll(env.url, env.admin, "PC-KETOAN")

    def start():
        jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]}, agent_id=aid)
        assert poll(env, h)["job"]["id"] == jid
        requests.post(f"{env.url}/api/jobs/{jid}/update", json={"progress": 5, "message": "x"}, headers=h, timeout=10)
        return jid
    jid = start()
    assert poll(env, h, startup=1)["job"] is None
    assert database.get_job(jid)["status"] == "failed"
    ev = _last_event(env)
    assert ev["title"] == "Sao lưu THẤT BẠI · PC-KETOAN" and "khởi động lại" in ev["message"]
    jid = start()
    database.cancel_job(jid)  # nguoi dung da bam huy truoc do: coi nhu huy xong, khong phai su co
    assert poll(env, h, startup=1)["job"] is None
    assert database.get_job(jid)["status"] == "cancelled" and _last_event(env)["id"] == ev["id"]


def test_lost_contact_alert_names_the_machine(env):
    """Nhieu may: canh bao "Sao lưu THẤT BẠI" khong ten may thi khong biet phai di xem may nao."""
    from server import scheduler
    h, aid = enroll(env.url, env.admin, "PC-KETOAN")
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]}, agent_id=aid)
    assert poll(env, h)["job"]["id"] == jid
    old = (datetime.now().astimezone() - timedelta(hours=1)).isoformat()
    with database.get_db() as c:
        c.execute("UPDATE jobs SET updated_at=?, message='đang chép' WHERE id=?", (old, jid))
        c.execute("UPDATE agents SET last_seen=? WHERE id=?", (old, aid))
    assert scheduler.fail_stale() == [jid]
    assert _last_event(env)["title"] == "Sao lưu THẤT BẠI · PC-KETOAN"


@pytest.mark.parametrize("method, answer", [
    ("fs.quick", None), ("fs.quick", {"quick_picks": [5]}), ("fs.list", {"folders": {}}), ("fs.list", {"error": 5}),
    ("fs.list", {"folders": [{"name": "a"}]}), ("v2.ls", {"entries": [{"name": "a", "path": 5}]}),
    ("v2.ls", {"total": 10 ** 400}), ("sysinfo", []), ("sysinfo", {"ips": [None]}), ("sysinfo", {"disks": [{"total": 5}]})])
def test_malformed_answer_from_a_machine_is_a_clear_error(method, answer):
    """Agent loi / khac phien ban tra loi sai khung: app phai nhan thong bao loi, khong nhan du lieu lam hong hop thoai."""
    from server.agenthub import AgentHub
    hub = AgentHub()
    t = threading.Thread(target=lambda: hub.deliver(7, hub.next_call(7, wait=5).id, answer))
    t.start()
    time.sleep(0.05)
    with pytest.raises(RuntimeError, match="không đúng định dạng"):
        hub.call(7, method, timeout=3)
    t.join(5)


def test_abandoned_control_poll_does_not_swallow_the_next_request(env):
    """Kenh dieu khien (duyet thu muc) cung vay: yeu cau phai toi long-poll moi nhat, khong vao ket noi da chet."""
    from server.agenthub import AgentHub
    hub, got = AgentHub(), {}

    def hold(name):
        c = hub.next_call(7, wait=1.5)
        got[name] = c
        if c:
            hub.deliver(7, c.id, {"ok": name})
    threads = []
    for name in ("cũ", "mới"):
        threads.append(threading.Thread(target=hold, args=(name,)))
        threads[-1].start()
        time.sleep(0.1)
    assert hub.call(7, "ping", timeout=3) == {"ok": "mới"}
    for t in threads:
        t.join(5)
    assert got["cũ"] is None


def test_abandoned_long_poll_does_not_swallow_the_next_job(env):
    """Agent rot mang giua long-poll roi hoi lai ngay: server van giu long-poll cu (khong biet dau kia da mat). Viec moi
    phai toi long-poll MOI, khong duoc giao cho ket noi chet."""
    h, aid = enroll(env.url, env.admin, "pc")
    host, port = env.url.split("//")[1].split(":")
    for _ in range(3):
        s = socket.create_connection((host, int(port)))
        s.sendall(("GET /api/jobs/poll?wait=8 HTTP/1.1\r\nHost: x\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items())
                   + "\r\n").encode())
        time.sleep(0.2)
        s.close()
        got = []
        t = threading.Thread(target=lambda: got.append(poll(env, h, wait=6)))
        t.start()
        time.sleep(0.4)
        jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]}, agent_id=aid)
        t.join(15)
        assert got and got[0]["job"] and got[0]["job"]["id"] == jid, got
        requests.post(f"{env.url}/api/jobs/{jid}/update", json={"status": "completed", "completed": True}, headers=h,
                      timeout=10)


def test_final_result_is_sent_again_after_a_long_outage(env, monkeypatch):
    """Mat mang lau hon thoi gian gui lai (1,5 phut) dung luc job xong: co mang lai thi phai bao ket qua that."""
    import agent.agent as A
    api = agent_api(env)
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]})
    job = api.poll()
    assert job["id"] == jid
    monkeypatch.setattr(A, "RETRY_WAITS", (0, 0))
    monkeypatch.setitem(A.HANDLERS, "backup", lambda api, job: "Sao lưu xong: 3 file")
    real = api.s.post

    def dead(*a, **k):
        raise requests.ConnectionError("mat mang")
    monkeypatch.setattr(api.s, "post", dead)
    A.run_job(api, job)
    assert database.get_job(jid)["status"] == "running"
    monkeypatch.setattr(api.s, "post", real)  # co mang lai
    assert api.poll() is None
    j = database.get_job(jid)
    assert (j["status"], j["message"]) == ("completed", "Sao lưu xong: 3 file")


def test_finished_job_is_not_changed_by_a_late_progress_report(env, monkeypatch):
    """Bao tien do bi cham (server ban) toi SAU bao cao cuoi: khong duoc ghi de tien do / thong bao cua job da xong."""
    from server.routes import agent_api as AA
    h, aid = enroll(env.url, env.admin, "pc")
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]}, agent_id=aid)
    poll(env, h)
    real = AA._agent_job

    def slow(job_id):
        j = real(job_id)  # doc "running", roi bao cao cuoi chen vao truoc khi ghi
        database.update_job(job_id, status="completed", progress=100, message="xong", completed_at=database.now_iso())
        return j
    monkeypatch.setattr(AA, "_agent_job", slow)
    requests.post(f"{env.url}/api/jobs/{jid}/update", json={"progress": 40, "message": "đang chép"}, headers=h, timeout=10)
    j = database.get_job(jid)
    assert (j["status"], j["progress"], j["message"]) == ("completed", 100, "xong")


def test_job_marked_lost_is_corrected_when_the_machine_comes_back(env):
    """May mat mang > 15 phut khi dang chep ra o ngoai: server bao mat lien lac; may xong viec va co mang lai thi ket qua
    that phai thay the."""
    h, aid = enroll(env.url, env.admin, "pc")
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"]}, agent_id=aid)
    poll(env, h)
    old = (datetime.now().astimezone() - timedelta(hours=1)).isoformat(timespec="seconds")
    with database.get_db() as c:
        c.execute("UPDATE jobs SET updated_at=? WHERE id=?", (old, jid))
        c.execute("UPDATE agents SET last_seen=? WHERE id=?", (old, aid))
    assert database.fail_stale_jobs() == [jid]
    requests.post(f"{env.url}/api/jobs/{jid}/update", headers=h, timeout=10,
                  json={"status": "completed", "progress": 100, "message": "xong", "completed": True})
    assert database.get_job(jid)["status"] == "completed"


@pytest.mark.parametrize("kind, hours", [("daily", None), ("weekly", None), ("hourly", 6)])
def test_schedule_recovers_after_the_server_clock_was_ahead(env, kind, hours):
    """Dong ho server tung dat nham nam sau roi chinh lai: moc "lan toi" nam o nam sau, lich im lang ca nam."""
    from server import scheduler
    sid, now = scheduler.create_schedule(env.admin["id"], "Hằng đêm", kind, hours, "02:00", 0, ["D:\\Data"]), datetime.now()

    def due(at):
        return scheduler._is_due(scheduler.get_schedule(sid), at)
    assert not due(now) and not due(now - timedelta(minutes=10))  # chinh gio vai phut: khong chay thua
    with database.get_db() as c:
        c.execute("UPDATE schedules SET next_run=? WHERE id=?", ((now + timedelta(days=365)).isoformat(timespec="seconds"), sid))
    assert scheduler.check_due(now) == 1
    nxt = datetime.fromisoformat(scheduler.get_schedule(sid)["next_run"])
    assert now < nxt <= now + timedelta(days=7) and not due(now + timedelta(seconds=30))


def test_one_broken_schedule_does_not_stop_the_others(env):
    from server import scheduler
    uid = env.admin["id"]
    good = scheduler.create_schedule(uid, "Tốt", "daily", 24, "02:00", 0, ["C:\\x"], ["files"])
    bad = scheduler.create_schedule(uid, "Hỏng", "weekly", 24, "02:00", 0, ["C:\\x"], ["files"])
    with database.get_db() as c:
        c.execute("UPDATE schedules SET next_run='2020-01-01T00:00:00'")
        c.execute("UPDATE schedules SET day_of_week='thu hai' WHERE id=?", (bad,))
    scheduler.check_due()
    jobs = [json.loads(j["params"])["schedule_id"] for j in database.list_jobs(uid)]
    assert jobs == [good]
    assert scheduler.get_schedule(good)["enabled"] and not scheduler.get_schedule(bad)["enabled"]
    ev = database.list_events(uid, 5)  # tat va bao 1 lan, khong thu lai (va ghi log loi) moi 30 giay
    assert [e["title"] for e in ev] == ["Đã tắt lịch 'Hỏng'"]
    scheduler.check_due()
    assert len(database.list_events(uid, 5)) == 1


# --- sao luu / khoi phuc

@windows_only
def test_restore_continues_past_a_locked_file(tmp_path):
    """Mot file dang bi chuong trinh khac giu (Outlook .pst, Excel): cac file khac van phai duoc khoi phuc."""
    src = tmp_path / "Data"
    for i in range(5):
        write(src / f"f{i}.txt", b"x" * 1000)
    repo = new_repo(tmp_path / "kho")
    sid = repo.backup([str(src)])["snapshot_id"]
    write(src / "f4.txt", b"bi sua")
    os.utime(src / "f2.txt", (1, 1))  # khac mtime -> phai doc lai noi dung de so
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = ctypes.c_void_p
    hnd = k32.CreateFileW(str(src / "f2.txt"), 0x80000000, 0, None, 3, 0, None)  # share mode 0: khoa hoan toan
    try:
        st = repo.restore(sid, in_place=True)
    finally:
        k32.CloseHandle(ctypes.c_void_p(hnd))
    assert (src / "f4.txt").read_bytes() == b"x" * 1000
    assert st["errors_count"] == 1 and "f2.txt" in st["errors"][0]["path"]


def test_replace_mode_with_read_only_files_leaves_no_leftovers(tmp_path):
    """File chi-doc trong nguon (rat hay gap khi chep tu dia CD / file tai ve): chay lap lai khong de lai .bks-old-*."""
    src, dest = tmp_path / "Data", tmp_path / "Dest"
    write(src / "con" / "chi_doc.txt", b"a")
    write(tmp_path / "mot_file.txt", b"b")
    for p in (src / "con" / "chi_doc.txt", tmp_path / "mot_file.txt"):
        os.chmod(p, 0o444)
    for _ in range(3):
        r = file_copy.copy_to_destination([str(src), str(tmp_path / "mot_file.txt")], str(dest))
        assert r["files"] == 2 and not r["skipped"]
    assert sorted(p.name for p in dest.iterdir()) == ["Data", "mot_file.txt"]


def _run_backup_job(env, params):
    import agent.agent as A
    api = agent_api(env)
    jid = database.create_job(env.admin["id"], "backup", params)
    A.run_job(api, api.poll())
    return database.get_job(jid)


def test_copy_job_that_copied_nothing_is_a_failure(env, tmp_path):
    """Nguon khong con (o USB chua cam, thu muc doi ten): khong duoc bao "Sao luu xong: chep 0 file" va lam RPO xanh."""
    j = _run_backup_job(env, {"components": ["files"], "paths": [str(tmp_path / "khong_co")], "dest": str(tmp_path / "D")})
    assert j["status"] == "failed", j["message"]
    assert "khong_co" in j["message"]
    assert database.count_backups(env.admin["id"]) == 0


def test_copy_job_names_the_missing_source(env, tmp_path):
    write(tmp_path / "Data" / "a.txt", b"a")
    j = _run_backup_job(env, {"components": ["files"], "paths": [str(tmp_path / "Data"), str(tmp_path / "khong_co")],
                              "dest": str(tmp_path / "D")})
    assert j["status"] == "completed" and "khong_co" in j["message"], j["message"]


@pytest.fixture()
def v2_repo(tmp_path, monkeypatch):
    new_repo(tmp_path / "kho")
    (tmp_path / "pw.txt").write_text(PASSWORD, encoding="utf-8")
    monkeypatch.setattr(config, "V2_REPO", str(tmp_path / "kho"))
    monkeypatch.setattr(config, "V2_PASSWORD_FILE", str(tmp_path / "pw.txt"))
    monkeypatch.setattr(config, "WORK_DIR", str(tmp_path / "work"))


@pytest.mark.parametrize("engine", ["v1", "v2"])
def test_repo_job_names_the_missing_source(env, v2_repo, tmp_path, monkeypatch, engine):
    """2 nguon, 1 o USB chua cam: ban sao luu van chay nhung phai noi ro nguon nao KHONG co. Khong con nguon nao thi
    loi phai kem duong dan, khong chi "không có thư mục nào"."""
    import agent.agent as A
    monkeypatch.setattr(config, "ENGINE", engine)
    monkeypatch.setattr(A, "_v2", None)
    write(tmp_path / "Data" / "a.txt", b"a")
    gone = str(tmp_path / "o_usb_chua_cam")
    j = _run_backup_job(env, {"components": ["files"], "paths": [str(tmp_path / "Data"), gone]})
    assert j["status"] == "completed" and gone in j["message"], j["message"]
    j = _run_backup_job(env, {"components": ["files"], "paths": [gone]})
    assert j["status"] == "failed" and gone in j["message"], j["message"]


def test_v2_dry_run_to_another_folder_counts_files(tmp_path, v2_repo):
    from agent.v2_engine import V2Engine
    write(tmp_path / "Data" / "a.txt", b"a")
    write(tmp_path / "Data" / "b.txt", b"b")
    eng = V2Engine()
    name = eng.backup([str(tmp_path / "Data")], ["files"])["filename"]
    r = eng.restore(name, {"dry_run": True, "target_dir": str(tmp_path / "ra")})
    assert r["to_add_or_overwrite"] == 2 and not (tmp_path / "ra").exists()


def test_v1_backup_does_not_hang_when_the_upload_dies_at_the_end(env, tmp_path, monkeypatch):
    """Mat mang dung luc doan cuoi cua file .bkup dang cho trong hang doi: phai bao loi, khong treo vinh vien."""
    write(tmp_path / "Data" / "a.bin", os.urandom(300_000))
    user = agent_user(env)
    puts = []
    real_write = backup_logic._QueueSink.write
    monkeypatch.setattr(backup_logic._QueueSink, "write", lambda self, b: puts.append(1) or real_write(self, b))
    backup_logic.perform_backup(user, paths=[str(tmp_path / "Data")], components=["files"])
    n = len(puts)
    monkeypatch.setattr(backup_logic, "_QUEUE_DEPTH", n)  # hang doi vua day dung luc ghi doan cuoi

    def dies(self, filename, chunks):
        time.sleep(1.0)
        raise requests.ConnectionError("mat mang")
    monkeypatch.setattr(backup_logic.RemoteStorageClient, "upload_stream", dies)
    out = []

    def run():
        try:
            out.append(backup_logic.perform_backup(user, paths=[str(tmp_path / "Data")], components=["files"]))
        except Exception as e:  # noqa: BLE001
            out.append(e)
    time.sleep(1.1)  # khac giay -> khac ten file
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(20)
    assert out, "perform_backup treo"
    assert isinstance(out[0], requests.ConnectionError), out


def test_two_machines_backing_up_in_the_same_second(env, tmp_path, monkeypatch):
    """2 may cung tai khoan, lich cung gio: file .bkup khong duoc trung ten (truoc day may thu 2 loi 409)."""
    write(tmp_path / "Data" / "a.txt", b"a")
    now = datetime(2026, 12, 22, 2, 0, 0)

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is None else now.astimezone(tz)
    monkeypatch.setattr(backup_logic, "datetime", Frozen)
    names = {backup_logic.perform_backup(agent_user(env, host=h), paths=[str(tmp_path / "Data")],
                                         components=["files"])["filename"] for h in ("may-1", "may-2")}
    assert len(names) == 2


# --- kho qua mang, kiem tra kho

class FlakyServer:
    """HTTP server: moi lan tra loi dau tien bi cat giua than, lan sau binh thuong."""

    def __init__(self, body):
        self.body, self.hits = body, 0
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            with c:
                c.recv(65536)
                self.hits += 1
                body = self.body if self.hits > 1 else self.body[:len(self.body) // 2]
                c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nConnection: close\r\n"
                          b"Content-Length: %d\r\n\r\n" % len(self.body) + body)

    def close(self):
        self.sock.close()


def test_connection_cut_in_the_middle_of_a_pack_is_retried():
    data = os.urandom(200_000)
    srv = FlakyServer(data)
    try:
        repo = HttpRepo(srv.url, sleep=lambda s: None, retries=3)
        assert repo.get_pack("0" * 64) == data and srv.hits == 2
    finally:
        srv.close()


def test_connection_always_cut_gives_a_clear_error():
    srv = FlakyServer(b"x" * 1000)
    srv.hits = -100
    try:
        with pytest.raises(CoreError):
            HttpRepo(srv.url, sleep=lambda s: None, retries=2).get_pack("0" * 64)
    finally:
        srv.close()


def test_check_reports_an_unreadable_pack_and_goes_on(tmp_path, monkeypatch):
    """O dia co sector hong: doc 1 pack loi OSError. Kiem tra kho phai bao pack do va kiem tra tiep cac pack con lai."""
    for i in range(6):
        write(tmp_path / "Data" / f"{i}.bin", os.urandom(60_000))
    repo = new_repo(tmp_path / "kho", pack_target=100_000)
    repo.backup([str(tmp_path / "Data")])
    packs = repo.backend.list_packs()
    assert len(packs) >= 3
    real = LocalRepo.get_pack

    def bad_sector(self, pid, *a):
        if pid == packs[1]:
            raise OSError(22, "Data error (cyclic redundancy check)")
        return real(self, pid, *a)
    monkeypatch.setattr(LocalRepo, "get_pack", bad_sector)
    rep = reopen(tmp_path / "kho").check()
    assert any(packs[1][:12] in e for e in rep["errors"]) and rep["packs"] == len(packs)


def test_check_stops_when_the_repo_is_unreachable(tmp_path, monkeypatch):
    """Kho 5.000 pack, mat mang giua chung: thu lai tung pack mot thi "Kiểm tra kho" chay ca ngay roi moi bao loi."""
    for i in range(8):
        write(tmp_path / "Data" / f"{i}.bin", os.urandom(60_000))
    repo = new_repo(tmp_path / "kho", pack_target=60_000)
    repo.backup([str(tmp_path / "Data")])
    assert len(repo.backend.list_packs()) >= 6
    tried = []

    def down(self, pid, *a):
        tried.append(pid)
        raise RepoError("Không kết nối được kho")
    monkeypatch.setattr(LocalRepo, "get_pack", down)
    with pytest.raises(RepoError, match="Không kết nối"):
        reopen(tmp_path / "kho").check()
    assert len(tried) == 3


@pytest.mark.parametrize("held", [2, 99])
def test_prune_lock_that_is_still_being_deleted(tmp_path, monkeypatch, held):
    """Windows: file khoa vua xoa con bi trinh diet virus giu -> tao lai bao "Permission denied". Cho mot chut; van
    khong duoc thi bao loi cua kho, khong vang loi la."""
    from core import locks
    real, tries = os.open, []

    def busy(path, *a, **k):
        if str(path).endswith(locks.EXCLUSIVE_NAME) and len(tries) < held:
            tries.append(path)
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *a, **k)
    monkeypatch.setattr(locks.os, "open", busy)
    monkeypatch.setattr(locks.time, "sleep", lambda s: None)
    new_repo(tmp_path / "kho")
    lock = locks.RepoLock(tmp_path / "kho", exclusive=True)
    if held < 5:
        lock.acquire().release()
    else:
        with pytest.raises(RepoError, match="Không tạo được khoá"):
            lock.acquire()
        assert len(tries) == 5


# --- gioi han toc do

def test_rate_limit_window_over_midnight():
    """Khung 22:00 -> 06:00 (ban dem, hay dung nhat) truoc day bi bo qua lang le."""
    s = Schedule([{"thu": [2], "tu": "22:00", "den": "06:00", "toc_do": "1MB/s"}])  # dem thu Hai
    mon, tue = datetime(2026, 12, 21), datetime(2026, 12, 22)
    assert mon.isoweekday() == 1
    assert s.rate_at(mon.replace(hour=23)) == 1024 ** 2
    assert s.rate_at(tue.replace(hour=5, minute=59)) == 1024 ** 2  # van la dem thu Hai
    assert s.rate_at(tue.replace(hour=6)) is None
    assert s.rate_at(mon.replace(hour=5)) is None  # dem Chu Nhat -> thu Hai: khong nam trong khung
    assert s.rate_at(tue.replace(hour=23)) is None


def test_tiny_rate_does_not_loop_forever():
    clock = [0.0]

    def sleep(s):
        assert s > 0
        clock[0] += s
    lim = RateLimiter(rate=0.5, monotonic=lambda: clock[0], sleep=sleep)
    n = []

    def tick(s, real=lim.sleep):
        n.append(s)
        assert len(n) < 100, "vong lap vo han"
        real(s)
    lim.sleep = tick
    lim.consume(3)
    assert clock[0] == pytest.approx(6, rel=0.2)  # 3 byte o 0,5 byte/giay


# --- cloud

def test_cloud_run_is_released_even_if_the_result_cannot_be_saved(env, monkeypatch):
    """CSDL loi dung luc ghi ket qua: khong duoc khoa "dang chay viec cloud khac" toi khi khoi dong lai server."""
    from server import cloud
    real = database.set_setting

    def broken(key, value):
        if key == "cloud_history":
            raise RuntimeError("database is locked")
        return real(key, value)
    monkeypatch.setattr(database, "set_setting", broken)
    cloud._begin("sync", "test")
    try:
        cloud.sync("secret", "test")
    except RuntimeError:
        pass
    monkeypatch.undo()
    assert cloud._status()["running"] is False


def test_cloud_restore_to_another_drive(env, monkeypatch, tmp_path):
    """Kho o o C:, chon thu muc dich o o D:: truoc day loi 500 (os.path.commonpath khac o dia)."""
    from server import cloud
    monkeypatch.setattr(config, "KHO_DIR", "Z:\\khong-co\\kho" if os.name == "nt" else "/khong-co/kho")
    started = []
    monkeypatch.setattr(cloud, "restore", lambda *a: started.append(a) or cloud._set(running=False))
    cloud.start_restore("secret", str(tmp_path / "ra"), "test")
    for _ in range(50):
        if started:
            break
        time.sleep(0.05)
    assert started


# --- danh tinh may

@pytest.mark.parametrize("content", ["[]", "null", "\"x\"", "5", "", "{", "{\"agent_uid\": 5}"])
def test_broken_identity_file_does_not_crash_the_agent(tmp_path, content):
    from agent.identity import Identity
    p = tmp_path / "id.json"
    p.write_text(content, encoding="utf-8")
    ident = Identity(str(p))
    assert isinstance(ident.agent_uid, str) and len(ident.agent_uid) >= 16
    assert Identity(str(p)).agent_uid == ident.agent_uid


def test_long_paths_survive_replace_mode(tmp_path):
    src = tmp_path / "Data"
    deep = src / "/".join(f"thu_muc_ten_dai_{i:02d}_{'x' * 20}" for i in range(6))
    write(deep / "a.txt", b"sau")
    for _ in range(2):
        file_copy.copy_to_destination([str(src)], str(tmp_path / "Dest"))
    assert len(str(deep)) > 230
    assert list(file_hashes(tmp_path / "Dest" / "Data").values()) == list(file_hashes(src).values())
    assert not [n for n in os.listdir(long_path(str(tmp_path / "Dest"))) if ".bks-" in n]
