"""
API kho v2. Khong xoa, khong ghi de, PUT trung id thi bo qua.

  POST /chunks/missing, /chunks/locate
  PUT|GET /packs/<id>            GET co ho tro Range;  GET /packs la danh sach
  PUT|GET /snapshots/<id>, GET /snapshots
  GET|PUT /config, /keys/<id>, GET /keys, /health, /stats
Method khac (DELETE, PATCH, MOVE...) tra 405. Khi chay that, Caddy dung truoc lo TLS va mTLS.
"""
import errno
import hashlib
import logging
import os
import shutil
import threading
import time
from datetime import datetime

from flask import Flask, g, jsonify, request, send_file
from werkzeug.exceptions import HTTPException

from core import packer
from core.errors import IntegrityError, NotFound, RepoError
from core.locks import RepoLock
from core.repo_local import MAX_SNAPSHOT, LocalRepo

log = logging.getLogger("kho")
VERSION = "1.0"
MAX_IDS = 10_000
MAX_SMALL = 1024 * 1024  # config va key file
STATS_TTL = 30  # giay; dem file ton IO nen nho lai dung luong kho


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _err(status, code, message):
    # Thong bao co the chep lai chu ben gui viet. Nua emoji khong ghi duoc ra UTF-8, khong thay di thi thanh loi 500
    # thay vi 400.
    return jsonify({"error": code, "message": message.encode("utf-8", "replace").decode()}), status


def _disk_full(e):
    return getattr(e, "errno", None) == errno.ENOSPC or getattr(e, "winerror", None) == 112


