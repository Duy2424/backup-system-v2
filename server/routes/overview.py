"""Trang tong quan (sao luu, may, job dang chay, lich sap toi, canh bao, cloud) va suc chua cua server (ket noi,
long-poll)."""
import platform
import shutil
import time

from flask import Blueprint, current_app, g, jsonify

from shared import config, database
from server import cloud, monitor, scheduler
from server.routes.common import _agent_names, _open_sockets, rt, ui_auth
from server.routes.serializers import agent_out, backup_out, event_out, job_out, schedule_out
from shared.text import os_name

bp = Blueprint("overview", __name__)


@bp.get("/api/ui/overview")
@ui_auth()
def ui_overview():
    uid = g.user["id"]
    hub = rt().hub
    st = database.backup_stats(uid)
    active = database.active_job(uid)
    agents = database.list_agents(uid)  # doc mot lan, dung chung cho ca trang
    running = database.running_jobs(uid)
    names = _agent_names(uid, agents)
    scheds = [s for s in scheduler.list_schedules(uid) if s["enabled"] and s.get("next_run")]
    nxt = min(scheds, key=lambda s: s["next_run"]) if scheds else None
    try:
        du = shutil.disk_usage(config.STORAGE_DIR)
        disk = {"total": du.total, "free": du.free}
    except OSError:
        disk = None
    return jsonify({
        "stats": {"total_backups": st["total_backups"], "total_size": st["total_size"],
                  "last_backup": backup_out(st["last_backup"]) if st["last_backup"] else None},
        "active_job": job_out(active, names) if active else None,
        "active_jobs": [job_out(j, names) for j in database.list_active_jobs(uid)],
        "agents": [agent_out(a, hub, running.get(a["id"])) for a in agents],
        "jobs": [job_out(j, names) for j in database.list_jobs(uid, 8)],
        "backups": [backup_out(b) for b in database.list_backups(uid, 5)],
        "next_schedule": schedule_out(nxt, names) if nxt else None,
        "disk": disk, "server_time": database.now_iso(),
        "v2": monitor.overview_v2(uid, hub, agents),
        "events": [event_out(e) for e in database.list_events(uid, 12)],
        "alerts_open": database.count_open_alerts(uid),
        "cloud": cloud.summary() if g.user["role"] == "admin" else None,
    })


@bp.get("/api/ui/system")
@ui_auth()
def ui_system():
    try:
        du = shutil.disk_usage(config.STORAGE_DIR)
        disk = {"total": du.total, "used": du.used, "free": du.free}
    except OSError:
        disk = None
    return jsonify({"version": config.VERSION, "hostname": platform.node(), "platform": os_name(),
                    "storage_dir": config.STORAGE_DIR if g.user["role"] == "admin" else None,
                    "disk": disk, "server_time": database.now_iso(),
                    "capacity": {"threads": config.SERVER_THREADS, "connection_limit": config.CONNECTION_LIMIT,
                                 "open_connections": _open_sockets(), "connections": _conn_stats(),
                                 "longpoll": rt().gate.stats(),
                                 "waiting": rt().wake.waiting()}})


def _conn_stats():
    """Xem server con cho khong: bao nhieu ket noi dang co yeu cau, bao nhieu dang ranh (keep-alive) va ranh bao lau."""
    m = current_app.config.get("socket_map")
    if m is None:
        return None
    now, busy, idle, ages = time.time(), 0, 0, []
    for ch in list(m.values()):
        if not hasattr(ch, "requests"):
            continue  # socket dang nghe hoac trigger
        if ch.requests:
            busy += 1
        else:
            idle += 1
            ages.append(now - ch.last_activity)
    ages.sort()
    return {"busy": busy, "idle": idle, "idle_p50_s": round(ages[len(ages) // 2], 1) if ages else 0,
            "idle_max_s": round(ages[-1], 1) if ages else 0}
