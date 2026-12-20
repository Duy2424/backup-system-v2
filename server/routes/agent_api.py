"""API cho agent tren may tram: dang ky may bang ma dang ky, kenh dieu khien (long-poll nhan yeu cau tu app quan
tri), nhan viec (long-poll), bao tien do / ket qua, ghi nhan ban sao luu, profile mang va sao luu router.
Ngoai dang ky, moi route xac thuc bang khoa rieng cua may (agent_auth) - token tai khoan khong dung duoc o day."""
import base64
import json
import logging
import os
import platform
import random
import re
import time
from contextlib import nullcontext
from datetime import datetime

from flask import Blueprint, current_app, g, jsonify, request

from shared import config, database
from server import agenthub, monitor, netstore, notify
from server.routes.common import (FILENAME_RE, MAX_STAT, ApiError, _agent_id, _body, _copy_items, _float, _int,
                                  _json_obj, _obj, _open_sockets, _stats_obj, _strs, _summary_obj, _touch_agent,
                                  agent_auth, rt, user_dir)
from server.routes.serializers import _loads

JOB_STATUSES = {"running", "completed", "failed", "cancelled"}
TERMINAL = {"completed", "failed", "cancelled"}
RESCAN = 5.0          # giay: long-poll nhan viec quet lai CSDL it nhat 1 lan / khoang nay
BUSY_RETRY = (2, 6)   # giay: het cho long-poll -> agent quay lai sau ngau nhien trong khoang nay (khong don cuc)

log = logging.getLogger("server")
bp = Blueprint("agent_api", __name__)
_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")  # dieu khien + dao chieu chu


@bp.post("/api/agents/enroll")
def api_agent_enroll():
    """May moi dang ky bang MA DANG KY (app quan tri: May tram > Them may - dung 1 lan / N lan, co han) va nhan khoa
    rieng cua may; tu do chi xac thuc bang khoa do. Token tai khoan bi tu choi: may tram khong giu token tai khoan.
    Ma: truong "code" trong JSON hoac header X-Enroll-Token (X-Auth-Token: agent ban cu dien ma vao AGENT_TOKEN)."""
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
    # ky tu dieu khien (xuong dong, NUL...) trong ten may lam lech dong bang / thong bao cua app -> doi thanh dau cach
    hostname = (" ".join(_CTRL.sub(" ", str(d.get("hostname") or "")).split()) or ip)[:100]
    # cung kieu / do dai nhu header X-Agent-* (_agent_info): truoc day luu nguyen van - engine la danh sach / so lam
    # trang May tram cua app loi khi ve (goi .upper())
    info = {k: v for k, v in (("engine", d.get("engine")[:10] if isinstance(d.get("engine"), str) else None),
                              ("elevated", d.get("elevated") if isinstance(d.get("elevated"), bool) else None),
                              ("os", d.get("os")[:120] if isinstance(d.get("os"), str) else None)) if v is not None}
    try:
        aid, key, t = database.enroll_with_code(code, agent_uid, hostname,
                                                str(d.get("platform") or "")[:120] or None,
                                                str(d.get("version") or "")[:20] or None, ip, info or None)
    except database.EnrollRefused as e:
        enroll_limiter.fail(ip)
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
    """Dong may -> agent bao tien do thua hon ("every" giay) va khong giu ket noi ranh ("close"): xet ca long-poll
    lan TONG ket noi (luc bao viec, may dang chay viec khong giu long-poll nhung giu ket noi bao cao + kenh dieu
    khien - truoc day chi xet long-poll nen khong bao dong may, server cham tran 480 ket noi)."""
    st = rt().gate.stats()
    socks = _open_sockets()
    load = max(st["active"] / max(1, st["limit"]), socks / max(1, config.CONNECTION_LIMIT))
    return {"every": round(min(8.0, 1.0 + 6.0 * load), 1), "close": load > 0.5}


def _call_out(c):
    return {"id": c.id, "method": c.method, "params": c.params} if c else None


def _busy(extra=None):
    """Het cho long-poll: tra loi ngay (khong giu luong), agent quay lai sau vai giay. WSGI khong cho server dat
    "Connection: close"; agent vua bi tu choi tu gui header do o lan hoi sau de server dong ket noi ngay."""
    ra = random.randint(BUSY_RETRY[0], BUSY_RETRY[1])
    resp = jsonify({"error": "busy", "message": f"Server đang phục vụ nhiều máy - thử lại sau {ra} giây",
                    "retry_after": ra, **(extra or {})})
    resp.status_code = 503
    resp.headers["Retry-After"] = str(ra)
    return resp


