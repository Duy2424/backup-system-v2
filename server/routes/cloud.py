"""Cloud S3 (Object Lock), chi danh cho quan tri: cai dat, thu ket noi, tao bucket, day kho len, kiem tra, thu xoa, va
tai kho tu cloud ve de dung lai khi mat server."""
from flask import Blueprint, current_app, g, jsonify

from server import cloud
from server.routes.common import ApiError, _body, _json_obj, ui_auth

bp = Blueprint("cloud", __name__)


def _cloud_err(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except cloud.CloudError as e:
        raise ApiError(e.status, str(e), e.code) from None


@bp.get("/api/ui/cloud")
@ui_auth(admin=True)
def ui_cloud_get():
    return jsonify(cloud.state())


@bp.post("/api/ui/cloud")
@ui_auth(admin=True)
def ui_cloud_save():
    return jsonify(_cloud_err(cloud.save_settings, _body(), current_app.config["SECRET_KEY"]))


@bp.post("/api/ui/cloud/test")
@ui_auth(admin=True)
def ui_cloud_test():
    return jsonify(_cloud_err(cloud.test_connection, _json_obj() or None, current_app.config["SECRET_KEY"]))


@bp.post("/api/ui/cloud/create-bucket")
@ui_auth(admin=True)
def ui_cloud_create_bucket():
    return jsonify(_cloud_err(cloud.create_bucket, current_app.config["SECRET_KEY"]))


@bp.post("/api/ui/cloud/sync")
@ui_auth(admin=True)
def ui_cloud_sync():
    return jsonify(_cloud_err(cloud.start_sync, current_app.config["SECRET_KEY"], by=g.user["username"])), 202


@bp.post("/api/ui/cloud/verify")
@ui_auth(admin=True)
def ui_cloud_verify():
    return jsonify(_cloud_err(cloud.start_verify, current_app.config["SECRET_KEY"], by=g.user["username"])), 202


@bp.post("/api/ui/cloud/test-delete")
@ui_auth(admin=True)
def ui_cloud_test_delete():
    return jsonify(_cloud_err(cloud.test_delete, current_app.config["SECRET_KEY"]))


@bp.post("/api/ui/cloud/restore")
@ui_auth(admin=True)
def ui_cloud_restore():
    d = _body()
    return jsonify(_cloud_err(cloud.start_restore, current_app.config["SECRET_KEY"], str(d.get("target_dir") or ""),
                              by=g.user["username"])), 202
