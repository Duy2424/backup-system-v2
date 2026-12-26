"""
Ban sao kho v2 tren cloud chuan S3 co Object Lock, da len la khong sua xoa duoc (AWS S3, Backblaze B2, Wasabi,
MinIO tu dung). Cloudflare R2 khong co Object Lock qua S3 nen chi dung duoc voi che do khoa NONE.

  - Chi them: file nao cloud chua co thi day len, khong xoa hay ghi de. Pack, snapshot, key dat ten theo SHA-256 noi
    dung nen cung ten la cung noi dung. File hong trong kho (noi dung khac ten) khong duoc day len, vi da khoa tren
    cloud thi khong thay lai duoc. "Kiem tra" doi chieu du file va kich thuoc.
  - Moi kho mot thu muc tren bucket. Thu muc dang chua kho khac thi khong day gi vao.
  - Moi file day len kem Object Lock (COMPLIANCE hoac GOVERNANCE, giu N ngay). Ransomware co lay duoc khoa truy cap
    cloud cung khong xoa duoc truoc han.
  - Thu tu day: config, keys, packs roi moi toi snapshots, de snapshot chi xuat hien khi moi pack no can da nam tren
    cloud.
  - Day xong thi HEAD tung file moi, so kich thuoc va MD5 (ETag).
  - Dung lai tu cloud (DR): tai ca prefix ve mot thu muc, kiem SHA-256 tung file, roi chay `python -m kho` tren do.

Cau hinh luu trong bang settings (cloud_*), secret key ma hoa AES-GCM bang khoa cua server.
"""
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from shared import config, database
from shared.fileops import under_any
from shared.text import file_error, os_reason, vn_bytes, vn_int, vn_secs

log = logging.getLogger("server.cloud")

LOCK_MODES = ("COMPLIANCE", "GOVERNANCE", "NONE")
DEFAULTS = {"endpoint": "", "region": "us-east-1", "bucket": "", "prefix": "kho", "access_key": "",
            "lock_mode": "COMPLIANCE", "retention_days": 30, "enabled": False, "time": "02:30", "verify_tls": True,
            "path_style": True, "workers": 4}
# File hop le cua kho tren cloud, dung bo cuc _inventory day len. Object ten khac (co '..', dau gach nguoc, thu muc la)
# khong duoc ghi xuong dia khi dung lai kho, de bucket bi chiem hay dung chung khong ghi duoc file ra ngoai thu muc
# dich.
KHO_REL = re.compile(r"^(?:config|keys/[0-9a-f]{64}|snapshots/[0-9a-f]{64}|packs/([0-9a-f]{2})/\1[0-9a-f]{62})$")
BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9]$")
HISTORY_MAX = 20


class CloudError(Exception):
    def __init__(self, message, status=400, code="cloud_error"):
        super().__init__(message)
        self.status, self.code = status, code


# --- ma hoa secret key
def _key(secret):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"bks-cloud-secret", info=b"v1").derive(secret.encode())


def _seal(plaintext, secret):
    nonce = secrets.token_bytes(12)
    return "v1:" + base64.b64encode(nonce + AESGCM(_key(secret)).encrypt(nonce, plaintext.encode(), b"cloud")).decode()


def _unseal(token, secret):
    if not token:
        return ""
    try:
        raw = base64.b64decode(token.split(":", 1)[1])
        return AESGCM(_key(secret)).decrypt(raw[:12], raw[12:], b"cloud").decode()
    except Exception:  # noqa: BLE001
        raise CloudError("Không giải mã được secret key cloud (khoá server đã đổi?) - hãy nhập lại", 409,
                         "secret_lost") from None


# --- cau hinh
def load_settings():
    raw = database.all_settings("cloud_")
    s = dict(DEFAULTS)
    for k, v in DEFAULTS.items():
        val = raw.get(f"cloud_{k}")
        if val is None:
            continue
        if isinstance(v, bool):
            s[k] = val == "1"
        elif isinstance(v, int):
            try:
                s[k] = int(val)
            except ValueError:
                pass
        else:
            s[k] = val
    s["secret_sealed"] = raw.get("cloud_secret")
    return s


def configured(s=None):
    s = s or load_settings()
    return bool(s["bucket"] and s["access_key"] and s.get("secret_sealed"))


def _clean(data):
    """Kiem tra va chuan hoa du lieu form. Tra ve dict cac truong hop le."""
    out = {}
    if "endpoint" in data:
        ep = str(data.get("endpoint") or "").strip().rstrip("/")
        if ep and not re.fullmatch(r"https?://[A-Za-z0-9.\-\[\]:]+(:\d{1,5})?(/[A-Za-z0-9._\-/]*)?", ep):
            raise CloudError("Endpoint dạng https://s3.us-west-004.backblazeb2.com hoặc http://100.x.y.z:9000 (MinIO)")
        out["endpoint"] = ep
    if "region" in data:
        rg = str(data.get("region") or "").strip() or "us-east-1"
        if not re.fullmatch(r"[a-z0-9\-]{2,40}", rg):
            raise CloudError("Region không hợp lệ (vd us-east-1)")
        out["region"] = rg
    if "bucket" in data:
        b = str(data.get("bucket") or "").strip()
        if b and not BUCKET_RE.fullmatch(b):
            raise CloudError("Tên bucket: 3-63 ký tự thường, số, dấu chấm, gạch ngang")
        out["bucket"] = b
    if "prefix" in data:
        p = str(data.get("prefix") or "").strip().strip("/")
        if not re.fullmatch(r"[A-Za-z0-9._\-/]{0,200}", p) or ".." in p:
            raise CloudError("Thư mục trên bucket chỉ gồm chữ, số, . _ - /")
        out["prefix"] = p
    if "access_key" in data:
        ak = str(data.get("access_key") or "").strip()
        if len(ak) > 256:
            raise CloudError("Access key quá dài")
        out["access_key"] = ak
    if "lock_mode" in data:
        m = str(data.get("lock_mode") or "COMPLIANCE").upper()
        if m not in LOCK_MODES:
            raise CloudError("Chế độ khoá: COMPLIANCE, GOVERNANCE hoặc NONE")
        out["lock_mode"] = m
    if "retention_days" in data:
        try:
            d = int(data.get("retention_days"))
        except (TypeError, ValueError, OverflowError):  # OverflowError khi JSON co Infinity
            raise CloudError("Số ngày giữ phải là số") from None
        if not 1 <= d <= 3650:
            raise CloudError("Số ngày giữ từ 1 đến 3650")
        out["retention_days"] = d
    if "time" in data:
        t = str(data.get("time") or "02:30")
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            raise CloudError("Giờ chạy dạng HH:MM")
        out["time"] = t
    if "workers" in data:
        try:
            out["workers"] = max(1, min(int(data.get("workers")), 16))
        except (TypeError, ValueError, OverflowError):
            raise CloudError("Số luồng phải là số") from None
    for k in ("enabled", "verify_tls", "path_style"):
        if k in data:
            out[k] = bool(data.get(k))
    return out


