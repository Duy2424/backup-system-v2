"""
Agent: hoi server lay viec (sao luu, khoi phuc, mang, router), lam roi bao tien do.

Chay: python -m agent
"""
import copy
import logging
import os
import platform
import sys
import threading
import time
import traceback

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests  # noqa: E402

from shared import config  # noqa: E402
from shared.log import setup_logging  # noqa: E402
from shared.startup import hold_alone  # noqa: E402
from shared.text import file_error, os_name, os_reason, server_said, vn_bytes, vn_int, vn_secs  # noqa: E402
from agent import backup_logic, copy_guard, file_copy, job_locks, restore_logic  # noqa: E402
from agent.backup_logic import JobCancelled  # noqa: E402
from agent.identity import offline_reason  # noqa: E402
from agent.job_slots import JobSlots  # noqa: E402

log = logging.getLogger("agent")


class AgentDisabled(RuntimeError):
    pass


class AgentUnauthorized(PermissionError):
    """Server khong nhan khoa cua may: may da bi go hoac chua dang ky. Agent khong tu dang ky lai bang ma cu."""


RETRY_WAITS = (2, 4, 8, 15, 30, 30)  # giay, nghi giua cac lan gui lai ket qua quan trong
# Luc server dong may, xin server dong ket noi ngay sau khi tra loi. Neu agent tu dong (s.close()) thi server chi biet
# khi luong I/O cua no ranh va doc lai socket. Do voi 200 may: khoang 260 ket noi da dong phia agent van chiem cho cua
# server vai giay, du de cham tran 480 ket noi.
CLOSE = {"Connection": "close"}


class ServerBusy(RuntimeError):
    """Server dang phuc vu nhieu may (503 busy). Hoi lai sau `retry_after` giay, day khong phai loi ket noi."""

    def __init__(self, retry_after):
        super().__init__(f"server bận, thử lại sau {retry_after:g} giây")
        self.retry_after = retry_after


class ServerApi:
    AUTH_HEADERS = ("X-Agent-Id", "X-Agent-Key")

    def __init__(self, url, identity=None):
        """identity (agent.identity.Identity) de xac thuc moi yeu cau bang khoa rieng cua may. Chua dang ky thi chua co
        khoa."""
        from shared.fsacl import is_elevated
        self.url = url.rstrip("/")
        self.identity = identity
        self.s = requests.Session()
        self.s.headers.update({
            "X-Agent-Version": config.VERSION,
            "X-Agent-Platform": platform.platform(),
            "X-Agent-Engine": config.ENGINE,
            "X-Agent-Elevated": "1" if is_elevated() else "0",
            "X-Agent-OS": os_name().encode("ascii", "replace").decode(),
        })
        if config.SERVER_CA:
            self.s.verify = False if config.SERVER_CA == "0" else config.SERVER_CA
        self.on_call = None              # ControlChannel.dispatch, dat khi kenh dieu khien chay
        self.rpc_in_poll = False         # server tra "rpc": true thi luc ranh mot long-poll lo ca viec lan dieu khien
        self.rpc_known = threading.Event()  # da biet server co ho tro dieu tren chua, co sau lan hoi viec dau tien
        self.polling_jobs = False        # vong nhan viec dang chay (main_loop), kenh dieu khien se doi rpc_known
        self.busy = threading.Event()    # het cho nhan viec, kenh dieu khien tu giu long-poll rieng
        self.pressure = False            # server dong may: khong giu ket noi ranh, kenh dieu khien hoi ngan
        self.rejected = False            # lan hoi viec truoc bi tu choi (503), lan sau nhieu kha nang cung vay
        self.unsent = {}                 # {job_id: bao cao cuoi} server chua nhan vi mat mang lau, poll() se gui tiep
        self.last_ok = time.monotonic()  # lan gan nhat server tra loi
        self.on_limit = None             # goi moi khi server cho biet so viec duoc chay cung luc
        self.others = lambda: False      # may con viec khac dang chay ngoai viec dang hoi khong
        self.main = self                 # ban cua vong nhan viec, xem for_job
        self.apply_auth()

    def for_job(self):
        """Ban rieng cho mot viec. Nhieu viec goi server cung luc nen moi viec mot ket noi HTTP, con lai dung chung."""
        api = copy.copy(self)
        api.s = requests.Session()
        api.s.headers.update(self.s.headers)
        api.s.verify = self.s.verify
        return api

    def heard(self, answer):
        """Doc phan chung trong moi cau tra loi cua server."""
        n = answer.get("max_jobs")  # server ban cu khong gui
        if isinstance(n, int) and self.main.on_limit:
            self.main.on_limit(n)

    def apply_auth(self):
        for k in self.AUTH_HEADERS:
            self.s.headers.pop(k, None)
        if self.identity is not None and self.identity.enrolled:
            self.s.headers.update(self.identity.headers())

    def auth_headers(self):
        return {k: v for k, v in self.s.headers.items() if k in self.AUTH_HEADERS}

    def poll(self, startup=False, wait=0.0, held=None):
        """held la id cac viec dang chay. Server giao them viec khi may con cho, va khong giao lai cac viec nay."""
        for jid, data in list(self.unsent.items()):
            if self._post(f"{self.url}/api/jobs/{jid}/update", data, 10).status_code < 500:  # 404: job khong con
                self.unsent.pop(jid, None)  # luong cua viec do co the vua tu gui duoc
        params = {"startup": int(startup), "wait": wait}
        if held is not None:
            params["jobs"] = ",".join(map(str, held))
        if self.on_call is not None and wait:
            params["rpc"] = 1  # nhan luon yeu cau dieu khien trong long-poll nay
        # Lan truoc bi tu choi vi het cho long-poll thi xin server dong ket noi ngay sau khi tra loi, phong khi lan nay
        # cung vay.
        r = self.s.get(f"{self.url}/api/jobs/poll", params=params, timeout=max(15, wait + 15),
                       headers=CLOSE if self.rejected else None)
        self.last_ok = time.monotonic()
        if r.status_code == 401:
            try:
                msg = r.json().get("message")
            except ValueError:
                msg = None
            raise AgentUnauthorized(msg or "Server không nhận khoá của máy")
        if r.status_code == 403:
            raise AgentDisabled("Máy này đã bị khoá trên server - mở khoá trong app quản trị (Máy trạm)")
        from agent.control import retry_after
        ra = retry_after(r)
        if ra is not None:
            if "rpc" in params:  # cau tra loi 503 cung bao long-poll nhan viec co mang yeu cau dieu khien hay khong
                try:
                    self.rpc_in_poll = bool(r.json().get("rpc"))
                except ValueError:
                    pass
                self.rpc_known.set()
            self.s.close()  # server dang het cho nen tra lai ket noi trong luc cho
            self.pressure = self.rejected = True
            raise ServerBusy(ra)
        self.rejected = False
        r.raise_for_status()
        d = r.json()
        self.heard(d)
        if "rpc" in params:
            self.rpc_in_poll = bool(d.get("rpc"))
            self.rpc_known.set()
        if d.get("call") and self.on_call is not None:
            self.on_call(d["call"])
        return d.get("job")

    def _post(self, url, payload, timeout, retry=False, close=False, extra=0):
        """POST. retry=True thi khi server qua tai hoac mat ket noi tam thoi se thu lai trong khoang 1,5 phut, them
        `extra` lan nua neu can doi lau hon. Chi dung cho yeu cau gui lai vo hai (trang thai cuoi, sao luu xong), server bo
        qua lan trung.

        close=True: xin server dong ket noi ngay sau khi tra loi, dung luc server dong may."""
        waits = RETRY_WAITS + RETRY_WAITS[-1:] * extra if retry else ()
        for i in range(len(waits) + 1):
            try:
                r = self.s.post(url, json=payload, timeout=timeout, headers=CLOSE if close else None)
                self.main.last_ok = time.monotonic()
                if r.status_code in (502, 503, 504) and i < len(waits):
                    self.s.close()
                    time.sleep(waits[i])
                    continue
                return r
            except (requests.ConnectionError, requests.Timeout) as e:
                if i >= len(waits):
                    raise
                log.warning("Server chưa nhận (%s), gửi lại sau %d giây", offline_reason(e, self.url), waits[i])
                self.s.close()
                time.sleep(waits[i])

    def update(self, job_id, **data):
        final = data.get("status") in ("completed", "failed", "cancelled") or bool(data.get("completed"))
        if final:
            data = self.unsent[job_id] = {**self.unsent.get(job_id, {}), **data}
        try:
            # Trang thai cuoi phai toi duoc server, khong thi job treo "dang chay" mai. Tien do mat mot lan cung khong
            # sao.
            r = self._post(f"{self.url}/api/jobs/{job_id}/update", data, 10, retry=final, close=self.pressure)
            if final and r.status_code < 500:
                self.unsent.pop(job_id, None)
            d = r.json() if r.ok else {}
            self.heard(d)
            self.pressure = self.main.pressure = bool(d.get("close"))
            if self.pressure:  # server dong may: khong giu ket noi ranh giua hai lan bao tien do
                self.s.close()
            return d
        except requests.RequestException as e:
            log.warning("Không gửi được tiến độ job #%s: %s", job_id, offline_reason(e, self.url))
            return {}

    def backup_done(self, job_id, payload):
        # Du lieu da nam trong kho, khong bao duoc thi app khong thay ban nay: kien nhan nua gio. Gui trung thi server tra
        # lai ban ghi da tao.
        self.post(job_id, "backup_done", payload, retry=True, extra=57)

    def post(self, job_id, action, payload, timeout=60, retry=False, extra=0):
        """Gui ket qua cua job len server (net_profile, router_info, router_done...)."""
        r = self._post(f"{self.url}/api/jobs/{job_id}/{action}", payload, timeout, retry=retry, extra=extra)
        if not r.ok:
            raise RuntimeError(f"Server từ chối ({r.status_code}): {server_said(r)}")
        return r.json()


