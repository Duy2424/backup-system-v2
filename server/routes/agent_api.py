"""API cho agent tren may tram: dang ky may, kenh dieu khien, nhan viec, bao tien do va ket qua, ghi nhan ban sao luu,
profile mang va sao luu router.

Tru buoc dang ky, route nao cung xac thuc bang khoa rieng cua may (agent_auth), token tai khoan khong dung duoc o
day."""
import base64
import ipaddress
import json
import logging
import os
import platform
import random
import re
import time
from contextlib import nullcontext
from datetime import datetime
from urllib.parse import urlsplit

import requests
from flask import Blueprint, current_app, g, jsonify, request

from shared import config, database
from server import agenthub, monitor, netstore, notify
from server.routes.common import (FILENAME_RE, MAX_STAT, ApiError, _agent_id, _body, _copy_items, _float, _int,
                                  _json_obj, _obj, _open_sockets, _stats_obj, _strs, _summary_obj, _touch_agent,
                                  agent_auth, rt, user_dir)

JOB_STATUSES = ("running", *database.FINISHED)
RESCAN = 5.0          # giay; long-poll nhan viec quet lai CSDL theo nhip nay
MAX_HELD = 64         # so viec toi da doc tu danh sach may noi dang giu
BUSY_RETRY = (2, 6)   # giay; het cho long-poll thi agent quay lai sau mot luc ngau nhien, de khong don cuc

log = logging.getLogger("server")
bp = Blueprint("agent_api", __name__)
_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")  # ky tu dieu khien va dao chieu chu


@bp.post("/api/agents/enroll")
def api_agent_enroll():
    """May moi dang ky bang ma dang ky va nhan khoa rieng, tu do chi xac thuc bang khoa nay. Ma tao trong app (May tram
    > Them may), dung mot hoac N lan, co han. Token tai khoan bi tu choi vi may tram khong duoc giu token do.

    Ma nam o truong "code" trong JSON hoac header X-Enroll-Token. Agent ban cu dien ma vao AGENT_TOKEN thi gui bang
    X-Auth-Token."""
    ip = request.remote_addr or "?"
    enroll_limiter = rt().enroll_limiter
    wait = enroll_limiter.blocked(ip)
    if wait:
        raise ApiError(429, f"Sai mã đăng ký quá nhiều lần, thử lại sau {wait} giây", "rate_limited")
    d = _body()
    agent_uid = str(d.get("agent_uid") or "")
    if not re.fullmatch(r"[A-Za-z0-9-]{16,64}", agent_uid):
        raise ApiError(400, "agent_uid không hợp lệ", "bad_uid")
    code = str(d.get("code") or request.headers.get("X-Enroll-Token")
               or request.headers.get("X-Auth-Token") or "").strip()
    if code and not code.startswith(database.ENROLL_PREFIX) and database.get_user_by_token(code):
        enroll_limiter.fail(ip)
        raise ApiError(401, "Đây là token tài khoản - không còn dùng để đăng ký máy. Tạo mã đăng ký ở app quản trị: "
                            "Máy trạm > Thêm máy", "account_token")
    # Ky tu dieu khien (xuong dong, NUL...) trong ten may lam lech dong bang va thong bao cua app, doi thanh dau cach
    hostname = (" ".join(_CTRL.sub(" ", str(d.get("hostname") or "")).split()) or ip)[:100]
    # Giu dung kieu va do dai nhu header X-Agent-* (_agent_info). engine ma la danh sach hay so thi trang May tram cua
    # app loi khi ve (goi .upper()).
    info = {k: v for k, v in (("engine", d.get("engine")[:10] if isinstance(d.get("engine"), str) else None),
                              ("elevated", d.get("elevated") if isinstance(d.get("elevated"), bool) else None),
                              ("os", d.get("os")[:120] if isinstance(d.get("os"), str) else None)) if v is not None}
    try:
        aid, key, t = database.enroll_with_code(code, agent_uid, hostname,
                                                str(d.get("platform") or "")[:120] or None,
                                                str(d.get("version") or "")[:20] or None, ip, info or None)
    except database.EnrollRefused as e:
        enroll_limiter.fail(ip)
        log.warning("Từ chối đăng ký máy từ %s: %s", ip, e)
        raise ApiError(401, str(e), f"enroll_{e.code}") from None
    except database.AgentConflict as e:
        raise ApiError(409, str(e), "conflict") from None
    enroll_limiter.ok(ip)
    a, user = database.get_agent(aid), database.get_user_by_id(t["user_id"])
    database.add_event("agent", f"Máy {hostname} đã đăng ký",
                       f"IP {ip}, agent {d.get('version') or '?'}, mã đăng ký #{t['id']} "
                       f"(đã dùng {t['uses']}/{t['max_uses']})", "info", t["user_id"])
    log.info("Đăng ký máy %s (#%s) cho %s từ %s bằng mã #%s", hostname, aid, user["username"], ip, t["id"])
    return jsonify({"agent_id": aid, "agent_key": key, "disabled": bool(a.get("disabled")),
                    "name": database.agent_label(a), "server": platform.node()}), 201