def save_settings(data, secret):
    for k, v in _clean(data).items():
        database.set_setting(f"cloud_{k}", ("1" if v else "0") if isinstance(v, bool) else v)
    sk = data.get("secret_key")
    if sk is not None and str(sk) != "":
        if len(str(sk)) > 512:
            raise CloudError("Secret key quá dài")
        database.set_setting("cloud_secret", _seal(str(sk), secret))
    if data.get("clear_secret"):
        database.set_setting("cloud_secret", None)
    s = load_settings()
    if s["enabled"] and not configured(s):
        database.set_setting("cloud_enabled", "0")
        raise CloudError("Cần bucket, access key và secret key trước khi bật lịch tự động")
    return state()


def _client(s, secret, timeout=120, attempts=6):
    try:
        import boto3
        from botocore.config import Config
    except ImportError:
        raise CloudError("Server chưa cài boto3 (pip install -r requirements.txt)", 500, "no_boto3") from None
    if not configured(s):
        raise CloudError("Chưa cấu hình cloud: cần bucket, access key, secret key", 409, "not_configured")
    cfg = Config(region_name=s["region"] or "us-east-1", signature_version="s3v4",
                 retries={"max_attempts": attempts, "mode": "standard"}, connect_timeout=10, read_timeout=timeout,
                 s3={"addressing_style": "path" if s.get("path_style") else "auto"},
                 max_pool_connections=max(10, int(s.get("workers") or 4) * 2))
    return boto3.client("s3", endpoint_url=s["endpoint"] or None, aws_access_key_id=s["access_key"],
                        aws_secret_access_key=_unseal(s["secret_sealed"], secret), config=cfg,
                        verify=bool(s.get("verify_tls", True)))


def _err_text(e):
    if isinstance(e, CloudError):
        return str(e)
    try:
        from botocore.exceptions import (ClientError, ConnectionClosedError, ConnectTimeoutError, EndpointConnectionError,
                                         NoCredentialsError, ReadTimeoutError, SSLError)
    except ImportError:
        return str(e)
    if isinstance(e, ClientError):
        c = e.response.get("Error", {})
        if c.get("Code") == "403":  # hoi bucket bang HEAD thi S3 chi tra so, khong kem ly do
            return ("cloud trả 403, thường do sai access key / secret key, khoá không có quyền với bucket này, hoặc đồng hồ "
                    "server lệch quá 15 phút")
        return f"{c.get('Code')}: {c.get('Message') or ''}".strip()
    if isinstance(e, NoCredentialsError):
        return "Thiếu access key / secret key"
    url = getattr(e, "kwargs", {}).get("endpoint_url")
    if isinstance(e, EndpointConnectionError):
        return f"không kết nối được {url}"
    if isinstance(e, (ConnectTimeoutError, ReadTimeoutError)):
        return f"{url} không trả lời kịp"
    if isinstance(e, ConnectionClosedError):
        return f"{url} ngắt kết nối giữa chừng"
    if isinstance(e, SSLError):
        return f"không tin được chứng chỉ TLS của {url} ({e.kwargs.get('error')})"
    if isinstance(e, OSError):
        return file_error(e, e.filename) if e.filename else os_reason(e)
    return f"{e.__class__.__name__}: {e}"


def _code(e):
    try:
        return e.response.get("Error", {}).get("Code")
    except AttributeError:
        return None


def _no_answer(e):
    """Dut mang hay cloud dang loi (5xx), khac voi bi cloud tu choi."""
    return not _code(e) or (e.response.get("ResponseMetadata") or {}).get("HTTPStatusCode", 0) >= 500


def _k(s, rel):
    return f"{s['prefix']}/{rel}" if s["prefix"] else rel


# --- trang thai chay, moi luc chi mot viec
_lock = threading.Lock()
_run = {"op": None, "running": False, "done": 0, "total": 0, "bytes": 0, "total_bytes": 0, "started": None,
        "message": "", "by": None}


def _set(**kw):
    with _lock:
        _run.update(kw)


def _status():
    with _lock:
        return dict(_run)


def _history():
    return database.load_json(database.get_setting("cloud_history")) or []


def _last(s):
    """Ban sao tren cloud dang ra sao: ket qua lan day gan nhat, hoac lan kiem tra sau do neu no khong dat. None neu
    chua day vao thu muc dang chon."""
    last = database.load_json(database.get_setting("cloud_last"))
    if last and "bucket" in last and (last["bucket"], last["prefix"]) != (s["bucket"], s["prefix"]):
        return None
    newest = next((h for h in _history() if h["op"] in ("sync", "verify")), last)
    return newest if newest and newest["status"] != "ok" else last


def _record(result):
    hist = [result] + _history()
    database.set_setting("cloud_history", json.dumps(hist[:HISTORY_MAX], ensure_ascii=False))
    if result.get("op") == "sync":
        database.set_setting("cloud_last", json.dumps(result, ensure_ascii=False))