class Reporter:
    """Gui tien do nhung khong gui qua day. Nem JobCancelled neu server bao huy."""

    def __init__(self, api, job_id, min_interval=1.0):
        self.api, self.job_id, self.min_interval = api, job_id, min_interval
        self.last_t, self.last_p = 0.0, -1

    def __call__(self, pct, msg, force=False):
        now = time.monotonic()
        gap = now - self.last_t
        due = gap >= self.min_interval
        jump = pct - self.last_p >= 5 and gap >= self.min_interval / 4  # nhay nhieu % thi bao som hon, van giu nhip
        if not force and pct < 100 and not (due or jump):
            return
        self.last_t, self.last_p = now, pct
        resp = self.api.update(self.job_id, progress=min(int(pct), 100), message=msg)
        try:  # server dong may thi bao thua hon: it may thi moi giay, tram may thi vai giay
            self.min_interval = max(0.5, min(float(resp.get("every") or self.min_interval), 15.0))
        except (TypeError, ValueError):
            pass
        if resp.get("cancel"):
            raise JobCancelled()


_v2 = None
_v2_lock = threading.Lock()  # hai viec cung bat dau thi van chung mot V2Engine
_api = None  # ServerApi dang chay; v2 di qua proxy kho cua server can header xac thuc cua may


def v2_engine():
    global _v2
    with _v2_lock:
        if _v2 is None:
            from agent.v2_engine import V2Engine
            _v2 = V2Engine(server_auth=(_api.auth_headers if _api else None),
                           server_verify=(_api.s.verify if _api else None))
        return _v2


def reset_v2():
    global _v2
    _v2 = None


def _sources_text(failed):
    """Doi [{path, error}] cua cac nguon khong sao luu duoc thanh chu de bao cho nguoi dung."""
    more = f" và {len(failed) - 3} mục khác" if len(failed) > 3 else ""
    return "; ".join(f"{f['path']} ({f['error']})" for f in failed[:3]) + more


MAX_LISTED = 200  # muc trong moi danh sach cua ket qua chi tiet, server chi giu 64 KB


