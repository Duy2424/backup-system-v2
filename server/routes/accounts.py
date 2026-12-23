"""Tai khoan: phien dang nhap cua app quan tri, tai khoan cua toi (doi mat khau, token webhook) va quan tri nguoi dung
(chi admin)."""
import logging
import platform
import re
import secrets
import sqlite3

from flask import Blueprint, g, jsonify, request, session

from shared import config, database
from server.routes.common import ApiError, _body, rt, ui_auth
from server.routes.serializers import user_out

log = logging.getLogger("server")
bp = Blueprint("accounts", __name__)


# --- phien

def _session_payload(user):
    return {"user": user_out(user), "csrf": session["csrf"], "version": config.VERSION,
            "components": config.BACKUP_COMPONENTS, "default_paths": config.DEFAULT_BACKUP_PATHS,
            "server": {"hostname": platform.node(), "version": config.VERSION,
                       "features": ["agents", "rpc", "kho-proxy", "cloud-s3", "long-poll"]}}


@bp.get("/api/ui/session")
def ui_session():
    uid = session.get("uid")
    user = database.get_user_by_id(uid) if uid else None
    if not user or session.get("pw") != user["password"][-16:]:
        raise ApiError(401, "Chưa đăng nhập", "unauthorized")
    return jsonify(_session_payload(user))


@bp.post("/api/ui/login")
def ui_login():
    ip = request.remote_addr or "?"
    limiter = rt().limiter
    wait = limiter.blocked(ip)
    if wait:
        raise ApiError(429, f"Sai quá nhiều lần, thử lại sau {wait} giây", "rate_limited")
    data = _body()
    name = str(data.get("username", "")).strip()
    user = database.authenticate(name, str(data.get("password", "")))
    if not user:
        limiter.fail(ip)
        # Nguoi dung hay go nham mat khau vao o ten, nen ten la thi khong ghi ra
        log.warning("Đăng nhập sai: %s từ %s", name if database.get_user_by_username(name) else "tên không có,", ip)
        raise ApiError(401, "Sai tên đăng nhập hoặc mật khẩu", "bad_credentials")
    limiter.ok(ip)
    user = database.get_user_by_id(user["id"])
    session.clear()
    session.permanent = True
    session.update(uid=user["id"], csrf=secrets.token_urlsafe(24), pw=user["password"][-16:])
    log.info("Đăng nhập: %s từ %s", user["username"], ip)
    return jsonify(_session_payload(user))


@bp.post("/api/ui/logout")
def ui_logout():
    session.clear()
    return jsonify({"ok": True})


# --- tai khoan

@bp.get("/api/ui/me")
@ui_auth()
def ui_me():
    return jsonify({"user": user_out(g.user, with_token=True), "server_url_hint": request.host_url.rstrip("/")})


@bp.post("/api/ui/me/password")
@ui_auth()
def ui_me_password():
    d = _body()
    ok, _ = database.verify_password(str(d.get("current", "")), g.user["password"])
    if not ok:
        raise ApiError(400, "Mật khẩu hiện tại không đúng", "bad_password")
    new = str(d.get("new", ""))
    if len(new) < 8:
        raise ApiError(400, "Mật khẩu mới cần ít nhất 8 ký tự", "weak_password")
    database.update_user(g.user["id"], password=new)
    session["pw"] = database.get_user_by_id(g.user["id"])["password"][-16:]
    return jsonify({"ok": True})


@bp.post("/api/ui/me/token")
@ui_auth()
def ui_me_token():
    return jsonify({"token": database.rotate_token(g.user["id"])})


# --- quan tri nguoi dung

@bp.get("/api/ui/users")
@ui_auth(admin=True)
def ui_users():
    return jsonify({"users": [user_out(u, with_token=True) for u in database.list_users()]})


@bp.post("/api/ui/users")
@ui_auth(admin=True)
def ui_user_create():
    d = _body()
    username = str(d.get("username", "")).strip()
    password = str(d.get("password", ""))
    role = d.get("role") if d.get("role") in ("admin", "user") else "user"
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", username):
        raise ApiError(400, "Tên đăng nhập 3-32 ký tự: chữ, số, . _ -", "bad_username")
    if len(password) < 8:
        raise ApiError(400, "Mật khẩu cần ít nhất 8 ký tự", "weak_password")
    if any(u["username"].lower() == username.lower() for u in database.list_users()):  # KeToan va ketoan de nham nhau
        raise ApiError(409, f"Tên '{username}' đã tồn tại", "exists")
    try:
        uid = database.create_user(username, password, role)
    except sqlite3.IntegrityError:  # hai yeu cau cung ten cung luc deu qua buoc kiem tra o tren
        raise ApiError(409, f"Tên '{username}' đã tồn tại", "exists") from None
    return jsonify({"user": user_out(database.get_user_by_id(uid), with_token=True)}), 201


@bp.patch("/api/ui/users/<int:uid>")
@ui_auth(admin=True)
def ui_user_update(uid):
    target = database.get_user_by_id(uid)
    if not target:
        raise ApiError(404, "Không tìm thấy người dùng", "not_found")
    d = _body()
    role = d.get("role") if d.get("role") in ("admin", "user") else None
    password = str(d.get("password") or "")
    if password and len(password) < 8:
        raise ApiError(400, "Mật khẩu cần ít nhất 8 ký tự", "weak_password")
    if role == "user" and target["role"] == "admin" and database.count_admins() <= 1:
        raise ApiError(409, "Phải còn ít nhất một quản trị viên", "last_admin")
    try:
        database.update_user(uid, password=password or None, role=role)
    except database.LastAdmin:  # hai admin ha quyen nhau cung luc
        raise ApiError(409, "Phải còn ít nhất một quản trị viên", "last_admin") from None
    return jsonify({"user": user_out(database.get_user_by_id(uid), with_token=True)})


@bp.post("/api/ui/users/<int:uid>/token")
@ui_auth(admin=True)
def ui_user_token(uid):
    if not database.get_user_by_id(uid):
        raise ApiError(404, "Không tìm thấy người dùng", "not_found")
    return jsonify({"token": database.rotate_token(uid)})


@bp.delete("/api/ui/users/<int:uid>")
@ui_auth(admin=True)
def ui_user_delete(uid):
    if uid == g.user["id"]:
        raise ApiError(409, "Không thể tự xoá tài khoản đang dùng", "self")
    if not database.get_user_by_id(uid):
        raise ApiError(404, "Không tìm thấy người dùng", "not_found")
    try:
        database.delete_user(uid)  # file sao luu trong kho khong bi xoa
    except database.LastAdmin:  # hai admin xoa nhau cung luc
        raise ApiError(409, "Phải còn ít nhất một quản trị viên", "last_admin") from None
    return jsonify({"ok": True})