def state():
    s = load_settings()
    pub = {k: s[k] for k in DEFAULTS}
    pub["has_secret"] = bool(s.get("secret_sealed"))
    return {"settings": pub, "configured": configured(s), "status": _status(), "last_sync": _last(s),
            "history": _history(), "next_auto": _next_auto(s), "source": _source_desc()}


def summary():
    s, st = load_settings(), _status()
    last = _last(s)
    return {"configured": configured(s), "enabled": s["enabled"], "bucket": s["bucket"], "lock_mode": s["lock_mode"],
            "retention_days": s["retention_days"], "running": st["running"], "op": st["op"],
            "last": {k: last.get(k) for k in ("status", "finished_at", "uploaded", "bytes", "errors_count", "message")}
            if last else None}


def _next_auto(s):
    if not s["enabled"]:
        return None
    hh, mm = (int(x) for x in s["time"].split(":"))
    now = datetime.now()
    t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if t <= now:
        # Da qua gio hom nay: chay roi thi hen mai, chua chay thi chay bu ngay (trong vong 30 giay)
        t = t + timedelta(days=1) if database.get_setting("cloud_auto_day") == now.strftime("%Y-%m-%d") else now
    return t.astimezone().isoformat(timespec="seconds")


# --- nguon: kho v2
def _source():
    if config.KHO_DIR:
        from core.repo_local import LocalRepo
        if not os.path.isdir(config.KHO_DIR):
            raise CloudError(f"Không thấy thư mục kho {config.KHO_DIR}", 409, "no_kho")
        return LocalRepo(config.KHO_DIR)
    if config.KHO_URL:
        from core.repo_http import HttpRepo
        return HttpRepo(config.KHO_URL, cert=config.KHO_CERT or None, key=config.KHO_KEY or None,
                        ca=config.KHO_CA or None, retries=2)
    raise CloudError("Server chưa cấu hình kho v2 (BACKUP_KHO_URL hoặc BACKUP_KHO_DIR)", 409, "no_kho")


def _source_desc():
    return config.KHO_DIR or config.KHO_URL or None


def _inventory(src):
    """Tra ve [(rel_path, fetch_fn)] theo thu tu day: config, keys, packs, snapshots.

    Liet ke snapshot truoc pack. Ban sao luu ghi xong giua hai lan liet ke thi pack cua no da co tren dia (snapshot luon
    ghi sau cung), nen khong co chuyen day len cloud mot snapshot thieu pack."""
    try:
        src.get_config()
    except Exception:  # noqa: BLE001 - kho chua khoi tao
        raise CloudError("Kho v2 chưa khởi tạo (chưa có config) - chưa có gì để đẩy lên cloud", 409, "kho_empty") from None
    snaps = [sn["id"] if isinstance(sn, dict) else sn for sn in src.list_snapshots()]
    items = [("config", src.get_config)]
    for kid in src.list_keys():
        items.append((f"keys/{kid}", lambda k=kid: src.get_key(k)))
    for pid in src.list_packs():
        items.append((f"packs/{pid[:2]}/{pid}", lambda p=pid: src.get_pack(p)))
    for sid in snaps:
        items.append((f"snapshots/{sid}", lambda x=sid: src.get_snapshot(x)))
    return items


def _remote_index(cli, s, sub=""):
    """{rel_path: {"size", "pushed"}} cua moi file tren cloud, hoac rieng thu muc `sub`."""
    out, root = {}, _k(s, "")
    kw = {"Bucket": s["bucket"], "Prefix": root + sub}
    while True:
        r = cli.list_objects_v2(**kw)
        for o in r.get("Contents") or []:
            out[o["Key"][len(root):]] = {"size": o["Size"], "pushed": o["LastModified"]}
        if not r.get("IsTruncated"):
            return out
        kw["ContinuationToken"] = r["NextContinuationToken"]


def _repo_id(data):
    """repo_id ghi trong file config cua kho, None neu config hong."""
    from core.errors import RepoError
    from core.repoconfig import parse_config
    try:
        return parse_config(data, allow_newer=True)["repo_id"]
    except RepoError:
        return None


def _same_repo(cli, s, src, remote):
    """Nem CloudError neu thu muc tren bucket dang chua kho khac voi kho dang dung. Moi kho mot khoa rieng ma config chi co
    mot, nen kho day sau du moi file van khong dung lai duoc.

    Tra ve "", hoac cau bao chua so duoc khi cloud khong cho doc config (access key chi duoc liet ke va ghi)."""
    if "config" not in remote:
        return ""
    try:
        theirs = _repo_id(cli.get_object(Bucket=s["bucket"], Key=_k(s, "config"))["Body"].read())
    except Exception as e:  # noqa: BLE001
        if _no_answer(e):
            raise
        return f". Không đọc được config trên cloud ({_err_text(e)}) nên chưa so được đó có đúng là kho đang dùng không"
    mine = _repo_id(src.get_config())
    if not mine:
        raise CloudError("config của kho đang dùng đã hỏng, hãy chạy Kiểm tra kho")
    if theirs != mine:
        what = "đang chứa một kho KHÁC" if theirs else "có file config đã hỏng"
        raise CloudError(f"thư mục {s['bucket']}/{s['prefix']} trên cloud {what}, đẩy chung vào đó thì kho đang dùng không "
                         "dựng lại được. Đổi ô Thư mục trên bucket sang tên mới, bấm Lưu cấu hình rồi đẩy lại")
    return ""


def _intact(rel, data):
    """Noi dung co dung voi ten (SHA-256) khong. Rieng config thi phai doc duoc."""
    return bool(_repo_id(data)) if rel == "config" else hashlib.sha256(data).hexdigest() == rel.rsplit("/", 1)[-1]


def _put(cli, s, rel, data):
    if not _intact(rel, data):
        raise CloudError(f"{rel}: file trong kho đã hỏng (nội dung khác SHA-256) - không đẩy lên cloud, hãy chạy "
                         "Kiểm tra kho")
    return _upload(cli, s, rel, data)


