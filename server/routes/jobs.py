"""Tac vu (job): danh sach, chi tiet, huy, chay lai sao luu that bai hoac bi huy."""
from flask import Blueprint, g, jsonify, request

from shared import database
from server import notify
from server.routes.common import ApiError, _agent_names, _int, _json_obj, _new_job, ui_auth
from server.routes.serializers import job_out

bp = Blueprint("jobs", __name__)


@bp.get("/api/ui/jobs")
@ui_auth()
def ui_jobs():
    limit = _int(request.args.get("limit"), 30, 1, 500)
    names = _agent_names(g.user["id"])
    aid = _int(request.args.get("agent_id"), 0, 0, 2 ** 31) if request.args.get("agent_id") else None
    # Loc ngay trong SQL de du `limit` dong
    jobs = database.list_jobs(g.user["id"], limit, agent_id=aid, job_type=request.args.get("type"))
    return jsonify({"jobs": [job_out(j, names) for j in jobs]})


@bp.get("/api/ui/jobs/<int:job_id>")
@ui_auth()
def ui_job_get(job_id):
    j = database.get_job(job_id)
    if not j or j["user_id"] != g.user["id"]:
        raise ApiError(404, "Không tìm thấy tác vụ", "not_found")
    return jsonify({"job": job_out(j, _agent_names(g.user["id"]), full=True)})


@bp.post("/api/ui/jobs/<int:job_id>/retry")
@ui_auth()
def ui_job_retry(job_id):
    """Chay lai tac vu sao luu that bai hoac bi huy, giu nguyen nguon, noi luu va may.

    force=true bo qua cong chan bat thuong cho rieng lan nay, dung khi quan tri da kiem tra va biet thay doi hang loat
    la co chu dich. Ai bo qua deu duoc ghi vao su kien."""
    j = database.get_job(job_id)
    if not j or j["user_id"] != g.user["id"]:
        raise ApiError(404, "Không tìm thấy tác vụ", "not_found")
    if j["job_type"] != "backup" or j["status"] not in ("failed", "cancelled"):
        raise ApiError(409, "Chỉ chạy lại được tác vụ sao lưu đã thất bại hoặc bị huỷ", "not_retryable")
    params = {k: v for k, v in (database.load_json(j.get("params")) or {}).items() if k != "force"}
    if _json_obj().get("force") is True:
        params["force"] = True
        notify.notify("anomaly", f"Bỏ qua cổng chặn bất thường cho tác vụ #{job_id}",
                      f"Bởi {g.user['username']}: chạy lại sao lưu không chặn lần này", "warn", g.user["id"],
                      buttons=False)
    return _new_job("backup", params, j.get("agent_id"))


@bp.post("/api/ui/jobs/<int:job_id>/cancel")
@ui_auth()
def ui_job_cancel(job_id):
    j = database.get_job(job_id)
    if not j or j["user_id"] != g.user["id"]:
        raise ApiError(404, "Không tìm thấy tác vụ", "not_found")
    return jsonify({"job": job_out(database.cancel_job(job_id), _agent_names(g.user["id"]))})
