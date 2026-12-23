"""
Server: API cho app quan tri va agent, kho file .bkup (chi them).

  /api/ui/*                     app quan tri, dung cookie kem X-CSRF-Token
  /api/agents/enroll            may tram dang ky bang ma dang ky (dung mot hoac N lan, co han), nhan khoa rieng cua may
  /api/jobs/*, /api/storage/*,  agent, chi nhan khoa rieng cua may (X-Agent-Id kem X-Agent-Key), go may la mat hieu luc.
  /api/agent/rpc, /api/kho/*    Token tai khoan khong dung duoc o day, chi dung cho webhook /api/notify.

File nay chi lap app (cau hinh, kenh dieu khien may, gioi han long-poll, xu ly loi, header bao mat) va chay server.
Route nam o server/routes/, moi nhom chuc nang mot Flask blueprint. Trang thai rieng cua app o routes.common.Runtime.

Chay: python -m server
"""
import logging
import os
import re
import secrets
import sys
from datetime import timedelta

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask, g, jsonify, request  # noqa: E402
from werkzeug.routing import IntegerConverter  # noqa: E402

from shared import config, database  # noqa: E402
from shared.fsacl import restrict_to_owner  # noqa: E402
from shared.log import setup_logging  # noqa: E402
from shared.startup import hold_alone, open_port  # noqa: E402
from server import agenthub, cloud, monitor, netinfo, notify, scheduler  # noqa: E402
from server.routes import register_blueprints  # noqa: E402
from server.routes.common import WRITE_METHODS, ApiError, LoginLimiter, Runtime  # noqa: E402
from server.routes.storage import remove_partial_uploads  # noqa: E402