def _upload(cli, s, rel, data, content_type="application/octet-stream"):
    """Day mot file kem khoa, roi hoi lai cloud de so kich thuoc va MD5."""
    md5 = hashlib.md5(data)  # noqa: S324 - PUT co Object Lock bat buoc Content-MD5, khong dung cho bao mat
    kw = {"Bucket": s["bucket"], "Key": _k(s, rel), "Body": data, "ContentMD5": base64.b64encode(md5.digest()).decode(),
          "ContentType": content_type}
    if s["lock_mode"] != "NONE":
        kw["ObjectLockMode"] = s["lock_mode"]
        kw["ObjectLockRetainUntilDate"] = datetime.now(timezone.utc) + timedelta(days=int(s["retention_days"]))
    cli.put_object(**kw)
    h = cli.head_object(Bucket=s["bucket"], Key=_k(s, rel))
    if h["ContentLength"] != len(data):
        raise CloudError(f"{rel}: cloud nhận {h['ContentLength']} byte, gửi {len(data)} byte")
    etag = (h.get("ETag") or "").strip('"')
    if etag and "-" not in etag and etag != md5.hexdigest():
        raise CloudError(f"{rel}: ETag trên cloud khác MD5 dữ liệu gửi")
    return len(data)


def _lock_of(cli, s, rel):
    """(che do khoa, khoa toi luc nao) cua mot file tren cloud, khong khoa thi (None, None)."""
    at = {"Bucket": s["bucket"], "Key": _k(s, rel)}
    h = cli.head_object(**at)
    if h.get("ObjectLockMode"):
        return h["ObjectLockMode"], h.get("ObjectLockRetainUntilDate")
    try:  # access key khong duoc doc han khoa thi HEAD cung thieu, hoi thang de phan biet voi khong khoa
        ret = cli.get_object_retention(**at).get("Retention") or {}
    except Exception as e:  # noqa: BLE001
        if _code(e) == "NoSuchObjectLockConfiguration":
            return None, None
        raise
    return ret.get("Mode"), ret.get("RetainUntilDate")


def _renew_locks(cli, s, rels):
    """Khoa tinh tu luc day len, trong khi ban sao luu moi van dung lai pack cu. File nao kho con giu ma khoa con duoi nua
    han thi khoa tiep cho du han. Tra ve (so file da gia han, cac loi).

    Phai hoi tung file nen chi quet moi 1/4 han, luc mong nhat khoa van con chung 1/4 han."""
    now, span = datetime.now(timezone.utc), timedelta(days=int(s["retention_days"]))
    where = f"{s['endpoint']} {s['bucket']}/{s['prefix']} {s['retention_days']}"
    last = database.load_json(database.get_setting("cloud_renewed")) or {}
    if last.get("where") == where and now - datetime.fromisoformat(last["at"]) < span / 4:
        return 0, []
    if rels:
        _set(message=f"Đang xem hạn khoá của {vn_int(len(rels))} file cũ…")

    def one(rel):
        mode, until = _lock_of(cli, s, rel)
        if until and until - now >= span / 2:
            return False
        cli.put_object_retention(Bucket=s["bucket"], Key=_k(s, rel),
                                 Retention={"Mode": mode or s["lock_mode"], "RetainUntilDate": now + span})
        return True

    renewed, errors = 0, []
    with ThreadPoolExecutor(max_workers=int(s.get("workers") or 4)) as ex:
        futs = {ex.submit(one, rel): rel for rel in rels}
        for f in as_completed(futs):
            try:
                renewed += f.result()
            except Exception as e:  # noqa: BLE001
                errors.append(f"{futs[f]}: {_err_text(e)}")
    if not errors:  # con loi thi lan day sau quet lai ngay
        database.set_setting("cloud_renewed", json.dumps({"where": where, "at": now.isoformat()}))
    return renewed, errors


_FAILED = {"sync": "Đẩy kho lên cloud: LỖI", "verify": "Kiểm tra cloud: LỖI", "restore": "Dựng lại kho từ cloud: LỖI"}


def _finish(op, t0, by, status, message, extra=None, level=None, notify_title=None):
    res = {"op": op, "status": status, "message": message, "seconds": round(time.monotonic() - t0, 1),
           "finished_at": database.now_iso(), "by": by, **(extra or {})}
    try:
        _record(res)
    except Exception:  # noqa: BLE001 - vd CSDL dang khoa, van phai nha co "dang chay" ben duoi
        log.exception("Không lưu được kết quả cloud")
    _set(running=False, message=message)
    try:
        from server import notify
        notify.notify("cloud", notify_title or _FAILED[op], message, level or ("ok" if status == "ok" else "err"), None,
                      data=res, buttons=status != "ok")
    except Exception:  # noqa: BLE001
        log.exception("Không ghi được sự kiện cloud")
    log.info("Cloud %s: %s", op, message)
    return res


def _begin(op, by):
    with _lock:
        if _run["running"]:
            raise CloudError(f"Đang chạy việc cloud khác ({_run['op']}) - đợi xong rồi thử lại", 409, "busy")
        _run.update(op=op, running=True, done=0, total=0, bytes=0, total_bytes=0, started=database.now_iso(),
                    message="Đang chuẩn bị…", by=by)


def _start(op, by, fn, *args):
    """Chay mot viec cloud o luong nen. Viec do vang loi giua chung cung phai nha co "dang chay"."""
    def run():
        try:
            fn(*args, by)
        except Exception as e:  # noqa: BLE001
            log.exception("Việc cloud '%s' dừng vì lỗi", op)
            _set(running=False, message=f"Lỗi: {_err_text(e)}")
    _begin(op, by)
    try:
        threading.Thread(target=run, daemon=True, name=f"cloud-{op}").start()
    except BaseException:
        _set(running=False)
        raise
    return {"started": True, "status": _status()}