@bp.get("/api/agent/rpc")
@agent_auth
def api_agent_rpc_poll():
    """Kenh dieu khien: agent giu long-poll, nhan yeu cau tu app quan tri (duyet thu muc, thong tin may)."""
    aid = _touch_agent(seen_only=True)
    hub, gate = rt().hub, rt().gate
    wait = _float(request.args.get("wait"), 20, 0, 25)
    if wait > 0 and not gate.try_enter():
        with hub.polling(aid):  # van tinh la dang giu kenh; lay yeu cau dang cho (neu co) roi bao ban
            c = hub.try_next(aid)
        return jsonify({"call": _call_out(c)}) if c else _busy({"call": None})
    try:
        c = hub.next_call(aid, wait=wait, yield_to_job_poll=True)
    finally:
        if wait > 0:
            gate.leave()
    _touch_agent(seen_only=True)
    return jsonify({"call": _call_out(c)})


@bp.post("/api/agent/rpc/<cid>")
@agent_auth
def api_agent_rpc_result(cid):
    d = _json_obj()
    return jsonify({"ok": rt().hub.deliver(_agent_id(), cid, d.get("result"), d.get("error"))})


@bp.get("/api/jobs/poll")
@agent_auth
def api_poll():
    """Agent hoi viec. wait=N (giay, toi da 25): long-poll - giu ket noi toi khi co job cho may nay."""
    uid = g.agent_user["id"]
    aid = _touch_agent(current_job=None)
    if request.args.get("startup") == "1":
        database.fail_running_jobs(uid, "Agent khởi động lại khi tác vụ đang chạy", aid)
    wait = _float(request.args.get("wait"), 0, 0, 25)
    with_rpc = request.args.get("rpc") == "1"  # agent moi: luc ranh chi giu 1 long-poll cho ca viec + dieu khien
    st = rt()
    busy = wait > 0 and not st.gate.try_enter()
    try:
        job, call = _wait_work(uid, aid, 0 if busy else wait, with_rpc)
    finally:
        if wait > 0 and not busy:
            st.gate.leave()
    if call:
        return jsonify({"job": None, "call": _call_out(call), "rpc": True})
    if not job:
        return _busy({"job": None, "rpc": with_rpc}) if busy else jsonify({"job": None, "rpc": with_rpc})
    database.touch_agent_row(aid, current_job=job["id"])
    with st.touched_lock:
        st.touched.pop(aid, None)  # current_job vua doi ngoai bo nho dem -> lan bao tiep theo phai ghi
    u = g.agent_user
    job["params"] = _loads(job.get("params"), {}) or {}
    # khong bao gio kem token tai khoan: agent gui / tai file bang khoa rieng cua may
    job["_user"] = {"id": u["id"], "username": u["username"], "encryption_key": u["encryption_key"]}
    try:
        _attach_secrets(job)
    except (netstore.InputError, ApiError) as e:
        database.update_job(job["id"], status="failed", message=f"Lỗi: {getattr(e, 'message', str(e))}",
                            completed_at=database.now_iso())
        database.touch_agent_row(aid, current_job=None)  # may khong chay job nay
        notify.job_finished(database.get_job(job["id"]), host=database.agent_label(g.agent), user_id=uid)
        return jsonify({"job": None})
    return jsonify({"job": job})


def _wait_work(uid, aid, wait, with_rpc):
    """Cho job cho may nay (hoac yeu cau dieu khien neu with_rpc). Chi thuc day khi co viec DUNG cua may nay;
    van quet lai CSDL moi RESCAN giay phong job tao tu tien trinh khac."""
    deadline = time.monotonic() + wait
    keys = agenthub.JobSignal.keys(uid, aid) + ((("rpc", aid),) if with_rpc else ())
    hub, wake = rt().hub, rt().wake
    w = wake.subscribe(*keys)
    if with_rpc and wait > 0:  # long-poll nay mang yeu cau dieu khien -> long-poll dieu khien rieng tra ve ngay
        hub.job_poll_took_over(aid)
    try:
        with hub.polling(aid) if with_rpc else nullcontext():
            while True:
                w.event.clear()
                if with_rpc:
                    c = hub.try_next(aid)
                    if c:
                        return None, c
                job = database.claim_next_job(uid, aid)
                left = deadline - time.monotonic()
                if job or left <= 0:
                    return job, None
                w.event.wait(min(left, RESCAN))
    finally:
        wake.unsubscribe(w)


