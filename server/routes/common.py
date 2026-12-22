"""Phan dung chung cua cac nhom route: loi tra ve cho client, doc / kiem tra du lieu gui len, xac thuc (phien app
+ CSRF, khoa rieng cua may tram), trang thai rieng cua moi app (Runtime) va cac buoc tao job dung o nhieu trang."""
import hmac
import math
import os
import re
import threading
import time
from functools import wraps

import requests
from flask import current_app, g, jsonify, request, session

from shared import config, database
from server.routes.serializers import job_out

FILENAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,120}\.bkup\Z")  # \Z: $ de lot ky tu xuong dong o cuoi ten
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
TOUCH_EVERY = 15      # giay: ghi lai last_seen cua may toi da 1 lan / khoang nay neu khong co gi doi (online = 45 giay)


class ApiError(Exception):
    def __init__(self, status, message, code=None):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code or "error"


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


class Runtime:
    """Trang thai rieng cua moi app (create_app tao, route doc qua rt()): kenh dieu khien may (hub), danh thuc
    long-poll, cong gioi han long-poll, dem dang nhap / dang ky sai theo IP va bo nho dem cua API agent."""

    def __init__(self, hub, wake, signal, gate, limiter, enroll_limiter):
        self.hub, self.wake, self.signal, self.gate = hub, wake, signal, gate
        self.limiter, self.enroll_limiter = limiter, enroll_limiter
        self.touched = {}  # agent_id -> (monotonic, ip, chu ky lan ghi day du) - bot ghi last_seen lap lai vao CSDL
        self.touched_lock = threading.Lock()
        # cung 1 job: lan gui lai cho lan dau xong roi moi kiem tra
        self.done_locks = [threading.Lock() for _ in range(64)]
        self.kho_http = requests.Session()  # proxy kho v2


def rt():
    """Runtime cua app dang phuc vu yeu cau."""
    return current_app.extensions["backup_server"]


# --- doc / kiem tra du lieu gui len

def _clean(v):
    """JSON co the chua nua ky tu UTF-16 ("\\ud800", vd ten file hong tren NTFS): json doc duoc nhung SQLite, file log
    va cau tra loi khong ghi duoc -> thay bang "?"."""
    if isinstance(v, str):
        return v if v.isascii() else v.encode("utf-8", "replace").decode("utf-8")
    if isinstance(v, list):
        return [_clean(x) for x in v]
    if isinstance(v, dict):
        return {_clean(k): _clean(x) for k, x in v.items()}
    return v


def read_json():
    """Than yeu cau dang JSON (da lam sach). Khong co / khong doc duoc / long nhau qua sau -> None."""
    try:
        return _clean(request.get_json(silent=True))
    except RecursionError:
        return None


def _body():
    data = read_json()
    if not isinstance(data, dict):
        raise ApiError(400, "Dữ liệu gửi lên không hợp lệ (cần JSON)", "bad_json")
    return data


def _json_obj():
    """Body JSON tuy chon: khong co / khong doc duoc -> {}; JSON hop le nhung khong phai object -> 400 (khong 500)."""
    data = read_json()
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ApiError(400, "Dữ liệu gửi lên phải là JSON object", "bad_json")
    return data


def _int(value, default, lo, hi):
    """So nguyen tu query/JSON; sai kieu -> 400 thay vi loi 500."""
    try:
        return max(lo, min(int(value if value not in (None, "") else default), hi))
    except (TypeError, ValueError, OverflowError):  # OverflowError: Infinity trong JSON (agent loi / gia mao)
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


COPY_SKIPPED = 100  # agent.file_copy.SKIPPED_KEPT
MAX_STAT = 2 ** 53  # so nguyen lon nhat JSON / JavaScript con giu dung tung don vi