# --- day len
def sync(secret, by="lịch"):
    """Day cac file kho moi len cloud, chay dong bo. Tra ve ket qua."""
    from server import cloud_days
    t0 = time.monotonic()
    s = load_settings()
    errors, uploaded, nbytes, skipped, undated = [], 0, 0, 0, ""
    try:
        cli = _client(s, secret)
        src = _source()
        _set(message="Đang liệt kê kho và bucket…")
        items = _inventory(src)
        remote = _remote_index(cli, s)
        unsure = _same_repo(cli, s, src, remote)
        todo = []
        for rel, fetch in items:
            r = remote.get(rel)
            if r is None:
                todo.append((rel, fetch))
            else:
                skipped += 1
        head = [t for t in todo if not t[0].startswith("snapshots/")]
        tail = [t for t in todo if t[0].startswith("snapshots/")]
        _set(total=len(todo), message=f"Cần đẩy {vn_int(len(todo))} file mới, {vn_int(skipped)} file đã có trên cloud")

        def one(rel, fetch):
            return _put(cli, s, rel, fetch())

        for group in (head, tail):  # snapshot chi day khi moi pack da len xong
            if errors and group is tail:
                break
            with ThreadPoolExecutor(max_workers=int(s.get("workers") or 4)) as ex:
                futs = {ex.submit(one, rel, fetch): rel for rel, fetch in group}
                for f in as_completed(futs):
                    rel = futs[f]
                    try:
                        n = f.result()
                        uploaded += 1
                        nbytes += n
                    except Exception as e:  # noqa: BLE001
                        errors.append(f"{rel}: {_err_text(e)}")
                    with _lock:
                        _run["done"] = uploaded + len(errors)
                        _run["bytes"] = nbytes
                        _run["message"] = f"Đã đẩy {vn_int(uploaded)}/{vn_int(len(todo))} file, {vn_bytes(nbytes)}"
        sids = {rel.partition("/")[2] for rel, _ in items if rel.startswith("snapshots/")}
        if not errors:  # con loi thi snapshot chua len
            try:
                cloud_days.push(cli, s, [sn for sn in src.list_snapshots() if sn["id"] in sids], remote)
            except Exception as e:  # noqa: BLE001 - du lieu da len du, thieu file ngay gio thi lan sau ghi bu
                undated = _err_text(e)
        renewed, unlocked = 0, []
        if s["lock_mode"] != "NONE":
            renewed, unlocked = _renew_locks(cli, s, [rel for rel, _ in items if rel in remote]
                                             + cloud_days.of_snapshots(remote, sids))
    except CloudError as e:
        return _finish("sync", t0, by, "error", f"Đẩy kho lên cloud LỖI: {e}", {"errors_count": 1})
    except Exception as e:  # noqa: BLE001
        log.exception("sync cloud")
        return _finish("sync", t0, by, "error", f"Đẩy kho lên cloud LỖI: {_err_text(e)}", {"errors_count": 1})
    extra = {"uploaded": uploaded, "bytes": nbytes, "skipped": skipped, "renewed": renewed,
             "errors_count": len(errors) + len(unlocked) + bool(undated),
             "errors": (errors + unlocked + [undated] * bool(undated))[:20], "bucket": s["bucket"],
             "prefix": s["prefix"], "lock_mode": s["lock_mode"], "retention_days": s["retention_days"]}
    lock = f"khoá {s['lock_mode']} {s['retention_days']} ngày" if s["lock_mode"] != "NONE" else "KHÔNG khoá"
    if errors:
        msg = (f"Đẩy kho lên cloud: {len(errors)} lỗi, đã đẩy {vn_int(uploaded)} file ({vn_bytes(nbytes)}); "
               f"snapshot mới chưa đẩy. Lỗi đầu: {errors[0][:200]}")
        return _finish("sync", t0, by, "error", msg + unsure, extra, notify_title="Đẩy kho lên cloud: CÓ LỖI")
    if unlocked:
        msg = (f"Đẩy kho lên cloud: đủ {vn_int(uploaded)} file mới nhưng không gia hạn khoá được cho {vn_int(len(unlocked))} "
               f"file cũ, để hết hạn là xoá được. Lỗi đầu: {unlocked[0][:200]}")
        return _finish("sync", t0, by, "error", msg + unsure, extra, notify_title="Đẩy kho lên cloud: khoá sắp hết hạn")
    if undated:
        msg = (f"Đẩy kho lên cloud: đủ {vn_int(uploaded)} file mới nhưng chưa ghi được ngày giờ của bản sao lưu mới, "
               f"lần đẩy sau sẽ ghi bù. Lỗi: {undated[:200]}")
        return _finish("sync", t0, by, "error", msg + unsure, extra, notify_title="Đẩy kho lên cloud: thiếu ngày giờ")
    msg = (f"Đẩy kho lên cloud: {vn_int(uploaded)} file mới ({vn_bytes(nbytes)}), {vn_int(skipped)} đã có"
           + (f", gia hạn khoá {vn_int(renewed)} file" if renewed else "")
           + f"; {s['bucket']}/{s['prefix']}, {lock}, {vn_secs(time.monotonic() - t0)}")
    return _finish("sync", t0, by, "ok", msg + unsure, extra, notify_title="Đẩy kho lên cloud: OK")


def start_sync(secret, by="?"):
    return _start("sync", by, sync, secret)