def _pressure():
    """Server dong may thi dan agent bao tien do thua hon ("every" giay) va khong giu ket noi ranh ("close").

    Phai xet ca long-poll lan tong so ket noi. May dang chay viec khong giu long-poll nhung van giu ket noi bao cao va
    kenh dieu khien, chi dem long-poll thi khong thay dong may cho toi khi cham tran 480 ket noi."""
    st = rt().gate.stats()
    socks = _open_sockets()
    load = max(st["active"] / max(1, st["limit"]), socks / max(1, config.CONNECTION_LIMIT))
    return {"every": round(min(8.0, 1.0 + 6.0 * load), 1), "close": load > 0.5}


def _call_out(c):
    return {"id": c.id, "method": c.method, "params": c.params} if c else None


def _busy(extra=None):
    """Het cho long-poll: tra loi ngay de khong giu luong, agent quay lai sau vai giay.

    WSGI khong cho server dat "Connection: close", nen agent vua bi tu choi tu gui header do o lan hoi sau de server
    dong ket noi ngay."""
    ra = random.randint(BUSY_RETRY[0], BUSY_RETRY[1])
    resp = jsonify({"error": "busy", "message": f"Server đang phục vụ nhiều máy - thử lại sau {ra} giây",
                    "retry_after": ra, **(extra or {})})
    resp.status_code = 503
    resp.headers["Retry-After"] = str(ra)
    return resp


@bp.get("/api/agent/rpc")
@agent_auth
def api_agent_rpc_poll():
    """Kenh dieu khien: agent giu long-poll, nhan yeu cau tu app quan tri nhu duyet thu muc, xem thong tin may."""
    aid = _touch_agent(seen_only=True)
    hub, gate = rt().hub, rt().gate
    wait = _float(request.args.get("wait"), 20, 0, 25)
    if wait > 0 and not gate.try_enter():
        c = hub.next_call(aid, wait=0)  # van tinh la dang giu kenh; co yeu cau dang cho thi lay, khong thi bao ban
        return jsonify({"call": _call_out(c)}) if c else _busy({"call": None})
    try:
        c = hub.next_call(aid, wait=wait, yield_to_job_poll=True)
    finally:
        if wait > 0:
            gate.leave()
    _touch_agent(seen_only=True)
    # max_jobs: may dang het cho thi khong hoi viec, nho day ma biet ngay khi duoc chuyen sang da luong
    return jsonify({"call": _call_out(c), "max_jobs": database.get_agent(aid)["max_jobs"]})


@bp.post("/api/agent/rpc/<cid>")
@agent_auth
def api_agent_rpc_result(cid):
    d = _json_obj()
    return jsonify({"ok": rt().hub.deliver(_agent_id(), cid, d.get("result"), d.get("error"))})


def _held_jobs():
    """Id cac viec may dang giu (jobs=12,15), de server giao them viec ma khong tuong may dang ranh. None la agent ban
    cu, no chi hoi khi da lam xong viec truoc."""
    v = request.args.get("jobs")
    if v is None:
        return None
    return [int(x) for x in v.split(",")[:MAX_HELD] if re.fullmatch(r"[0-9]{1,18}", x)]


