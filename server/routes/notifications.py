"""Canh bao va su kien (xem, xac nhan binh thuong / su co), cai dat Telegram (chi admin) va webhook /api/notify cho
script tren may quan tri / server."""
import re

from flask import Blueprint, g, jsonify, request

from shared import config, database
from server import notify
from server.routes.common import ApiError, _body, _int, ui_auth
from server.routes.serializers import event_out

bp = Blueprint("notifications", __name__)


# --- su kien / thong bao

@bp.get("/api/ui/events")
@ui_auth()
def ui_events():
    limit = _int(request.args.get("limit"), 50, 1, 500)
    return jsonify({"events": [event_out(e) for e in database.list_events(g.user["id"], limit,
                                                                          request.args.get("open") == "1")],
                    "alerts_open": database.count_open_alerts(g.user["id"])})


@bp.post("/api/ui/events/<int:eid>/ack")
@ui_auth()
def ui_event_ack(eid):
    e = database.get_event(eid)
    if not e or (e["user_id"] not in (None, g.user["id"]) and g.user["role"] != "admin"):
        raise ApiError(404, "Không tìm thấy sự kiện", "not_found")
    verdict = _body().get("verdict")
    if verdict not in database.ACK_VALUES:
        raise ApiError(400, "Chọn 'binh_thuong' hoặc 'su_co'", "bad_verdict")
    ev = database.ack_event(eid, verdict, g.user["username"])
    notify.after_web_ack(ev)  # bo nut tren tin Telegram tuong ung (neu da gui)
    return jsonify({"event": event_out(ev)})


# --- Telegram (chi admin)

def _telegram_state():
    s = notify.settings()
    tok = s["token"]
    return {"configured": bool(tok and s["chat_id"]), "has_token": bool(tok),
            "token_masked": f"{tok[:6]}…{tok[-4:]}" if len(tok) > 12 else ("•" * len(tok)),
            "chat_id": s["chat_id"], "enabled": s["enabled"], "notify_ok": s["notify_ok"],
            "from_env": bool(config.TELEGRAM_TOKEN) and not database.get_setting("telegram_token")}


@bp.get("/api/ui/settings/telegram")
@ui_auth(admin=True)
def ui_telegram_get():
    return jsonify(_telegram_state())


@bp.post("/api/ui/settings/telegram")
@ui_auth(admin=True)
def ui_telegram_set():
    d = _body()
    if "token" in d:
        tok = str(d.get("token") or "").strip()
        if tok and not re.fullmatch(r"\d{6,12}:[A-Za-z0-9_-]{30,}", tok):
            raise ApiError(400, "Token không đúng dạng 123456789:ABC… (lấy từ @BotFather)", "bad_token")
        database.set_setting("telegram_token", tok or None)
    if "chat_id" in d:
        cid = str(d.get("chat_id") or "").strip()
        if cid and not re.fullmatch(r"-?\d{1,20}", cid):
            raise ApiError(400, "Chat ID là một số (nhắn /id cho bot để lấy)", "bad_chat_id")
        database.set_setting("telegram_chat_id", cid or None)
    for k in ("enabled", "notify_ok"):
        if k in d:
            database.set_setting(f"telegram_{k}", "1" if d[k] else "0")
    return jsonify(_telegram_state())


@bp.post("/api/ui/settings/telegram/test")
@ui_auth(admin=True)
def ui_telegram_test():
    s = notify.settings()
    if not (s["token"] and s["chat_id"]):
        raise ApiError(400, "Chưa có token hoặc chat ID", "not_configured")
    ev = database.add_event("test", "Tin thử từ Backup System",
                            f"Gửi bởi {g.user['username']} từ trang Cài đặt. Bấm một nút bên dưới để thử xác nhận.",
                            "info", g.user["id"])
    if not notify.send_event(ev, buttons=True, force=True):
        raise ApiError(502, f"Không gửi được: {notify.last_error()}", "telegram_failed")
    return jsonify({"ok": True, "event": event_out(database.get_event(ev["id"]))})


# --- webhook thong bao
# python -m core verify|backup --notify-url http://127.0.0.1:5000/api/notify?token=<token webhook - app: Cai dat>
# Token tai khoan chi con dung o day (script tren may quan tri / server), khong dung cho agent.
# verify_sql_restore.ps1 -NotifyUrl ...   -> ghi su kien + Telegram

@bp.post("/api/notify")
def api_notify():
    user = database.get_user_by_token(request.headers.get("X-Auth-Token") or request.args.get("token", ""))
    if not user:
        raise ApiError(401, "Token không hợp lệ", "unauthorized")
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ApiError(400, "Cần JSON", "bad_json")
    try:
        ev = notify.from_webhook(payload, user_id=user["id"])
    except (TypeError, AttributeError, ValueError, OverflowError):  # OverflowError: Infinity trong JSON
        raise ApiError(400, "Nội dung thông báo không hợp lệ", "bad_payload") from None
    return jsonify({"ok": True, "event_id": ev["id"]})
