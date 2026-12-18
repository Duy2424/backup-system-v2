"""May tram: danh sach, doi ten / khoa / go may, duyet thu muc va thong tin may qua kenh dieu khien, ma dang ky may
moi va dia chi server ghi vao cau hinh may tram."""
import logging
import re

from flask import Blueprint, g, jsonify, request

from shared import config, database
from server import agenthub, monitor, netinfo
from server.routes.common import ApiError, _body, _int, _json_obj, rt, ui_auth
from server.routes.serializers import agent_config_text, agent_out, enroll_token_out, ts

log = logging.getLogger("server")
bp = Blueprint("agents", __name__)


def _own_agent(aid):
    a = database.get_agent(aid)
    if not a or (a["user_id"] != g.user["id"] and g.user["role"] != "admin"):
        raise ApiError(404, "Không tìm thấy máy", "not_found")
    return a


@bp.get("/api/ui/agents")
@ui_auth()
def ui_agents():
    uid = g.user["id"]
    agents = database.list_agents(uid)
    hub = rt().hub
    per = {m.get("agent_id"): m for m in monitor.machines(uid, hub, agents=agents)}
    out = []
    for a in agents:
        d = agent_out(a, hub)
        m = per.get(a["id"]) or {}
        d.update(last_backup=ts(m.get("last_backup")), rpo=m.get("rpo"))
        out.append(d)
    return jsonify({"agents": out})


@bp.patch("/api/ui/agents/<int:aid>")
@ui_auth()
def ui_agent_update(aid):
    _own_agent(aid)
    d = _body()
    database.update_agent(aid, display_name=d["display_name"] if "display_name" in d else ...,
                          disabled=bool(d["disabled"]) if "disabled" in d else None)
    return jsonify({"agent": agent_out(database.get_agent(aid), rt().hub)})


@bp.delete("/api/ui/agents/<int:aid>")
@ui_auth()
def ui_agent_delete(aid):
    a = _own_agent(aid)
    database.delete_agent(aid)
    rt().hub.forget(aid)
    database.add_event("agent", f"Đã gỡ máy {database.agent_label(a)}",
                       f"Bởi {g.user['username']}. Khoá của máy hết hiệu lực; thêm lại máy cần mã đăng ký mới.",
                       "info", a["user_id"])
    return jsonify({"ok": True})


def _rpc(aid, method, params=None, timeout=12.0):
    a = _own_agent(aid)
    try:
        return rt().hub.call(aid, method, params, timeout=timeout)
    except agenthub.AgentUnavailable as e:
        raise ApiError(503, f"{database.agent_label(a)}: {e}", "agent_offline") from None
    except agenthub.RpcTimeout as e:
        raise ApiError(504, f"{database.agent_label(a)}: {e}", "agent_timeout") from None
    except RuntimeError as e:
        raise ApiError(502, f"{database.agent_label(a)}: {e}", "agent_error") from None


@bp.get("/api/ui/agents/<int:aid>/fs/quick")
@ui_auth()
def ui_agent_fs_quick(aid):
    return jsonify(_rpc(aid, "fs.quick"))


@bp.get("/api/ui/agents/<int:aid>/fs/list")
@ui_auth()
def ui_agent_fs_list(aid):
    return jsonify(_rpc(aid, "fs.list", {"path": request.args.get("path", "")[:1024]}))


@bp.get("/api/ui/agents/<int:aid>/sysinfo")
@ui_auth()
def ui_agent_sysinfo(aid):
    return jsonify(_rpc(aid, "sysinfo", timeout=20))


def _agent_server_url():
    """Dia chi server cho may tram (Tailscale/LAN, khong phai 127.0.0.1): (url, public_url, cac dia chi tim thay)."""
    addrs = netinfo.server_addresses(request.host.rsplit(":", 1)[-1] if ":" in request.host else config.SERVER_PORT)
    public = database.get_setting("public_url") or None
    url = public or (request.host_url.rstrip("/") if not netinfo.is_loopback_url(request.host_url)
                     else addrs["recommended"])
    return url, public, addrs


@bp.get("/api/ui/enroll")
@ui_auth()
def ui_enroll_info():
    """Dia chi server de them may moi. Ma dang ky tao rieng: POST /api/ui/enroll-tokens (khong con token tai khoan)."""
    url, public, addrs = _agent_server_url()
    return jsonify({"server_url": url, "public_url": public, "addresses": addrs})