def _stat_num(v):
    """So lieu agent bao (so file, so byte, so giay...): so huu han >= 0, toi da MAX_STAT; sai kieu, am, NaN, vo cuc,
    true/false -> None. Truoc day luu nguyen van: mot chuoi 'abc' lam trang Tong quan loi 500 va dung luon viec
    kiem tra RPO cua ca tai khoan."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and not math.isfinite(v) or v < 0:
        return None
    v = min(v, MAX_STAT)
    return int(v) if isinstance(v, int) or v.is_integer() else v


def _stats_obj(value, limit=64):
    """Bang thong ke agent bao: chi giu cap ten -> so (da lam sach) hoac true/false."""
    out = {}
    for k, v in list(_obj(value).items())[:limit]:
        if not isinstance(k, str) or len(k) > 64:
            continue
        if isinstance(v, bool):
            out[k] = v
        elif (n := _stat_num(v)) is not None:
            out[k] = n
    return out


def _summary_obj(value):
    """Tom tat snapshot agent bao: tong so file, tong dung luong, so file bo qua - so nguyen >= 0, sai -> bo."""
    v = _obj(value)
    return {k: int(n) for k in ("total_files", "total_size", "skipped") if (n := _stat_num(v.get(k))) is not None}


def _copy_items(value, limit=50):
    """Danh sach muc da chep (sao luu kieu sao chep) agent bao: dung kieu tung truong, app hien thang ra bang."""
    out = []
    for it in (value if isinstance(value, list) else [])[:limit]:
        if not isinstance(it, dict):
            continue
        txt = {k: (str(it[k])[:4096] if isinstance(it.get(k), (str, int, float)) and not isinstance(it.get(k), bool)
                   else None) for k in ("source", "target")}
        n = {k: (int(x) if (x := _stat_num(it.get(k))) is not None else None) for k in ("files", "bytes")}
        item = {**txt, "kind": str(it["kind"])[:16] if isinstance(it.get("kind"), str) else None,
                "replaced": bool(it.get("replaced")) if isinstance(it.get("replaced"), (bool, int)) else False, **n}
        raw = it.get("skipped") or []
        skipped = _strs(raw, COPY_SKIPPED)
        if skipped:  # muc luc sao luu khong doc duoc: khoi phuc + xoa file thua khong duoc xoa chung
            item["skipped"] = skipped
        if it.get("skipped_more") is True or not isinstance(raw, list) or len(raw) != len(skipped):
            item["skipped_more"] = True  # khong biet het nhung muc nao
        out.append(item)
    return out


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


DUPLICATE_MSG = "Tác vụ giống hệt đang chờ hoặc đang chạy"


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


# --- xac thuc: phien app (+ CSRF voi yeu cau ghi), khoa rieng cua may tram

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
                if not hmac.compare_digest(sent.encode("utf-8"), session.get("csrf", "").encode("utf-8")):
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
    st = rt()
    with st.touched_lock:
        last = st.touched.get(aid)
        fresh = last and now - last[0] < TOUCH_EVERY and last[1] == ip and (seen_only or last[2] == sig)
    if not fresh:
        database.touch_agent_row(aid, ip=ip, seen_only=seen_only, **({} if seen_only else kw))
        with st.touched_lock:
            st.touched[aid] = (now, ip, sig if sig is not None else (last[2] if last else None))
    return aid


def _agent_id():
    """Id ban ghi agent cua may dang goi (khong doi current_job)."""
    return g.agent["id"]


def _open_sockets():
    f = current_app.config.get("open_sockets")  # chi co khi chay waitress (main); test / server khac: khong biet
    return f() if f else 0


# --- tao job tu app quan tri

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
    """Bam 2 lan / gui lai cung 1 yeu cau -> khong tao them job giong het dang cho/chay (tren cung may); kiem tra va
    tao nguyen tu trong CSDL (database.create_job unique=True)."""
    jid = database.create_job(g.user["id"], job_type, params, backup_id=backup_id, agent_id=agent_id,
                              unique=check_dup)
    if jid is None:
        raise ApiError(409, DUPLICATE_MSG, "duplicate")
    return jsonify({"job": job_out(database.get_job(jid), _agent_names(g.user["id"]))}), 201
