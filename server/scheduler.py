"""Lich sao luu: moi 30 giay tao job cho cac lich toi han (hourly, daily, weekly). Job truoc chua xong thi bo qua lan
nay."""
import json
import logging
import threading
import time as _time
from datetime import datetime, timedelta

from shared import database

log = logging.getLogger("server.scheduler")
TYPES = ("hourly", "daily", "weekly")
JOB_TYPES = ("backup", "verify")  # verify la khoi phuc thu: agent khoi phuc vai file roi so SHA-256


def _parse_hhmm(value):
    try:
        hh, mm = str(value or "02:00").split(":")
        hh, mm = int(hh), int(mm)
        if 0 <= hh < 24 and 0 <= mm < 60:
            return hh, mm
    except ValueError:
        pass
    return 2, 0


def compute_next_run(schedule_type, interval_hours, time_of_day, day_of_week, frm=None):
    now = frm or datetime.now()
    st = (schedule_type or "daily").lower()
    if st == "hourly":
        return now + timedelta(hours=max(1, int(interval_hours or 1)))
    hh, mm = _parse_hhmm(time_of_day)
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if st == "weekly":
        target += timedelta(days=(int(day_of_week or 0) % 7 - now.weekday()) % 7)
        return target if target > now else target + timedelta(days=7)
    return target if target > now else target + timedelta(days=1)


def create_schedule(user_id, name, schedule_type, interval_hours, time_of_day, day_of_week,
                    backup_paths, components=None, job_type="backup", options=None, agent_id=None):
    """agent_id la may chay lich nay, None thi may nao cua tai khoan nhan truoc cung duoc."""
    if job_type not in JOB_TYPES:
        raise ValueError(f"job_type không hợp lệ: {job_type}")
    nxt = compute_next_run(schedule_type, interval_hours, time_of_day, day_of_week).isoformat(timespec="seconds")
    with database.get_db() as conn:
        cur = conn.execute(
            """INSERT INTO schedules (user_id, name, schedule_type, interval_hours, time_of_day, day_of_week,
                                      backup_paths, components, enabled, next_run, created_at, job_type, options,
                                      agent_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)""",
            (user_id, name, schedule_type, interval_hours, time_of_day, day_of_week,
             json.dumps(backup_paths, ensure_ascii=False) if backup_paths else None,
             json.dumps(components) if components else None, nxt, database.now_iso(), job_type,
             json.dumps(options, ensure_ascii=False) if options else None, agent_id))
        return cur.lastrowid


def list_schedules(user_id=None):
    with database.get_db() as conn:
        if user_id is None:
            rows = conn.execute("SELECT * FROM schedules ORDER BY id DESC")
        else:
            rows = conn.execute("SELECT * FROM schedules WHERE user_id=? ORDER BY id DESC", (user_id,))
        return [dict(r) for r in rows]


def get_schedule(sched_id):
    with database.get_db() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id=?", (sched_id,)).fetchone()
        return dict(row) if row else None


def toggle_schedule(sched_id):
    s = get_schedule(sched_id)
    if not s:
        return None
    new = 0 if s["enabled"] else 1
    with database.get_db() as conn:
        if new:  # bat lai thi tinh moc ke tiep tu bay gio, khong chay bu
            nxt = compute_next_run(s["schedule_type"], s["interval_hours"], s["time_of_day"],
                                   s["day_of_week"]).isoformat(timespec="seconds")
            conn.execute("UPDATE schedules SET enabled=1, next_run=? WHERE id=?", (nxt, sched_id))
        else:
            conn.execute("UPDATE schedules SET enabled=0 WHERE id=?", (sched_id,))
    return bool(new)


def delete_schedule(sched_id):
    with database.get_db() as conn:
        conn.execute("DELETE FROM schedules WHERE id=?", (sched_id,))


def job_params(s):
    by = {"schedule_id": s["id"], "schedule_name": s["name"]}
    if (s.get("job_type") or "backup") == "verify":
        return {"sample": 20, **by}
    p = {"paths": database.load_json(s.get("backup_paths")), "components": database.load_json(s.get("components")), **by}
    opts = database.load_json(s.get("options")) or {}  # kieu chep file: noi luu va che do
    if opts.get("dest"):
        p.update(dest=opts["dest"], copy_mode=opts.get("copy_mode") or "replace")
    return p


def machine_problem(s):
    """May cua lich da bi go thi tra "gone", dang bi khoa thi "locked", con lai None.

    Job cho may nhu vay khong ai nhan, nam "Dang cho" mai va chan luon cac lan sau cua lich vi lan truoc chua xong."""
    if not s.get("agent_id"):
        return None
    a = database.get_agent(s["agent_id"])
    if not a or a["user_id"] != s["user_id"]:
        return "gone"
    return "locked" if a.get("disabled") else None


def _next_after_due(s, now):
    """Moc ke tiep cua lich "moi N gio", tinh tu moc da hen chu khong tu luc vong quet chay toi. Vong quet 30 giay mot
    lan, neu tinh tu do thi moi lan tre them mot it, lich moi gio troi khoang 6 phut mot ngay.

    Tra ve None neu khong phai lich theo gio, hoac server tat lau da qua nhieu moc; khi do tinh lai tu bay gio."""
    if (s.get("schedule_type") or "").lower() != "hourly" or not s.get("next_run"):
        return None
    try:
        due = datetime.fromisoformat(s["next_run"]).replace(tzinfo=None)
        step = timedelta(hours=max(1, int(s.get("interval_hours") or 1)))
    except (TypeError, ValueError):
        return None
    if not due <= now < due + step:
        return None
    return due + step