def _list_all(job, title, items):
    """Thong bao cua job chi du cho vai muc. Danh sach day du gui kem luc bao xong, app hien o o Ket qua chi tiet."""
    if items:
        lines = [f"{x['path']}: {x['error']}" if isinstance(x, dict) else x for x in items[:MAX_LISTED]]
        if len(items) > MAX_LISTED:
            lines.append(f"… và {vn_int(len(items) - MAX_LISTED)} mục nữa")
        job.setdefault("_result", []).append("\n".join([f"{title} ({vn_int(len(items))}):", *lines]))


def _left_out(job, r):
    """Nhung gi ban sao luu nay khong co: file khong doc duoc, kho v2, nguon da chon nhung khong con. r la ket qua cua
    V2Engine.backup hoac perform_backup."""
    _list_all(job, "Không có trong bản này", r["missing"])
    n = r["stats"].get("skipped")
    text = f", bỏ qua {vn_int(n)} file không đọc được" if n else ""
    if r["kho_skipped"]:
        text += f". Không sao lưu kho v2: {', '.join(r['kho_skipped'])}"
    if r["missing"]:
        text += f". KHÔNG có trong bản này: {_sources_text(r['missing'])}"
    return text


def _extras(result):
    """SQL Server va Registry chi co trong ban .bkup chon toan bo."""
    s, parts = result["snapshot_summary"], []
    if s["databases"]:
        parts.append(f"{vn_int(len(s['databases']))} CSDL SQL Server")
    if s["registry"]:
        parts.append("Registry")
    return f", kèm {' và '.join(parts)}" if parts else ""


def _legacy_backup(api, job, rep):
    """Job khong co noi luu (lich cu, CLI): file dong goi vao .bkup hoac kho v2."""
    user, params = job["_user"], job.get("params") or {}
    if config.ENGINE == "v2":
        from core.anomaly import AnomalyDetected
        try:
            payload = v2_engine().backup(params.get("paths"), params.get("components"), progress_cb=rep,
                                         force=params.get("force") is True)
        except AnomalyDetected as e:
            raise RuntimeError(f"BẤT THƯỜNG - đã dừng, không gửi gì lên kho: {'; '.join(e.report['reasons'])}") from None
        _list_all(job, "File không đọc được", payload.pop("unreadable"))
        api.backup_done(job["id"], payload)
        s = payload["stats"]
        return (f"Sao lưu v2 xong: {vn_int(s['files'])} file, mẩu mới {vn_int(s['chunks_new'])}/{vn_int(s['chunks'])}, "
                f"gửi {vn_bytes(s['bytes_uploaded'])}, {vn_secs(s['seconds'])}" + _left_out(job, payload))
    result = backup_logic.perform_backup(user, paths=params.get("paths"),
                                         components=params.get("components"), progress_cb=rep)
    _list_all(job, "File không đọc được", result["unreadable"])
    api.backup_done(job["id"], {
        "filename": result["filename"], "size": result["size"], "sha256": result["sha256"],
        "snapshot_summary": result["snapshot_summary"], "stats": result["stats"],
        "paths": params.get("paths") or config.DEFAULT_BACKUP_PATHS, "components": result["components"],
    })
    s = result["stats"]
    return (f"Sao lưu xong: {vn_int(s['files'])} file{_extras(result)}, gửi {vn_bytes(s['bytes_uploaded'])}, "
            f"{vn_secs(s['seconds'])}" + _left_out(job, result))


def _scaled(rep, start, end):
    """Doi tien do 0-100 cua mot phan viec sang doan [start, end] cua ca job."""
    return lambda p, m: rep(start + (end - start) * min(max(p, 0), 100) / 100, m)


def _copy_files(paths, mode, params, rep, end):
    """Qua cong chan bat thuong roi chep ra noi luu. Tra ve (ket qua copy_to_destination, so giay)."""
    # Cong chan chay truoc khi chep, khong de file bi ma hoa de len ban sao tot.
    from core.anomaly import AnomalyDetected
    rep(1, "Kiểm tra dấu hiệu bất thường (file mồi, file bị mã hoá)…")
    copy_guard.check_targets(file_copy.plan_copy(paths, params["dest"], mode)[0])
    try:
        _, guard_entries = copy_guard.check(paths, force=params.get("force") is True)
    except AnomalyDetected as e:
        raise RuntimeError(f"BẤT THƯỜNG - đã dừng, không chép gì ra nơi lưu: {'; '.join(e.report['reasons'])}") from None
    t0 = time.perf_counter()
    r = file_copy.copy_to_destination(paths, params["dest"], mode, progress_cb=_scaled(rep, 0, end))
    secs = time.perf_counter() - t0
    try:
        copy_guard.save_baseline(paths, guard_entries)
        copy_guard.remember_targets(r["items"])
    except OSError as e:
        log.warning("Không lưu được mốc cổng chặn: %s", e)
    return r, secs


def handle_backup(api, job):
    """
    Thanh phan "files" duoc chep nguyen ra noi nguoi dung chon, thay ban cu hoac luu thanh ban moi. Cau hinh mang va he
    thong thi van vao .bkup hoac kho v2.
    """
    params = job.get("params") or {}
    rep = Reporter(api, job["id"])
    comps = list(params.get("components") or config.BACKUP_COMPONENTS)
    if "files" in comps and not params.get("dest"):
        return _legacy_backup(api, job, rep)
    sys_comps = [c for c in comps if c != "files"]
    full = set(comps) >= set(config.BACKUP_COMPONENTS)
    msgs = []
    if "files" in comps:
        paths, mode = params.get("paths") or [], params.get("copy_mode") or "replace"
        with job_locks.writing([it["place"] for it in file_copy.plan_copy(paths, params["dest"], mode)[0]], rep):
            r, secs = _copy_files(paths, mode, params, rep, 60 if sys_comps else 99)
        _list_all(job, "File không đọc được", r["skipped"])
        _list_all(job, "Không có trong bản sao này", r["failed"])
        api.backup_done(job["id"], {"engine": "copy", "copy": {**r, "skipped": r["skipped"][:500]}, "components": ["files"],
                                    "stats": {"seconds": round(secs, 2), "files": r["files"], "bytes_source": r["bytes"],
                                              "skipped": len(r["skipped"])}})
        replaced, n_skip = sum(1 for it in r["items"] if it["replaced"]), max(0, len(r["skipped"]) - len(r["failed"]))
        msgs.append(f"Chép {vn_int(r['files'])} file ({vn_bytes(r['bytes'])}) vào {r['dest']}"
                    + (f", thay thế {replaced} bản cũ" if replaced else "")
                    + (f", bỏ qua {vn_int(n_skip)} file không đọc được" if n_skip else "")
                    + (f". KHÔNG có trong bản sao này: {_sources_text(r['failed'])}" if r["failed"] else ""))
    if sys_comps:
        try:
            msgs.append(_backup_system(api, job, sys_comps, full, _scaled(rep, 60, 100) if msgs else rep))
        except Exception as e:
            if not msgs or isinstance(e, JobCancelled):
                raise
            raise RuntimeError(f"{msgs[0]}. Riêng cấu hình hệ thống CHƯA sao lưu được: {e}") from e
    return "Sao lưu xong: " + "; ".join(msgs)