# --- kiem tra: dung kho nay, moi file kho da co tren cloud va dung kich thuoc
def verify(secret, by="?"):
    t0 = time.monotonic()
    s = load_settings()
    try:
        cli = _client(s, secret)
        src = _source()
        items = _inventory(src)
        remote = {rel: r for rel, r in _remote_index(cli, s).items() if KHO_REL.fullmatch(rel)}
        unsure = _same_repo(cli, s, src, remote)
        _set(total=len(items), message="Đang so sánh kho với cloud…")
        missing, bad = [], []
        for i, (rel, _fetch) in enumerate(items, 1):
            if rel not in remote:
                missing.append(rel)
            _set(done=i)
        # Kho la thu muc thi so them kich thuoc tung pack, khong phai tai ve
        if hasattr(src, "_pack_path"):
            for rel, r in remote.items():
                if rel.startswith("packs/"):
                    p = src._pack_path(rel.rsplit("/", 1)[1])
                    if p.is_file() and p.stat().st_size != r["size"]:
                        bad.append(rel)
        locked, lock_text = None, ""
        packs = [rel for rel, _ in items if rel.startswith("packs/") and rel in remote]
        if s["lock_mode"] != "NONE" and packs:  # pack cu nhat het khoa dau tien, xem no la biet ca kho
            oldest = min(packs, key=lambda rel: remote[rel]["pushed"])
            try:
                mode, until = _lock_of(cli, s, oldest)
            except Exception as e:  # noqa: BLE001
                mode, until, lock_text = None, None, f", không đọc được hạn khoá ({_err_text(e)})"
            locked = {"key": oldest, "mode": mode, "until": str(until or "")}
            if until and until > datetime.now(timezone.utc):
                lock_text = f", khoá {mode} tới {until.astimezone().strftime('%d/%m/%Y')}"
            elif not (lock_text or missing or bad):
                return _finish("verify", t0, by, "error", "Kiểm tra cloud: đủ file nhưng pack cũ nhất đã hết khoá nên xoá "
                               f"được. Bấm Đẩy lên cloud ngay để khoá lại{unsure}",
                               {"retention_sample": locked, "missing_count": 0},
                               notify_title="Kiểm tra cloud: HẾT KHOÁ")
    except CloudError as e:
        return _finish("verify", t0, by, "error", f"Kiểm tra cloud LỖI: {e}")
    except Exception as e:  # noqa: BLE001
        log.exception("verify cloud")
        return _finish("verify", t0, by, "error", f"Kiểm tra cloud LỖI: {_err_text(e)}")
    extra = {"local": len(items), "remote": len(remote), "missing": missing[:50], "missing_count": len(missing),
             "bad": bad[:50], "bad_count": len(bad), "retention_sample": locked}
    if missing or bad:
        return _finish("verify", t0, by, "error",
                       f"Kiểm tra cloud: thiếu {vn_int(len(missing))} file, {vn_int(len(bad))} file khác kích thước "
                       f"(kho {vn_int(len(items))}, cloud {vn_int(len(remote))}){unsure}", extra,
                       notify_title="Kiểm tra cloud: THIẾU DỮ LIỆU")
    return _finish("verify", t0, by, "ok",
                   f"Kiểm tra cloud: đủ {vn_int(len(items))}/{vn_int(len(items))} file của kho đã nằm trên cloud{lock_text}"
                   f"{unsure}", extra, notify_title="Kiểm tra cloud: OK")


def start_verify(secret, by="?"):
    return _start("verify", by, verify, secret)


# --- ket noi / bucket
def test_connection(override, secret):
    """Thu ket noi bang cau hinh da luu, hoac bang `override` lay tu form chua luu."""
    s = load_settings()
    if override:
        s.update(_clean(override))
        if override.get("secret_key"):
            s["secret_sealed"] = _seal(str(override["secret_key"]), secret)
    cli = _client(s, secret, timeout=20)
    out = {"ok": False, "endpoint": s["endpoint"] or "AWS S3", "bucket": s["bucket"], "warnings": []}
    t0 = time.perf_counter()
    try:
        cli.head_bucket(Bucket=s["bucket"])
        out["bucket_exists"] = True
    except Exception as e:  # noqa: BLE001
        if _code(e) in ("404", "NoSuchBucket", "NotFound"):
            out.update(bucket_exists=False, message="Kết nối được nhưng bucket chưa tồn tại - bấm Tạo bucket")
            out["latency_ms"] = round((time.perf_counter() - t0) * 1000)
            return out
        raise CloudError(f"Không truy cập được bucket: {_err_text(e)}", 502, "cloud_unreachable") from None
    out["latency_ms"] = round((time.perf_counter() - t0) * 1000)
    try:
        lc = cli.get_object_lock_configuration(Bucket=s["bucket"]).get("ObjectLockConfiguration") or {}
        rule = (lc.get("Rule") or {}).get("DefaultRetention") or {}
        out["object_lock"] = {"enabled": lc.get("ObjectLockEnabled") == "Enabled", "default_mode": rule.get("Mode"),
                              "default_days": rule.get("Days"), "default_years": rule.get("Years")}
    except Exception as e:  # noqa: BLE001
        out["object_lock"] = {"enabled": False, "error": _err_text(e)}
    try:
        v = cli.get_bucket_versioning(Bucket=s["bucket"])
        out["versioning"] = v.get("Status") or "Off"
    except Exception:  # noqa: BLE001
        out["versioning"] = "?"
    try:
        r = cli.list_objects_v2(Bucket=s["bucket"], Prefix=(s["prefix"] + "/") if s["prefix"] else "", MaxKeys=1000)
        out["objects_sample"] = r.get("KeyCount", 0)
    except Exception as e:  # noqa: BLE001
        out["warnings"].append(f"Không liệt kê được: {_err_text(e)}")
    if not out["object_lock"].get("enabled"):
        out["warnings"].append("Bucket KHÔNG bật Object Lock: bản sao trên cloud có thể bị xoá. "
                               "Object Lock chỉ bật được lúc tạo bucket - nên tạo bucket mới bằng nút Tạo bucket.")
        if s["lock_mode"] != "NONE":
            out["warnings"].append(f"Đang chọn khoá {s['lock_mode']} nhưng bucket không hỗ trợ - đẩy lên sẽ bị từ chối.")
    out["ok"] = True
    out["message"] = (f"Kết nối OK ({out['latency_ms']} ms), Object Lock "
                      f"{'BẬT' if out['object_lock'].get('enabled') else 'TẮT'}, versioning {out['versioning']}")
    return out