@bp.get("/api/jobs/poll")
@agent_auth
def api_poll():
    """Agent hoi viec. wait=N (giay, toi da 25) la long-poll, giu ket noi toi khi co job cho may nay."""
    uid, held = g.agent_user["id"], _held_jobs()
    aid = _touch_agent(current_job=held[0] if held else None)
    me = rt().hub.open_poll("job", aid)
    # Lam truoc: job giao vao ket noi cua agent vua tat thi agent moi khong he biet, chay lai chu khong bao that bai
    for jid in database.requeue_lost_jobs(uid, aid, held or ()):
        log.warning("Job #%s: máy #%s hỏi việc tiếp mà chưa nhận được job này - giao lại", jid, aid)
    if request.args.get("startup") == "1":
        for j in database.fail_running_jobs(aid, "Agent khởi động lại khi tác vụ đang chạy"):
            notify.job_finished(j, host=database.agent_label(g.agent), user_id=uid)
    wait = _float(request.args.get("wait"), 0, 0, 25)
    with_rpc = request.args.get("rpc") == "1"  # agent moi: luc ranh chi giu mot long-poll cho ca viec lan dieu khien
    st = rt()
    busy = wait > 0 and not st.gate.try_enter()
    try:
        job, call = _wait_work(uid, aid, me, 0 if busy else wait, with_rpc, held)
    finally:
        if wait > 0 and not busy:
            st.gate.leave()
    slots = {"max_jobs": database.get_agent(aid)["max_jobs"]}
    if call:
        return jsonify({"job": None, "call": _call_out(call), "rpc": True, **slots})
    if not job:
        none = {"job": None, "rpc": with_rpc, **slots}
        return _busy(none) if busy else jsonify(none)
    database.touch_agent_row(aid, current_job=job["id"])
    with st.touched_lock:
        st.touched.pop(aid, None)  # current_job vua doi ngoai bo nho dem, lan bao tiep theo phai ghi
    u = g.agent_user
    job["params"] = database.load_json(job.get("params")) or {}
    # Khong gui kem token tai khoan, agent gui va tai file bang khoa rieng cua may
    job["_user"] = {"id": u["id"], "username": u["username"], "encryption_key": u["encryption_key"]}
    try:
        _attach_secrets(job)
    except (netstore.InputError, ApiError) as e:
        database.update_job(job["id"], status="failed", message=f"Lỗi: {getattr(e, 'message', str(e))}",
                            completed_at=database.now_iso())
        database.touch_agent_row(aid, current_job=None)  # may khong chay job nay
        notify.job_finished(database.get_job(job["id"]), host=database.agent_label(g.agent), user_id=uid)
        return jsonify({"job": None, **slots})
    return jsonify({"job": job, **slots})


def _has_room(aid, held):
    """May con cho cho mot viec nua khong. Hoi lai CSDL moi lan vi nguoi dung co the vua doi don luong / da luong."""
    return not held or len(held) < database.get_agent(aid)["max_jobs"]


def _wait_work(uid, aid, me, wait, with_rpc, held):
    """Cho job cho may nay, hoac ca yeu cau dieu khien neu with_rpc. Chi thuc day khi co viec cua chinh may nay, nhung
    van quet lai CSDL moi RESCAN giay phong job tao tu tien trinh khac. me la so cua long-poll nay (hub.open_poll), held
    la cac viec may dang giu."""
    deadline = time.monotonic() + wait
    keys = agenthub.JobSignal.keys(uid, aid) + ((("rpc", aid),) if with_rpc else ())
    hub, wake = rt().hub, rt().wake
    w = wake.subscribe(*keys)
    if with_rpc and wait > 0:  # long-poll dieu khien rieng cua may khong can nua, cho no tra ve ngay
        hub.end_rpc_poll(aid)
    try:
        with hub.polling(aid) if with_rpc else nullcontext():
            while True:
                w.event.clear()
                job, newest = None, hub.is_newest("job", aid, me)
                if newest and with_rpc:
                    c = hub.try_next(aid)
                    if c:
                        return None, c
                if newest and _has_room(aid, held):
                    job = database.claim_next_job(uid, aid)
                left = deadline - time.monotonic()
                if job or left <= 0:
                    return job, None
                w.event.wait(min(left, RESCAN))
    finally:
        wake.unsubscribe(w)