def _backup_system(api, job, sys_comps, full, rep):
    """Phan cau hinh he thong cua mot job co noi luu file rieng. Tra ve dong ket qua."""
    user, params = job["_user"], job.get("params") or {}
    if config.ENGINE == "v2":
        from core.anomaly import AnomalyDetected
        try:
            payload = v2_engine().backup(None, sys_comps, progress_cb=rep, force=params.get("force") is True)
        except AnomalyDetected as e:
            raise RuntimeError(f"BẤT THƯỜNG - đã dừng, không gửi gì lên kho: {'; '.join(e.report['reasons'])}") from None
        api.backup_done(job["id"], payload)
        s = payload["stats"]
        return (f"cấu hình hệ thống lên kho v2 (mẩu mới {vn_int(s['chunks_new'])}/{vn_int(s['chunks'])}, "
                f"gửi {vn_bytes(s['bytes_uploaded'])}, {vn_secs(s['seconds'])})")
    result = backup_logic.perform_backup(user, components=sys_comps, progress_cb=rep, full=full)
    api.backup_done(job["id"], {
        "filename": result["filename"], "size": result["size"], "sha256": result["sha256"],
        "snapshot_summary": result["snapshot_summary"], "stats": result["stats"],
        "paths": [], "components": result["components"],
    })
    s = result["stats"]
    return (f"cấu hình hệ thống ({len(sys_comps)} thành phần{_extras(result)}) "
            f"vào {result['filename']}, gửi {vn_bytes(s['bytes_uploaded'])}, {vn_secs(s['seconds'])}"
            + _left_out(job, result))


def handle_restore(api, job):
    user, params = job["_user"], job.get("params") or {}
    if not params.get("filename"):
        raise ValueError("Job khôi phục thiếu tên file")
    rep = Reporter(api, job["id"])
    from agent.v2_engine import is_v2_name
    if params.get("include") and not is_v2_name(params["filename"]):
        raise ValueError("Chỉ tải từng file được với bản sao lưu kho v2")
    if params["filename"].startswith("copy_"):
        return _restore_copy(job, rep, api.others)
    if is_v2_name(params["filename"]):
        r = v2_engine().restore(params["filename"], params, progress_cb=rep, others=api.others)
        _list_changes(job, r)
        _raise_file_errors(r, r.get("files", r.get("to_add_or_overwrite", 0)))
        cloud = " từ cloud" if params.get("from_cloud") else ""
        if r.get("selected"):
            if r["dry_run"]:
                return f"Chạy thử tải về: {vn_int(r['to_add_or_overwrite'])} file sẽ được ghi vào {r['target']}"
            return (f"Tải về{cloud} xong: {vn_int(r['files'])} file ({vn_bytes(r['bytes'])}) từ {vn_int(r['selected'])} mục "
                    f"đã chọn, vào {r['target']}")
        head = f"Chạy thử{cloud}" if r["dry_run"] else f"Khôi phục{cloud or ' v2'} xong"
        return _restore_done(f"{head}: ghi {vn_int(r['to_add_or_overwrite'])}, giữ nguyên {vn_int(r['unchanged'])}, "
                             f"xoá {vn_int(r['deleted'])}", r)

    def progress(p, m):
        rep(p, m)
        if p >= 100 and not params.get("dry_run"):
            # Bao xong truoc khi doi IP / tuong lua, vi buoc do co the cat ket noi toi server.
            api.update(job["id"], status="completed", progress=100, message=m, completed=True)

    res = restore_logic.perform_restore(
        user, params["filename"], progress_cb=progress, dry_run=bool(params.get("dry_run")),
        delete_extra=bool(params.get("delete_extra")), target_dir=params.get("target_dir") or None,
        restore_system=params.get("restore_system", True))
    _list_changes(job, res)
    s = res["compare_result"]["summary"]
    _raise_file_errors(res, max(0, s["to_add"] + s["to_overwrite"]
                                - (0 if params.get("target_dir") else res.get("errors_count", 0))))
    return _restore_done(_restore_counts(s, params), res)


def _restore_counts(s, params):
    """Dong ket qua chung cho ban .bkup va ban chep file."""
    head = "Chạy thử" if params.get("dry_run") else "Khôi phục xong"
    return (f"{head}: thêm {vn_int(s['to_add'])}, ghi đè {vn_int(s['to_overwrite'])}, "
            f"{'xoá' if params.get('delete_extra') else 'thừa (giữ lại)'} {vn_int(s['to_delete'])}, "
            f"giữ nguyên {vn_int(s['unchanged'])}")


def _list_changes(job, r):
    """Danh sach day du cua mot lan khoi phuc hoac chay thu, xem _list_all."""
    for title, key in (("Cấu hình hệ thống sẽ đổi", "system_diffs"), ("Cấu hình hệ thống còn khác bản sao lưu", "system_left"),
                       ("File lỗi", "errors"), ("File thừa không xoá được", "delete_errors"),
                       ("Sẽ xoá", "delete_paths"), ("Sẽ ghi", "write_paths")):
        _list_all(job, title, r.get(key))