def create_bucket(secret):
    s = load_settings()
    cli = _client(s, secret, timeout=30)
    kw = {"Bucket": s["bucket"], "ObjectLockEnabledForBucket": True}
    if s["region"] and s["region"] != "us-east-1":
        kw["CreateBucketConfiguration"] = {"LocationConstraint": s["region"]}
    try:
        # us-east-1 va MinIO tra 200 khi tao lai bucket cua chinh minh, nen phai hoi truoc, khong thi tuong vua tao moi
        cli.head_bucket(Bucket=s["bucket"])
    except Exception as e:  # noqa: BLE001
        if _code(e) not in ("404", "NoSuchBucket", "NotFound"):
            raise CloudError(f"Không kiểm tra được bucket: {_err_text(e)}", 502, "cloud_unreachable") from None
    else:
        raise CloudError(f"Bucket {s['bucket']} đã tồn tại", 409, "exists")
    try:
        cli.create_bucket(**kw)
    except Exception as e:  # noqa: BLE001
        if _code(e) in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
            raise CloudError(f"Bucket {s['bucket']} đã tồn tại", 409, "exists") from None
        raise CloudError(f"Không tạo được bucket: {_err_text(e)}", 502, "create_failed") from None
    lock = "không đặt khoá mặc định"
    if s["lock_mode"] != "NONE":
        try:
            cli.put_object_lock_configuration(Bucket=s["bucket"], ObjectLockConfiguration={
                "ObjectLockEnabled": "Enabled",
                "Rule": {"DefaultRetention": {"Mode": s["lock_mode"], "Days": int(s["retention_days"])}}})
            lock = f"khoá {s['lock_mode']} {s['retention_days']} ngày"
        except Exception as e:  # noqa: BLE001
            log.warning("Không đặt được retention mặc định: %s", _err_text(e))
    database.add_event("cloud", f"Đã tạo bucket {s['bucket']} (Object Lock)",
                       f"{s['endpoint'] or 'AWS S3'}, {lock}", "info")
    return test_connection(None, secret)


def _no_verdict(e):
    """Dut mang hay cloud dang loi thi chua biet co xoa duoc khong, dung ket luan ve khoa."""
    if _no_answer(e):
        raise CloudError(f"Cloud không trả lời giữa lúc thử nên chưa kết luận được, hãy thử lại: {_err_text(e)}", 502,
                         "probe_failed") from None


def test_delete(secret):
    """Thu xem cloud co that su khong cho xoa: day mot file thu (khoa 1 ngay) roi xoa dung phien ban do, phai bi tu choi
    moi dat.

    Dung file thu rieng nen bucket khong khoa thi cung khong mat du lieu kho."""
    s = load_settings()
    if s["lock_mode"] == "NONE":
        raise CloudError("Đang chọn chế độ khoá NONE - không có gì để thử", 409, "no_lock")
    cli = _client(s, secret, timeout=30)
    key = _k(s, f"_thu-xoa/{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}")
    body = f"bai thu xoa - {database.now_iso()}".encode()
    try:
        put = cli.put_object(Bucket=s["bucket"], Key=key, Body=body,
                             ContentMD5=base64.b64encode(hashlib.md5(body).digest()).decode(),  # noqa: S324
                             ObjectLockMode=s["lock_mode"],
                             ObjectLockRetainUntilDate=datetime.now(timezone.utc) + timedelta(days=1))
    except Exception as e:  # noqa: BLE001
        raise CloudError(f"Không đẩy được file thử (bucket có bật Object Lock?): {_err_text(e)}", 502,
                         "probe_failed") from None
    vid = put.get("VersionId")
    attempts = []
    for label, kw in (("Xoá đúng phiên bản", {"VersionId": vid} if vid else {}),
                      ("Xoá kèm bỏ qua governance", {"VersionId": vid, "BypassGovernanceRetention": True} if vid else {})):
        if not kw:
            continue
        try:
            cli.delete_object(Bucket=s["bucket"], Key=key, **kw)
            attempts.append({"action": label, "denied": False, "detail": "XOÁ ĐƯỢC"})
        except Exception as e:  # noqa: BLE001
            _no_verdict(e)
            attempts.append({"action": label, "denied": True, "detail": _err_text(e)})
    try:
        still = cli.head_object(Bucket=s["bucket"], Key=key, **({"VersionId": vid} if vid else {}))
        survived = still["ContentLength"] == len(body)
    except Exception as e:  # noqa: BLE001
        _no_verdict(e)
        if _code(e) != "404" and all(a["denied"] for a in attempts):
            raise CloudError("Cloud không cho xoá, nhưng cũng không cho đọc lại file thử nên chưa kết luận được. "
                             f"Hãy cấp thêm quyền đọc file cho khoá truy cập rồi thử lại: {_err_text(e)}", 502,
                             "probe_failed") from None
        survived = False
    ok = bool(attempts) and survived and attempts[0]["denied"]
    if s["lock_mode"] == "COMPLIANCE":
        ok = ok and all(a["denied"] for a in attempts)
    msg = ("Thử xoá bản đang khoá: BỊ TỪ CHỐI như mong đợi - file vẫn còn trên cloud" if ok else
           "Thử xoá bản đang khoá: XOÁ ĐƯỢC - bucket không bảo vệ bản sao lưu!")
    database.add_event("cloud", msg, "; ".join(f"{a['action']}: {a['detail']}" for a in attempts), "ok" if ok else "err")
    return {"ok": ok, "key": key, "version_id": vid, "attempts": attempts, "survived": survived, "message": msg,
            "mode": s["lock_mode"]}


# --- dung lai kho tu cloud (DR)
def _fetch(cli, s, rel, size, target_dir):
    """Tai mot file kho ve. Tra ve so byte da ghi, None neu da co san, False neu noi dung hong (khong ghi)."""
    dest = os.path.join(target_dir, *rel.split("/"))
    if rel != "config" and os.path.isfile(dest) and os.path.getsize(dest) == size:
        return None
    data = cli.get_object(Bucket=s["bucket"], Key=_k(s, rel))["Body"].read()
    if not _intact(rel, data):
        return False
    if rel == "config" and os.path.isfile(dest):
        with open(dest, "rb") as f:
            if f.read() != data:
                raise CloudError(f"{target_dir} đang chứa một kho KHÁC với kho trên cloud - chọn thư mục trống")
        return None
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)
    return len(data)