def _mark_run(s, now, nxt):
    with database.get_db() as conn:
        conn.execute("UPDATE schedules SET last_run=?, next_run=? WHERE id=?",
                     (now.isoformat(timespec="seconds"), nxt.isoformat(timespec="seconds"), s["id"]))


def run_now(s):
    """Nguoi dung bam Chay ngay: tao job nhu luc toi gio, moc hen ke tiep giu nguyen."""
    jid = database.create_job(s["user_id"], s.get("job_type") or "backup", params=job_params(s),
                              agent_id=s.get("agent_id"))
    now = datetime.now().isoformat(timespec="seconds")
    with database.get_db() as conn:
        conn.execute("UPDATE schedules SET last_run=? WHERE id=?", (now, s["id"]))
    return jid


def _turn_off(s, reason):
    """Lich khong chay duoc nua: tat di va bao mot lan, dung thu lai moi 30 giay."""
    with database.get_db() as conn:
        conn.execute("UPDATE schedules SET enabled=0 WHERE id=?", (s["id"],))
    database.add_event("agent", f"Đã tắt lịch '{s['name']}'", reason, "warn", s["user_id"])
    log.warning("Tắt lịch '%s': %s", s["name"], reason)


def _is_due(s, now):
    """Toi gio chua. Moc da luu ma xa hon moc tinh tu bay gio qua 1 gio thi dong ho server tung chay truoc roi duoc
    chinh lai: chay luon, khong thi lich im lang toi tan ngay do."""
    try:
        due = datetime.fromisoformat(s["next_run"]).replace(tzinfo=None)
        return now >= due or due - timedelta(hours=1) > compute_next_run(s["schedule_type"], s["interval_hours"],
                                                                         s["time_of_day"], s["day_of_week"], frm=now)
    except (TypeError, ValueError, OverflowError):  # chua co moc hoac du lieu sai, de _run_due xet
        return True


def _run_due(s, now):
    """Xu ly mot lich toi han. Tra ve True neu da tao job."""
    problem = machine_problem(s)
    if problem == "gone":  # vd lich duoc bat lai tu du lieu cu
        _turn_off(s, "Máy của lịch này đã bị gỡ khỏi hệ thống - tạo lịch mới cho máy khác nếu vẫn cần.")
        return False
    try:  # tinh moc sau truoc khi tao job, khong tinh duoc ma van tao thi cu 30 giay lai them mot job
        nxt = _next_after_due(s, now) or compute_next_run(s["schedule_type"], s["interval_hours"], s["time_of_day"],
                                                          s["day_of_week"], frm=now)
    except (TypeError, ValueError, OverflowError) as e:
        _turn_off(s, f"Giờ chạy của lịch không hợp lệ ({e}) - tạo lại lịch này.")
        return False
    if problem == "locked":
        log.info("Lịch '%s' đến hạn nhưng máy #%s đang bị khoá - bỏ qua lần này", s["name"], s["agent_id"])
        _mark_run(s, now, nxt)
        return False
    # Xet moi job dang cho hoac dang chay cua tai khoan, vi nhieu may chay song song
    busy = any((database.load_json(j.get("params")) or {}).get("schedule_id") == s["id"]
               for j in database.list_active_jobs(s["user_id"]))
    if busy:
        log.info("Lịch '%s' đến hạn nhưng lần trước chưa xong - bỏ qua lần này", s["name"])
    else:
        jt = s.get("job_type") or "backup"
        database.create_job(s["user_id"], jt, params=job_params(s), agent_id=s.get("agent_id"))
        log.info("Tạo job %s theo lịch '%s' (user %s, máy %s)", jt, s["name"], s["user_id"],
                 s.get("agent_id") or "bất kỳ")
    _mark_run(s, now, nxt)
    return not busy


def check_due(now=None):
    """Quet mot luot. Tra ve so job da tao. Mot lich loi khong chan cac lich khac."""
    now = now or datetime.now()
    created = 0
    for s in list_schedules():
        if not s.get("enabled") or not _is_due(s, now):
            continue
        try:
            created += _run_due(s, now)
        except Exception:  # noqa: BLE001
            log.exception("Lỗi khi chạy lịch '%s'", s["name"])
    return created


def fail_stale():
    """Job 'running' ma may chay no mat lien lac qua lau thi danh dau that bai, de khong treo mai va chan lich sau."""
    ids = database.fail_stale_jobs()
    for jid in ids:
        log.warning("Job #%s: mất liên lạc với máy đang chạy - chuyển sang thất bại", jid)
        try:
            from server import notify
            job = database.get_job(jid)
            notify.job_finished(job, host=database.agent_label(database.get_agent(job["claimed_by"])),
                                user_id=job["user_id"])
        except Exception:  # noqa: BLE001
            log.exception("Không báo được job #%s", jid)
    return ids


_started = False
_lock = threading.Lock()


def start_scheduler(interval=30):
    global _started
    with _lock:
        if _started:
            return
        _started = True

    def loop():
        while True:
            try:
                check_due()
            except Exception:  # noqa: BLE001
                log.exception("Lỗi khi quét lịch")
            try:
                fail_stale()
            except Exception:  # noqa: BLE001
                log.exception("Lỗi khi dọn job treo")
            _time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="backup-scheduler").start()
    log.info("Scheduler đã chạy (chu kỳ %ss)", interval)