def create_app(root, repo=None, hold_lock=True):
    """root la thu muc kho, chua co thi init se tao. repo: truyen san mot LocalRepo neu muon.

    hold_lock: giu khoa dung chung cua kho trong luc chay (app.config["kho_lock"]). Nho vay prune khong chay duoc khi
    API kho dang phuc vu, va API kho khong khoi dong duoc khi dang don kho, index trong bo nho khong bao gio cu."""
    root = os.path.abspath(root)
    os.makedirs(root, exist_ok=True)
    kho_lock = RepoLock(root).acquire() if hold_lock else None
    app = Flask(__name__)
    app.json.ensure_ascii = False
    app.config["MAX_CONTENT_LENGTH"] = MAX_SNAPSHOT + 1024 * 1024  # lon hon moi gioi han rieng ben duoi
    repo = repo or LocalRepo(root)
    lock = threading.Lock()
    state = {"started": _now(), "requests": 0, "packs_created": 0, "snapshots_created": 0, "bytes_in": 0,
             "rejected": 0, "last_write": None}
    cache = {"at": 0.0, "value": None}
    app.config["kho_repo"], app.config["kho_state"], app.config["kho_lock"] = repo, state, kho_lock

    # --- loi / log
    @app.errorhandler(HTTPException)
    def _http_error(e):
        code = {404: "not_found", 405: "method_not_allowed", 413: "too_large", 416: "range_not_satisfiable",
                411: "length_required"}.get(e.code, "error")
        msg = {404: "Không có đường dẫn này", 405: "Kho chỉ cho THÊM: không có lệnh xoá/sửa",
               413: "Quá lớn", 416: "Range không hợp lệ"}.get(e.code, e.description)
        if e.code in (405, 413):
            state["rejected"] += 1
        return _err(e.code, code, msg)

    @app.errorhandler(NotFound)
    def _nf(e):
        return _err(404, "not_found", str(e))

    @app.before_request
    def _begin():
        g.t0 = time.perf_counter()
        state["requests"] += 1

    @app.after_request
    def _log(resp):
        who = request.headers.get("X-Client-Subject") or request.remote_addr or "?"
        ms = (time.perf_counter() - getattr(g, "t0", time.perf_counter())) * 1000
        log.info("%s %s %s -> %s (%s byte vào, %.0f ms)", who, request.method, request.path, resp.status_code,
                 f"{request.content_length or 0:,}", ms)
        resp.headers.setdefault("Cache-Control", "no-store")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        return resp

    # --- tien ich
    def _ids():
        try:
            d = request.get_json(silent=True)
        except RecursionError:  # JSON long nhau qua sau
            d = None
        if not isinstance(d, dict) or not isinstance(d.get("ids"), list):
            return None, _err(400, "bad_request", 'Cần JSON {"ids": [...]}')
        if len(d["ids"]) > MAX_IDS:
            return None, _err(413, "too_many_ids", f"Tối đa {MAX_IDS} ID mỗi lần")
        if not packer.all_hex_ids(d["ids"]):
            return None, _err(400, "bad_request", "ID phải là 64 ký tự hex thường")
        return d["ids"], None

    def _body(limit):
        n = request.content_length
        if n is None:
            return None, _err(411, "length_required", "Cần Content-Length")
        if n > limit:
            state["rejected"] += 1
            return None, _err(413, "too_large", f"Tối đa {limit:,} byte")
        data = request.get_data()
        if len(data) != n:
            return None, _err(400, "incomplete", f"Nhận {len(data):,}/{n:,} byte")
        state["bytes_in"] += len(data)
        return data, None

    def _put(kind, write, data):
        """Ghi mot lan (pack, snapshot, key, config) roi tra response theo ket qua."""
        try:
            with lock:
                status = write(data)
        except IntegrityError as ex:
            state["rejected"] += 1
            return _err(400, f"bad_{kind}", str(ex))
        except RepoError as ex:
            state["rejected"] += 1
            return _err(409, "conflict", str(ex))
        except OSError as ex:
            if _disk_full(ex):
                log.error("Đĩa kho đầy: %s", ex)
                return _err(507, "insufficient_storage", "Đĩa kho đầy")
            raise
        if status == "created":
            state["last_write"] = _now()
        return status

    # --- bon lenh chinh
    @app.post("/chunks/missing")
    def missing():
        ids, e = _ids()
        if e:
            return e
        return jsonify({"missing": repo.missing_chunks(ids)})

    @app.put("/packs/<pid>")
    def put_pack(pid):
        if not packer.is_hex_id(pid):
            return _err(400, "bad_id", "pack_id phải là 64 ký tự hex thường")
        if repo._pack_path(pid).is_file():
            return jsonify({"status": "exists"}), 200
        data, e = _body(packer.MAX_PACK_SIZE)
        if e:
            return e
        if hashlib.sha256(data).hexdigest() != pid:
            state["rejected"] += 1
            return _err(400, "hash_mismatch", "SHA-256(body) khác pack_id trong URL")
        r = _put("pack", lambda d: repo.put_pack(pid, d), data)
        if r == "created":
            state["packs_created"] += 1
            _, _, ids = packer.parse_structure(data)
            cache["at"] = 0
            return jsonify({"status": "created", "chunks": len(ids)}), 201
        if r == "exists":
            return jsonify({"status": "exists"}), 200
        return r

    @app.get("/packs")
    def list_packs():
        """Danh sach pack, chi doc. Dung khi day ban sao kho len cloud va khi kiem tra."""
        return jsonify({"packs": repo.list_packs()})

    @app.get("/packs/<pid>")
    def get_pack(pid):
        if not packer.is_hex_id(pid):
            return _err(400, "bad_id", "pack_id phải là 64 ký tự hex thường")
        path = repo._pack_path(pid)
        if not path.is_file():
            return _err(404, "not_found", f"Không có pack {pid[:12]}")
        # conditional=True: Range bytes=a-b va bytes=-N tra 206, Range sai tra 416
        return send_file(str(path), mimetype="application/octet-stream", conditional=True, etag=pid, max_age=0)

    @app.put("/snapshots/<sid>")
    def put_snapshot(sid):
        if not packer.is_hex_id(sid):
            return _err(400, "bad_id", "snapshot_id phải là 64 ký tự hex thường")
        data, e = _body(MAX_SNAPSHOT)
        if e:
            return e
        if hashlib.sha256(data).hexdigest() != sid:
            state["rejected"] += 1
            return _err(400, "hash_mismatch", "SHA-256(body) khác snapshot_id trong URL")
        r = _put("snapshot", lambda d: repo.put_snapshot(sid, d), data)
        if r in ("created", "exists"):
            if r == "created":
                state["snapshots_created"] += 1
                cache["at"] = 0
            return jsonify({"status": r}), 201 if r == "created" else 200
        return r

    # --- doc va ghi mot lan
    @app.post("/chunks/locate")
    def locate():
        ids, e = _ids()
        if e:
            return e
        loc = repo.locate_chunks(ids)
        return jsonify({"locations": loc, "missing": [i for i in ids if i not in loc]})

    @app.get("/snapshots")
    def list_snapshots():
        return jsonify({"snapshots": repo.list_snapshots()})

    @app.get("/snapshots/<sid>")
    def get_snapshot(sid):
        if not packer.is_hex_id(sid):
            return _err(400, "bad_id", "snapshot_id phải là 64 ký tự hex thường")
        return repo.get_snapshot(sid), 200, {"Content-Type": "application/octet-stream", "ETag": f'"{sid}"'}

    @app.get("/config")
    def get_config():
        return repo.get_config(), 200, {"Content-Type": "application/json"}

    @app.put("/config")
    def put_config():
        data, e = _body(MAX_SMALL)
        if e:
            return e
        r = _put("config", repo.put_config, data)
        return (jsonify({"status": r}), 201 if r == "created" else 200) if r in ("created", "exists") else r

    @app.get("/keys")
    def list_keys():
        return jsonify({"keys": repo.list_keys()})

    @app.get("/keys/<kid>")
    def get_key(kid):
        if not packer.is_hex_id(kid):
            return _err(400, "bad_id", "key_id phải là 64 ký tự hex thường")
        return repo.get_key(kid), 200, {"Content-Type": "application/json"}

    @app.put("/keys/<kid>")
    def put_key(kid):
        if not packer.is_hex_id(kid):
            return _err(400, "bad_id", "key_id phải là 64 ký tự hex thường")
        data, e = _body(MAX_SMALL)
        if e:
            return e
        if hashlib.sha256(data).hexdigest() != kid:
            return _err(400, "hash_mismatch", "key_id khác SHA-256(body)")
        r = _put("key", lambda d: repo.put_key(kid, d), data)
        return (jsonify({"status": r}), 201 if r == "created" else 200) if r in ("created", "exists") else r

    # --- trang thai
    def _usage():
        if time.monotonic() - cache["at"] < STATS_TTL and cache["value"] is not None:
            return cache["value"]
        total = {"packs": 0, "snapshots": 0}
        for name in total:
            d = os.path.join(root, name)
            for dp, _, files in os.walk(d):
                for f in files:
                    try:
                        total[name] += os.path.getsize(os.path.join(dp, f))
                    except OSError:
                        pass
        try:
            du = shutil.disk_usage(root)
            disk = {"total": du.total, "free": du.free}
        except OSError:
            disk = None
        snaps = repo.list_snapshots()
        v = {"packs": len(repo.list_packs()), "snapshots": len(snaps), "keys": len(repo.list_keys()),
             "last_snapshot": snaps[-1]["mtime"] if snaps else None,
             "bytes_packs": total["packs"], "bytes_snapshots": total["snapshots"],
             "bytes_on_disk": total["packs"] + total["snapshots"], "disk": disk, "has_config": repo.exists()}
        cache["at"], cache["value"] = time.monotonic(), v
        return v

    @app.get("/health")
    def health():
        u = _usage()
        return jsonify({"ok": True, "version": VERSION, "packs": u["packs"], "snapshots": u["snapshots"],
                        "initialized": u["has_config"], "time": _now()})

    @app.get("/stats")
    def stats():
        u = _usage()
        # Dich vu vua khoi dong lai thi last_write con trong, lay gio snapshot moi nhat tren dia.
        return jsonify({**u, "version": VERSION, "kho": root, **state,
                        "last_write": state["last_write"] or u["last_snapshot"], "time": _now()})

    return app