def restore(secret, target_dir, by="?"):
    t0 = time.monotonic()
    s = load_settings()
    n = nbytes = skipped = 0
    try:
        cli = _client(s, secret)
        remote = _remote_index(cli, s)
        cand = [r for r in remote if r == "config" or r.startswith(("keys/", "packs/", "snapshots/"))]
        rels = [r for r in cand if KHO_REL.fullmatch(r)]
        odd = sorted(r for r in cand if not KHO_REL.fullmatch(r))  # ten la: khong tai, bao loi
        bad = list(odd)
        if odd:
            log.warning("Dựng lại kho từ cloud: bỏ qua %s object tên lạ (vd %s)", len(odd), odd[0])
        if "config" not in rels:
            raise CloudError("Trên cloud không có kho (thiếu file config) ở thư mục này")
        _set(total=len(rels), total_bytes=sum(remote[r]["size"] for r in rels),
             message=f"Tải {vn_int(len(rels))} file từ cloud về {target_dir}")
        snaps = [r for r in rels if r.startswith("snapshots/")]
        with ThreadPoolExecutor(max_workers=int(s.get("workers") or 4)) as ex:
            # config tai truoc, thu muc dich la kho khac thi dung ngay. Snapshot tai sau cung, dut giua chung cung khong
            # co snapshot nao thieu pack.
            for group in (["config"], [r for r in rels if r.startswith(("keys/", "packs/"))], snaps):
                futs = {ex.submit(_fetch, cli, s, rel, remote[rel]["size"], target_dir): rel for rel in group}
                try:
                    for f in as_completed(futs):
                        got = f.result()
                        if got is None:
                            skipped += 1
                        elif got is False:
                            bad.append(futs[f])  # noi dung khong khop ten (SHA-256) thi khong ghi
                        else:
                            n += 1
                            nbytes += got
                        _set(done=n + skipped + len(bad), bytes=nbytes,
                             message=f"Đã tải {vn_int(n)} file ({vn_bytes(nbytes)}), bỏ qua {vn_int(skipped)} đã có")
                except BaseException:
                    for f in futs:
                        f.cancel()
                    raise
    except CloudError as e:
        return _finish("restore", t0, by, "error", f"Tải kho từ cloud LỖI: {e}")
    except Exception as e:  # noqa: BLE001
        log.exception("restore cloud")
        return _finish("restore", t0, by, "error", f"Tải kho từ cloud LỖI: {_err_text(e)}")
    extra = {"target_dir": target_dir, "downloaded": n, "bytes": nbytes, "skipped": skipped, "bad": bad[:20],
             "bad_count": len(bad)}
    if bad:
        why = ", ".join(f"{vn_int(c)} file {what}" for c, what in ((len(bad) - len(odd), "sai SHA-256"),
                                                                   (len(odd), "tên lạ")) if c)
        return _finish("restore", t0, by, "error", f"Tải kho từ cloud: đã tải {vn_int(n)} file, không ghi {why} "
                                                   f"(vd {bad[-1]})", extra)
    return _finish("restore", t0, by, "ok",
                   f"Đã dựng lại kho từ cloud vào {target_dir}: {vn_int(n)} file ({vn_bytes(nbytes)}), "
                   f"{vn_int(skipped)} đã có. Chạy kho: .venv\\Scripts\\python -m kho --kho \"{target_dir}\"", extra,
                   notify_title="Dựng lại kho từ cloud: xong")


def start_restore(secret, target_dir, by="?"):
    target_dir = (target_dir or "").strip()
    if not target_dir or not os.path.isabs(target_dir) or len(target_dir) > 400:
        raise CloudError("Chọn thư mục đích là đường dẫn đầy đủ trên máy server, vd E:\\kho-tu-cloud")
    real = os.path.realpath(target_dir)
    if config.KHO_DIR and under_any(real, {os.path.normcase(os.path.realpath(config.KHO_DIR))}):
        raise CloudError("Không tải đè vào thư mục kho đang chạy - chọn thư mục khác")
    try:
        if os.path.isdir(real) and os.listdir(real) and not os.path.isfile(os.path.join(real, "config")):
            raise CloudError("Thư mục đích đã có dữ liệu khác - chọn thư mục trống")
        os.makedirs(real, exist_ok=True)
    except OSError as e:
        raise CloudError(f"Không tạo được thư mục {target_dir} trên máy server, hãy xem lại ổ đĩa và quyền ghi "
                         f"({os_reason(e)})") from None
    return _start("restore", by, restore, secret, real)


# --- lich hang ngay
_sched_started = False


def tick(secret, now=None):
    """Toi gio (HH:MM) ma hom nay chua chay thi day len. Tra ve True neu da bat dau."""
    s = load_settings()
    if not s["enabled"] or not configured(s):
        return False
    now = now or datetime.now()
    hh, mm = (int(x) for x in s["time"].split(":"))
    if (now.hour, now.minute) < (hh, mm):
        return False
    day = now.strftime("%Y-%m-%d")
    if database.get_setting("cloud_auto_day") == day:
        return False
    try:
        _start("sync", "lịch", sync, secret)
    except CloudError:
        return False
    database.set_setting("cloud_auto_day", day)
    return True


def start_scheduler(secret, interval=30):
    global _sched_started
    if _sched_started:
        return
    _sched_started = True

    def loop():
        while True:
            try:
                tick(secret)
            except Exception:  # noqa: BLE001
                log.exception("Lịch cloud lỗi")
            time.sleep(interval)
    threading.Thread(target=loop, daemon=True, name="cloud-scheduler").start()
