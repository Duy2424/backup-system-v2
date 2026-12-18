"""
Server: web dieu khien, API cho agent, kho file .bkup (chi them).

  /api/ui/*                     API cho web (cookie + X-CSRF-Token)
  /api/agents/enroll            may tram dang ky bang MA DANG KY (1 lan / N lan, co han) -> nhan khoa rieng cua may
  /api/jobs/*, /api/storage/*,  API cho agent: chi khoa rieng cua may (X-Agent-Id + X-Agent-Key), go may la thu hoi.
  /api/agent/rpc, /api/kho/*    Token tai khoan KHONG dung duoc o day (chi con cho webhook /api/notify).

Chay: python -m server
"""
import hashlib
import logging
import os
import re
import secrets
import sys
from datetime import datetime, timedelta
from urllib.parse import quote

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests  # noqa: E402
from flask import Flask, Response, g, jsonify, request, send_file, stream_with_context  # noqa: E402

from shared import config, database  # noqa: E402
from shared.fsacl import restrict_to_owner  # noqa: E402
from shared.log import setup_logging  # noqa: E402
from server import agenthub, cloud, monitor, netinfo, notify, scheduler  # noqa: E402
from server.routes import register_blueprints  # noqa: E402
from server.routes.common import (  # noqa: E402
    FILENAME_RE, ApiError, LoginLimiter, Runtime, _touch_agent, agent_auth, user_dir)
from server.routes.serializers import ts  # noqa: E402

log = logging.getLogger("server")

STREAM_BUF = 1024 * 1024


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


def longpoll_limit():
    """So long-poll dong thoi toi da; vuot -> agent duoc tra loi ngay (van nhan job / yeu cau dang cho neu co) kem
    'thu lai sau N giay' (503 + Retry-After) - may do thanh hoi ngan, khong giu socket.
    = min(luong tru phan de danh, NUA so ket noi): nua con lai cho bao tien do, tai len, app quan tri, keep-alive.
    Windows (480 ket noi): 240 - do tai 300 may giu 300 long-poll thi cac yeu cau ngan het cho, bi tu choi ket noi."""
    threads = config.SERVER_THREADS - max(config.LONGPOLL_RESERVE, config.SERVER_THREADS // 8)
    return max(1, min(threads, config.CONNECTION_LIMIT // 2))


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
    wake = agenthub.Wakeups()  # danh thuc DUNG may dang cho (job moi / yeu cau dieu khien)
    hub = agenthub.AgentHub(connected_ttl=config.AGENT_ONLINE_SECONDS, wakeups=wake)
    signal = agenthub.JobSignal(wake)
    database.job_listeners[:] = [signal.notify]  # job moi -> danh thuc agent dang long-poll
    # long-poll dong thoi toi da (so luong - phan de danh cho app quan tri); vuot -> agent thu lai sau
    gate = agenthub.LongPollGate(longpoll_limit())
    app.config["hub"], app.config["job_signal"], app.config["longpoll_gate"] = hub, signal, gate
    runtime = Runtime(hub, wake, signal, gate, limiter=LoginLimiter(),
                      enroll_limiter=LoginLimiter(max_fails=10, lock_seconds=300))
    app.extensions["backup_server"] = runtime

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

    register_blueprints(app)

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
    kho_http = runtime.kho_http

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