def _attach_secrets(job):
    """Du lieu nhay cam / lon chi gan luc agent nhan job, KHONG luu trong bang jobs:
    noi dung profile mang, mat khau router, file cau hinh router can khoi phuc."""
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


def _agent_job(job_id):
    """Job ma CHINH MAY NAY da nhan: may khac cung tai khoan khong bao / sua duoc ket qua job cua no."""
    j = database.get_job(job_id)
    if not j or j["user_id"] != g.agent_user["id"] or j.get("claimed_by") != g.agent["id"]:
        raise ApiError(404, "Không tìm thấy job", "not_found")
    return j


@bp.post("/api/jobs/<int:job_id>/update")
@agent_auth
def api_job_update(job_id):
    j = _agent_job(job_id)
    d = _json_obj()
    upd = {}
    status = d.get("status") if isinstance(d.get("status"), str) else None
    # bao xong som roi moi loi (doi IP / ap profile mang co the cat ket noi nen agent bao xong truoc): chinh may
    # da chay job duoc doi "xong" -> "that bai", de app va Telegram khong bao thanh cong
    late_fail = (status == "failed" and j["status"] == "completed" and j.get("claimed_by") is not None
                 and j["claimed_by"] == _agent_id())
    if status in JOB_STATUSES and (j["status"] not in TERMINAL or late_fail):
        upd["status"] = status
    if j["status"] not in TERMINAL or status in TERMINAL:
        if "progress" in d:
            upd["progress"] = _int(d.get("progress"), 0, 0, 100)
        if "message" in d:
            upd["message"] = str(d.get("message") or "")[:1000]
        if "result" in d:
            upd["result"] = str(d.get("result") or "")[:65536] or None
    if d.get("completed") and j["status"] not in TERMINAL:
        upd["completed_at"] = database.now_iso()
    if upd:
        database.update_job(job_id, **upd)
        if upd.get("status") in TERMINAL:  # su kien + Telegram khi job ket thuc
            notify.job_finished(database.get_job(job_id), host=database.agent_label(g.agent),
                                user_id=g.agent_user["id"])
    _touch_agent(current_job=None if upd.get("status") in TERMINAL else job_id)
    # dong may: cang nhieu may dang ket noi, agent bao tien do thua hon va khong giu ket noi ranh giua 2 lan bao
    return jsonify({"ok": True, "cancel": bool(j.get("cancel_requested")), **_pressure()})


def _host():
    """Ten may luc dang ky (khong tin header ma agent tu khai)."""
    return g.agent["hostname"]


def _after_backup(uid):
    """Sao luu xong: doc lai so lieu kho ngay va tinh lai RPO (doi mau -> su kien) khong cho chu ky 5 phut.
    Gop lai: tram may cung bao xong chi tinh RPO moi tai khoan 1 lan / vai giay (khong moi lan 1 luong)."""
    monitor.invalidate_kho()
    monitor.request_check(uid, notify.notify)


@bp.post("/api/jobs/<int:job_id>/backup_done")
@agent_auth
def api_backup_done(job_id):
    """Idempotent: agent gui lai (mat tra loi, het thoi gian cho) -> tra ve ban ghi da tao, khong tao ban thu 2."""
    locks = rt().done_locks
    with locks[job_id % len(locks)]:
        return _backup_done(job_id)


def _backup_done(job_id):
    j = _agent_job(job_id)
    if j["job_type"] != "backup":
        raise ApiError(400, "Job không phải sao lưu", "bad_job")
    d = _json_obj()
    filename = str(d.get("filename", ""))
    # agent gui lai (lan truoc server da ghi nhung tra loi bi mat) -> tra lai ban da ghi, khong tao ban thu 2.
    # Xet theo BAN SAO LUU chu khong theo job: 1 job "file + cau hinh he thong" bao 2 lan (ban chep file roi
    # snapshot cau hinh) - ca 2 deu phai duoc ghi.
    uid = g.agent_user["id"]
    old = (database.find_backup(uid, copy_of_job=job_id) if d.get("engine") == "copy"
           else database.find_backup(uid, filename) if filename else None)
    if old:
        return jsonify({"ok": True, "backup_id": old["id"], "duplicate": True})
    if d.get("engine") == "v2":
        # v2: du lieu nam trong kho v2 (khu trung lap, ma hoa phia agent); server chi luu thong ke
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
        # sao luu file kieu sao chep: du lieu nam o noi nguoi dung chon tren may agent; server luu danh sach muc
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
    p = _loads(j.get("params"), {}) or {}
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
    p = _loads(j.get("params"), {}) or {}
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