@bp.get("/api/ui/enroll-tokens")
@ui_auth()
def ui_enroll_tokens():
    return jsonify({"tokens": [enroll_token_out(t) for t in database.list_enroll_tokens(g.user["id"])]})


@bp.post("/api/ui/enroll-tokens")
@ui_auth()
def ui_enroll_token_create():
    """Tao ma dang ky may cho tai khoan dang dang nhap. hours: hieu luc (1..720, mac dinh 24); uses: so may dung
    duoc (1..1000, mac dinh 1); server_url: dia chi ghi vao cau hinh mau. Ma chi tra ve MOT lan."""
    d = _json_obj()
    hours = _int(d.get("hours"), 24, 1, database.ENROLL_MAX_HOURS)
    uses = _int(d.get("uses"), 1, 1, database.ENROLL_MAX_USES)
    note = str(d.get("note") or "").strip()[:80] or None
    url = str(d.get("server_url") or "").strip().rstrip("/")
    if url and not re.fullmatch(r"https?://[A-Za-z0-9.\-\[\]:]+(:\d{1,5})?", url):
        raise ApiError(400, "Địa chỉ dạng http://ten-may.tailnet.ts.net:5000", "bad_url")
    url = url or _agent_server_url()[0]
    t, code = database.create_enroll_token(g.user["id"], hours, uses, note, g.user["username"])
    log.info("Tạo mã đăng ký #%s (%s lượt, %s giờ) cho %s", t["id"], uses, hours, g.user["username"])
    return jsonify({"token": enroll_token_out(t), "code": code, "server_url": url,
                    "config_text": agent_config_text(url, code, t),
                    "install_cmd": (f"powershell -ExecutionPolicy Bypass -File deploy\\agent\\cai_dat_agent.ps1 "
                                    f"-ServerUrl {url} -Token {code}")}), 201


@bp.delete("/api/ui/enroll-tokens/<int:tid>")
@ui_auth()
def ui_enroll_token_revoke(tid):
    t = database.get_enroll_token(tid)
    if not t or (t["user_id"] != g.user["id"] and g.user["role"] != "admin"):
        raise ApiError(404, "Không tìm thấy mã đăng ký", "not_found")
    database.revoke_enroll_token(tid)
    return jsonify({"token": enroll_token_out(database.get_enroll_token(tid))})


@bp.post("/api/ui/settings/public-url")
@ui_auth(admin=True)
def ui_set_public_url():
    url = str(_body().get("url") or "").strip().rstrip("/")
    if url and not re.fullmatch(r"https?://[A-Za-z0-9.\-\[\]:]+(:\d{1,5})?", url):
        raise ApiError(400, "Địa chỉ dạng http://ten-may.tailnet.ts.net:5000", "bad_url")
    if url and netinfo.is_loopback_url(url):
        raise ApiError(400, "Không dùng 127.0.0.1/localhost: máy khác không truy cập được địa chỉ này", "loopback")
    database.set_setting("public_url", url or None)
    return jsonify({"public_url": url or None})


# --- duyet thu muc may agent (giao dien web cu: khong chon may -> may dang ket noi dau tien)

def _agent_browser(method, params=None):
    """Chi qua kenh dieu khien nguoc (agent tu ket noi ra). Kieu cu - server goi vao cong 5001 cua agent kem token
    tai khoan - da bo: may tram khong mo cong va khong bao gio nhan token tai khoan."""
    want = request.args.get("agent_id")
    agents = [a for a in database.list_agents(g.user["id"]) if not a.get("disabled")]
    if want:
        agents = [a for a in agents if str(a["id"]) == want]
    if not agents:
        raise ApiError(503, "Chưa có agent nào kết nối - hãy chạy agent trước", "no_agent")
    hub = rt().hub
    live = [a for a in agents if hub.is_connected(a["id"])]
    if not live:
        raise ApiError(503, "Agent chưa mở kênh điều khiển - kiểm tra agent đang chạy", "agent_offline")
    return jsonify(_rpc(live[0]["id"], method, params))


@bp.get("/api/ui/fs/quick")
@ui_auth()
def ui_fs_quick():
    return _agent_browser("fs.quick")


@bp.get("/api/ui/fs/list")
@ui_auth()
def ui_fs_list():
    return _agent_browser("fs.list", {"path": request.args.get("path", "")[:1024]})