def _raise_file_errors(r, done):
    """Vai file khong ghi duoc (dang mo, het quyen): cac file khac da khoi phuc xong, job van bao that bai kem ten
    file."""
    if r.get("errors_count"):
        sample = "; ".join(f"{e['path']}: {e['error']}" for e in r["errors"][:3])
        raise RuntimeError(f"Đã khôi phục {vn_int(done)} mục nhưng {vn_int(r['errors_count'])} file lỗi - {sample}")


def _first(items, limit=3):
    return "; ".join(items[:limit]) + ("…" if len(items) > limit else "")


def _refused():
    """Thieu quyen quan tri thi Windows tu choi moi lenh doi cau hinh, nen ly do nay phai dung dau thong bao loi."""
    from shared.fsacl import is_elevated
    return "" if is_elevated() else "Agent không có quyền quản trị nên Windows từ chối đổi cấu hình. "


def _restore_done(msg, r):
    msg += _restore_notes(r)
    if r.get("system_left") and _refused():
        raise RuntimeError(_refused() + msg)
    return msg


def _restore_notes(r):
    notes = ""
    if r.get("dry_run") and r.get("system_diffs"):
        notes += f"; cấu hình hệ thống khác {len(r['system_diffs'])} mục: {_first(r['system_diffs'])}"
    if r.get("system_left"):
        notes += f"; cấu hình hệ thống còn {len(r['system_left'])} mục khác bản sao lưu: {_first(r['system_left'])}"
    elif r.get("system_applied"):
        notes += "; đã áp cấu hình hệ thống"
    if r.get("databases"):
        notes += (f"; {vn_int(r['databases'])} CSDL SQL Server {'sẽ ' if r['dry_run'] else ''}nằm trong "
                  f"{os.path.join(r['target'], '_sql')}")
    if r.get("delete_errors"):
        notes += f"; {vn_int(len(r['delete_errors']))} file thừa không xoá được (đang mở?)"
    if r.get("kept_unreadable"):
        notes += f"; giữ {vn_int(r['kept_unreadable'])} file lúc sao lưu không đọc được"
    if r.get("kept_own"):
        notes += f"; để nguyên {vn_int(r['kept_own'])} file của kho v2 và hệ thống sao lưu trên máy"
    if r.get("delete_skipped"):
        notes += f"; {r['delete_skipped']}"
    return notes


def _restore_copy(job, rep, others=lambda: False):
    """Ban sao luu kieu chep file: chep nguoc tu noi luu ve vi tri goc hoac thu muc khac."""
    params = job.get("params") or {}
    items = params.get("copy_items") or []
    if not items:
        raise ValueError("Bản sao lưu không có danh sách mục đã chép")
    target = params.get("target_dir") or None
    with job_locks.writing([target] if target else [it["source"] for it in items if it.get("source")], rep,
                           reading=[it["target"] for it in items if it.get("target")]):
        s = job_locks.restore_past_locks(lambda: file_copy.restore_copies(
            items, target_dir=target, delete_extra=bool(params.get("delete_extra")), dry_run=bool(params.get("dry_run")),
            progress_cb=rep), others, rep)
    _list_changes(job, s)
    if len(s["missing"]) == len(items):
        raise FileNotFoundError("Không còn bản sao nào ở nơi lưu: " + ", ".join(s["missing"][:3]))
    _raise_file_errors(s, max(0, s["to_add"] + s["to_overwrite"] - s.get("errors_count", 0)))
    msg = _restore_counts(s, params)
    if s["missing"]:
        msg += f"; không tìm thấy bản sao: {', '.join(s['missing'][:3])}"
    return msg + _restore_notes(s)


# --- mang: profile va router

def handle_net_capture(api, job):
    """Chup cau hinh mang hien tai cua may nay thanh mot profile luu tren server."""
    from agent import system_state
    params = job.get("params") or {}
    rep = Reporter(api, job["id"])
    comps = params.get("components") or []
    with job_locks.system(rep):
        rep(10, f"Đang ghi nhận cấu hình mạng: {', '.join(comps)}", force=True)
        state = system_state.capture_system_state(comps)
    state.pop("wifi", None)
    rep(80, "Đang lưu profile lên server…", force=True)
    r = api.post(job["id"], "net_profile", {"state": state})
    ads = state.get("adapters") or []
    more = f" và {len(ads) - 3} card khác" if len(ads) > 3 else ""
    return (f"Đã {'chụp lại' if params.get('profile_id') else 'lưu'} profile '{r.get('name')}': {len(ads)} card mạng"
            + (f" ({', '.join(a['name'] for a in ads[:3])}{more})" if ads else ""))


def handle_net_apply(api, job):
    """Ap mot profile: so voi cau hinh hien tai roi chi chay cac buoc khac biet. dry_run thi chi hien ke hoach."""
    rep = Reporter(api, job["id"])
    with job_locks.system(rep):
        return _net_apply(api, job, rep)


