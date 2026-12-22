"""Mang: profile cau hinh mang (chup tu may, nhap tay, nhap file, ap len may khac) va router MikroTik (thu ket noi, sao
luu, xem, so sanh, tai cau hinh, khoi phuc). Agent lam viec, server luu ket qua."""
import re

from flask import Blueprint, current_app, g, jsonify, request, send_file

from shared import database
from server import netstore
from server.routes.common import ApiError, _body, _json_obj, _new_job, _pick, _target_agent, ui_auth

bp = Blueprint("network", __name__)


def _net_err(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except netstore.NameTaken as e:
        raise ApiError(409, f"Đã có profile tên '{e}'", "exists") from None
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
    """data la than request, co the co agent_id: may chup / ap profile, hoac may dung de SSH toi router."""
    return _new_job(job_type, params, _target_agent(data if data is not None else _json_obj()))


@bp.get("/api/ui/net/profiles")
@ui_auth()
def ui_profiles():
    return jsonify({"profiles": [netstore.profile_out(p) for p in netstore.list_profiles(g.user["id"])],
                    "components": netstore.PROFILE_COMPONENTS})


@bp.get("/api/ui/net/profiles/<int:pid>")
@ui_auth()
def ui_profile_get(pid):
    return jsonify({"profile": netstore.profile_out(_own_profile(pid), full=True)})


@bp.post("/api/ui/net/profiles")
@ui_auth()
def ui_profile_create():
    """mode: capture (agent chup cau hinh hien tai), manual (form) hoac import (noi dung JSON)."""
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
    pid = _net_err(netstore.save_profile, g.user["id"], name, state, mode, desc, rename=False)
    return jsonify({"profile": netstore.profile_out(netstore.get_profile(pid))}), 201


@bp.patch("/api/ui/net/profiles/<int:pid>")
@ui_auth()
def ui_profile_update(pid):
    p = _own_profile(pid)
    d = _body()
    name = _net_err(netstore.check_name, d["name"]) if "name" in d else None
    if name and netstore.name_taken(g.user["id"], name, except_id=pid):
        raise ApiError(409, f"Đã có profile tên '{name}'", "exists")
    if d.get("adapters") is not None or d.get("routes") is not None:  # sua noi dung profile nhap tay
        _net_err(netstore.save_profile, g.user["id"], p["name"], _net_err(netstore.manual_state, d), "manual",
                 profile_id=pid)
    _net_err(netstore.update_profile_meta, pid, name,
             str(d["description"]).strip()[:300] if "description" in d else None)
    return jsonify({"profile": netstore.profile_out(netstore.get_profile(pid))})


@bp.post("/api/ui/net/profiles/<int:pid>/recapture")
@ui_auth()
def ui_profile_recapture(pid):
    p = _own_profile(pid)
    return _net_job("net_capture", {"name": p["name"], "profile_id": pid,
                                    "components": database.load_json(p.get("components")) or netstore.PROFILE_COMPONENTS})


@bp.delete("/api/ui/net/profiles/<int:pid>")
@ui_auth()
def ui_profile_delete(pid):
    _own_profile(pid)
    netstore.delete_profile(pid)
    return jsonify({"ok": True})


@bp.post("/api/ui/net/profiles/<int:pid>/apply")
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


@bp.get("/api/ui/net/routers")
@ui_auth()
def ui_routers():
    return jsonify({"routers": [netstore.router_out(r, last) for r, last in netstore.list_routers(g.user["id"])]})


@bp.post("/api/ui/net/routers")
@ui_auth()
def ui_router_create():
    d = _net_err(netstore.check_router_input, _body())
    rid = _net_err(netstore.create_router, g.user["id"], d, current_app.config["SECRET_KEY"])
    return jsonify({"router": netstore.router_out(netstore.get_router(rid))}), 201


@bp.patch("/api/ui/net/routers/<int:rid>")
@ui_auth()
def ui_router_update(rid):
    _own_router(rid)
    d = _net_err(netstore.check_router_input, _body(), need_password=False)
    _net_err(netstore.update_router, rid, d, current_app.config["SECRET_KEY"])
    return jsonify({"router": netstore.router_out(netstore.get_router(rid))})


@bp.delete("/api/ui/net/routers/<int:rid>")
@ui_auth()
def ui_router_delete(rid):
    _own_router(rid)
    netstore.delete_router(rid)
    return jsonify({"ok": True})


@bp.post("/api/ui/net/routers/<int:rid>/test")
@ui_auth()
def ui_router_test(rid):
    r = _own_router(rid)
    return _net_job("router_test", {"router_id": rid, "router_name": r["name"]})


@bp.post("/api/ui/net/routers/<int:rid>/backup")
@ui_auth()
def ui_router_backup(rid):
    r = _own_router(rid)
    d = _json_obj()
    return _net_job("router_backup", {"router_id": rid, "router_name": r["name"], "binary": d.get("binary", True) is not False})


@bp.get("/api/ui/net/routers/<int:rid>/backups")
@ui_auth()
def ui_router_backups(rid):
    _own_router(rid)
    return jsonify({"backups": [netstore.router_backup_out(b) for b in netstore.list_router_backups(rid)]})


def _own_router_backup(bid):
    b = netstore.get_router_backup(bid)
    if not b or b["user_id"] != g.user["id"]:
        raise ApiError(404, "Không tìm thấy bản sao lưu router", "not_found")
    return b


@bp.get("/api/ui/net/router-backups/<int:bid>/rsc")
@ui_auth()
def ui_router_rsc(bid):
    b = _own_router_backup(bid)
    text = netstore.read_rsc(b)
    if text is None:
        raise ApiError(404, "File cấu hình không còn trong kho", "missing")
    return jsonify({"text": text, "backup": netstore.router_backup_out(b)})


@bp.get("/api/ui/net/router-backups/<int:bid>/download/<kind>")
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


@bp.get("/api/ui/net/router-backups/<int:bid>/diff")
@ui_auth()
def ui_router_diff(bid):
    b = _own_router_backup(bid)
    other = request.args.get("with")
    if other:
        a = _own_router_backup(int(other) if re.fullmatch("[0-9]{1,18}", other) else 0)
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


@bp.post("/api/ui/net/router-backups/<int:bid>/restore")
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
