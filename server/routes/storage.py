"""Kho file .bkup, chi them, khong xoa: agent gui len, tai ve, liet ke file cua tai khoan. Kem proxy kho v2 cho agent o
may khac, va ban sao cua kho tren cloud de lay thang mot ban sao luu ve."""
import hashlib
import logging
import os
import re
import secrets
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

import requests
from flask import Blueprint, Response, current_app, g, jsonify, request, send_file, stream_with_context

from core.packer import MAX_PACK_SIZE, all_hex_ids
from core.repo_local import MAX_SNAPSHOT
from shared import config, database
from shared.fileops import iso_time
from server import cloud, cloud_kho, monitor
from server.routes.common import FILENAME_RE, ApiError, _json_obj, _touch_agent, agent_auth, rt, user_dir

STREAM_BUF = 1024 * 1024

log = logging.getLogger("server")
bp = Blueprint("storage", __name__)


def remove_partial_uploads():
    """Phan file nhan do luc server bi tat. Agent gui lai tu dau voi ten khac nen khong ai dung toi nua."""
    for p in Path(config.STORAGE_DIR).glob("user_*/.*.part"):
        try:
            p.unlink()
            log.info("Dọn file nhận dở: %s", p.name)
        except OSError as e:
            log.warning("Không xoá được %s: %s", p, e)


# --- file .bkup (chi them, khong xoa)

@bp.put("/api/storage/backups/<filename>")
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
            os.link(tmp, dest)  # dich da co thi loi, nen khong bao gio ghi de
        except FileExistsError:
            raise
        except OSError:  # o dia khong co hard link (FAT, exFAT...)
            os.rename(tmp, dest)  # tren Windows dich da co thi van loi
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


@bp.get("/api/storage/backups/<filename>")
@agent_auth
def api_storage_get(filename):
    if not FILENAME_RE.match(filename):
        raise ApiError(400, "Tên file không hợp lệ", "bad_filename")
    path = os.path.join(user_dir(g.agent_user["id"]), filename)
    if not os.path.isfile(path):
        raise ApiError(404, "Không có file này", "not_found")
    return send_file(path, mimetype="application/octet-stream", conditional=True, max_age=0)


@bp.get("/api/storage/backups")
@agent_auth
def api_storage_list():
    d = user_dir(g.agent_user["id"])
    files = [{"filename": n, "size": (st := os.stat(os.path.join(d, n))).st_size, "modified": iso_time(st.st_mtime_ns)}
             for n in sorted(os.listdir(d)) if FILENAME_RE.match(n)]
    return jsonify({"files": files})


# --- proxy kho v2: agent o may khac chi can cong cua server, xac thuc bang khoa may, con kho van chi nghe 127.0.0.1

KHO_PATHS = re.compile(r"^(chunks/(missing|locate)|packs/[0-9a-f]{64}|packs|snapshots(/[0-9a-f]{64})?|config|"
                       r"keys(/[0-9a-f]{64})?|health|stats)$")


@bp.route("/api/kho/<path:sub>", methods=["GET", "HEAD", "PUT", "POST"])
@agent_auth
def api_kho_proxy(sub):
    if not KHO_PATHS.match(sub):
        raise ApiError(404, "Không có đường dẫn này trên kho", "not_found")
    if not config.KHO_URL:
        raise ApiError(503, "Server chưa cấu hình kho v2 (BACKUP_KHO_URL)", "no_kho")
    _touch_agent(seen_only=True)
    n = request.content_length
    if request.method in ("PUT", "POST"):
        if n is None:
            raise ApiError(411, "Cần Content-Length", "length_required")
        if n > (MAX_SNAPSHOT if sub.startswith("snapshots") else MAX_PACK_SIZE) + 1024 * 1024:
            raise ApiError(413, "Quá lớn", "too_large")
    body = request.get_data() if request.method in ("PUT", "POST") else None
    headers = {k: request.headers[k] for k in ("Content-Type", "Range") if k in request.headers}
    headers["X-Client-Subject"] = "agent:" + quote(str(database.agent_label(g.agent) or "?"), safe="")
    kho_http = rt().kho_http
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


# --- ban sao cua kho tren cloud, chi doc

CLOUD_PATHS = re.compile(r"^(config|keys(/[0-9a-f]{64})?|snapshots/[0-9a-f]{64}|packs/([0-9a-f]{2})[0-9a-f]{62})$")


def _from_cloud(fn, *a):
    """Goi cloud ho agent. Ma loi chon theo cach agent xu ly: 503 thi no doi noi lai, ma khac thi bao loi ngay."""
    from botocore.exceptions import BotoCoreError, ClientError
    try:
        return fn(*a)
    except cloud.CloudError as e:
        raise ApiError(e.status, str(e), e.code) from None
    except ClientError as e:
        text, status = cloud._err_text(e), (e.response.get("ResponseMetadata") or {}).get("HTTPStatusCode") or 0
        if cloud._code(e) in ("NoSuchKey", "404"):
            raise ApiError(404, "Trên cloud không có file này", "not_found") from None
        if cloud._code(e) == "InvalidRange":
            raise ApiError(416, "Range không hợp lệ", "range_not_satisfiable") from None
        if status < 500:  # sai khoa, het quyen, bucket da xoa: doi cung khong tu het
            raise ApiError(409, f"Cloud từ chối: {text}", "cloud_denied") from None
        raise ApiError(503, f"Cloud đang lỗi: {text}", "cloud_unreachable") from None
    except (BotoCoreError, OSError) as e:
        raise ApiError(503, f"Server không gọi được cloud: {cloud._err_text(e)}", "cloud_unreachable") from None


@bp.post("/api/kho-cloud/chunks/locate")
@agent_auth
def api_kho_cloud_locate():
    ids = _json_obj().get("ids")
    if not isinstance(ids, list) or len(ids) > 10_000 or not all_hex_ids(ids):
        raise ApiError(400, "Cần tối đa 10.000 mã mẩu", "bad_request")
    _touch_agent(seen_only=True)
    kho = _from_cloud(cloud_kho.open_kho, current_app.config["SECRET_KEY"])
    found = _from_cloud(kho.locate, ids)
    return jsonify({"locations": found, "missing": [i for i in ids if i not in found]})


@bp.get("/api/kho-cloud/<path:sub>")
@agent_auth
def api_kho_cloud(sub):
    m = CLOUD_PATHS.fullmatch(sub)
    if not m:
        raise ApiError(404, "Không có đường dẫn này trên kho cloud", "not_found")
    _touch_agent(seen_only=True)
    kho = _from_cloud(cloud_kho.open_kho, current_app.config["SECRET_KEY"])
    if sub == "keys":
        return jsonify({"keys": _from_cloud(kho.keys)})
    want = request.headers.get("Range")
    r = _from_cloud(kho.read, sub.replace("packs/", f"packs/{m[3]}/", 1) if m[3] else sub, want)

    def gen():
        with closing(r["Body"]) as body:
            yield from body.iter_chunks(256 * 1024)
    headers = {"Content-Type": "application/octet-stream", "Content-Length": str(r["ContentLength"])}
    if r.get("ContentRange"):
        headers["Content-Range"] = r["ContentRange"]
    return Response(stream_with_context(gen()), status=206 if r.get("ContentRange") else 200, headers=headers)