log = logging.getLogger("server")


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
    """So long-poll giu cung luc toi da. Vuot muc nay thi agent duoc tra loi ngay (van nhan job / yeu cau dang cho neu
    co) kem "thu lai sau N giay" (503 + Retry-After), may do chuyen sang hoi ngan va khong giu socket.

    Lay so nho hon giua so luong tru phan de danh va nua so ket noi. Nua con lai danh cho bao tien do, tai len, app quan
    tri, keep-alive. Tren Windows (480 ket noi) la 240: do voi 300 may giu 300 long-poll thi cac yeu cau ngan het cho,
    bi tu choi ket noi."""
    threads = config.SERVER_THREADS - max(config.LONGPOLL_RESERVE, config.SERVER_THREADS // 8)
    return max(1, min(threads, config.CONNECTION_LIMIT // 2))


PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "x-forwarded-proto")


def web_server(app, host, port):
    """Tao waitress voi cau hinh dung khi chay that."""
    from waitress import create_server
    # channel_timeout: ket noi keep-alive khong lam gi 30 giay thi dong (10 giay kiem tra mot lan) de tra socket cho may
    # khac, vi Windows chi co 480 socket. Ket noi dang co yeu cau (long-poll, tai file lon) khong bi dong.
    # asyncore_use_poll: Linux/macOS dung poll() de giu duoc hon nghin ket noi, select() chi nhan so hieu socket < 1024.
    # sockmap: bang socket cua waitress. len() cua no la con so waitress so voi connection_limit, ke ca ket noi
    # keep-alive dang ranh, nen server biet dung luc nao dong may.
    sockmap = {}
    srv = create_server(app, map=sockmap, sockets=open_port(host, port), threads=config.SERVER_THREADS,
                        connection_limit=config.CONNECTION_LIMIT, max_request_body_size=config.MAX_UPLOAD_BYTES,
                        channel_timeout=30, cleanup_interval=10, ident="backup-server",
                        asyncore_use_poll=sys.platform != "win32", trusted_proxy=config.TRUSTED_PROXY,
                        trusted_proxy_headers=PROXY_HEADERS if config.TRUSTED_PROXY else ())
    app.config["open_sockets"], app.config["socket_map"] = sockmap.__len__, sockmap
    return srv


# --- app

class IdConverter(IntegerConverter):
    """<int:...> trong duong dan la id trong CSDL. So lon hon SQLite chua duoc thi tra 404, khong de thanh loi 500."""
    regex = r"\d{1,19}"

    def __init__(self, url_map):
        super().__init__(url_map, max=2 ** 63 - 1)


BIG_BODY_PATHS = ("/api/storage/", "/api/kho/")  # file .bkup va mau kho: route tu kiem tra kich thuoc
OPEN_PATHS = ("/api/agents/enroll", "/api/ui/login", "/api/notify")  # goi duoc khi chua dang nhap
OPEN_BODY_LIMIT = 1024 ** 2  # 1 MB, trong khi cac yeu cau nay chi vai tram byte
JSON_BODY_LIMIT = 64 * 1024 ** 2  # bao cao lon nhat cua agent (file .backup router dang base64) con xa moi toi


def create_app(start_scheduler=False):
    config.ensure_dirs()
    app = Flask(__name__, static_folder=None)
    app.config.update(
        SECRET_KEY=_secret_key(), SESSION_COOKIE_NAME="bks_session", SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=config.COOKIE_SECURE,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12), MAX_CONTENT_LENGTH=None)
    app.json.ensure_ascii = False
    app.url_map.converters["int"] = IdConverter
    wake = agenthub.Wakeups()  # danh thuc dung may dang cho khi co job moi hoac yeu cau dieu khien
    hub = agenthub.AgentHub(connected_ttl=config.AGENT_ONLINE_SECONDS, wakeups=wake)
    signal = agenthub.JobSignal(wake)
    database.job_listeners[:] = [signal.notify]  # co job moi thi danh thuc agent dang long-poll
    # Gioi han long-poll, xem longpoll_limit(). Vuot thi agent thu lai sau.
    gate = agenthub.LongPollGate(longpoll_limit())
    # Route doc cac doi tuong nay qua Runtime (routes.common.rt)
    app.config["hub"], app.config["job_signal"], app.config["longpoll_gate"] = hub, signal, gate
    runtime = Runtime(hub, wake, signal, gate, limiter=LoginLimiter(),
                      enroll_limiter=LoginLimiter(max_fails=10, lock_seconds=300))
    app.extensions["backup_server"] = runtime

    created_pw = database.init_db()
    if created_pw and config.ADMIN_PASSWORD and created_pw == config.ADMIN_PASSWORD:
        log.warning("Tạo tài khoản quản trị lần đầu: admin (mật khẩu lấy từ BACKUP_ADMIN_PASSWORD)")
    elif created_pw:
        # Mat khau ngau nhien chi ghi ra file chi chu so huu doc duoc va hien o console, khong ghi vao file log
        pw_file = os.path.join(config.INSTANCE_DIR, "admin_password.txt")
        os.makedirs(config.INSTANCE_DIR, exist_ok=True)
        with open(pw_file, "w", encoding="utf-8") as f:
            f.write(f"admin / {created_pw}\n")
        restrict_to_owner(pw_file)
        log.warning("Tạo tài khoản quản trị lần đầu: admin - mật khẩu ở %s (đổi mật khẩu rồi xoá file này)", pw_file)
        print(f"Mật khẩu admin lần đầu: {created_pw}", file=sys.stderr)

    # --- loi va header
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

    @app.before_request
    def _body_limit():
        """Than JSON qua lon thi tra 413 truoc khi doc.

        MAX_CONTENT_LENGTH de trong cho file .bkup va mau kho (route do tu kiem tra). Khong chan o day thi
        /api/agents/enroll hay /api/ui/login, von goi duoc khi chua dang nhap, se doc va giai JSON lon bao nhieu cung
        duoc, vai yeu cau 1 GB la het RAM."""
        if request.method not in ("POST", "PUT", "PATCH") or request.path.startswith(BIG_BODY_PATHS):
            return None
        n = request.content_length
        limit = OPEN_BODY_LIMIT if request.path in OPEN_PATHS else JSON_BODY_LIMIT
        if n is not None and n > limit:
            raise ApiError(413, f"Dữ liệu gửi lên quá lớn (tối đa {limit // 1024 ** 2} MB)", "too_large")
        return None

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

    @app.after_request
    def _who_did_what(resp):
        """Ghi ai vua doi gi, tu may nao, de sau con tra duoc ai da xoa lich hay doi cau hinh cloud."""
        if request.method in WRITE_METHODS and "user" in g:
            log.info("Thao tác: %s từ %s, %s %s, trả %s", g.user["username"], request.remote_addr, request.method,
                     request.path, resp.status_code)
        return resp

    # --- route, xem server/routes/
    register_blueprints(app)

    if start_scheduler:
        scheduler.start_scheduler()
        cloud.start_scheduler(app.config["SECRET_KEY"])
        notify.start_poller()  # nhan nut Binh thuong / Su co tu Telegram
        monitor.start_rpo_monitor(notify.notify)  # RPO doi mau thi ghi su kien va bao Telegram
        monitor.prefetch_kho()  # doc kho san de trang Tong quan dau tien da co so lieu
    return app


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Backup server (web + API + kho)")
    ap.add_argument("--host", default=config.SERVER_HOST, help="địa chỉ nghe (mặc định 0.0.0.0, chỉ thử trên máy này thì 127.0.0.1)")
    ap.add_argument("--port", type=int, default=config.SERVER_PORT)
    ap.add_argument("--set-public-url", metavar="URL",
                    help="lưu địa chỉ máy trạm dùng để tới server (vd http://may-chu.tailnet.ts.net:5000) rồi thoát")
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
    alone = hold_alone(os.path.join(config.WORK_DIR, "server.lock"))
    if not alone:  # hai bo lich cung giao viec tren mot CSDL
        log.error("Server ở thư mục này đang chạy rồi (tác vụ cài sẵn hoặc cửa sổ khác) nên không chạy thêm")
        sys.exit(2)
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
        srv = web_server(app, args.host, args.port)
    except ImportError:
        log.warning("Chưa cài waitress - dùng server thử nghiệm của Flask")
        app.run(host=args.host, port=args.port, threaded=True)
        return
    except OSError as e:
        log.error("%s", e)
        sys.exit(2)
    remove_partial_uploads()  # chi co mot server tren thu muc nay nen khong con ai dang nhan file
    lp = longpoll_limit()
    log.info("Sức chứa: %d luồng, tối đa %d kết nối, %d long-poll đồng thời (phần còn lại để trống cho app / yêu "
             "cầu ngắn; máy vượt ngưỡng chuyển sang hỏi ngắn) - agent bản mới mỗi máy giữ 1 kết nối, bản cũ giữ 2",
             config.SERVER_THREADS, config.CONNECTION_LIMIT, lp)
    srv.print_listen("Serving on http://{}:{}")
    srv.run()


if __name__ == "__main__":
    main()