def _net_apply(api, job, rep):
    from agent import netplan, system_state
    params = job.get("params") or {}
    state = job.get("_profile") or {}
    only = params.get("components") or state.get("components") or None
    rep(10, "Đang đọc cấu hình hiện tại để so sánh…", force=True)
    current = system_state.capture_system_state(only)
    steps, warnings = netplan.build_plan(state, current, params.get("map") or {}, only)
    plan_text = netplan.render(steps, warnings)
    name = params.get("profile_name") or "?"
    note = f"; {len(warnings)} cảnh báo: {_first(warnings)}" if warnings else ""
    if params.get("dry_run"):
        api.update(job["id"], result=plan_text)
        return f"Chạy thử profile '{name}': {len(steps)} bước sẽ áp, xem chi tiết kế hoạch{note}"
    if not steps:
        api.update(job["id"], result=plan_text)
        cards = netplan.match_adapters(state.get("adapters", []), current.get("adapters", []), params.get("map"))
        if warnings and not any(new for _, new, _ in cards):
            raise RuntimeError(f"Chưa áp được gì từ profile '{name}': {_first(warnings)}")
        return f"Profile '{name}': " + (f"các phần ghép được đã đúng như profile{note}" if warnings
                                        else "máy đã đúng như profile, không cần thay đổi")
    logs = []
    head = f"Đã áp profile '{name}': {len(steps)} bước{note}"
    early = any(st.kind == "adapter" for st in steps)
    if early:
        # Doi IP co the cat ket noi toi server nen bao xong truoc, nhu khi khoi phuc.
        api.update(job["id"], status="completed", progress=100, message=head, completed=True, result=plan_text)
    else:
        rep(50, f"Đang áp {len(steps)} bước…", force=True)
    netplan.apply(steps, log=logs.append)
    # Netsh bi tu choi thi khong nem loi: doc lai may, buoc nao con trong ke hoach la chua ap duoc
    current = system_state.capture_system_state(only)
    left = [st.title for st in netplan.build_plan(state, current, params.get("map") or {}, only)[0]]
    logs += [f"CHƯA ÁP ĐƯỢC: {title}" for title in left]
    final = plan_text + "\n\n--- Kết quả ---\n" + "\n".join(logs)
    # Job da ket thuc (early) thi phai kem status server moi nhan ket qua. Chua ket thuc thi chi gui ket qua.
    api.update(job["id"], **({"status": "completed"} if early else {}), result=final)
    if left:
        raise RuntimeError(f"{_refused()}{len(left)} bước chưa áp được: {_first(left)}")
    return head


def _router_conn(job):
    conn = dict(job.get("_router") or {})
    if not conn.get("host"):
        raise ValueError("Thiếu thông tin kết nối router")
    return conn


def _one_at_a_time(handler):
    def run(api, job):
        with job_locks.router(_router_conn(job)["host"], Reporter(api, job["id"])):
            return handler(api, job)
    return run


@_one_at_a_time
def handle_router_test(api, job):
    from agent import mikrotik
    rep = Reporter(api, job["id"])
    conn = _router_conn(job)
    rep(20, f"Đang kết nối SSH {conn['host']}:{conn.get('port', 22)}…", force=True)
    with mikrotik.MikroTik(**conn) as r:
        info = r.info()
    api.post(job["id"], "router_info", {"info": info})
    return (f"Kết nối được router '{info['identity']}' - RouterOS {info['version']}, {info['board']} "
            f"({info['architecture']}), chạy {info['uptime']}")


@_one_at_a_time
def handle_router_backup(api, job):
    from agent import mikrotik
    params = job.get("params") or {}
    rep = Reporter(api, job["id"])
    conn = _router_conn(job)
    rep(5, f"Đang kết nối SSH {conn['host']}:{conn.get('port', 22)}…", force=True)
    res = mikrotik.backup(conn, want_binary=params.get("binary", True) is not False, progress=lambda p, m: rep(p, m, force=True))
    rep(90, "Đang gửi bản sao lưu router về kho…", force=True)
    api.post(job["id"], "router_done", res, timeout=300)
    info = res["info"]
    nbin, missing = len(res["binary_b64"]) * 3 // 4, mikrotik.missing_menus(res["rsc"])
    return (f"Sao lưu router '{info['identity']}' (RouterOS {info['version']}) xong: "
            f"cấu hình {vn_int(res['rsc'].count(chr(10)))} dòng"
            + (f" + file .backup {vn_bytes(nbin)}" if nbin else "")
            + (f"; router xuất không kịp nên bản .rsc thiếu {_first(missing)}" if missing else ""))


@_one_at_a_time
def handle_router_restore(api, job):
    import base64
    from agent import mikrotik
    params = job.get("params") or {}
    rep = Reporter(api, job["id"])
    conn, payload = _router_conn(job), job.get("_payload") or {}
    rep(10, f"Đang kết nối SSH {conn['host']}:{conn.get('port', 22)}…", force=True)
    with mikrotik.MikroTik(**conn) as r:
        if params.get("mode") == "binary":
            rep(40, "Đang tải file .backup lên router và nạp (router sẽ khởi động lại)…", force=True)
            ok, out = r.load_backup(base64.b64decode(payload.get("binary_b64") or ""))
        else:
            rep(40, "Đang tải script .rsc lên router và chạy /import…", force=True)
            ok, out = r.import_rsc(payload.get("rsc") or "")
    api.update(job["id"], result=out[-60000:])
    why = mikrotik.last_line(out)
    if params.get("mode") == "binary":
        if not ok:
            raise RuntimeError(f"Router không nạp bản .backup: {why}")
        return "Đã nạp bản .backup - router đang khởi động lại, chờ 1-2 phút rồi bấm Kiểm tra kết nối"
    if not ok:
        raise RuntimeError(f"Router dừng nhập script: {why}. Những dòng trước chỗ lỗi đã được áp"
                           + (". Muốn đưa cả cấu hình về như cũ thì nạp file .backup" if "already" in why else ""))
    return "Đã nhập script .rsc vào router (gộp với cấu hình hiện có) - xem kết quả chi tiết"


def _need_v2():
    if config.ENGINE != "v2":
        raise RuntimeError("Việc này cần ENGINE=v2 (kho v2) trong agent_config.txt")
    return v2_engine()


def handle_verify(api, job):
    """Khoi phuc thu vai file ngau nhien tu snapshot moi nhat va so SHA-256. Sai thi job that bai."""
    params = job.get("params") or {}
    rep = Reporter(api, job["id"])
    eng = _need_v2()
    rep(5, "Đang khôi phục thử vài file ngẫu nhiên từ snapshot mới nhất…", force=True)
    r = eng.verify(sample=int(params.get("sample") or 20), progress_cb=rep)
    msg = (f"Khôi phục thử snapshot {r['snapshot'][:12]} ({str(r['snapshot_time'])[:16]}): "
           f"{vn_int(r['ok'])}/{vn_int(r['checked'])} file khớp SHA-256, {vn_bytes(r['bytes'])}, {vn_secs(r['seconds'])}")
    if r["result"] != "OK":
        raise RuntimeError(msg + "; LỖI: " + "; ".join(f"{f['path']}: {f['error']}" for f in r["failed"][:3]))
    return msg


