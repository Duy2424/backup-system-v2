"""Ban sao luu: danh sach, tao sao luu, khoi phuc / tai ve tung muc (kho v2) va xem file trong ban sao luu qua mot
agent dang truc tuyen."""
import time

from flask import Blueprint, g, jsonify, request

from shared import database
from server.routes.common import (ApiError, _body, _components, _copy_options, _int, _new_job, _target_agent, rt,
                                  ui_auth)
from server.routes.serializers import _loads, backup_kind, backup_out

BROWSE_TIMEOUT = 120.0  # lan dau mo snapshot lon qua proxy kho co the mat vai chuc giay; sau do agent giu danh muc

bp = Blueprint("backups", __name__)


@bp.get("/api/ui/backups")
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


@bp.post("/api/ui/backups")
@ui_auth()
def ui_backup_create():
    data = _body()
    comps = _components(data.get("components"))
    params = {"components": comps, "paths": None, **_copy_options(data, comps)}
    return _new_job("backup", params, _target_agent(data))


@bp.post("/api/ui/backups/<int:backup_id>/restore")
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


def _browse_agents(b, want=None):
    """May se mo ban sao luu: may da tao ban nay truoc, roi may khac dang chay kho v2 (toi da 3 may)."""
    agents = [a for a in database.list_agents(g.user["id"]) if not a.get("disabled")]
    if want:
        agents = [a for a in agents if str(a["id"]) == str(want)]
        if not agents:
            raise ApiError(404, "Không tìm thấy máy đã chọn", "no_agent")
    hub = rt().hub
    live = [a for a in agents if hub.is_connected(a["id"])]
    if not live:
        raise ApiError(503, "Không có máy nào đang trực tuyến để mở bản sao lưu - cần một agent có mật khẩu kho "
                            "đang chạy", "agent_offline")
    live.sort(key=lambda a: (a["id"] != b.get("agent_id"), (_loads(a.get("info"), {}) or {}).get("engine") != "v2"))
    return live[:3]


@bp.get("/api/ui/backups/<int:backup_id>/files")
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
            res = rt().hub.call(a["id"], "v2.ls", params, timeout=left)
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
