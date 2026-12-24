"""Dang JSON tra ve cho app: job, ban sao luu, lich, may tram, nguoi dung, ma dang ky, su kien."""
from datetime import datetime, timezone

from shared import config, database
from server import scheduler


def ts(v):
    """Dua moc thoi gian ve ISO 8601 co mui gio. Du lieu cu cua v1 lan lon UTC va gio may."""
    if not v:
        return None
    s = str(v)
    try:
        if "T" not in s:  # CURRENT_TIMESTAMP cua SQLite la gio UTC
            return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).isoformat()
        d = datetime.fromisoformat(s)
        return (d if d.tzinfo else d.astimezone()).isoformat(timespec="seconds")
    except ValueError:
        return s


def job_out(j, names=None, full=False):
    """names la {agent_id: ten hien thi}, de app biet job chay tren may nao. full: kem ket qua chi tiet, co the dai hang
    chuc KB nen danh sach chi bao la co."""
    p = database.load_json(j.get("params")) or {}
    names = names or {}
    params = {k: p[k] for k in ("components", "paths", "filename", "dry_run", "delete_extra",
                                "target_dir", "restore_system", "schedule_id", "schedule_name", "dest", "copy_mode",
                                "profile_id", "profile_name", "name", "router_id", "router_name",
                                "router_backup_id", "mode", "binary", "sample", "full", "from_cloud", "target") if k in p}
    if p.get("include"):  # tai ve tung muc: danh sach co the dai nen chi gui 20 muc dau kem tong so
        params.update(include=p["include"][:20], include_count=len(p["include"]))
    return {"id": j["id"], "type": j["job_type"], "status": j["status"], "progress": j.get("progress") or 0,
            "message": j.get("message") or "", "backup_id": j.get("backup_id"),
            "created_at": ts(j.get("created_at")), "started_at": ts(j.get("started_at")),
            "completed_at": ts(j.get("completed_at")), "updated_at": ts(j.get("updated_at")),
            "cancel_requested": bool(j.get("cancel_requested")),
            "agent_id": j.get("agent_id"), "agent_name": names.get(j.get("agent_id")),
            "claimed_by": j.get("claimed_by"), "claimed_by_name": names.get(j.get("claimed_by")),
            "params": params, "has_result": bool(j.get("result")), **({"result": j.get("result") or None} if full else {})}


def backup_kind(filename):
    return "copy" if filename.startswith("copy_") else "v2" if filename.startswith("v2-") else "bkup"


def backup_out(b):
    ss = database.load_json(b.get("snapshot_summary")) or {}
    ss = ss if isinstance(ss, dict) else {}  # ban ghi cu hoac hong, khong de mot ban lam loi ca danh sach
    return {"id": b["id"], "filename": b["filename"], "size": b.get("size") or 0, "status": b["status"],
            "created_at": ts(b.get("created_at")), "backup_type": b.get("backup_type"),
            "components": ss.get("components") or [], "files": ss.get("total_files"),
            "source_bytes": ss.get("total_size"), "paths": database.load_json(b.get("paths")) or [],
            "stats": st if isinstance(st := database.load_json(b.get("stats")) or {}, dict) else {},
            "kind": backup_kind(b["filename"]), "databases": ss.get("databases"), "registry": bool(ss.get("registry")),
            "copy": ss.get("copy"), "host": b.get("host"), "agent_id": b.get("agent_id")}


def schedule_out(s, names=None):
    p = scheduler.job_params(s)
    return {"id": s["id"], "name": s["name"], "schedule_type": s["schedule_type"],
            "interval_hours": s.get("interval_hours"), "time_of_day": s.get("time_of_day"),
            "day_of_week": s.get("day_of_week"), "enabled": bool(s.get("enabled")),
            "paths": p.get("paths") or [], "components": p.get("components") or list(config.BACKUP_COMPONENTS),
            "last_run": ts(s.get("last_run")), "next_run": ts(s.get("next_run")),
            "job_type": s.get("job_type") or "backup", "dest": p.get("dest"), "copy_mode": p.get("copy_mode"),
            "agent_id": s.get("agent_id"), "agent_name": (names or {}).get(s.get("agent_id"))}


def agent_out(a, hub=None, running=None):
    """running la cac job may nay dang chay (database.running_jobs)."""
    online, running = False, running or []
    try:
        seen = datetime.fromisoformat(a["last_seen"])
        online = (datetime.now(seen.tzinfo) - seen).total_seconds() < config.AGENT_ONLINE_SECONDS
    except (TypeError, ValueError, KeyError):
        pass
    connected = bool(hub and hub.is_connected(a["id"]))
    info = database.load_json(a.get("info")) or {}
    return {"id": a["id"], "hostname": a["hostname"], "name": database.agent_label(a),
            "display_name": a.get("display_name"), "ip": a.get("ip"), "version": a.get("version"),
            "platform": a.get("platform"), "last_seen": ts(a.get("last_seen")), "online": online or connected,
            "connected": connected, "current_job": running[0]["id"] if running else a.get("current_job"),
            "running_jobs": [{k: j.get(k) for k in ("id", "job_type", "progress", "message")} for j in running],
            "max_jobs": a.get("max_jobs"), "disabled": bool(a.get("disabled")),
            "enrolled": bool(a.get("agent_uid")), "enrolled_at": ts(a.get("enrolled_at")),
            "engine": info.get("engine"), "elevated": info.get("elevated"), "os": info.get("os"),
            "uid": (a.get("agent_uid") or "")[:8] or None, "enroll_token_id": a.get("enroll_token_id")}


def user_out(u, with_token=False):
    """with_token: kem token tai khoan. Token nay chi dung cho webhook /api/notify (script bao ket qua), khong dung cho
    agent."""
    out = {"id": u["id"], "username": u["username"], "role": u["role"], "created_at": ts(u.get("created_at"))}
    if with_token:
        out["token"] = u["token"]
    return out


def enroll_token_out(t):
    """Thong tin ma dang ky, khong kem ma vi ma chi tra ve mot lan luc tao."""
    return {"id": t["id"], "note": t.get("note"), "max_uses": t["max_uses"], "uses": t["uses"],
            "created_by": t.get("created_by"), "created_at": ts(t.get("created_at")),
            "expires_at": ts(t.get("expires_at")), "last_used_at": ts(t.get("last_used_at")),
            "revoked_at": ts(t.get("revoked_at")), "status": database.enroll_token_status(t)}


def agent_config_text(server_url, code, token=None):
    """Noi dung agent_config.txt cho may moi, ASCII nhu file mau."""
    note = ""
    if token:
        note = (f"# Ma dang ky dung duoc {token['max_uses']} may, het han {token['expires_at']}. Agent dang ky xong "
                f"tu xoa ma khoi file nay\n# va chi giu khoa rieng cua may (instance\\agent_identity.json).\n")
    return (f"SERVER_URL={server_url}\nAGENT_TOKEN={code}\n{note}"
            f"ENGINE=v2\nV2_REPO=server\nV2_PASSWORD_FILE=C:\\backup-secrets\\kho.txt\n")


def event_out(e):
    return {"id": e["id"], "level": e["level"], "kind": e["kind"], "title": e["title"], "message": e.get("message") or "",
            "created_at": ts(e.get("created_at")), "ack": e.get("ack"), "ack_by": e.get("ack_by"),
            "ack_at": ts(e.get("ack_at")), "telegram": bool(e.get("telegram_msg_id")),
            "data": database.load_json(e.get("data"))}