def handle_check(api, job):
    params = job.get("params") or {}
    rep = Reporter(api, job["id"])
    eng = _need_v2()
    full = bool(params.get("full"))
    rep(5, "Đang kiểm tra toàn vẹn kho " + ("(đầy đủ: giải mã từng mẩu)…" if full else "(nhanh: SHA-256 + cấu trúc)…"), force=True)
    r = eng.check(full=full, progress_cb=rep)
    msg = (f"Kiểm tra kho {'đầy đủ' if full else 'nhanh'}: {vn_int(r['packs'])} pack, {vn_int(r['chunks'])} mẩu, "
           f"{vn_int(r['snapshots'])} snapshot")
    if r["errors"]:
        raise RuntimeError(f"KHO CÓ LỖI ({len(r['errors'])}): " + "; ".join(r["errors"][:3]))
    return msg + " - toàn vẹn"


def handle_os_image(api, job):
    from agent import os_image
    rep, said = Reporter(api, job["id"]), []
    try:
        with job_locks.image(rep):
            folder, size = os_image.create((job.get("params") or {}).get("target"), rep, said)
    finally:
        job["_result"] = ["\n".join(said)] if said else []
    return f"Đã tạo ảnh hệ điều hành tại {folder}, {vn_bytes(size)}"


HANDLERS = {"backup": handle_backup, "restore": handle_restore, "verify": handle_verify, "check": handle_check,
            "net_capture": handle_net_capture, "net_apply": handle_net_apply,
            "router_test": handle_router_test, "router_backup": handle_router_backup, "router_restore": handle_router_restore,
            "os_image": handle_os_image}


def _error_text(e):
    """Loi mang cua requests la tieng Anh kem dia chi noi bo ("HTTPConnectionPool(host=...): Max retries exceeded..."),
    khong dua nguyen van len app."""
    if isinstance(e, requests.Timeout):
        return "server không trả lời kịp khi gửi / nhận dữ liệu"
    if isinstance(e, requests.ConnectionError):
        return "mất kết nối tới server giữa chừng"
    if isinstance(e, OSError) and e.filename:
        return file_error(e, e.filename)
    return os_reason(e) or type(e).__name__


def run_job(api, job):
    jid, jtype = job["id"], job.get("job_type")

    def finish(status, message, **kw):
        if job.get("_result"):
            kw["result"] = "\n\n".join(job["_result"])
        api.update(jid, status=status, message=message, completed=True, **kw)
    log.info("Nhận job #%s (%s)", jid, jtype)
    if isinstance(job.get("_user"), dict):
        job["_user"]["_auth_headers"] = api.auth_headers()  # gui va tai file .bkup bang khoa cua may
    try:
        handler = HANDLERS.get(jtype)
        if handler is None:
            raise ValueError(f"Loại job không hỗ trợ: {jtype}")
        # Bao ngay khi nhan viec. Neu hoi viec tiep ma server chua thay lan bao nay, no tuong job mat tren duong va giao
        # lai.
        Reporter(api, jid)(0, "Máy đã nhận việc", force=True)
        msg = handler(api, job)
        finish("completed", msg, progress=100)
        log.info("Job #%s xong: %s", jid, msg)
    except JobCancelled:
        api.update(jid, status="cancelled", message="Đã huỷ theo yêu cầu", completed=True)
        log.info("Job #%s đã huỷ", jid)
    except Exception as e:  # noqa: BLE001 - loi gi cung bao ve server
        log.error("Job #%s lỗi: %s\n%s", jid, e, traceback.format_exc())
        finish("failed", f"Lỗi: {_error_text(e)}")


ENROLL_RECHECK = 60      # giay; chua co ma dang ky dung duoc thi doc lai agent_config.txt theo nhip nay
ENROLL_WARN_EVERY = 600  # giay; nhac loi "can ma dang ky" toi da mot lan trong khoang nay, khoi day log


def _wait(stop, seconds):
    if stop is not None:
        stop.wait(seconds)
    else:
        time.sleep(seconds)


def try_enroll(api, identity, refused):
    """Dang ky bang ma dang co, moi lan deu doc lai agent_config.txt. Dang ky xong thi xoa ma khoi file do.

    Khong dung lai ma da dung lan truoc (may bi go tren app thi khong tu quay lai) hay ma server da tu choi (`refused`
    giu dau van tay cac ma do).
    Tra ve True neu da dang ky, False neu khong co ma dung duoc hoac bi tu choi, None neu loi tam thoi (mat mang, server
    ban) va nen thu lai."""
    from agent.identity import EnrollError, code_fingerprint, current_enroll_code, forget_enroll_code
    code = current_enroll_code()
    fp = code_fingerprint(code) if code else None
    if not code or fp == identity.enrolled_with or fp in refused:
        return False
    try:
        identity.enroll(config.SERVER_URL, code, session=api.s, verify=api.s.verify)
    except EnrollError as e:
        if e.retry:
            log.warning("Đăng ký máy lỗi tạm thời: %s", e)
            return None
        refused.add(fp)
        log.error("Mã đăng ký bị từ chối: %s", e)
        return False
    api.apply_auth()
    reset_v2()
    forget_enroll_code()
    return True


def ensure_enrolled(api, identity, stop=None):
    """Dang ky may neu chua co khoa.

    Chua co ma dung duoc thi cho va doc lai agent_config.txt moi phut, nen quan tri dan ma vao la chay, khong phai khoi
    dong lai agent. Loi mang thi thu lai, cho lau dan.
    Tra ve True khi da dang ky, False neu `stop` duoc dat truoc do."""
    if identity.enrolled:
        return True
    refused, backoff, warned = set(), 5, None
    while not (stop is not None and stop.is_set()):
        ok = try_enroll(api, identity, refused)
        if ok:
            return True
        if ok is None:
            _wait(stop, backoff)
            backoff = min(backoff * 2, 120)
            continue
        if warned is None or time.monotonic() - warned >= ENROLL_WARN_EVERY:
            log.error("Máy chưa đăng ký và chưa có mã đăng ký dùng được. Tạo mã ở app quản trị: Máy trạm > Thêm máy, "
                      "rồi điền AGENT_TOKEN=<mã> vào %s (agent tự đọc lại mỗi phút).", config.AGENT_CONFIG_FILE)
            warned = time.monotonic()
        _wait(stop, ENROLL_RECHECK)
    return False