def _attach_secrets(job):
    """Du lieu nhay cam hoac lon chi gan vao luc agent nhan job, khong luu trong bang jobs: noi dung profile mang, mat
    khau router, file cau hinh router can khoi phuc."""
    p, uid = job["params"], g.agent_user["id"]
    if job["job_type"] == "net_apply":
        prof = netstore.get_profile(int(p.get("profile_id") or 0))
        if not prof or prof["user_id"] != uid:
            raise ApiError(404, "Profile đã bị xoá")
        job["_profile"] = json.loads(prof["state"])
    if job["job_type"] in ("router_test", "router_backup", "router_restore"):
        r = netstore.get_router(int(p.get("router_id") or 0))
        if not r or r["user_id"] != uid:
            raise ApiError(404, "Thiết bị router đã bị xoá")
        job["_router"] = netstore.conn_params(r, current_app.config["SECRET_KEY"])
    if job["job_type"] == "router_restore":
        b = netstore.get_router_backup(int(p.get("router_backup_id") or 0))
        if not b or b["user_id"] != uid:
            raise ApiError(404, "Bản sao lưu router đã bị xoá")
        if p.get("mode") == "binary":
            path = netstore.backup_path(b, "bin")
            if not path:
                raise ApiError(404, "File .backup không còn trong kho")
            with open(path, "rb") as f:
                job["_payload"] = {"binary_b64": base64.b64encode(f.read()).decode()}
        else:
            text = netstore.read_rsc(b)
            if text is None:
                raise ApiError(404, "File .rsc không còn trong kho")
            job["_payload"] = {"rsc": text}


def _is_loopback(host):
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@bp.get("/api/agent/link")
@agent_auth
def api_agent_link():
    """Duong tu server toi may kho con thong khong. Agent chay cung may voi server hoi, vi no khong tu thay duoc may kho.
    kho la None neu kho nam ngay tren may nay. Agent cho cau tra loi nay ASK_LINK giay (agent/net_recovery.py)."""
    url = config.KHO_URL.rstrip("/")
    if not url or _is_loopback(urlsplit(url).hostname or ""):
        return jsonify({"kho": None})
    try:
        ok = rt().kho_http.get(url + "/health", timeout=5, verify=config.KHO_CA or True,
                               cert=(config.KHO_CERT, config.KHO_KEY) if config.KHO_CERT else None).ok
    except requests.RequestException:
        ok = False
    return jsonify({"kho": url, "ok": ok})


@bp.post("/api/agent/net_recovery")
@agent_auth
def api_net_recovery():
    """May vua tu tra lai cau hinh mang de noi lai. Ghi su kien va bao Telegram."""
    d = _json_obj()
    minutes = max(1, round(_int(d.get("offline_seconds"), 0, 0, 10 ** 8) / 60))
    notify.notify("network", f"Máy tự khôi phục cấu hình mạng · {database.agent_label(g.agent)}",
                  f"Mất kết nối khoảng {minutes} phút. Đã trả lại: " + "; ".join(_strs(d.get("changes"), 20, 200)),
                  "warn", g.agent_user["id"])
    return jsonify({"ok": True})


def _agent_job(job_id):
    """Job ma chinh may nay da nhan. May khac cung tai khoan khong bao hay sua duoc ket qua."""
    j = database.get_job(job_id)
    if not j or j["user_id"] != g.agent_user["id"] or j.get("claimed_by") != g.agent["id"]:
        raise ApiError(404, "Không tìm thấy job", "not_found")
    if j["message"] is None:  # may da nhan job, du bao cao nay sai dinh dang: requeue_lost_jobs khong giao lai
        database.update_job(job_id, message="")
    return j


