"""Lich sao luu tu dong: danh sach, tao, bat, tat, chay ngay, xoa."""
import re

from flask import Blueprint, g, jsonify

from shared import config, database
from server import scheduler
from server.routes.common import (ApiError, _agent_names, _body, _components, _copy_options, _int, _target_agent,
                                  ui_auth)
from server.routes.serializers import job_out, schedule_out

bp = Blueprint("schedules", __name__)


def _own_schedule(sid):
    s = scheduler.get_schedule(sid)
    if not s or (s["user_id"] != g.user["id"] and g.user["role"] != "admin"):
        raise ApiError(404, "Không tìm thấy lịch", "not_found")
    return s


def _machine_ok(s):
    """Lich cua may da go hoac dang khoa ma bat lai / chay ngay thi bao ro, dung tao job khong may nao nhan."""
    problem = scheduler.machine_problem(s)
    if problem == "gone":
        raise ApiError(409, "Máy của lịch này đã bị gỡ khỏi hệ thống - xoá lịch hoặc tạo lịch mới cho máy khác",
                       "agent_gone")
    if problem == "locked":
        raise ApiError(409, "Máy của lịch này đang bị khoá - mở khoá máy trước", "agent_disabled")


@bp.get("/api/ui/schedules")
@ui_auth()
def ui_schedules():
    names = _agent_names(g.user["id"])
    return jsonify({"schedules": [schedule_out(s, names) for s in scheduler.list_schedules(g.user["id"])]})


@bp.post("/api/ui/schedules")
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


@bp.post("/api/ui/schedules/<int:sid>/toggle")
@ui_auth()
def ui_schedule_toggle(sid):
    s = _own_schedule(sid)
    if not s.get("enabled"):  # tat thi luc nao cung duoc, bat lai thi may phai con dung duoc
        _machine_ok(s)
    scheduler.toggle_schedule(sid)
    return jsonify({"schedule": schedule_out(scheduler.get_schedule(sid), _agent_names(g.user["id"]))})


@bp.post("/api/ui/schedules/<int:sid>/run")
@ui_auth()
def ui_schedule_run(sid):
    s = _own_schedule(sid)
    _machine_ok(s)
    jid = database.create_job(s["user_id"], s.get("job_type") or "backup", scheduler.job_params(s),
                              agent_id=s.get("agent_id"))
    return jsonify({"job": job_out(database.get_job(jid), _agent_names(g.user["id"]))}), 201


@bp.delete("/api/ui/schedules/<int:sid>")
@ui_auth()
def ui_schedule_delete(sid):
    _own_schedule(sid)
    scheduler.delete_schedule(sid)
    return jsonify({"ok": True})
