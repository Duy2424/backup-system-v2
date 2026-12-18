"""
Server: web dieu khien, API cho agent, kho file .bkup (chi them).

  /api/ui/*                     API cho web (cookie + X-CSRF-Token)
  /api/agents/enroll            may tram dang ky bang MA DANG KY (1 lan / N lan, co han) -> nhan khoa rieng cua may
  /api/jobs/*, /api/storage/*,  API cho agent: chi khoa rieng cua may (X-Agent-Id + X-Agent-Key), go may la thu hoi.
  /api/agent/rpc, /api/kho/*    Token tai khoan KHONG dung duoc o day (chi con cho webhook /api/notify).

Chay: python -m server
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import platform
import random
import re
import secrets
import shutil
import sys
import threading
import time
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import quote

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests  # noqa: E402
from flask import Flask, Response, g, jsonify, render_template, request, send_file, session, stream_with_context  # noqa: E402

from shared import config, database  # noqa: E402
from shared.fsacl import restrict_to_owner  # noqa: E402
from shared.log import setup_logging  # noqa: E402
from server import agenthub, cloud, monitor, netinfo, netstore, notify, scheduler  # noqa: E402

log = logging.getLogger("server")

FILENAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,120}\.bkup$")
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
JOB_STATUSES = {"running", "completed", "failed", "cancelled"}
TERMINAL = {"completed", "failed", "cancelled"}
STREAM_BUF = 1024 * 1024
TOUCH_EVERY = 15      # giay: ghi lai last_seen cua may toi da 1 lan / khoang nay neu khong co gi doi (online = 45 giay)
RESCAN = 5.0          # giay: long-poll nhan viec quet lai CSDL it nhat 1 lan / khoang nay
BUSY_RETRY = (2, 6)   # giay: het cho long-poll -> agent quay lai sau ngau nhien trong khoang nay (khong don cuc)


class ApiError(Exception):
    def __init__(self, status, message, code=None):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code or "error"


# --- tien ich

def _secret_key():
    if config.SECRET_KEY:
        return config.SECRET_KEY
    path = os.path.join(config.INSTANCE_DIR, "secret_key")
    try:
        with open(path, encoding="ascii") as f:
            key = f.read().strip()
            if key:
                return key
    except OSError:
        pass
    key = secrets.token_hex(32)
    os.makedirs(config.INSTANCE_DIR, exist_ok=True)
    with open(path, "w", encoding="ascii") as f:
        f.write(key)
    return key


def ts(v):
    """Chuan hoa moc thoi gian ve ISO 8601 co mui gio (du lieu cu cua v1 lan lon UTC/gio may)."""
    if not v:
        return None
    s = str(v)
    try:
        if "T" not in s:  # CURRENT_TIMESTAMP cua SQLite = UTC
            return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).isoformat()
        d = datetime.fromisoformat(s)
        return (d if d.tzinfo else d.astimezone()).isoformat(timespec="seconds")
    except ValueError:
        return s


def _loads(v, default=None):
    try:
        return json.loads(v) if v else default
    except (TypeError, ValueError):
        return default


def job_out(j, names=None):
    """names: {agent_id: ten hien thi} de app biet job chay / da chay tren may nao."""
    p = _loads(j.get("params"), {}) or {}
    names = names or {}
    params = {k: p[k] for k in ("components", "paths", "filename", "dry_run", "delete_extra",
                                "target_dir", "restore_system", "schedule_id", "dest", "copy_mode",
                                "profile_id", "profile_name", "name", "router_id", "router_name",
                                "router_backup_id", "mode", "binary", "sample", "full") if k in p}
    if p.get("include"):  # tai ve tung muc: danh sach co the dai - chi gui 20 muc dau + tong so
        params.update(include=p["include"][:20], include_count=len(p["include"]))
    return {"id": j["id"], "type": j["job_type"], "status": j["status"], "progress": j.get("progress") or 0,
            "message": j.get("message") or "", "backup_id": j.get("backup_id"),
            "created_at": ts(j.get("created_at")), "started_at": ts(j.get("started_at")),
            "completed_at": ts(j.get("completed_at")), "updated_at": ts(j.get("updated_at")),
            "cancel_requested": bool(j.get("cancel_requested")),
            "agent_id": j.get("agent_id"), "agent_name": names.get(j.get("agent_id")),
            "claimed_by": j.get("claimed_by"), "claimed_by_name": names.get(j.get("claimed_by")),
            "params": params, "result": j.get("result") or None}


def backup_kind(filename):
    return "copy" if filename.startswith("copy_") else "v2" if filename.startswith("v2-") else "bkup"


def backup_out(b):
    ss = _loads(b.get("snapshot_summary"), {}) or {}
    return {"id": b["id"], "filename": b["filename"], "size": b.get("size") or 0, "status": b["status"],
            "created_at": ts(b.get("created_at")), "backup_type": b.get("backup_type"),
            "components": ss.get("components") or [], "files": ss.get("total_files"),
            "source_bytes": ss.get("total_size"), "paths": _loads(b.get("paths"), []) or [],
            "stats": _loads(b.get("stats"), {}) or {}, "kind": backup_kind(b["filename"]),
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


def agent_out(a, hub=None):
    online = False
    try:
        seen = datetime.fromisoformat(a["last_seen"])
        online = (datetime.now(seen.tzinfo) - seen).total_seconds() < config.AGENT_ONLINE_SECONDS
    except (TypeError, ValueError, KeyError):
        pass
    connected = bool(hub and hub.is_connected(a["id"]))
    info = _loads(a.get("info"), {}) or {}
    return {"id": a["id"], "hostname": a["hostname"], "name": database.agent_label(a),
            "display_name": a.get("display_name"), "ip": a.get("ip"), "version": a.get("version"),
            "platform": a.get("platform"), "last_seen": ts(a.get("last_seen")), "online": online or connected,
            "connected": connected, "current_job": a.get("current_job"), "disabled": bool(a.get("disabled")),
            "enrolled": bool(a.get("agent_uid")), "enrolled_at": ts(a.get("enrolled_at")),
            "engine": info.get("engine"), "elevated": info.get("elevated"), "os": info.get("os"),
            "uid": (a.get("agent_uid") or "")[:8] or None, "enroll_token_id": a.get("enroll_token_id")}


def user_out(u, with_token=False):
    """with_token: kem token tai khoan - chi con dung cho webhook /api/notify (script bao ket qua), KHONG cho agent."""
    out = {"id": u["id"], "username": u["username"], "role": u["role"], "created_at": ts(u.get("created_at"))}
    if with_token:
        out["token"] = u["token"]
    return out


def enroll_token_out(t):
    """Ma dang ky (khong bao gio kem ma: ma chi tra ve 1 lan luc tao)."""
    return {"id": t["id"], "note": t.get("note"), "max_uses": t["max_uses"], "uses": t["uses"],
            "created_by": t.get("created_by"), "created_at": ts(t.get("created_at")),
            "expires_at": ts(t.get("expires_at")), "last_used_at": ts(t.get("last_used_at")),
            "revoked_at": ts(t.get("revoked_at")), "status": database.enroll_token_status(t)}


def agent_config_text(server_url, code, token=None):
    """Noi dung agent_config.txt cho may moi (ASCII nhu file mau)."""
    note = ""
    if token:
        note = (f"# Ma dang ky dung duoc {token['max_uses']} may, het han {token['expires_at']}. Agent dang ky xong "
                f"tu xoa ma khoi file nay\n# va chi giu khoa rieng cua may (instance\\agent_identity.json).\n")
    return (f"SERVER_URL={server_url}\nAGENT_TOKEN={code}\n{note}"
            f"ENGINE=v2\nV2_REPO=server\nV2_PASSWORD_FILE=C:\\backup-secrets\\kho.txt\n")


def event_out(e):
    return {"id": e["id"], "level": e["level"], "kind": e["kind"], "title": e["title"], "message": e.get("message") or "",
            "created_at": ts(e.get("created_at")), "ack": e.get("ack"), "ack_by": e.get("ack_by"),
            "ack_at": ts(e.get("ack_at")), "telegram": bool(e.get("telegram_msg_id")), "data": _loads(e.get("data"), None)}


def _body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(400, "Dữ liệu gửi lên không hợp lệ (cần JSON)", "bad_json")
    return data


def _json_obj():
    """Body JSON tuy chon: khong co / khong doc duoc -> {}; JSON hop le nhung khong phai object -> 400 (khong 500)."""
    data = request.get_json(silent=True)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ApiError(400, "Dữ liệu gửi lên phải là JSON object", "bad_json")
    return data


def _int(value, default, lo, hi):
    """So nguyen tu query/JSON; sai kieu -> 400 thay vi loi 500."""
    try:
        return max(lo, min(int(value if value not in (None, "") else default), hi))
    except (TypeError, ValueError):
        raise ApiError(400, "Giá trị số không hợp lệ", "bad_number") from None


def _components(value):
    comps = _pick(value, config.BACKUP_COMPONENTS)
    if not comps:
        raise ApiError(400, "Chọn ít nhất một thành phần", "no_components")
    return comps


def _pick(value, allowed):
    """Danh sach ten chon trong `allowed` (JSON tu client): sai kieu -> rong; giu thu tu, bo trung."""
    if not isinstance(value, (list, tuple)):
        return []
    return list(dict.fromkeys(c for c in value if isinstance(c, str) and c in allowed))


def _obj(value):
    """Doi tuong JSON con do agent gui: sai kieu -> {} (ban sao luu van duoc ghi nhan)."""
    return value if isinstance(value, dict) else {}


def _strs(value, limit=1000, maxlen=4096):
    """Danh sach chuoi do agent gui (duong dan, thanh phan): bo phan tu sai kieu."""
    return [v[:maxlen] for v in value[:limit] if isinstance(v, str)] if isinstance(value, list) else []


def _paths(value):
    if value in (None, "", []):
        return None
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or len(value) > 20 or not all(isinstance(p, str) and 0 < len(p) < 1024
                                                                   for p in value):
        raise ApiError(400, "Danh sách thư mục không hợp lệ", "bad_paths")
    return [p.strip() for p in value]


_DEST_RE = re.compile(r"^([A-Za-z]:[\\/]|\\\\[^\\/]+[\\/][^\\/]+|/)")  # C:\..., \\may\share..., /...


def _copy_options(data, comps):
    """Thanh phan "files":
      storage="kho"  -> dong goi vao kho tap trung (v2: ma hoa + khu trung lap; day len cloud bat bien duoc), chi can nguon.
      mac dinh (copy) -> chep nguyen file ra noi luu (bat buoc) + che do khi da co ban cu."""
    if "files" not in comps:
        return {}
    if data.get("storage") == "kho":
        paths = _paths(data.get("paths"))
        if not paths:
            raise ApiError(400, "Chọn ít nhất một thư mục nguồn để đưa vào kho", "no_paths")
        return {"paths": paths}
    dest = data.get("dest")
    if not isinstance(dest, str) or not dest.strip():
        raise ApiError(400, "Chọn nơi lưu bản sao lưu file (thư mục, hoặc tên file nếu chỉ chép 1 file)", "no_dest")
    dest = dest.strip()
    if len(dest) > 1024 or not _DEST_RE.match(dest) or any(c in dest for c in '<>|?*"'):
        raise ApiError(400, "Nơi lưu phải là đường dẫn đầy đủ, vd E:\\Backup", "bad_dest")
    mode = data.get("copy_mode") or "replace"
    if mode not in config.COPY_MODES:
        raise ApiError(400, "Chọn: thay thế bản cũ hoặc lưu thành bản mới", "bad_mode")
    paths = _paths(data.get("paths"))
    if not paths:
        raise ApiError(400, "Chọn ít nhất một file hoặc thư mục nguồn", "no_paths")
    return {"paths": paths, "dest": dest, "copy_mode": mode}


def _reject_duplicate(user_id, job_type, params, agent_id=None):
    """Bam 2 lan / gui lai cung 1 yeu cau -> khong tao them job giong het dang cho/chay (tren cung may)."""
    # loc theo may ngay trong SQL: hang nghin job dang cho tren tram may khong bi doc + giai JSON moi lan tao job
    with database.get_db() as conn:
        rows = conn.execute("SELECT params FROM jobs WHERE user_id=? AND job_type=? AND agent_id IS ? "
                            "AND status IN ('pending','running')", (user_id, job_type, agent_id)).fetchall()
    for r in rows:
        if (_loads(r["params"], {}) or {}) == params:
            raise ApiError(409, "Tác vụ giống hệt đang chờ hoặc đang chạy", "duplicate")


def longpoll_limit():
    """So long-poll dong thoi toi da; vuot -> agent duoc tra loi ngay (van nhan job / yeu cau dang cho neu co) kem
    'thu lai sau N giay' (503 + Retry-After) - may do thanh hoi ngan, khong giu socket.
    = min(luong tru phan de danh, NUA so ket noi): nua con lai cho bao tien do, tai len, app quan tri, keep-alive.
    Windows (480 ket noi): 240 - do tai 300 may giu 300 long-poll thi cac yeu cau ngan het cho, bi tu choi ket noi."""
    threads = config.SERVER_THREADS - max(config.LONGPOLL_RESERVE, config.SERVER_THREADS // 8)
    return max(1, min(threads, config.CONNECTION_LIMIT // 2))


def _agent_names(user_id, agents=None):
    return {a["id"]: database.agent_label(a) for a in (agents if agents is not None else database.list_agents(user_id))}


def _float(v, default, lo, hi):
    try:
        return max(lo, min(float(v if v not in (None, "") else default), hi))
    except (TypeError, ValueError):
        return default


def user_dir(user_id):
    d = os.path.join(config.STORAGE_DIR, f"user_{int(user_id)}")
    os.makedirs(d, exist_ok=True)
    return d


class LoginLimiter:
    """Sai mat khau 5 lan -> khoa IP 60 giay."""
    MAX_TRACKED = 10_000  # quet tu rat nhieu IP: khong de bang dem phinh mai trong bo nho

    def __init__(self, max_fails=5, lock_seconds=60):
        self.max_fails, self.lock_seconds = max_fails, lock_seconds
        self.state, self.lock = {}, threading.Lock()

    def blocked(self, ip):
        with self.lock:
            fails, until = self.state.get(ip, (0, 0))
            return max(0, int(until - time.time()))

    def fail(self, ip):
        with self.lock:
            if len(self.state) >= self.MAX_TRACKED:  # bo cac IP khong con bi khoa (giu cac IP dang bi khoa)
                now = time.time()
                self.state = {k: v for k, v in self.state.items() if v[1] > now}
            fails, _ = self.state.get(ip, (0, 0))
            fails += 1
            until = time.time() + self.lock_seconds if fails >= self.max_fails else 0
            self.state[ip] = (0 if until else fails, until)

    def ok(self, ip):
        with self.lock:
            self.state.pop(ip, None)


# --- app

def create_app(start_scheduler=False):
    config.ensure_dirs()
    app = Flask(__name__, static_folder="static", template_folder="templates")
    app.config.update(
        SECRET_KEY=_secret_key(), SESSION_COOKIE_NAME="bks_session", SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=config.COOKIE_SECURE,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12), MAX_CONTENT_LENGTH=None,
        SEND_FILE_MAX_AGE_DEFAULT=0)
    app.json.ensure_ascii = False
    limiter = LoginLimiter()
    enroll_limiter = LoginLimiter(max_fails=10, lock_seconds=300)
    wake = agenthub.Wakeups()  # danh thuc DUNG may dang cho (job moi / yeu cau dieu khien)
    hub = agenthub.AgentHub(connected_ttl=config.AGENT_ONLINE_SECONDS, wakeups=wake)
    signal = agenthub.JobSignal(wake)
    database.job_listeners[:] = [signal.notify]  # job moi -> danh thuc agent dang long-poll
    # long-poll dong thoi toi da (so luong - phan de danh cho app quan tri); vuot -> agent thu lai sau
    gate = agenthub.LongPollGate(longpoll_limit())
    app.config["hub"], app.config["job_signal"], app.config["longpoll_gate"] = hub, signal, gate
    touched = {}  # agent_id -> (monotonic, ip, chu ky lan ghi day du) - bot ghi last_seen lap lai vao CSDL
    touched_lock = threading.Lock()

    created_pw = database.init_db()
    if created_pw and config.ADMIN_PASSWORD and created_pw == config.ADMIN_PASSWORD:
        log.warning("Tạo tài khoản quản trị lần đầu: admin (mật khẩu lấy từ BACKUP_ADMIN_PASSWORD)")
    elif created_pw:
        # mat khau ngau nhien: chi ghi ra file (chi chu so huu doc duoc) va man hinh console, KHONG vao file log
        pw_file = os.path.join(config.INSTANCE_DIR, "admin_password.txt")
        os.makedirs(config.INSTANCE_DIR, exist_ok=True)
        with open(pw_file, "w", encoding="utf-8") as f:
            f.write(f"admin / {created_pw}\n")
        restrict_to_owner(pw_file)
        log.warning("Tạo tài khoản quản trị lần đầu: admin - mật khẩu ở %s (đổi mật khẩu rồi xoá file này)", pw_file)
        print(f"Mật khẩu admin lần đầu: {created_pw}", file=sys.stderr)

    # --- loi + header
    @app.errorhandler(ApiError)
    def _api_error(e):
        return jsonify({"error": e.code, "message": e.message}), e.status

    @app.errorhandler(404)
    def _not_found(e):
        if request.path.startswith("/api/"):
            return jsonify({"error": "not_found", "message": "Không tìm thấy"}), 404
        return e

    @app.errorhandler(405)
    def _not_allowed(e):
        return jsonify({"error": "method_not_allowed", "message": "Phương thức không được phép"}), 405

    @app.after_request
    def _headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if request.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    # --- xac thuc UI
    def ui_auth(admin=False):
        def deco(f):
            @wraps(f)
            def wrapper(*a, **kw):
                uid = session.get("uid")
                user = database.get_user_by_id(uid) if uid else None
                if not user or session.get("pw") != user["password"][-16:]:
                    session.clear()
                    raise ApiError(401, "Phiên đăng nhập đã hết, hãy đăng nhập lại", "unauthorized")
                if request.method in WRITE_METHODS:
                    sent = request.headers.get("X-CSRF-Token", "")
                    if not hmac.compare_digest(sent, session.get("csrf", "")):
                        raise ApiError(403, "Thiếu hoặc sai mã CSRF, hãy tải lại trang", "csrf")
                if admin and user["role"] != "admin":
                    raise ApiError(403, "Chỉ quản trị viên được làm việc này", "forbidden")
                g.user = user
                return f(*a, **kw)
            return wrapper
        return deco

    def agent_auth(f):
        """Chi may da dang ky: X-Agent-Id + X-Agent-Key (khoa rieng tung may; khoa / go may la thu hoi ngay).
        Token tai khoan (X-Auth-Token) KHONG con dung cho agent: lo token mot may tram khong mo duoc ca tai khoan."""
        @wraps(f)
        def wrapper(*a, **kw):
            h = request.headers
            uid_h, key_h = h.get("X-Agent-Id", ""), h.get("X-Agent-Key", "")
            g.agent = None
            ag = database.authenticate_agent(uid_h, key_h) if uid_h and key_h else None
            if not ag:
                if uid_h and key_h:
                    msg = ("Khoá máy không hợp lệ hoặc máy đã bị gỡ khỏi hệ thống - muốn dùng lại cần mã đăng ký mới "
                           "(app quản trị > Máy trạm > Thêm máy)")
                elif h.get("X-Auth-Token"):
                    msg = ("Token tài khoản không còn dùng cho agent - đăng ký máy bằng mã đăng ký "
                           "(app quản trị > Máy trạm > Thêm máy)")
                else:
                    msg = "Thiếu khoá máy - agent phải đăng ký bằng mã đăng ký trước"
                raise ApiError(401, msg, "agent_unauthorized")
            if ag.get("disabled"):
                raise ApiError(403, "Máy này đã bị khoá trên server", "agent_disabled")
            user = database.get_user_by_id(ag["user_id"])
            if not user:
                raise ApiError(401, "Tài khoản của máy không còn", "agent_unauthorized")
            g.agent_user, g.agent = user, ag
            return f(*a, **kw)
        return wrapper

    def _agent_info():
        h = request.headers
        info = {}
        if h.get("X-Agent-Engine"):
            info["engine"] = h.get("X-Agent-Engine", "")[:10]
        if h.get("X-Agent-Elevated"):
            info["elevated"] = h.get("X-Agent-Elevated") == "1"
        if h.get("X-Agent-OS"):
            info["os"] = h.get("X-Agent-OS", "")[:120]
        return info or None

    def _touch_agent(current_job=..., seen_only=False):
        """Cap nhat 'lan cuoi thay' cua may dang goi va tra ve id ban ghi agent cua no."""
        h = request.headers
        aid, ip = g.agent["id"], request.remote_addr
        kw = {"version": h.get("X-Agent-Version", "")[:20] or None, "platform": h.get("X-Agent-Platform", "")[:120] or None,
              "info": _agent_info(), "current_job": current_job}
        sig = None if seen_only else repr(sorted(kw.items(), key=lambda x: x[0]))
        now = time.monotonic()
        with touched_lock:
            last = touched.get(aid)
            fresh = last and now - last[0] < TOUCH_EVERY and last[1] == ip and (seen_only or last[2] == sig)
        if not fresh:
            database.touch_agent_row(aid, ip=ip, seen_only=seen_only, **({} if seen_only else kw))
            with touched_lock:
                touched[aid] = (now, ip, sig if sig is not None else (last[2] if last else None))
        return aid

    def _agent_id():
        """Id ban ghi agent cua may dang goi (khong doi current_job)."""
        return g.agent["id"]

    # --- trang
    @app.get("/")
    def index():
        return render_template("app.html", version=config.VERSION)

    @app.get("/api/ping")
    def api_ping():
        return jsonify({"ok": True, "time": database.now_iso(), "version": config.VERSION})

    # --- phien
    def _session_payload(user):
        return {"user": user_out(user), "csrf": session["csrf"], "version": config.VERSION,
                "components": config.BACKUP_COMPONENTS, "default_paths": config.DEFAULT_BACKUP_PATHS,
                "server": {"hostname": platform.node(), "version": config.VERSION,
                           "features": ["agents", "rpc", "kho-proxy", "cloud-s3", "long-poll"]}}

    @app.get("/api/ui/session")
    def ui_session():
        uid = session.get("uid")
        user = database.get_user_by_id(uid) if uid else None
        if not user or session.get("pw") != user["password"][-16:]:
            raise ApiError(401, "Chưa đăng nhập", "unauthorized")
        return jsonify(_session_payload(user))

    @app.post("/api/ui/login")
    def ui_login():
        ip = request.remote_addr or "?"
        wait = limiter.blocked(ip)
        if wait:
            raise ApiError(429, f"Sai quá nhiều lần, thử lại sau {wait} giây", "rate_limited")
        data = _body()
        user = database.authenticate(str(data.get("username", "")).strip(), str(data.get("password", "")))
        if not user:
            limiter.fail(ip)
            raise ApiError(401, "Sai tên đăng nhập hoặc mật khẩu", "bad_credentials")
        limiter.ok(ip)
        user = database.get_user_by_id(user["id"])
        session.clear()
        session.permanent = True
        session.update(uid=user["id"], csrf=secrets.token_urlsafe(24), pw=user["password"][-16:])
        log.info("Đăng nhập: %s từ %s", user["username"], ip)
        return jsonify(_session_payload(user))

    @app.post("/api/ui/logout")
    def ui_logout():
        session.clear()
        return jsonify({"ok": True})

    # --- tong quan
    @app.get("/api/ui/overview")
    @ui_auth()
    def ui_overview():
        uid = g.user["id"]
        st = database.backup_stats(uid)
        active = database.active_job(uid)
        agents = database.list_agents(uid)  # doc 1 lan, dung chung cho ca trang tong quan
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
            "agents": [agent_out(a, hub) for a in agents],
            "jobs": [job_out(j, names) for j in database.list_jobs(uid, 8)],
            "backups": [backup_out(b) for b in database.list_backups(uid, 5)],
            "next_schedule": schedule_out(nxt, names) if nxt else None,
            "disk": disk, "server_time": database.now_iso(),
            "v2": monitor.overview_v2(uid, hub, agents),
            "events": [event_out(e) for e in database.list_events(uid, 12)],
            "alerts_open": database.count_open_alerts(uid),
            "cloud": cloud.summary() if g.user["role"] == "admin" else None,
        })

    # --- backup / restore
    @app.get("/api/ui/backups")
    @ui_auth()
    def ui_backups():
        """Moi nhat truoc, theo trang: limit (mac dinh 500, toi da 5000), offset; agent_id: chi ban cua may do;
        total = tong so ban khop bo loc."""
        uid = g.user["id"]
        limit = _int(request.args.get("limit"), 500, 1, 5000)
        offset = _int(request.args.get("offset"), 0, 0, 2 ** 31)
        status = request.args.get("status") or None
        agent = None
        if request.args.get("agent_id"):
            a = database.get_agent(_int(request.args.get("agent_id"), 0, 0, 2 ** 31))
            if not a or a["user_id"] != uid:
                raise ApiError(404, "Không tìm thấy máy", "not_found")
            agent = (a["id"], a["hostname"])
        rows = database.list_backups(uid, limit, offset=offset, status=status, agent=agent)
        return jsonify({"backups": [backup_out(b) for b in rows], "total": database.count_backups(uid, status, agent),
                        "limit": limit, "offset": offset})

    def _target_agent(data, default=None):
        """May se chay job. Khong chon: dung `default`; tai khoan chi co 1 may thi giao cho may do;
        con lai None (may nao nhan truoc - cach cu). Chon may cua nguoi khac / may bi khoa -> loi."""
        v = data.get("agent_id") if isinstance(data, dict) else None
        if v in (None, "", 0, "0"):
            if default:
                a = database.get_agent(default)
                if a and a["user_id"] == g.user["id"] and not a.get("disabled"):
                    return default
            agents = [a for a in database.list_agents(g.user["id"]) if not a.get("disabled")]
            return agents[0]["id"] if len(agents) == 1 else None
        aid = _int(v, 0, 0, 2 ** 31)
        a = database.get_agent(aid)
        if not a or a["user_id"] != g.user["id"]:
            raise ApiError(404, "Không tìm thấy máy đã chọn", "no_agent")
        if a.get("disabled"):
            raise ApiError(409, f"Máy {database.agent_label(a)} đang bị khoá", "agent_disabled")
        return aid

    def _new_job(job_type, params, agent_id=None, backup_id=None, check_dup=True):
        if check_dup:
            _reject_duplicate(g.user["id"], job_type, params, agent_id)
        jid = database.create_job(g.user["id"], job_type, params, backup_id=backup_id, agent_id=agent_id)
        return jsonify({"job": job_out(database.get_job(jid), _agent_names(g.user["id"]))}), 201

    @app.post("/api/ui/backups")
    @ui_auth()
    def ui_backup_create():
        data = _body()
        comps = _components(data.get("components"))
        params = {"components": comps, "paths": None, **_copy_options(data, comps)}
        return _new_job("backup", params, _target_agent(data))

    @app.post("/api/ui/backups/<int:backup_id>/restore")
    @ui_auth()
    def ui_restore(backup_id):
        b = database.get_backup(backup_id)
        if not b or b["user_id"] != g.user["id"]:
            raise ApiError(404, "Không tìm thấy bản sao lưu", "not_found")
        if b["status"] != "completed":
            raise ApiError(409, "Bản sao lưu chưa hoàn tất", "not_completed")
        data = _body()
        target = data.get("target_dir") or None
        if target is not None and (not isinstance(target, str) or len(target) > 1024):
            raise ApiError(400, "Thư mục đích không hợp lệ", "bad_target")
        params = {"filename": b["filename"], "dry_run": bool(data.get("dry_run")),
                  "delete_extra": bool(data.get("delete_extra")), "target_dir": target,
                  "restore_system": bool(data.get("restore_system", True))}
        if data.get("include") is not None:
            return _download(b, data, params)
        if backup_kind(b["filename"]) == "copy":  # ban sao chep: agent chep nguoc tu noi luu
            params["copy_items"] = (backup_out(b).get("copy") or {}).get("items") or []
        # mac dinh khoi phuc ve CHINH may da tao ban sao luu; chon may khac = dung lai tren may moi (K2)
        return _new_job("restore", params, _target_agent(data, default=b.get("agent_id")), backup_id=backup_id)

    def _include_list(v):
        """Cac muc chon de tai ve: duong dan trong ban sao luu (dau '/'), 1..1000 muc, khong '..'."""
        if not isinstance(v, list) or not v or len(v) > 1000:
            raise ApiError(400, "Danh sách mục cần tải không hợp lệ (1-1000 mục)", "bad_include")
        out = []
        for p in v:
            c = p.replace("\\", "/").strip("/") if isinstance(p, str) else ""
            if not c or len(c) > 4096 or any(x in ("", ".", "..") for x in c.split("/")):
                raise ApiError(400, f"Mục cần tải không hợp lệ: {str(p)[:200]}", "bad_include")
            out.append(c)
        if sum(map(len, out)) > 256 * 1024:
            raise ApiError(400, "Chọn quá nhiều mục - hãy chọn thư mục chứa chúng", "bad_include")
        return list(dict.fromkeys(out))

    def _download(b, data, params):
        """Tai ve cac file / thu muc chon trong app (ban kho v2): agent may nhan chi tai mau cua dung cac muc do, giai
        ma tai may roi ghi vao thu muc dich. Server va cloud chi chuyen du lieu da ma hoa. Ghi nhat ky ai tai gi."""
        include = _include_list(data.get("include"))
        if backup_kind(b["filename"]) != "v2":
            raise ApiError(400, "Chỉ tải từng file được với bản sao lưu kho v2", "not_v2")
        if not params["target_dir"]:
            raise ApiError(400, "Chọn thư mục để lưu file tải về", "need_target")
        aid = _target_agent(data, default=b.get("agent_id"))
        if not aid:
            raise ApiError(400, "Chọn máy nhận file", "need_agent")
        params.update(include=include, delete_extra=False, restore_system=False)
        resp = _new_job("restore", params, aid, backup_id=b["id"])
        names = ", ".join(p.rsplit("/", 1)[-1] for p in include[:5]) + (
            f" và {len(include) - 5} mục khác" if len(include) > 5 else "")
        database.add_event("restore", f"Yêu cầu tải {len(include)} mục từ bản #{b['id']}",
                           f"Bởi {g.user['username']}, về {params['target_dir']} trên máy "
                           f"{database.agent_label(database.get_agent(aid))}: {names}", "info", g.user["id"])
        return resp

    BROWSE_TIMEOUT = 120.0  # lan dau mo snapshot lon qua proxy kho co the mat vai chuc giay; sau do agent giu danh muc

    def _browse_agents(b, want=None):
        """May se mo ban sao luu: may da tao ban nay truoc, roi may khac dang chay kho v2 (toi da 3 may)."""
        agents = [a for a in database.list_agents(g.user["id"]) if not a.get("disabled")]
        if want:
            agents = [a for a in agents if str(a["id"]) == str(want)]
            if not agents:
                raise ApiError(404, "Không tìm thấy máy đã chọn", "no_agent")
        live = [a for a in agents if hub.is_connected(a["id"])]
        if not live:
            raise ApiError(503, "Không có máy nào đang trực tuyến để mở bản sao lưu - cần một agent có mật khẩu kho "
                                "đang chạy", "agent_offline")
        live.sort(key=lambda a: (a["id"] != b.get("agent_id"), (_loads(a.get("info"), {}) or {}).get("engine") != "v2"))
        return live[:3]

    @app.get("/api/ui/backups/<int:backup_id>/files")
    @ui_auth()
    def ui_backup_files(backup_id):
        """
        Xem trong ban sao luu kho v2 co file gi: tung thu muc (path), tim theo ten (q), phan trang (offset, limit).
        Server khong giu mat khau kho nen nho mot agent dang truc tuyen (uu tien may da tao ban nay) mo snapshot qua
        kenh dieu khien - agent chi giai ma danh sach ten / kich thuoc / ngay sua, khong doc noi dung file; noi dung
        van ma hoa trong kho va cloud, chi giai ma khi tai ve. Server khong luu lai danh sach.
        """
        b = database.get_backup(backup_id)
        if not b or b["user_id"] != g.user["id"]:
            raise ApiError(404, "Không tìm thấy bản sao lưu", "not_found")
        if b["status"] != "completed":
            raise ApiError(409, "Bản sao lưu chưa hoàn tất", "not_completed")
        if backup_kind(b["filename"]) != "v2":
            raise ApiError(400, "Chỉ xem danh sách file được với bản sao lưu kho v2", "not_v2")
        params = {"filename": b["filename"], "path": request.args.get("path", "")[:4096],
                  "q": request.args.get("q", "").strip()[:200],
                  "offset": _int(request.args.get("offset"), 0, 0, 10 ** 9),
                  "limit": _int(request.args.get("limit"), 500, 1, 2000)}
        errors = []
        deadline = time.monotonic() + BROWSE_TIMEOUT  # tong cho moi may thu, khong nhan 3: app chi cho ~2 phut
        for a in _browse_agents(b, request.args.get("agent_id")):
            name = database.agent_label(a)
            left = deadline - time.monotonic()
            if left < 5:
                errors.append(f"{name}: hết thời gian chờ")
                break
            try:
                res = hub.call(a["id"], "v2.ls", params, timeout=left)
            except RuntimeError as e:  # may tat giua chung / het gio / kho cua may nay khong co ban nay -> may sau
                errors.append(f"{name}: {e}")
                continue
            if not isinstance(res, dict):  # agent loi / khac phien ban: thu may sau
                errors.append(f"{name}: trả lời không hợp lệ")
                continue
            if res.get("error") == "not_found":
                raise ApiError(404, str(res.get("message") or "Bản sao lưu không có thư mục này"), "not_found")
            return jsonify({**res, "agent_id": a["id"], "agent_name": name})
        raise ApiError(502, "Không mở được bản sao lưu: " + "; ".join(errors), "browse_failed")

    @app.get("/api/ui/jobs")
    @ui_auth()
    def ui_jobs():
        limit = _int(request.args.get("limit"), 30, 1, 500)
        names = _agent_names(g.user["id"])
        aid = _int(request.args.get("agent_id"), 0, 0, 2 ** 31) if request.args.get("agent_id") else None
        jobs = database.list_jobs(g.user["id"], limit, agent_id=aid)  # loc theo may trong SQL (du `limit` dong)
        return jsonify({"jobs": [job_out(j, names) for j in jobs]})

    @app.get("/api/ui/jobs/<int:job_id>")
    @ui_auth()
    def ui_job_get(job_id):
        j = database.get_job(job_id)
        if not j or j["user_id"] != g.user["id"]:
            raise ApiError(404, "Không tìm thấy tác vụ", "not_found")
        return jsonify({"job": job_out(j, _agent_names(g.user["id"]))})

    @app.post("/api/ui/jobs/<int:job_id>/retry")
    @ui_auth()
    def ui_job_retry(job_id):
        """Chay lai tac vu sao luu that bai / bi huy (cung nguon, noi luu, may). force=true: bo qua cong chan bat
        thuong DUY NHAT lan nay - khi quan tri da kiem tra thay doi hang loat la co chu dich; ghi su kien ai bo qua."""
        j = database.get_job(job_id)
        if not j or j["user_id"] != g.user["id"]:
            raise ApiError(404, "Không tìm thấy tác vụ", "not_found")
        if j["job_type"] != "backup" or j["status"] not in ("failed", "cancelled"):
            raise ApiError(409, "Chỉ chạy lại được tác vụ sao lưu đã thất bại hoặc bị huỷ", "not_retryable")
        params = {k: v for k, v in (_loads(j.get("params"), {}) or {}).items() if k != "force"}
        if _json_obj().get("force") is True:
            params["force"] = True
            notify.notify("anomaly", f"Bỏ qua cổng chặn bất thường cho tác vụ #{job_id}",
                          f"Bởi {g.user['username']}: chạy lại sao lưu không chặn lần này", "warn", g.user["id"],
                          buttons=False)
        return _new_job("backup", params, j.get("agent_id"))

    @app.post("/api/ui/jobs/<int:job_id>/cancel")
    @ui_auth()
    def ui_job_cancel(job_id):
        j = database.get_job(job_id)
        if not j or j["user_id"] != g.user["id"]:
            raise ApiError(404, "Không tìm thấy tác vụ", "not_found")
        return jsonify({"job": job_out(database.cancel_job(job_id), _agent_names(g.user["id"]))})

    # --- may tram (agent): danh sach, doi ten, khoa, go, them may moi
    def _own_agent(aid):
        a = database.get_agent(aid)
        if not a or (a["user_id"] != g.user["id"] and g.user["role"] != "admin"):
            raise ApiError(404, "Không tìm thấy máy", "not_found")
        return a

    @app.get("/api/ui/agents")
    @ui_auth()
    def ui_agents():
        uid = g.user["id"]
        agents = database.list_agents(uid)
        per = {m.get("agent_id"): m for m in monitor.machines(uid, hub, agents=agents)}
        out = []
        for a in agents:
            d = agent_out(a, hub)
            m = per.get(a["id"]) or {}
            d.update(last_backup=ts(m.get("last_backup")), rpo=m.get("rpo"))
            out.append(d)
        return jsonify({"agents": out})

    @app.patch("/api/ui/agents/<int:aid>")
    @ui_auth()
    def ui_agent_update(aid):
        _own_agent(aid)
        d = _body()
        database.update_agent(aid, display_name=d["display_name"] if "display_name" in d else ...,
                              disabled=bool(d["disabled"]) if "disabled" in d else None)
        return jsonify({"agent": agent_out(database.get_agent(aid), hub)})

    @app.delete("/api/ui/agents/<int:aid>")
    @ui_auth()
    def ui_agent_delete(aid):
        a = _own_agent(aid)
        database.delete_agent(aid)
        hub.forget(aid)
        database.add_event("agent", f"Đã gỡ máy {database.agent_label(a)}",
                           f"Bởi {g.user['username']}. Khoá của máy hết hiệu lực; thêm lại máy cần mã đăng ký mới.",
                           "info", a["user_id"])
        return jsonify({"ok": True})

    def _rpc(aid, method, params=None, timeout=12.0):
        a = _own_agent(aid)
        try:
            return hub.call(aid, method, params, timeout=timeout)
        except agenthub.AgentUnavailable as e:
            raise ApiError(503, f"{database.agent_label(a)}: {e}", "agent_offline") from None
        except agenthub.RpcTimeout as e:
            raise ApiError(504, f"{database.agent_label(a)}: {e}", "agent_timeout") from None
        except RuntimeError as e:
            raise ApiError(502, f"{database.agent_label(a)}: {e}", "agent_error") from None

    @app.get("/api/ui/agents/<int:aid>/fs/quick")
    @ui_auth()
    def ui_agent_fs_quick(aid):
        return jsonify(_rpc(aid, "fs.quick"))

    @app.get("/api/ui/agents/<int:aid>/fs/list")
    @ui_auth()
    def ui_agent_fs_list(aid):
        return jsonify(_rpc(aid, "fs.list", {"path": request.args.get("path", "")[:1024]}))

    @app.get("/api/ui/agents/<int:aid>/sysinfo")
    @ui_auth()
    def ui_agent_sysinfo(aid):
        return jsonify(_rpc(aid, "sysinfo", timeout=20))

    def _agent_server_url():
        """Dia chi server cho may tram (Tailscale/LAN, khong phai 127.0.0.1): (url, public_url, cac dia chi tim thay)."""
        addrs = netinfo.server_addresses(request.host.rsplit(":", 1)[-1] if ":" in request.host else config.SERVER_PORT)
        public = database.get_setting("public_url") or None
        url = public or (request.host_url.rstrip("/") if not netinfo.is_loopback_url(request.host_url)
                         else addrs["recommended"])
        return url, public, addrs

    @app.get("/api/ui/enroll")
    @ui_auth()
    def ui_enroll_info():
        """Dia chi server de them may moi. Ma dang ky tao rieng: POST /api/ui/enroll-tokens (khong con token tai khoan)."""
        url, public, addrs = _agent_server_url()
        return jsonify({"server_url": url, "public_url": public, "addresses": addrs})

    @app.get("/api/ui/enroll-tokens")
    @ui_auth()
    def ui_enroll_tokens():
        return jsonify({"tokens": [enroll_token_out(t) for t in database.list_enroll_tokens(g.user["id"])]})

    @app.post("/api/ui/enroll-tokens")
    @ui_auth()
    def ui_enroll_token_create():
        """Tao ma dang ky may cho tai khoan dang dang nhap. hours: hieu luc (1..720, mac dinh 24); uses: so may dung
        duoc (1..1000, mac dinh 1); server_url: dia chi ghi vao cau hinh mau. Ma chi tra ve MOT lan."""
        d = _json_obj()
        hours = _int(d.get("hours"), 24, 1, database.ENROLL_MAX_HOURS)
        uses = _int(d.get("uses"), 1, 1, database.ENROLL_MAX_USES)
        note = str(d.get("note") or "").strip()[:80] or None
        url = str(d.get("server_url") or "").strip().rstrip("/")
        if url and not re.fullmatch(r"https?://[A-Za-z0-9.\-\[\]:]+(:\d{1,5})?", url):
            raise ApiError(400, "Địa chỉ dạng http://ten-may.tailnet.ts.net:5000", "bad_url")
        url = url or _agent_server_url()[0]
        t, code = database.create_enroll_token(g.user["id"], hours, uses, note, g.user["username"])
        log.info("Tạo mã đăng ký #%s (%s lượt, %s giờ) cho %s", t["id"], uses, hours, g.user["username"])
        return jsonify({"token": enroll_token_out(t), "code": code, "server_url": url,
                        "config_text": agent_config_text(url, code, t),
                        "install_cmd": (f"powershell -ExecutionPolicy Bypass -File deploy\\agent\\cai_dat_agent.ps1 "
                                        f"-ServerUrl {url} -Token {code}")}), 201

    @app.delete("/api/ui/enroll-tokens/<int:tid>")
    @ui_auth()
    def ui_enroll_token_revoke(tid):
        t = database.get_enroll_token(tid)
        if not t or (t["user_id"] != g.user["id"] and g.user["role"] != "admin"):
            raise ApiError(404, "Không tìm thấy mã đăng ký", "not_found")
        database.revoke_enroll_token(tid)
        return jsonify({"token": enroll_token_out(database.get_enroll_token(tid))})

    @app.post("/api/ui/settings/public-url")
    @ui_auth(admin=True)
    def ui_set_public_url():
        url = str(_body().get("url") or "").strip().rstrip("/")
        if url and not re.fullmatch(r"https?://[A-Za-z0-9.\-\[\]:]+(:\d{1,5})?", url):
            raise ApiError(400, "Địa chỉ dạng http://ten-may.tailnet.ts.net:5000", "bad_url")
        if url and netinfo.is_loopback_url(url):
            raise ApiError(400, "Không dùng 127.0.0.1/localhost: máy khác không truy cập được địa chỉ này", "loopback")
        database.set_setting("public_url", url or None)
        return jsonify({"public_url": url or None})

    # --- su kien / thong bao
    @app.get("/api/ui/events")
    @ui_auth()
    def ui_events():
        limit = _int(request.args.get("limit"), 50, 1, 500)
        return jsonify({"events": [event_out(e) for e in database.list_events(g.user["id"], limit,
                                                                              request.args.get("open") == "1")],
                        "alerts_open": database.count_open_alerts(g.user["id"])})

    @app.post("/api/ui/events/<int:eid>/ack")
    @ui_auth()
    def ui_event_ack(eid):
        e = database.get_event(eid)
        if not e or (e["user_id"] not in (None, g.user["id"]) and g.user["role"] != "admin"):
            raise ApiError(404, "Không tìm thấy sự kiện", "not_found")
        verdict = _body().get("verdict")
        if verdict not in database.ACK_VALUES:
            raise ApiError(400, "Chọn 'binh_thuong' hoặc 'su_co'", "bad_verdict")
        ev = database.ack_event(eid, verdict, g.user["username"])
        notify.after_web_ack(ev)  # bo nut tren tin Telegram tuong ung (neu da gui)
        return jsonify({"event": event_out(ev)})

    # --- kho v2: trang thai + viec cho agent
    @app.get("/api/ui/kho")
    @ui_auth()
    def ui_kho():
        return jsonify({"kho": monitor.kho_stats(force=request.args.get("refresh") == "1"),
                        "dedup": monitor.dedup(database.list_backups(g.user["id"], 300)), "rpo_hours": config.RPO_HOURS})

    @app.post("/api/ui/kho/verify")
    @ui_auth()
    def ui_kho_verify():
        d = _json_obj()
        return _new_job("verify", {"sample": _int(d.get("sample") or 20, 20, 1, 500)}, _target_agent(d))

    @app.post("/api/ui/kho/check")
    @ui_auth()
    def ui_kho_check():
        d = _json_obj()
        return _new_job("check", {"full": bool(d.get("full"))}, _target_agent(d))

    # --- lich
    def _own_schedule(sid):
        s = scheduler.get_schedule(sid)
        if not s or (s["user_id"] != g.user["id"] and g.user["role"] != "admin"):
            raise ApiError(404, "Không tìm thấy lịch", "not_found")
        return s

    @app.get("/api/ui/schedules")
    @ui_auth()
    def ui_schedules():
        names = _agent_names(g.user["id"])
        return jsonify({"schedules": [schedule_out(s, names) for s in scheduler.list_schedules(g.user["id"])]})

    @app.post("/api/ui/schedules")
    @ui_auth()
    def ui_schedule_create():
        d = _body()
        name = str(d.get("name", "")).strip()[:80]
        stype = d.get("schedule_type")
        if not name:
            raise ApiError(400, "Hãy đặt tên cho lịch", "no_name")
        if stype not in scheduler.TYPES:
            raise ApiError(400, "Kiểu lịch không hợp lệ", "bad_type")
        hours = _int(d.get("interval_hours") or 24, 24, 1, 720)
        tod = str(d.get("time_of_day") or "02:00")
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", tod):
            raise ApiError(400, "Giờ chạy phải dạng HH:MM", "bad_time")
        dow = _int(d.get("day_of_week") or 0, 0, 0, 6)
        jt = d.get("job_type") if d.get("job_type") in scheduler.JOB_TYPES else "backup"
        comps = _components(d.get("components") or config.BACKUP_COMPONENTS) if jt == "backup" else []
        opts = _copy_options(d, comps)
        sid = scheduler.create_schedule(g.user["id"], name, stype, hours, tod, dow, opts.get("paths"),
                                        comps, job_type=jt,
                                        options={k: opts[k] for k in ("dest", "copy_mode") if k in opts} or None,
                                        agent_id=_target_agent(d))
        return jsonify({"schedule": schedule_out(scheduler.get_schedule(sid), _agent_names(g.user["id"]))}), 201

    @app.post("/api/ui/schedules/<int:sid>/toggle")
    @ui_auth()
    def ui_schedule_toggle(sid):
        _own_schedule(sid)
        scheduler.toggle_schedule(sid)
        return jsonify({"schedule": schedule_out(scheduler.get_schedule(sid), _agent_names(g.user["id"]))})

    @app.post("/api/ui/schedules/<int:sid>/run")
    @ui_auth()
    def ui_schedule_run(sid):
        s = _own_schedule(sid)
        jid = database.create_job(s["user_id"], s.get("job_type") or "backup", scheduler.job_params(s),
                                  agent_id=s.get("agent_id"))
        return jsonify({"job": job_out(database.get_job(jid), _agent_names(g.user["id"]))}), 201

    @app.delete("/api/ui/schedules/<int:sid>")
    @ui_auth()
    def ui_schedule_delete(sid):
        _own_schedule(sid)
        scheduler.delete_schedule(sid)
        return jsonify({"ok": True})

    # --- mang: profile + router MikroTik
    def _net_err(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except netstore.InputError as e:
            raise ApiError(400, str(e), "bad_input") from None

    def _own_profile(pid):
        p = netstore.get_profile(pid)
        if not p or p["user_id"] != g.user["id"]:
            raise ApiError(404, "Không tìm thấy profile", "not_found")
        return p

    def _own_router(rid):
        r = netstore.get_router(rid)
        if not r or r["user_id"] != g.user["id"]:
            raise ApiError(404, "Không tìm thấy thiết bị", "not_found")
        return r

    def _net_job(job_type, params, data=None):
        """data: than request (co the co agent_id = may chup/ap profile, may di SSH toi router)."""
        return _new_job(job_type, params, _target_agent(data if data is not None else _json_obj()))

    @app.get("/api/ui/net/profiles")
    @ui_auth()
    def ui_profiles():
        return jsonify({"profiles": [netstore.profile_out(p) for p in netstore.list_profiles(g.user["id"])],
                        "components": netstore.PROFILE_COMPONENTS})

    @app.get("/api/ui/net/profiles/<int:pid>")
    @ui_auth()
    def ui_profile_get(pid):
        return jsonify({"profile": netstore.profile_out(_own_profile(pid), full=True)})

    @app.post("/api/ui/net/profiles")
    @ui_auth()
    def ui_profile_create():
        """mode: capture (agent chup cau hinh hien tai) | manual (form) | import (noi dung JSON)."""
        d = _body()
        name = _net_err(netstore.check_name, d.get("name"))
        desc = str(d.get("description") or "").strip()[:300]
        mode = d.get("mode")
        if netstore.name_taken(g.user["id"], name):
            raise ApiError(409, f"Đã có profile tên '{name}'", "exists")
        if mode == "capture":
            comps = _pick(d.get("components") or netstore.PROFILE_COMPONENTS, netstore.PROFILE_COMPONENTS)
            if not comps:
                raise ApiError(400, "Chọn ít nhất một thành phần", "no_components")
            return _net_job("net_capture", {"name": name, "description": desc, "components": comps})
        if mode == "manual":
            state = _net_err(netstore.manual_state, d)
        elif mode == "import":
            state = d.get("state")
        else:
            raise ApiError(400, "Kiểu tạo profile không hợp lệ", "bad_mode")
        pid = _net_err(netstore.save_profile, g.user["id"], name, state, mode, desc)
        return jsonify({"profile": netstore.profile_out(netstore.get_profile(pid))}), 201

    @app.patch("/api/ui/net/profiles/<int:pid>")
    @ui_auth()
    def ui_profile_update(pid):
        p = _own_profile(pid)
        d = _body()
        name = _net_err(netstore.check_name, d["name"]) if "name" in d else None
        if name and netstore.name_taken(g.user["id"], name, except_id=pid):
            raise ApiError(409, f"Đã có profile tên '{name}'", "exists")
        if d.get("adapters") is not None or d.get("routes") is not None:  # sua noi dung (kieu nhap tay)
            _net_err(netstore.save_profile, g.user["id"], p["name"], _net_err(netstore.manual_state, d), "manual",
                     profile_id=pid)
        netstore.update_profile_meta(pid, name, str(d["description"]).strip()[:300] if "description" in d else None)
        return jsonify({"profile": netstore.profile_out(netstore.get_profile(pid))})

    @app.post("/api/ui/net/profiles/<int:pid>/recapture")
    @ui_auth()
    def ui_profile_recapture(pid):
        p = _own_profile(pid)
        return _net_job("net_capture", {"name": p["name"], "profile_id": pid,
                                        "components": json.loads(p.get("components") or "[]") or netstore.PROFILE_COMPONENTS})

    @app.delete("/api/ui/net/profiles/<int:pid>")
    @ui_auth()
    def ui_profile_delete(pid):
        _own_profile(pid)
        netstore.delete_profile(pid)
        return jsonify({"ok": True})

    @app.post("/api/ui/net/profiles/<int:pid>/apply")
    @ui_auth()
    def ui_profile_apply(pid):
        p = _own_profile(pid)
        d = _json_obj()
        mapping = d.get("map") or {}
        if not isinstance(mapping, dict) or len(mapping) > 32 or not all(
                isinstance(k, str) and isinstance(v, str) and 0 < len(k) < 129 and len(v) < 129 for k, v in mapping.items()):
            raise ApiError(400, "Ghép card không hợp lệ", "bad_map")
        only = _pick(d.get("components"), netstore.PROFILE_COMPONENTS) or None
        return _net_job("net_apply", {"profile_id": pid, "profile_name": p["name"], "dry_run": bool(d.get("dry_run")),
                                      "map": {k: v for k, v in mapping.items() if v and v != k}, "components": only})

    @app.get("/api/ui/net/routers")
    @ui_auth()
    def ui_routers():
        return jsonify({"routers": [netstore.router_out(r, last) for r, last in netstore.list_routers(g.user["id"])]})

    @app.post("/api/ui/net/routers")
    @ui_auth()
    def ui_router_create():
        d = _net_err(netstore.check_router_input, _body())
        rid = _net_err(netstore.create_router, g.user["id"], d, app.config["SECRET_KEY"])
        return jsonify({"router": netstore.router_out(netstore.get_router(rid))}), 201

    @app.patch("/api/ui/net/routers/<int:rid>")
    @ui_auth()
    def ui_router_update(rid):
        _own_router(rid)
        d = _net_err(netstore.check_router_input, _body(), need_password=False)
        _net_err(netstore.update_router, rid, d, app.config["SECRET_KEY"])
        return jsonify({"router": netstore.router_out(netstore.get_router(rid))})

    @app.delete("/api/ui/net/routers/<int:rid>")
    @ui_auth()
    def ui_router_delete(rid):
        _own_router(rid)
        netstore.delete_router(rid)
        return jsonify({"ok": True})

    @app.post("/api/ui/net/routers/<int:rid>/test")
    @ui_auth()
    def ui_router_test(rid):
        r = _own_router(rid)
        return _net_job("router_test", {"router_id": rid, "router_name": r["name"]})

    @app.post("/api/ui/net/routers/<int:rid>/backup")
    @ui_auth()
    def ui_router_backup(rid):
        r = _own_router(rid)
        d = _json_obj()
        return _net_job("router_backup", {"router_id": rid, "router_name": r["name"], "binary": d.get("binary", True) is not False})

    @app.get("/api/ui/net/routers/<int:rid>/backups")
    @ui_auth()
    def ui_router_backups(rid):
        _own_router(rid)
        return jsonify({"backups": [netstore.router_backup_out(b) for b in netstore.list_router_backups(rid)]})

    def _own_router_backup(bid):
        b = netstore.get_router_backup(bid)
        if not b or b["user_id"] != g.user["id"]:
            raise ApiError(404, "Không tìm thấy bản sao lưu router", "not_found")
        return b

    @app.get("/api/ui/net/router-backups/<int:bid>/rsc")
    @ui_auth()
    def ui_router_rsc(bid):
        b = _own_router_backup(bid)
        text = netstore.read_rsc(b)
        if text is None:
            raise ApiError(404, "File cấu hình không còn trong kho", "missing")
        return jsonify({"text": text, "backup": netstore.router_backup_out(b)})

    @app.get("/api/ui/net/router-backups/<int:bid>/download/<kind>")
    @ui_auth()
    def ui_router_download(bid, kind):
        b = _own_router_backup(bid)
        if kind not in ("rsc", "backup"):
            raise ApiError(404, "Không có loại file này", "not_found")
        path = netstore.backup_path(b, "rsc" if kind == "rsc" else "bin")
        if not path:
            raise ApiError(404, "File không còn trong kho", "missing")
        r = netstore.get_router(b["router_id"]) or {}
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", (b.get("identity") or r.get("name") or "router"))[:40]
        return send_file(path, as_attachment=True, max_age=0, mimetype="application/octet-stream",
                         download_name=f"{name}_{str(b['created_at'])[:10]}_{b['id']}.{kind}")

    @app.get("/api/ui/net/router-backups/<int:bid>/diff")
    @ui_auth()
    def ui_router_diff(bid):
        b = _own_router_backup(bid)
        other = request.args.get("with", "")
        if other.isdigit():
            a = _own_router_backup(int(other))
        else:
            prev = [x for x in netstore.list_router_backups(b["router_id"], 1000) if x["id"] < b["id"]]
            if not prev:
                raise ApiError(404, "Đây là bản sao lưu đầu tiên của router này - chưa có bản nào để so sánh", "no_prev")
            a = prev[0]
        ta, tb = netstore.read_rsc(a), netstore.read_rsc(b)
        if ta is None or tb is None:
            raise ApiError(404, "File cấu hình không còn trong kho", "missing")
        res = netstore.diff_rsc(ta, tb, f"#{a['id']} {str(a['created_at'])[:16]}", f"#{b['id']} {str(b['created_at'])[:16]}")
        return jsonify({**res, "old": netstore.router_backup_out(a), "new": netstore.router_backup_out(b)})

    @app.post("/api/ui/net/router-backups/<int:bid>/restore")
    @ui_auth()
    def ui_router_restore(bid):
        b = _own_router_backup(bid)
        mode = _json_obj().get("mode")
        if mode not in ("import", "binary"):
            raise ApiError(400, "Chọn cách khôi phục: nhập script .rsc hoặc nạp bản .backup", "bad_mode")
        if mode == "binary" and not b.get("bin_file"):
            raise ApiError(400, "Bản này không có file .backup", "no_binary")
        r = _own_router(b["router_id"])
        return _net_job("router_restore", {"router_id": r["id"], "router_name": r["name"], "router_backup_id": bid,
                                           "mode": mode})

    # --- tai khoan
    @app.get("/api/ui/me")
    @ui_auth()
    def ui_me():
        return jsonify({"user": user_out(g.user, with_token=True), "server_url_hint": request.host_url.rstrip("/")})

    @app.post("/api/ui/me/password")
    @ui_auth()
    def ui_me_password():
        d = _body()
        ok, _ = database.verify_password(str(d.get("current", "")), g.user["password"])
        if not ok:
            raise ApiError(400, "Mật khẩu hiện tại không đúng", "bad_password")
        new = str(d.get("new", ""))
        if len(new) < 8:
            raise ApiError(400, "Mật khẩu mới cần ít nhất 8 ký tự", "weak_password")
        database.update_user(g.user["id"], password=new)
        session["pw"] = database.get_user_by_id(g.user["id"])["password"][-16:]
        return jsonify({"ok": True})

    @app.post("/api/ui/me/token")
    @ui_auth()
    def ui_me_token():
        return jsonify({"token": database.rotate_token(g.user["id"])})

    @app.get("/api/ui/system")
    @ui_auth()
    def ui_system():
        try:
            du = shutil.disk_usage(config.STORAGE_DIR)
            disk = {"total": du.total, "used": du.used, "free": du.free}
        except OSError:
            disk = None
        return jsonify({"version": config.VERSION, "hostname": platform.node(), "platform": platform.platform(),
                        "storage_dir": config.STORAGE_DIR if g.user["role"] == "admin" else None,
                        "disk": disk, "server_time": database.now_iso(),
                        "capacity": {"threads": config.SERVER_THREADS, "connection_limit": config.CONNECTION_LIMIT,
                                     "open_connections": _open_sockets(), "connections": _conn_stats(),
                                     "longpoll": gate.stats(),
                                     "waiting": wake.waiting()}})

    # --- quan tri user
    @app.get("/api/ui/users")
    @ui_auth(admin=True)
    def ui_users():
        return jsonify({"users": [user_out(u, with_token=True) for u in database.list_users()]})

    @app.post("/api/ui/users")
    @ui_auth(admin=True)
    def ui_user_create():
        d = _body()
        username = str(d.get("username", "")).strip()
        password = str(d.get("password", ""))
        role = d.get("role") if d.get("role") in ("admin", "user") else "user"
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", username):
            raise ApiError(400, "Tên đăng nhập 3-32 ký tự: chữ, số, . _ -", "bad_username")
        if len(password) < 8:
            raise ApiError(400, "Mật khẩu cần ít nhất 8 ký tự", "weak_password")
        if database.get_user_by_username(username):
            raise ApiError(409, f"Tên '{username}' đã tồn tại", "exists")
        uid = database.create_user(username, password, role)
        return jsonify({"user": user_out(database.get_user_by_id(uid), with_token=True)}), 201

    @app.patch("/api/ui/users/<int:uid>")
    @ui_auth(admin=True)
    def ui_user_update(uid):
        target = database.get_user_by_id(uid)
        if not target:
            raise ApiError(404, "Không tìm thấy người dùng", "not_found")
        d = _body()
        role = d.get("role") if d.get("role") in ("admin", "user") else None
        password = str(d.get("password") or "")
        if password and len(password) < 8:
            raise ApiError(400, "Mật khẩu cần ít nhất 8 ký tự", "weak_password")
        if role == "user" and target["role"] == "admin" and database.count_admins() <= 1:
            raise ApiError(409, "Phải còn ít nhất một quản trị viên", "last_admin")
        database.update_user(uid, password=password or None, role=role)
        return jsonify({"user": user_out(database.get_user_by_id(uid), with_token=True)})

    @app.post("/api/ui/users/<int:uid>/token")
    @ui_auth(admin=True)
    def ui_user_token(uid):
        if not database.get_user_by_id(uid):
            raise ApiError(404, "Không tìm thấy người dùng", "not_found")
        return jsonify({"token": database.rotate_token(uid)})

    @app.delete("/api/ui/users/<int:uid>")
    @ui_auth(admin=True)
    def ui_user_delete(uid):
        if uid == g.user["id"]:
            raise ApiError(409, "Không thể tự xoá tài khoản đang dùng", "self")
        if not database.get_user_by_id(uid):
            raise ApiError(404, "Không tìm thấy người dùng", "not_found")
        database.delete_user(uid)  # file backup trong kho khong bi xoa
        return jsonify({"ok": True})

    # --- Telegram (chi admin)
    def _telegram_state():
        s = notify.settings()
        tok = s["token"]
        return {"configured": bool(tok and s["chat_id"]), "has_token": bool(tok),
                "token_masked": f"{tok[:6]}…{tok[-4:]}" if len(tok) > 12 else ("•" * len(tok)),
                "chat_id": s["chat_id"], "enabled": s["enabled"], "notify_ok": s["notify_ok"],
                "from_env": bool(config.TELEGRAM_TOKEN) and not database.get_setting("telegram_token")}

    @app.get("/api/ui/settings/telegram")
    @ui_auth(admin=True)
    def ui_telegram_get():
        return jsonify(_telegram_state())

    @app.post("/api/ui/settings/telegram")
    @ui_auth(admin=True)
    def ui_telegram_set():
        d = _body()
        if "token" in d:
            tok = str(d.get("token") or "").strip()
            if tok and not re.fullmatch(r"\d{6,12}:[A-Za-z0-9_-]{30,}", tok):
                raise ApiError(400, "Token không đúng dạng 123456789:ABC… (lấy từ @BotFather)", "bad_token")
            database.set_setting("telegram_token", tok or None)
        if "chat_id" in d:
            cid = str(d.get("chat_id") or "").strip()
            if cid and not re.fullmatch(r"-?\d{1,20}", cid):
                raise ApiError(400, "Chat ID là một số (nhắn /id cho bot để lấy)", "bad_chat_id")
            database.set_setting("telegram_chat_id", cid or None)
        for k in ("enabled", "notify_ok"):
            if k in d:
                database.set_setting(f"telegram_{k}", "1" if d[k] else "0")
        return jsonify(_telegram_state())

    @app.post("/api/ui/settings/telegram/test")
    @ui_auth(admin=True)
    def ui_telegram_test():
        s = notify.settings()
        if not (s["token"] and s["chat_id"]):
            raise ApiError(400, "Chưa có token hoặc chat ID", "not_configured")
        ev = database.add_event("test", "Tin thử từ Backup System",
                                f"Gửi bởi {g.user['username']} từ trang Cài đặt. Bấm một nút bên dưới để thử xác nhận.",
                                "info", g.user["id"])
        if not notify.send_event(ev, buttons=True, force=True):
            raise ApiError(502, f"Không gửi được: {notify.last_error()}", "telegram_failed")
        return jsonify({"ok": True, "event": event_out(database.get_event(ev["id"]))})

    # --- duyet thu muc may agent (giao dien web cu: khong chon may -> may dang ket noi dau tien)
    def _agent_browser(method, params=None):
        """Chi qua kenh dieu khien nguoc (agent tu ket noi ra). Kieu cu - server goi vao cong 5001 cua agent kem token
        tai khoan - da bo: may tram khong mo cong va khong bao gio nhan token tai khoan."""
        want = request.args.get("agent_id")
        agents = [a for a in database.list_agents(g.user["id"]) if not a.get("disabled")]
        if want:
            agents = [a for a in agents if str(a["id"]) == want]
        if not agents:
            raise ApiError(503, "Chưa có agent nào kết nối - hãy chạy agent trước", "no_agent")
        live = [a for a in agents if hub.is_connected(a["id"])]
        if not live:
            raise ApiError(503, "Agent chưa mở kênh điều khiển - kiểm tra agent đang chạy", "agent_offline")
        return jsonify(_rpc(live[0]["id"], method, params))

    @app.get("/api/ui/fs/quick")
    @ui_auth()
    def ui_fs_quick():
        return _agent_browser("fs.quick")

    @app.get("/api/ui/fs/list")
    @ui_auth()
    def ui_fs_list():
        return _agent_browser("fs.list", {"path": request.args.get("path", "")[:1024]})

    # --- API cho agent
    @app.post("/api/agents/enroll")
    def api_agent_enroll():
        """May moi dang ky bang MA DANG KY (app quan tri: May tram > Them may - dung 1 lan / N lan, co han) va nhan khoa
        rieng cua may; tu do chi xac thuc bang khoa do. Token tai khoan bi tu choi: may tram khong giu token tai khoan.
        Ma: truong "code" trong JSON hoac header X-Enroll-Token (X-Auth-Token: agent ban cu dien ma vao AGENT_TOKEN)."""
        ip = request.remote_addr or "?"
        wait = enroll_limiter.blocked(ip)
        if wait:
            raise ApiError(429, f"Sai mã đăng ký quá nhiều lần, thử lại sau {wait} giây", "rate_limited")
        d = _body()
        agent_uid = str(d.get("agent_uid") or "")
        if not re.fullmatch(r"[A-Za-z0-9-]{16,64}", agent_uid):
            raise ApiError(400, "agent_uid không hợp lệ", "bad_uid")
        code = str(d.get("code") or request.headers.get("X-Enroll-Token")
                   or request.headers.get("X-Auth-Token") or "").strip()
        if code and not code.startswith(database.ENROLL_PREFIX) and database.get_user_by_token(code):
            enroll_limiter.fail(ip)
            raise ApiError(401, "Đây là token tài khoản - không còn dùng để đăng ký máy. Tạo mã đăng ký ở app quản trị: "
                                "Máy trạm > Thêm máy", "account_token")
        hostname = (str(d.get("hostname") or "").strip() or ip)[:100]
        info = {k: d[k] for k in ("engine", "elevated", "os") if k in d}
        try:
            aid, key, t = database.enroll_with_code(code, agent_uid, hostname,
                                                    str(d.get("platform") or "")[:120] or None,
                                                    str(d.get("version") or "")[:20] or None, ip, info or None)
        except database.EnrollRefused as e:
            enroll_limiter.fail(ip)
            raise ApiError(401, str(e), f"enroll_{e.code}") from None
        except database.AgentConflict as e:
            raise ApiError(409, str(e), "conflict") from None
        enroll_limiter.ok(ip)
        a, user = database.get_agent(aid), database.get_user_by_id(t["user_id"])
        database.add_event("agent", f"Máy {hostname} đã đăng ký",
                           f"IP {ip}, agent {d.get('version') or '?'}, mã đăng ký #{t['id']} "
                           f"(đã dùng {t['uses']}/{t['max_uses']})", "info", t["user_id"])
        log.info("Đăng ký máy %s (#%s) cho %s từ %s bằng mã #%s", hostname, aid, user["username"], ip, t["id"])
        return jsonify({"agent_id": aid, "agent_key": key, "disabled": bool(a.get("disabled")),
                        "name": database.agent_label(a), "server": platform.node()}), 201

    def _open_sockets():
        f = app.config.get("open_sockets")  # chi co khi chay waitress (main); test / server khac: khong biet
        return f() if f else 0

    def _conn_stats():
        """Chan doan suc chua: ket noi dang co yeu cau / keep-alive dang ranh, va ranh bao lau."""
        m = app.config.get("socket_map")
        if m is None:
            return None
        now, busy, idle, ages = time.time(), 0, 0, []
        for ch in list(m.values()):
            if not hasattr(ch, "requests"):
                continue  # socket dang nghe / trigger
            if ch.requests:
                busy += 1
            else:
                idle += 1
                ages.append(now - ch.last_activity)
        ages.sort()
        return {"busy": busy, "idle": idle, "idle_p50_s": round(ages[len(ages) // 2], 1) if ages else 0,
                "idle_max_s": round(ages[-1], 1) if ages else 0}

    def _pressure():
        """Dong may -> agent bao tien do thua hon ("every" giay) va khong giu ket noi ranh ("close"): xet ca long-poll
        lan TONG ket noi (luc bao viec, may dang chay viec khong giu long-poll nhung giu ket noi bao cao + kenh dieu
        khien - truoc day chi xet long-poll nen khong bao dong may, server cham tran 480 ket noi)."""
        st = gate.stats()
        socks = _open_sockets()
        load = max(st["active"] / max(1, st["limit"]), socks / max(1, config.CONNECTION_LIMIT))
        return {"every": round(min(8.0, 1.0 + 6.0 * load), 1), "close": load > 0.5}

    def _call_out(c):
        return {"id": c.id, "method": c.method, "params": c.params} if c else None

    def _busy(extra=None):
        """Het cho long-poll: tra loi ngay (khong giu luong), agent quay lai sau vai giay. WSGI khong cho server dat
        "Connection: close"; agent vua bi tu choi tu gui header do o lan hoi sau de server dong ket noi ngay."""
        ra = random.randint(BUSY_RETRY[0], BUSY_RETRY[1])
        resp = jsonify({"error": "busy", "message": f"Server đang phục vụ nhiều máy - thử lại sau {ra} giây",
                        "retry_after": ra, **(extra or {})})
        resp.status_code = 503
        resp.headers["Retry-After"] = str(ra)
        return resp

    @app.get("/api/agent/rpc")
    @agent_auth
    def api_agent_rpc_poll():
        """Kenh dieu khien: agent giu long-poll, nhan yeu cau tu app quan tri (duyet thu muc, thong tin may)."""
        aid = _touch_agent(seen_only=True)
        wait = _float(request.args.get("wait"), 20, 0, 25)
        if wait > 0 and not gate.try_enter():
            with hub.polling(aid):  # van tinh la dang giu kenh; lay yeu cau dang cho (neu co) roi bao ban
                c = hub.try_next(aid)
            return jsonify({"call": _call_out(c)}) if c else _busy({"call": None})
        try:
            c = hub.next_call(aid, wait=wait, yield_to_job_poll=True)
        finally:
            if wait > 0:
                gate.leave()
        _touch_agent(seen_only=True)
        return jsonify({"call": _call_out(c)})

    @app.post("/api/agent/rpc/<cid>")
    @agent_auth
    def api_agent_rpc_result(cid):
        d = _json_obj()
        return jsonify({"ok": hub.deliver(_agent_id(), cid, d.get("result"), d.get("error"))})

    @app.get("/api/jobs/poll")
    @agent_auth
    def api_poll():
        """Agent hoi viec. wait=N (giay, toi da 25): long-poll - giu ket noi toi khi co job cho may nay."""
        uid = g.agent_user["id"]
        aid = _touch_agent(current_job=None)
        if request.args.get("startup") == "1":
            database.fail_running_jobs(uid, "Agent khởi động lại khi tác vụ đang chạy", aid)
        wait = _float(request.args.get("wait"), 0, 0, 25)
        with_rpc = request.args.get("rpc") == "1"  # agent moi: luc ranh chi giu 1 long-poll cho ca viec + dieu khien
        busy = wait > 0 and not gate.try_enter()
        try:
            job, call = _wait_work(uid, aid, 0 if busy else wait, with_rpc)
        finally:
            if wait > 0 and not busy:
                gate.leave()
        if call:
            return jsonify({"job": None, "call": _call_out(call), "rpc": True})
        if not job:
            return _busy({"job": None, "rpc": with_rpc}) if busy else jsonify({"job": None, "rpc": with_rpc})
        database.touch_agent_row(aid, current_job=job["id"])
        with touched_lock:
            touched.pop(aid, None)  # current_job vua doi ngoai bo nho dem -> lan bao tiep theo phai ghi
        u = g.agent_user
        job["params"] = _loads(job.get("params"), {}) or {}
        # khong bao gio kem token tai khoan: agent gui / tai file bang khoa rieng cua may
        job["_user"] = {"id": u["id"], "username": u["username"], "encryption_key": u["encryption_key"]}
        try:
            _attach_secrets(job)
        except (netstore.InputError, ApiError) as e:
            database.update_job(job["id"], status="failed", message=f"Lỗi: {getattr(e, 'message', str(e))}",
                                completed_at=database.now_iso())
            database.touch_agent_row(aid, current_job=None)  # may khong chay job nay
            notify.job_finished(database.get_job(job["id"]), host=database.agent_label(g.agent), user_id=uid)
            return jsonify({"job": None})
        return jsonify({"job": job})

    def _wait_work(uid, aid, wait, with_rpc):
        """Cho job cho may nay (hoac yeu cau dieu khien neu with_rpc). Chi thuc day khi co viec DUNG cua may nay;
        van quet lai CSDL moi RESCAN giay phong job tao tu tien trinh khac."""
        deadline = time.monotonic() + wait
        keys = agenthub.JobSignal.keys(uid, aid) + ((("rpc", aid),) if with_rpc else ())
        w = wake.subscribe(*keys)
        if with_rpc and wait > 0:  # long-poll nay mang yeu cau dieu khien -> long-poll dieu khien rieng tra ve ngay
            hub.job_poll_took_over(aid)
        try:
            with hub.polling(aid) if with_rpc else nullcontext():
                while True:
                    w.event.clear()
                    if with_rpc:
                        c = hub.try_next(aid)
                        if c:
                            return None, c
                    job = database.claim_next_job(uid, aid)
                    left = deadline - time.monotonic()
                    if job or left <= 0:
                        return job, None
                    w.event.wait(min(left, RESCAN))
        finally:
            wake.unsubscribe(w)

    def _attach_secrets(job):
        """Du lieu nhay cam / lon chi gan luc agent nhan job, KHONG luu trong bang jobs:
        noi dung profile mang, mat khau router, file cau hinh router can khoi phuc."""
        p, uid = job["params"], g.agent_user["id"]
        if job["job_type"] == "net_apply":
            prof = netstore.get_profile(int(p.get("profile_id") or 0))
            if not prof or prof["user_id"] != uid:
                raise ApiError(404, "Profile đã bị xoá")
            job["_profile"] = json.loads(prof["state"])
        if job["job_type"] in ("router_test", "router_backup", "router_restore"):
            r = netstore.get_router(int(p.get("router_id") or 0))
            if not r or r["user_id"] != uid:
                raise ApiError(404, "Thiết bị router đã bị xoá")
            job["_router"] = netstore.conn_params(r, app.config["SECRET_KEY"])
        if job["job_type"] == "router_restore":
            b = netstore.get_router_backup(int(p.get("router_backup_id") or 0))
            if not b or b["user_id"] != uid:
                raise ApiError(404, "Bản sao lưu router đã bị xoá")
            if p.get("mode") == "binary":
                path = netstore.backup_path(b, "bin")
                if not path:
                    raise ApiError(404, "File .backup không còn trong kho")
                with open(path, "rb") as f:
                    job["_payload"] = {"binary_b64": base64.b64encode(f.read()).decode()}
            else:
                text = netstore.read_rsc(b)
                if text is None:
                    raise ApiError(404, "File .rsc không còn trong kho")
                job["_payload"] = {"rsc": text}

    def _agent_job(job_id):
        """Job ma CHINH MAY NAY da nhan: may khac cung tai khoan khong bao / sua duoc ket qua job cua no."""
        j = database.get_job(job_id)
        if not j or j["user_id"] != g.agent_user["id"] or j.get("claimed_by") != g.agent["id"]:
            raise ApiError(404, "Không tìm thấy job", "not_found")
        return j

    @app.post("/api/jobs/<int:job_id>/update")
    @agent_auth
    def api_job_update(job_id):
        j = _agent_job(job_id)
        d = _json_obj()
        upd = {}
        status = d.get("status") if isinstance(d.get("status"), str) else None
        # bao xong som roi moi loi (doi IP / ap profile mang co the cat ket noi nen agent bao xong truoc): chinh may
        # da chay job duoc doi "xong" -> "that bai", de app va Telegram khong bao thanh cong
        late_fail = (status == "failed" and j["status"] == "completed" and j.get("claimed_by") is not None
                     and j["claimed_by"] == _agent_id())
        if status in JOB_STATUSES and (j["status"] not in TERMINAL or late_fail):
            upd["status"] = status
        if j["status"] not in TERMINAL or status in TERMINAL:
            if "progress" in d:
                upd["progress"] = _int(d.get("progress"), 0, 0, 100)
            if "message" in d:
                upd["message"] = str(d.get("message") or "")[:1000]
            if "result" in d:
                upd["result"] = str(d.get("result") or "")[:65536] or None
        if d.get("completed") and j["status"] not in TERMINAL:
            upd["completed_at"] = database.now_iso()
        if upd:
            database.update_job(job_id, **upd)
            if upd.get("status") in TERMINAL:  # su kien + Telegram khi job ket thuc
                notify.job_finished(database.get_job(job_id), host=database.agent_label(g.agent),
                                    user_id=g.agent_user["id"])
        _touch_agent(current_job=None if upd.get("status") in TERMINAL else job_id)
        # dong may: cang nhieu may dang ket noi, agent bao tien do thua hon va khong giu ket noi ranh giua 2 lan bao
        return jsonify({"ok": True, "cancel": bool(j.get("cancel_requested")), **_pressure()})

    def _host():
        """Ten may luc dang ky (khong tin header ma agent tu khai)."""
        return g.agent["hostname"]

    def _after_backup(uid):
        """Sao luu xong: doc lai so lieu kho ngay va tinh lai RPO (doi mau -> su kien) khong cho chu ky 5 phut.
        Gop lai: tram may cung bao xong chi tinh RPO moi tai khoan 1 lan / vai giay (khong moi lan 1 luong)."""
        monitor.invalidate_kho()
        monitor.request_check(uid, notify.notify)

    done_locks = [threading.Lock() for _ in range(64)]  # cung 1 job: lan gui lai cho lan dau xong roi moi kiem tra

    @app.post("/api/jobs/<int:job_id>/backup_done")
    @agent_auth
    def api_backup_done(job_id):
        """Idempotent: agent gui lai (mat tra loi, het thoi gian cho) -> tra ve ban ghi da tao, khong tao ban thu 2."""
        with done_locks[job_id % len(done_locks)]:
            return _backup_done(job_id)

    def _backup_done(job_id):
        j = _agent_job(job_id)
        if j["job_type"] != "backup":
            raise ApiError(400, "Job không phải sao lưu", "bad_job")
        d = _json_obj()
        filename = str(d.get("filename", ""))
        # agent gui lai (lan truoc server da ghi nhung tra loi bi mat) -> tra lai ban da ghi, khong tao ban thu 2.
        # Xet theo BAN SAO LUU chu khong theo job: 1 job "file + cau hinh he thong" bao 2 lan (ban chep file roi
        # snapshot cau hinh) - ca 2 deu phai duoc ghi.
        uid = g.agent_user["id"]
        old = (database.find_backup(uid, copy_of_job=job_id) if d.get("engine") == "copy"
               else database.find_backup(uid, filename) if filename else None)
        if old:
            return jsonify({"ok": True, "backup_id": old["id"], "duplicate": True})
        if d.get("engine") == "v2":
            # v2: du lieu nam trong kho v2 (khu trung lap, ma hoa phia agent); server chi luu thong ke
            if not re.fullmatch(r"v2-[0-9a-f]{64}", filename):
                raise ApiError(400, "Tên snapshot v2 không hợp lệ", "bad_filename")
            comps = _strs(d.get("components"), 64, 64)
            ss = dict(_obj(d.get("snapshot_summary")), components=comps)
            bid = database.create_backup_record(g.agent_user["id"], filename, _strs(d.get("paths")),
                                                "full" if set(comps) >= set(config.BACKUP_COMPONENTS) else "selected")
            database.update_backup(bid, size=_int(d.get("size"), 0, 0, 2 ** 62), status="completed",
                                   host=_host(), agent_id=_agent_id(),
                                   snapshot_summary=json.dumps(ss, ensure_ascii=False),
                                   stats=json.dumps(dict(_obj(d.get("stats")), engine="v2"), ensure_ascii=False))
            database.update_job(job_id, backup_id=bid)
            _after_backup(g.agent_user["id"])
            return jsonify({"ok": True, "backup_id": bid})
        if d.get("engine") == "copy":
            # sao luu file kieu sao chep: du lieu nam o noi nguoi dung chon tren may agent; server luu danh sach muc
            cp = _obj(d.get("copy"))
            items = [{k: it.get(k) for k in ("source", "kind", "target", "replaced", "files", "bytes")}
                     for it in (cp.get("items") if isinstance(cp.get("items"), list) else [])[:50] if isinstance(it, dict)]
            name = f"copy_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{job_id}"
            ss = {"components": ["files"], "total_files": _int(cp.get("files"), 0, 0, 2 ** 62), "total_size": _int(cp.get("bytes"), 0, 0, 2 ** 62),
                  "copy": {"dest": str(cp.get("dest") or "")[:1024], "mode": str(cp.get("mode") or "")[:16] or None,
                           "items": items, "skipped": len(cp["skipped"]) if isinstance(cp.get("skipped"), list) else 0}}
            bid = database.create_backup_record(g.agent_user["id"], name,
                                                [str(it.get("source") or "")[:4096] for it in items], "selected")
            database.update_backup(bid, size=_int(cp.get("bytes"), 0, 0, 2 ** 62), status="completed",
                                   host=_host(), agent_id=_agent_id(),
                                   snapshot_summary=json.dumps(ss, ensure_ascii=False),
                                   stats=json.dumps(dict(_obj(d.get("stats")), engine="copy"), ensure_ascii=False))
            database.update_job(job_id, backup_id=bid)
            _after_backup(g.agent_user["id"])
            return jsonify({"ok": True, "backup_id": bid})
        if not FILENAME_RE.match(filename):
            raise ApiError(400, "Tên file không hợp lệ", "bad_filename")
        path = os.path.join(user_dir(g.agent_user["id"]), filename)
        if not os.path.isfile(path) or os.path.getsize(path) != _int(d.get("size"), -1, -1, 2 ** 62):
            raise ApiError(409, "File backup trên kho không khớp báo cáo của agent", "mismatch")
        comps = _strs(d.get("components"), 64, 64)
        ss = dict(_obj(d.get("snapshot_summary")), components=comps)
        is_full = set(comps) >= set(config.BACKUP_COMPONENTS)
        bid = database.create_backup_record(g.agent_user["id"], filename, _strs(d.get("paths")),
                                            "full" if is_full else "selected")
        database.update_backup(bid, size=os.path.getsize(path), status="completed",
                               host=_host(), agent_id=_agent_id(),
                               snapshot_summary=json.dumps(ss, ensure_ascii=False),
                               stats=json.dumps(_obj(d.get("stats")), ensure_ascii=False))
        database.update_job(job_id, backup_id=bid)
        _after_backup(g.agent_user["id"])
        return jsonify({"ok": True, "backup_id": bid})

    @app.post("/api/jobs/<int:job_id>/net_profile")
    @agent_auth
    def api_net_profile(job_id):
        j = _agent_job(job_id)
        if j["job_type"] != "net_capture":
            raise ApiError(400, "Job không phải chụp profile", "bad_job")
        p = _loads(j.get("params"), {}) or {}
        d = _json_obj()
        host = _host()
        prof = netstore.get_profile(int(p.get("profile_id") or 0)) if p.get("profile_id") else None
        try:
            if prof and prof["user_id"] == g.agent_user["id"]:
                pid = netstore.save_profile(g.agent_user["id"], prof["name"], d.get("state"), "capture", host=host,
                                            profile_id=prof["id"])
            else:
                pid = netstore.save_profile(g.agent_user["id"], p.get("name") or "Profile", d.get("state"), "capture",
                                            p.get("description") or "", host=host)
        except netstore.InputError as e:
            raise ApiError(400, str(e), "bad_input") from None
        return jsonify({"ok": True, "profile_id": pid, "name": netstore.get_profile(pid)["name"]})

    def _agent_router_job(job_id, types):
        j = _agent_job(job_id)
        if j["job_type"] not in types:
            raise ApiError(400, "Job không phải việc router", "bad_job")
        p = _loads(j.get("params"), {}) or {}
        r = netstore.get_router(int(p.get("router_id") or 0))
        if not r or r["user_id"] != g.agent_user["id"]:
            raise ApiError(404, "Thiết bị router đã bị xoá", "not_found")
        return r

    @app.post("/api/jobs/<int:job_id>/router_info")
    @agent_auth
    def api_router_info(job_id):
        r = _agent_router_job(job_id, ("router_test", "router_backup", "router_restore"))
        netstore.set_router_seen(r["id"], _json_obj().get("info"))
        return jsonify({"ok": True})

    @app.post("/api/jobs/<int:job_id>/router_done")
    @agent_auth
    def api_router_done(job_id):
        r = _agent_router_job(job_id, ("router_backup",))
        try:
            bid = netstore.save_router_backup(g.agent_user["id"], r["id"], _json_obj())
        except (netstore.InputError, ValueError) as e:
            raise ApiError(400, str(e), "bad_input") from None
        return jsonify({"ok": True, "router_backup_id": bid})

    # --- webhook thong bao
    # python -m core verify|backup --notify-url http://127.0.0.1:5000/api/notify?token=<token webhook - app: Cai dat>
    # Token tai khoan chi con dung o day (script tren may quan tri / server), khong dung cho agent.
    # verify_sql_restore.ps1 -NotifyUrl ...   -> ghi su kien + Telegram
    @app.post("/api/notify")
    def api_notify():
        user = database.get_user_by_token(request.headers.get("X-Auth-Token") or request.args.get("token", ""))
        if not user:
            raise ApiError(401, "Token không hợp lệ", "unauthorized")
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise ApiError(400, "Cần JSON", "bad_json")
        try:
            ev = notify.from_webhook(payload, user_id=user["id"])
        except (TypeError, AttributeError, ValueError):
            raise ApiError(400, "Nội dung thông báo không hợp lệ", "bad_payload") from None
        return jsonify({"ok": True, "event_id": ev["id"]})

    # --- kho (chi them, khong xoa)
    @app.put("/api/storage/backups/<filename>")
    @agent_auth
    def api_storage_put(filename):
        if not FILENAME_RE.match(filename):
            raise ApiError(400, "Tên file không hợp lệ", "bad_filename")
        d = user_dir(g.agent_user["id"])
        dest = os.path.join(d, filename)
        if os.path.exists(dest):
            raise ApiError(409, "File đã tồn tại - kho không cho ghi đè", "exists")
        tmp = os.path.join(d, f".{filename}.{secrets.token_hex(4)}.part")
        h, size = hashlib.sha256(), 0
        try:
            with open(tmp, "wb") as out:
                stream = request.stream
                while True:
                    block = stream.read(STREAM_BUF)
                    if not block:
                        break
                    size += len(block)
                    if size > config.MAX_UPLOAD_BYTES:
                        raise ApiError(413, "File vượt giới hạn dung lượng", "too_large")
                    h.update(block)
                    out.write(block)
                out.flush()
                os.fsync(out.fileno())
            if request.content_length is not None and size != request.content_length:
                raise ApiError(400, "Nhận thiếu dữ liệu", "incomplete")
            try:
                os.link(tmp, dest)  # loi neu dich da co -> khong bao gio ghi de
            except FileExistsError:
                raise
            except OSError:  # o dia khong ho tro hard link (FAT/exFAT...)
                os.rename(tmp, dest)  # Windows: van loi neu dich da co
            else:
                os.remove(tmp)
        except BaseException as e:
            try:
                os.remove(tmp)
            except OSError:
                pass
            if isinstance(e, FileExistsError):
                raise ApiError(409, "File đã tồn tại - kho không cho ghi đè", "exists") from None
            raise
        log.info("Nhận %s của %s (%s byte)", filename, g.agent_user["username"], f"{size:,}")
        return jsonify({"ok": True, "size": size, "sha256": h.hexdigest(),
                        "path": f"user_{g.agent_user['id']}/{filename}"}), 201

    @app.get("/api/storage/backups/<filename>")
    @agent_auth
    def api_storage_get(filename):
        if not FILENAME_RE.match(filename):
            raise ApiError(400, "Tên file không hợp lệ", "bad_filename")
        path = os.path.join(user_dir(g.agent_user["id"]), filename)
        if not os.path.isfile(path):
            raise ApiError(404, "Không có file này", "not_found")
        return send_file(path, mimetype="application/octet-stream", conditional=True, max_age=0)

    @app.get("/api/storage/backups")
    @agent_auth
    def api_storage_list():
        d = user_dir(g.agent_user["id"])
        files = [{"filename": n, "size": os.path.getsize(os.path.join(d, n)),
                  "modified": ts(datetime.fromtimestamp(os.path.getmtime(os.path.join(d, n))).isoformat())}
                 for n in sorted(os.listdir(d)) if FILENAME_RE.match(n)]
        return jsonify({"files": files})

    # --- proxy kho v2 cho agent o may khac: chi 1 cong (server), xac thuc bang khoa may, kho van chi nghe 127.0.0.1
    kho_paths = re.compile(r"^(chunks/(missing|locate)|packs/[0-9a-f]{64}|packs|snapshots(/[0-9a-f]{64})?|config|"
                           r"keys(/[0-9a-f]{64})?|health|stats)$")
    kho_http = requests.Session()

    @app.route("/api/kho/<path:sub>", methods=["GET", "HEAD", "PUT", "POST"])
    @agent_auth
    def api_kho_proxy(sub):
        if not kho_paths.match(sub):
            raise ApiError(404, "Không có đường dẫn này trên kho", "not_found")
        if not config.KHO_URL:
            raise ApiError(503, "Server chưa cấu hình kho v2 (BACKUP_KHO_URL)", "no_kho")
        _touch_agent(seen_only=True)
        n = request.content_length
        if request.method in ("PUT", "POST"):
            if n is None:
                raise ApiError(411, "Cần Content-Length", "length_required")
            if n > 64 * 1024 * 1024 + 1024 * 1024:
                raise ApiError(413, "Quá lớn", "too_large")
        body = request.get_data() if request.method in ("PUT", "POST") else None
        headers = {k: request.headers[k] for k in ("Content-Type", "Range") if k in request.headers}
        headers["X-Client-Subject"] = "agent:" + quote(str(database.agent_label(g.agent) or "?"), safe="")
        try:
            r = kho_http.request(request.method, config.KHO_URL.rstrip("/") + "/" + sub, data=body, headers=headers,
                                 stream=True, timeout=(5, 300),
                                 cert=(config.KHO_CERT, config.KHO_KEY) if config.KHO_CERT else None,
                                 verify=config.KHO_CA or True)
        except requests.RequestException as e:
            raise ApiError(503, f"Server không gọi được kho v2 ({config.KHO_URL}): {e.__class__.__name__}",
                           "kho_unreachable") from None
        r.raw.decode_content = False
        keep = {k: r.headers[k] for k in ("Content-Type", "Content-Range", "Content-Length", "ETag", "Accept-Ranges")
                if k in r.headers}

        def gen():
            try:
                for block in r.raw.stream(256 * 1024, decode_content=False):
                    yield block
            finally:
                r.close()
        if request.method == "PUT" and r.status_code in (200, 201):
            monitor.invalidate_kho()
        return Response(stream_with_context(gen()), status=r.status_code, headers=keep)

    # --- cloud S3 (Object Lock): chi quan tri
    def _cloud_err(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except cloud.CloudError as e:
            raise ApiError(e.status, str(e), e.code) from None

    @app.get("/api/ui/cloud")
    @ui_auth(admin=True)
    def ui_cloud_get():
        return jsonify(cloud.state())

    @app.post("/api/ui/cloud")
    @ui_auth(admin=True)
    def ui_cloud_save():
        return jsonify(_cloud_err(cloud.save_settings, _body(), app.config["SECRET_KEY"]))

    @app.post("/api/ui/cloud/test")
    @ui_auth(admin=True)
    def ui_cloud_test():
        return jsonify(_cloud_err(cloud.test_connection, _json_obj() or None, app.config["SECRET_KEY"]))

    @app.post("/api/ui/cloud/create-bucket")
    @ui_auth(admin=True)
    def ui_cloud_create_bucket():
        return jsonify(_cloud_err(cloud.create_bucket, app.config["SECRET_KEY"]))

    @app.post("/api/ui/cloud/sync")
    @ui_auth(admin=True)
    def ui_cloud_sync():
        return jsonify(_cloud_err(cloud.start_sync, app.config["SECRET_KEY"], by=g.user["username"])), 202

    @app.post("/api/ui/cloud/verify")
    @ui_auth(admin=True)
    def ui_cloud_verify():
        return jsonify(_cloud_err(cloud.start_verify, app.config["SECRET_KEY"], by=g.user["username"])), 202

    @app.post("/api/ui/cloud/test-delete")
    @ui_auth(admin=True)
    def ui_cloud_test_delete():
        return jsonify(_cloud_err(cloud.test_delete, app.config["SECRET_KEY"]))

    @app.post("/api/ui/cloud/restore")
    @ui_auth(admin=True)
    def ui_cloud_restore():
        d = _body()
        return jsonify(_cloud_err(cloud.start_restore, app.config["SECRET_KEY"], str(d.get("target_dir") or ""),
                                  by=g.user["username"])), 202

    if start_scheduler:
        scheduler.start_scheduler()
        cloud.start_scheduler(app.config["SECRET_KEY"])
        notify.start_poller()  # nhan nut Binh thuong / Su co tu Telegram
        monitor.start_rpo_monitor(notify.notify)  # RPO doi mau -> su kien + Telegram
    return app


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Backup server (web + API + kho)")
    ap.add_argument("--host", default=config.SERVER_HOST, help="dia chi nghe (mac dinh 0.0.0.0; thu tren may: 127.0.0.1)")
    ap.add_argument("--port", type=int, default=config.SERVER_PORT)
    ap.add_argument("--set-public-url", metavar="URL",
                    help="luu dia chi may tram dung de toi server (vd http://may-chu.tailnet.ts.net:5000) roi thoat")
    args = ap.parse_args(argv)
    if args.set_public_url is not None:
        url = args.set_public_url.strip().rstrip("/")
        if url and not re.fullmatch(r"https?://[A-Za-z0-9.\-\[\]:]+(:\d{1,5})?", url):
            ap.error("địa chỉ dạng http://ten-may.tailnet.ts.net:5000")
        if url and netinfo.is_loopback_url(url):
            ap.error("không dùng 127.0.0.1/localhost (loopback): máy khác không truy cập được")
        create_app(start_scheduler=False)
        database.set_setting("public_url", url or None)
        print(f"Đã lưu địa chỉ cho máy trạm: {url or '(xoá)'}")
        return
    setup_logging("server", config.LOGS_DIR)
    app = create_app(start_scheduler=True)
    log.info("BACKUP SERVER %s - nghe http://%s:%s", config.VERSION, args.host, args.port)
    log.info("Dữ liệu: kho=%s | CSDL=%s", config.STORAGE_DIR, config.DB_PATH)
    try:
        addrs = netinfo.server_addresses(args.port)
        log.info("Máy khác kết nối tới: %s", " | ".join(c["url"] for c in addrs["candidates"][:4]))
        if not (addrs.get("tailscale") or {}).get("ips"):
            log.warning("Không thấy Tailscale trên máy này - agent ở mạng khác sẽ không tới được server")
    except Exception:  # noqa: BLE001
        pass
    try:
        from waitress import create_server
    except ImportError:
        log.warning("Chưa cài waitress - dùng server thử nghiệm của Flask")
        app.run(host=args.host, port=args.port, threaded=True)
        return
    lp = longpoll_limit()
    log.info("Sức chứa: %d luồng, tối đa %d kết nối, %d long-poll đồng thời (phần còn lại để trống cho app / yêu "
             "cầu ngắn; máy vượt ngưỡng chuyển sang hỏi ngắn) - agent bản mới mỗi máy giữ 1 kết nối, bản cũ giữ 2",
             config.SERVER_THREADS, config.CONNECTION_LIMIT, lp)
    # channel_timeout: ket noi giu song (keep-alive) khong lam gi 30 giay thi dong (kiem tra moi 10 giay) - tra socket
    # cho may khac; Windows chi co 480 socket. Ket noi dang co yeu cau (long-poll, tai file lon) khong bi dong.
    # Linux/macOS: poll() thay select() (select gioi han so hieu socket < 1024) -> vuot nghin ket noi
    # sockmap: bang socket cua waitress (dang nghe + moi ket noi) - len() chinh la so waitress so voi connection_limit;
    # cho server biet khi nao dong may that su (ke ca ket noi keep-alive dang ranh, khong chi long-poll)
    sockmap = {}
    srv = create_server(app, map=sockmap, host=args.host, port=args.port, threads=config.SERVER_THREADS,
                        connection_limit=config.CONNECTION_LIMIT, max_request_body_size=config.MAX_UPLOAD_BYTES,
                        channel_timeout=30, cleanup_interval=10, ident="backup-server",
                        asyncore_use_poll=sys.platform != "win32")
    app.config["open_sockets"], app.config["socket_map"] = sockmap.__len__, sockmap
    srv.print_listen("Serving on http://{}:{}")
    srv.run()


if __name__ == "__main__":
    main()