@bp.post("/api/jobs/<int:job_id>/update")
@agent_auth
def api_job_update(job_id):
    _agent_job(job_id)
    d = _json_obj()
    status = next((x for x in JOB_STATUSES if x == d.get("status")), None)
    fields = {}
    if "progress" in d:
        fields["progress"] = _int(d.get("progress"), 0, 0, 100)
    if "message" in d:
        fields["message"] = str(d.get("message") or "")[:1000]
    if "result" in d:
        fields["result"] = str(d.get("result") or "")[:65536] or None
    j, ended = database.report_job(job_id, status, bool(d.get("completed")), **fields)
    if ended:  # ghi su kien va bao Telegram khi job ket thuc
        notify.job_finished(j, host=database.agent_label(g.agent), user_id=g.agent_user["id"])
    _touch_agent(current_job=None if status in database.FINISHED else job_id)
    # _pressure() bao agent biet server dong may, de no bao tien do thua hon va khong giu ket noi ranh giua hai lan bao
    return jsonify({"ok": True, "cancel": bool(j and j["cancel_requested"]), "max_jobs": g.agent["max_jobs"], **_pressure()})


def _host():
    """Ten may luc dang ky. Khong tin header ma agent tu khai."""
    return g.agent["hostname"]


def _after_backup(uid):
    """Sao luu xong thi doc lai so lieu kho va tinh lai RPO ngay, khong cho chu ky 5 phut. Tram may cung bao xong thi
    cac lan tinh duoc gop lai."""
    monitor.invalidate_kho()
    monitor.request_check(uid, notify.notify)


@bp.post("/api/jobs/<int:job_id>/backup_done")
@agent_auth
def api_backup_done(job_id):
    """Goi lai bao nhieu lan cung duoc. Agent gui lai (mat tra loi, het gio cho) thi tra ve ban ghi da tao, khong tao
    ban thu hai."""
    locks = rt().done_locks
    with locks[job_id % len(locks)]:
        return _backup_done(job_id)


def _backup_done(job_id):
    j = _agent_job(job_id)
    if j["job_type"] != "backup":
        raise ApiError(400, "Job không phải sao lưu", "bad_job")
    d = _json_obj()
    filename = str(d.get("filename", ""))
    # Lan truoc server co the da ghi ma agent khong nhan duoc tra loi, nen phai tim ban da ghi truoc khi tao moi.
    # Tim theo ban sao luu chu khong theo job, vi job "file + cau hinh he thong" bao hai lan (ban chep file roi snapshot
    # cau hinh) va ca hai deu phai duoc ghi.
    uid = g.agent_user["id"]
    old = (database.find_backup(uid, copy_of_job=job_id) if d.get("engine") == "copy"
           else database.find_backup(uid, filename) if filename else None)
    if old:
        return jsonify({"ok": True, "backup_id": old["id"], "duplicate": True})
    if d.get("engine") == "v2":
        # v2: du lieu nam trong kho v2, da khu trung lap va ma hoa tu phia agent. Server chi luu thong ke.
        if not re.fullmatch(r"v2-[0-9a-f]{64}", filename):
            raise ApiError(400, "Tên snapshot v2 không hợp lệ", "bad_filename")
        comps = _strs(d.get("components"), 64, 64)
        ss = dict(_summary_obj(d.get("snapshot_summary")), components=comps)
        bid = database.create_backup_record(g.agent_user["id"], filename, _strs(d.get("paths")),
                                            "full" if set(comps) >= set(config.BACKUP_COMPONENTS) else "selected")
        database.update_backup(bid, size=_int(d.get("size"), 0, 0, MAX_STAT), status="completed",
                               host=_host(), agent_id=_agent_id(),
                               snapshot_summary=json.dumps(ss, ensure_ascii=False),
                               stats=json.dumps(dict(_stats_obj(d.get("stats")), engine="v2"), ensure_ascii=False))
        database.update_job(job_id, backup_id=bid)
        _after_backup(g.agent_user["id"])
        return jsonify({"ok": True, "backup_id": bid})
    if d.get("engine") == "copy":
        # Sao luu kieu chep file: du lieu nam o noi nguoi dung chon tren may agent, server chi luu danh sach muc
        cp = _obj(d.get("copy"))
        items = _copy_items(cp.get("items"))
        name = f"copy_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{job_id}"
        dest, mode = cp.get("dest"), cp.get("mode")
        ss = {"components": ["files"], "total_files": _int(cp.get("files"), 0, 0, MAX_STAT),
              "total_size": _int(cp.get("bytes"), 0, 0, MAX_STAT),
              "copy": {"dest": dest[:1024] if isinstance(dest, str) else "",
                       "mode": mode[:16] if isinstance(mode, str) and mode else None,
                       "items": items, "skipped": len(cp["skipped"]) if isinstance(cp.get("skipped"), list) else 0}}
        bid = database.create_backup_record(g.agent_user["id"], name, [it["source"] or "" for it in items], "selected")
        database.update_backup(bid, size=_int(cp.get("bytes"), 0, 0, MAX_STAT), status="completed",
                               host=_host(), agent_id=_agent_id(),
                               snapshot_summary=json.dumps(ss, ensure_ascii=False),
                               stats=json.dumps(dict(_stats_obj(d.get("stats")), engine="copy"), ensure_ascii=False))
        database.update_job(job_id, backup_id=bid)
        _after_backup(g.agent_user["id"])
        return jsonify({"ok": True, "backup_id": bid})
    if not FILENAME_RE.match(filename):
        raise ApiError(400, "Tên file không hợp lệ", "bad_filename")
    path = os.path.join(user_dir(g.agent_user["id"]), filename)
    if not os.path.isfile(path) or os.path.getsize(path) != _int(d.get("size"), -1, -1, MAX_STAT):
        raise ApiError(409, "File backup trên kho không khớp báo cáo của agent", "mismatch")
    comps = _strs(d.get("components"), 64, 64)
    ss = dict(_summary_obj(d.get("snapshot_summary")), components=comps)
    is_full = set(comps) >= set(config.BACKUP_COMPONENTS)
    bid = database.create_backup_record(g.agent_user["id"], filename, _strs(d.get("paths")),
                                        "full" if is_full else "selected")
    database.update_backup(bid, size=os.path.getsize(path), status="completed",
                           host=_host(), agent_id=_agent_id(),
                           snapshot_summary=json.dumps(ss, ensure_ascii=False),
                           stats=json.dumps(_stats_obj(d.get("stats")), ensure_ascii=False))
    database.update_job(job_id, backup_id=bid)
    _after_backup(g.agent_user["id"])
    return jsonify({"ok": True, "backup_id": bid})


