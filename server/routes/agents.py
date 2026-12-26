"""May tram: danh sach, doi ten, khoa, go may, duyet thu muc va xem thong tin may qua kenh dieu khien, ma dang ky may
moi, dia chi server ghi vao cau hinh may tram."""
import logging
import re

from flask import Blueprint, g, jsonify, request

from shared import config, database
from shared.fileops import image_target
from server import agenthub, monitor, netinfo
from server.routes.common import ApiError, _body, _int, _json_obj, _new_job, _target_agent, rt, ui_auth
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
    running = database.running_jobs(uid)
    out = []
    for a in agents:
        d = agent_out(a, hub, running.get(a["id"]))
        m = per.get(a["id"]) or {}
        d.update(last_backup=ts(m.get("last_backup")), rpo=m.get("rpo"))
        out.append(d)
    return jsonify({"agents": out})


@bp.patch("/api/ui/agents/<int:aid>")
@ui_auth()
def ui_agent_update(aid):
    a = _own_agent(aid)
    d = _body()
    slots = d.get("max_jobs")
    if "max_jobs" in d and not (type(slots) is int and 1 <= slots <= database.MAX_JOBS_LIMIT):
        raise ApiError(400, f"Số việc chạy cùng lúc phải từ 1 đến {database.MAX_JOBS_LIMIT}", "bad_max_jobs")
    database.update_agent(aid, display_name=d["display_name"] if "display_name" in d else ...,
                          disabled=bool(d["disabled"]) if "disabled" in d else None, max_jobs=slots)
    if slots:
        rt().signal.notify(agent_id=aid)  # viec dang cho duoc giao ngay, khoi doi long-poll quet lai
        rt().hub.end_rpc_poll(aid)  # may dang het cho chi giu long-poll nay, viec dang chay co the ca phut moi bao mot lan
    return jsonify({"agent": agent_out(database.get_agent(aid), rt().hub, database.running_jobs(a["user_id"]).get(aid))})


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


@bp.post("/api/ui/agents/<int:aid>/os_image")
@ui_auth()
def ui_agent_os_image(aid):
    """Tao anh ca he dieu hanh cua may, luu ra o khac hoac thu muc chia se ma may do ghi duoc."""
    try:
        target = image_target(_json_obj().get("target"))
    except ValueError as e:
        raise ApiError(400, str(e), "bad_target") from None
    return _new_job("os_image", {"target": target}, _target_agent({"agent_id": aid}))


def _agent_server_url():
    """Dia chi server cho may tram (Tailscale hoac LAN, khong phai 127.0.0.1). Tra ve (url, public_url, cac dia chi tim
    thay)."""
    port = request.host.rpartition(":")[2]
    if not port.isdigit():
        port = 443 if request.is_secure else config.SERVER_PORT
    addrs = netinfo.server_addresses(port, request.scheme)
    public = database.get_setting("public_url") or None
    url = public or (request.host_url.rstrip("/") if not netinfo.is_loopback_url(request.host_url)
                     else addrs["recommended"])
    return url, public, addrs


@bp.get("/api/ui/enroll")
@ui_auth()
def ui_enroll_info():
    """Dia chi server de them may moi. Ma dang ky thi tao rieng qua POST /api/ui/enroll-tokens."""
    url, public, addrs = _agent_server_url()
    return jsonify({"server_url": url, "public_url": public, "addresses": addrs})


@bp.get("/api/ui/enroll-tokens")
@ui_auth()
def ui_enroll_tokens():
    return jsonify({"tokens": [enroll_token_out(t) for t in database.list_enroll_tokens(g.user["id"])]})


@bp.post("/api/ui/enroll-tokens")
@ui_auth()
def ui_enroll_token_create():
    """Tao ma dang ky may cho tai khoan dang dang nhap. Ma chi tra ve mot lan.

    hours la so gio hieu luc (1..720, mac dinh 24), uses la so may dung duoc (1..1000, mac dinh 1), server_url la dia
    chi ghi vao cau hinh mau."""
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
