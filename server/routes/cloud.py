"""Cloud S3 (Object Lock), chi danh cho quan tri: cai dat, thu ket noi, tao bucket, day kho len, kiem tra, thu xoa, xem
cac ban sao luu theo ngay gio va lay mot ban ve, tai ca kho tu cloud ve de dung lai khi mat server."""
from flask import Blueprint, current_app, g, jsonify

from core.packer import is_hex_id
from shared import database
from server import cloud, cloud_days
from server.routes.backups import list_files, restore_job
from server.routes.common import ApiError, _body, _json_obj, ui_auth
from server.routes.serializers import backup_out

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


def _cloud_backup(e, row):
    """Mot ban sao luu tren cloud, dang giong backup_out. row la ban ghi cua server, None neu CSDL khong co (server dung
    lai tu dau): chi con ngay gio va ten may doc tu cloud."""
    b = backup_out(row or {"id": None, "filename": f"v2-{e['sid']}", "status": "completed", "host": e["machine"],
                           "created_at": e["time"]})
    return {"sid": e["sid"], **{k: b[k] for k in ("id", "kind", "status", "created_at", "components", "files",
                                                  "source_bytes", "host", "agent_id")}}


@bp.get("/api/ui/cloud/backups")
@ui_auth(admin=True)
def ui_cloud_backups():
    """Cac ban sao luu dang nam tren cloud, moi nhat truoc."""
    rows = database.v2_backups()
    found = [_cloud_backup(e, rows.get(e["sid"])) for e in _cloud_err(cloud_days.read, current_app.config["SECRET_KEY"])]
    return jsonify({"backups": found})


def _pick(sid):
    """Ban ghi cua ban sao luu `sid`. CSDL khong con, hay ban cua tai khoan khac, thi viec tao ra khong gan voi so ban
    nao."""
    if not is_hex_id(sid):
        raise ApiError(404, "Không tìm thấy bản sao lưu", "not_found")
    b = database.v2_backups(sid).get(sid) or {"filename": f"v2-{sid}", "user_id": None}
    return b if b["user_id"] == g.user["id"] else {**b, "id": None}


@bp.get("/api/ui/cloud/backups/<sid>/files")
@ui_auth(admin=True)
def ui_cloud_backup_files(sid):
    """Xem file trong mot ban sao luu tren cloud, giong /api/ui/backups/<id>/files."""
    return list_files(_pick(sid), from_cloud=True)


@bp.post("/api/ui/cloud/backups/<sid>/restore")
@ui_auth(admin=True)
def ui_cloud_backup_restore(sid):
    """Lay mot ban sao luu, hoac vai file cua no, tu cloud ve. Chi doc, moi ban tren cloud van con nguyen."""
    return restore_job(_pick(sid), _body(), from_cloud=True)


@bp.post("/api/ui/cloud/restore")
@ui_auth(admin=True)
def ui_cloud_restore():
    d = _body()
    return jsonify(_cloud_err(cloud.start_restore, current_app.config["SECRET_KEY"], str(d.get("target_dir") or ""),
                              by=g.user["username"])), 202