@bp.post("/api/jobs/<int:job_id>/net_profile")
@agent_auth
def api_net_profile(job_id):
    j = _agent_job(job_id)
    if j["job_type"] != "net_capture":
        raise ApiError(400, "Job không phải chụp profile", "bad_job")
    p = database.load_json(j.get("params")) or {}
    d = _json_obj()
    host = _host()
    prof = netstore.get_profile(int(p.get("profile_id") or 0)) if p.get("profile_id") else None
    try:
        if prof and prof["user_id"] == g.agent_user["id"]:
            pid = netstore.save_profile(g.agent_user["id"], prof["name"], d.get("state"), "capture", host=host,
                                        profile_id=prof["id"])
        else:
            pid = netstore.save_profile(g.agent_user["id"], p.get("name") or "Profile", d.get("state"), "capture",
                                        p.get("description") or "", host=host)
    except netstore.InputError as e:
        raise ApiError(400, str(e), "bad_input") from None
    return jsonify({"ok": True, "profile_id": pid, "name": netstore.get_profile(pid)["name"]})


def _agent_router_job(job_id, types):
    j = _agent_job(job_id)
    if j["job_type"] not in types:
        raise ApiError(400, "Job không phải việc router", "bad_job")
    p = database.load_json(j.get("params")) or {}
    r = netstore.get_router(int(p.get("router_id") or 0))
    if not r or r["user_id"] != g.agent_user["id"]:
        raise ApiError(404, "Thiết bị router đã bị xoá", "not_found")
    return r


@bp.post("/api/jobs/<int:job_id>/router_info")
@agent_auth
def api_router_info(job_id):
    r = _agent_router_job(job_id, ("router_test", "router_backup", "router_restore"))
    netstore.set_router_seen(r["id"], _json_obj().get("info"))
    return jsonify({"ok": True})


@bp.post("/api/jobs/<int:job_id>/router_done")
@agent_auth
def api_router_done(job_id):
    r = _agent_router_job(job_id, ("router_backup",))
    try:
        bid = netstore.save_router_backup(g.agent_user["id"], r["id"], _json_obj())
    except (netstore.InputError, ValueError) as e:
        raise ApiError(400, str(e), "bad_input") from None
    return jsonify({"ok": True, "router_backup_id": bid})
