"""Kho v2 tren app quan tri: so lieu kho (dung luong, khu trung lap, RPO) va giao viec kiem tra kho cho agent."""
from flask import Blueprint, g, jsonify, request

from shared import config, database
from server import monitor
from server.routes.common import _int, _json_obj, _new_job, _target_agent, ui_auth

bp = Blueprint("kho", __name__)


@bp.get("/api/ui/kho")
@ui_auth()
def ui_kho():
    return jsonify({"kho": monitor.kho_stats(force=request.args.get("refresh") == "1"),
                    "dedup": monitor.dedup(database.list_backups(g.user["id"], 300)), "rpo_hours": config.RPO_HOURS,
                    "cache_seconds": monitor.KHO_TTL})


@bp.post("/api/ui/kho/verify")
@ui_auth()
def ui_kho_verify():
    d = _json_obj()
    return _new_job("verify", {"sample": _int(d.get("sample") or 20, 20, 1, 500)}, _target_agent(d))


@bp.post("/api/ui/kho/check")
@ui_auth()
def ui_kho_check():
    d = _json_obj()
    return _new_job("check", {"full": bool(d.get("full"))}, _target_agent(d))