def main_loop():
    global _api
    from agent.control import ControlChannel
    from agent.identity import EnrollError, Identity, scrub_enroll_code
    from agent.net_recovery import NetRecovery
    try:
        identity = Identity()
    except EnrollError as e:
        log.error("%s", e)
        sys.exit(2)
    scrub_enroll_code(identity)  # xoa token tai khoan ban cu hoac ma da dung con sot trong agent_config.txt
    api = ServerApi(config.SERVER_URL, identity)
    _api = api
    if config.SERVER_URL.split("//", 1)[-1].startswith(("127.", "localhost")):
        log.info("SERVER_URL là %s: agent chỉ nói chuyện được với server CÙNG máy. Máy khác: dùng IP/tên Tailscale "
                 "của server (app quản trị > Máy trạm > Thêm máy).", config.SERVER_URL)
    ensure_enrolled(api, identity)
    wait = max(0.0, config.AGENT_LONG_POLL)
    api.polling_jobs = wait > 0  # kenh dieu khien doi lan hoi viec dau de biet co can long-poll rieng khong
    ControlChannel(api).start()
    if config.AUTO_NET_RECOVERY > 0 and config.IS_WINDOWS:
        NetRecovery(api).start()
    slots = JobSlots(lambda job: run_job(api.for_job(), job))
    api.on_limit, api.others = slots.set_limit, lambda: len(slots.held()) > 1
    startup, lost, backoff = True, False, config.AGENT_POLL_INTERVAL
    refused, warned = set(), None
    log.info("Kết nối server %s (%s)", config.SERVER_URL,
             f"chờ việc tối đa {wait:g} giây/lần" if wait else f"hỏi việc mỗi {config.AGENT_POLL_INTERVAL:g} giây")
    while True:
        if slots.full():
            api.busy.set()  # khong hoi viec nua nen kenh dieu khien tu giu long-poll
            slots.wait_free()
            api.busy.clear()
        try:
            # Moi chay hay vua mat ket noi thi hoi mot luot ngan, noi duoc la bao ngay chu khong doi het long-poll
            job = api.poll(startup=startup, wait=min(wait, 1) if startup or lost else wait, held=slots.held())
            if startup or lost:
                log.info("%s server - máy #%s", "Đã kết nối" if startup else "Đã nối lại với", identity.agent_id)
            startup, lost, backoff = False, False, config.AGENT_POLL_INTERVAL
            if job:
                slots.start(job)
                continue
            if wait:
                continue  # long-poll da cho roi nen hoi lai ngay
        except AgentUnauthorized as e:
            # Khoa bi tu choi nghia la may da bi go khoi he thong. Khong tu dang ky lai bang ma cu, neu khong viec go
            # may khong co tac dung. Chi dang ky lai khi quan tri dan ma moi vao agent_config.txt.
            if try_enroll(api, identity, refused):
                startup = True
                continue
            if warned is None or time.monotonic() - warned >= ENROLL_WARN_EVERY:
                log.error("Server từ chối khoá của máy: %s. Agent không tự đăng ký lại bằng mã cũ; muốn dùng tiếp, tạo "
                          "mã đăng ký mới ở app quản trị (Máy trạm > Thêm máy) rồi điền AGENT_TOKEN=<mã> vào %s "
                          "(agent tự đọc lại mỗi phút).", e, config.AGENT_CONFIG_FILE)
                warned = time.monotonic()
            backoff = ENROLL_RECHECK
        except AgentDisabled as e:
            log.error("%s", e)
            backoff = 60
        except ServerBusy as e:
            log.debug("%s", e)
            time.sleep(e.retry_after)
            continue
        except requests.RequestException as e:
            log.warning("Mất kết nối server: %s", offline_reason(e, config.SERVER_URL))
            lost, backoff = True, min(backoff * 2, 60)
        except Exception:  # noqa: BLE001 - tra loi la (proxy tra HTML, JSON hong...) khong duoc lam chet agent
            log.exception("Lỗi không mong đợi khi hỏi việc - thử lại sau %s giây", backoff)
            backoff = min(backoff * 2, 60)
        time.sleep(backoff)


def _clean_temp():
    """Lan chay truoc bi tat ngang thi thu muc tam con du lieu da giai ma, SQL va Registry da xuat ra. Luc khoi dong
    chua co viec nao dang chay nen xoa het duoc."""
    for d in (config.BACKUP_TEMP_DIR, config.RESTORE_TEMP_DIR):
        for name in os.listdir(d):
            log.info("Dọn dữ liệu tạm của lần chạy bị ngắt: %s", name)
            file_copy.discard(os.path.join(d, name))


def main():
    setup_logging("agent", config.LOGS_DIR)
    config.ensure_dirs()
    log.info("BACKUP AGENT %s - máy %s", config.VERSION, platform.node())
    alone = hold_alone(os.path.join(config.WORK_DIR, "agent.lock"))
    if not alone:  # chay tiep se don thu muc tam va lam server giao lai viec ma agent kia dang lam do
        log.error("Agent ở thư mục này đang chạy rồi (tác vụ cài sẵn hoặc cửa sổ khác) nên không chạy thêm")
        sys.exit(2)
    if config.SERVER_CA not in ("", "0") and not os.path.isfile(config.SERVER_CA):
        log.error("Không thấy file CA %s. Sửa dòng SERVER_CA trong %s", config.SERVER_CA, config.AGENT_CONFIG_FILE)
        sys.exit(2)
    _clean_temp()
    try:
        main_loop()
    except KeyboardInterrupt:
        log.info("Dừng agent")


if __name__ == "__main__":
    main()
