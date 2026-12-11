"""
Agent - chay tren may can backup (trong do an: PC o nha, cung may voi server).

  - Poll server moi AGENT_POLL_INTERVAL giay lay job CUA chinh user so huu token.
  - Moi lan poll gui kem ten may/phien ban -> web hien agent online/offline.
  - Bao tien do toi da ~2 lan/giay; server tra ve co 'cancel' khi nguoi dung bam Huy.
  - Lan poll dau tien (startup=1): server danh dau cac job 'running' cu la that bai.

Chay:  python -m agent.agent      (hoac agent\\start_agent.bat)
"""
import logging
import os
import platform
import sys
import time
import traceback

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests  # noqa: E402

from shared import config  # noqa: E402
from shared.log import setup_logging  # noqa: E402
from shared.text import vn_int, vn_mb, vn_num  # noqa: E402
from agent import backup_logic, folder_browser, restore_logic  # noqa: E402
from agent.backup_logic import JobCancelled  # noqa: E402

# Cum tu trong message job -> server/notify.py doi muc thong bao sang "warn" (job van "completed")
AUTO_EXCLUDED_MARK = "TỰ BỎ QUA"           # sao luu: gap thu muc kho / file bi mat trong nguon
RESTORE_FAILED_MARK = "KHÔNG GHI ĐƯỢC"     # khoi phuc: vai file dang bi chuong trinh khac mo

log = logging.getLogger("agent")


class ServerApi:
    def __init__(self, url, token):
        self.url = url.rstrip("/")
        self.s = requests.Session()
        self.s.headers.update({
            "X-Auth-Token": token,
            "X-Agent-Host": platform.node(),
            "X-Agent-Version": config.VERSION,
            "X-Agent-Platform": platform.platform(),
            "X-Agent-Browser-Port": str(config.BROWSER_PORT),
        })

    def poll(self, startup=False):
        r = self.s.get(f"{self.url}/api/jobs/poll", params={"startup": int(startup)}, timeout=15)
        if r.status_code == 401:
            raise PermissionError("AGENT_TOKEN không hợp lệ")
        r.raise_for_status()
        return r.json().get("job")

    def update(self, job_id, **data):
        try:
            r = self.s.post(f"{self.url}/api/jobs/{job_id}/update", json=data, timeout=10)
            return r.json() if r.ok else {}
        except requests.RequestException as e:
            log.warning("Không gửi được tiến độ job #%s: %s", job_id, e)
            return {}

    def backup_done(self, job_id, payload):
        r = self.s.post(f"{self.url}/api/jobs/{job_id}/backup_done", json=payload, timeout=30)
        r.raise_for_status()


class Reporter:
    """Gui tien do co gioi han tan suat; nem JobCancelled neu server bao huy."""

    def __init__(self, api, job_id, min_interval=0.5):
        self.api, self.job_id, self.min_interval = api, job_id, min_interval
        self.last_t, self.last_p = 0.0, -1

    def __call__(self, pct, msg, force=False):
        now = time.monotonic()
        if not force and pct < 100 and now - self.last_t < self.min_interval and pct - self.last_p < 5:
            return
        self.last_t, self.last_p = now, pct
        resp = self.api.update(self.job_id, progress=min(int(pct), 100), message=msg)
        if resp.get("cancel"):
            raise JobCancelled()


_v2 = None


def v2_engine():
    global _v2
    if _v2 is None:
        from agent.v2_engine import V2Engine
        _v2 = V2Engine()
    return _v2


def handle_backup(api, job):
    user, params = job["_user"], job.get("params") or {}
    rep = Reporter(api, job["id"])
    if config.ENGINE == "v2":
        from core.anomaly import AnomalyDetected
        try:
            payload = v2_engine().backup(params.get("paths"), params.get("components"), progress_cb=rep)
        except AnomalyDetected as e:
            raise RuntimeError(f"BẤT THƯỜNG - đã dừng, không gửi gì lên kho: {'; '.join(e.report['reasons'])}") from None
        api.backup_done(job["id"], payload)
        s = payload["stats"]
        msg = (f"Sao lưu v2 xong: {vn_int(s['files'])} file, mẩu mới {vn_int(s['chunks_new'])}/{vn_int(s['chunks'])}, "
               f"gửi {vn_mb(s['bytes_uploaded'])}, {vn_num(s['seconds'])} giây")
        if s.get("auto_excluded"):
            what = {"repo": "thư mục kho sao lưu", "excluded": "file bí mật: mật khẩu kho / khoá riêng"}
            msg += (f". {AUTO_EXCLUDED_MARK} {len(s['auto_excluded'])} mục (không bao giờ sao lưu kho vào chính nó "
                    f"hay chìa khoá giải mã): "
                    + "; ".join(f"{x['path']} ({what.get(x['reason'], x['reason'])})" for x in s["auto_excluded"][:5])
                    + ". Nên bỏ chúng khỏi danh sách thư mục sao lưu")
        return msg
    result = backup_logic.perform_backup(user, paths=params.get("paths"),
                                         components=params.get("components"), progress_cb=rep)
    api.backup_done(job["id"], {
        "filename": result["filename"], "size": result["size"], "sha256": result["sha256"],
        "snapshot_summary": result["snapshot_summary"], "stats": result["stats"],
        "paths": params.get("paths") or config.DEFAULT_BACKUP_PATHS, "components": result["components"],
    })
    s = result["stats"]
    return (f"Sao lưu xong: {vn_int(s['files'])} file, gửi {vn_mb(s['bytes_uploaded'])}, "
            f"{vn_num(s['seconds'])} giây" + (f", bỏ qua {s['skipped']} file" if s["skipped"] else ""))


def handle_restore(api, job):
    user, params = job["_user"], job.get("params") or {}
    if not params.get("filename"):
        raise ValueError("Job khôi phục thiếu tên file")
    rep = Reporter(api, job["id"])
    from agent.v2_engine import is_v2_name
    if is_v2_name(params["filename"]):
        r = v2_engine().restore(params["filename"], params, progress_cb=rep)
        head = "Chạy thử" if r["dry_run"] else "Khôi phục v2 xong"
        errs = r.get("errors") or []
        msg = (f"{head}: ghi {vn_int(r['to_add_or_overwrite'] - len(errs))}, giữ nguyên {vn_int(r['unchanged'])}, "
               f"xoá {vn_int(r['deleted'])}" + ("; đã áp cấu hình hệ thống" if r["system_applied"] else ""))
        if r.get("protected"):
            msg += f"; không đụng tới thư mục kho trong bản sao lưu: {', '.join(r['protected'][:3])}"
        if errs:
            msg += (f". {RESTORE_FAILED_MARK} {vn_int(len(errs))} file (đã bỏ qua, phần còn lại vẫn khôi phục): "
                    + "; ".join(f"{x['path']} - {x['error']}" for x in errs[:3])
                    + (f"; … và {vn_int(len(errs) - 3)} file khác" if len(errs) > 3 else "")
                    + ". Đóng chương trình đang mở các file đó rồi khôi phục lại")
        return msg

    def progress(p, m):
        rep(p, m)
        if p >= 100 and not params.get("dry_run"):
            # Bao xong TRUOC khi doi IP/firewall (co the cat ket noi toi server)
            api.update(job["id"], status="completed", progress=100, message=m, completed=True)

    res = restore_logic.perform_restore(
        user, params["filename"], progress_cb=progress, dry_run=bool(params.get("dry_run")),
        delete_extra=bool(params.get("delete_extra")), target_dir=params.get("target_dir") or None,
        restore_system=params.get("restore_system", True))
    s = res["compare_result"]["summary"]
    head = "Chạy thử" if res["dry_run"] else "Khôi phục xong"
    msg = (f"{head}: thêm {s['to_add']}, ghi đè {s['to_overwrite']}, "
           f"{'xoá' if params.get('delete_extra') else 'thừa (giữ lại)'} {s['to_delete']}, "
           f"giữ nguyên {s['unchanged']}")
    if res["system_diffs"]:
        msg += f"; cấu hình hệ thống khác {len(res['system_diffs'])} mục"
    return msg


def _need_v2():
    if config.ENGINE != "v2":
        raise RuntimeError("Việc này cần ENGINE=v2 (kho v2) trong agent_config.txt")
    return v2_engine()


def handle_verify(api, job):
    """Tuan 6: khoi phuc thu vai file ngau nhien tu snapshot moi nhat, so SHA-256. Loi -> job that bai -> Telegram."""
    params = job.get("params") or {}
    rep = Reporter(api, job["id"])
    eng = _need_v2()
    rep(5, "Đang khôi phục thử vài file ngẫu nhiên từ snapshot mới nhất…", force=True)
    r = eng.verify(sample=int(params.get("sample") or 20))
    msg = (f"Khôi phục thử snapshot {r['snapshot'][:12]} ({str(r['snapshot_time'])[:16]}): "
           f"{vn_int(r['ok'])}/{vn_int(r['checked'])} file khớp SHA-256, {vn_mb(r['bytes'])}, {vn_num(r['seconds'])} giây")
    if r["result"] != "OK":
        raise RuntimeError(msg + "; LỖI: " + "; ".join(f"{f['path']}: {f['error']}" for f in r["failed"][:3]))
    return msg


def handle_check(api, job):
    params = job.get("params") or {}
    rep = Reporter(api, job["id"])
    eng = _need_v2()
    full = bool(params.get("full"))
    rep(5, "Đang kiểm tra toàn vẹn kho " + ("(đầy đủ: giải mã từng mẩu)…" if full else "(nhanh: SHA-256 + cấu trúc)…"), force=True)
    r = eng.check(full=full, progress=lambda n, t, m: rep(5 + int(90 * n / t) if t else 50, m))
    msg = f"Kiểm tra kho {'đầy đủ' if full else 'nhanh'}: {r['packs']} pack, {vn_int(r['chunks'])} mẩu, {r['snapshots']} snapshot"
    if r["errors"]:
        raise RuntimeError(f"KHO CÓ LỖI ({len(r['errors'])}): " + "; ".join(r["errors"][:3]))
    return msg + " - toàn vẹn"


def handle_tamper(api, job):
    """Tuan 8 - K5 tu web: agent (giong ransomware tren may agent, co chung chi hop le) gui lenh xoa / ghi de
    toi snapshot moi nhat. Bang tung lenh gui len server (jobs.result) -> trang Cai dat ve bang ket qua."""
    rep = Reporter(api, job["id"])
    eng = _need_v2()
    rep(5, "Đang gửi lệnh xoá / ghi đè tới kho…", force=True)
    r = eng.tamper(progress=lambda n, t, m: rep(10 + int(70 * n / t) if t else 50, f"Lệnh {n + 1}/{t}: {m}"))
    rep(90, "Đang kiểm tra lại dữ liệu kho…", force=True)
    api.update(job["id"], result=r)
    msg = (f"Kho chặn {r['blocked']}/{r['total']} lệnh xoá / ghi đè vào snapshot {r['snapshot'][:12]} · "
           f"dữ liệu {'nguyên vẹn' if r['intact'] else 'ĐÃ BỊ ĐỔI'} (SHA-256 trước/sau "
           f"{'khớp' if r['intact'] else 'KHÁC'}), giải mã lại {'được' if r['decrypt_ok'] else 'KHÔNG được'}")
    if r["accepted"] or not r["intact"] or not r["decrypt_ok"]:
        raise RuntimeError("KHO BỊ XOÁ / SỬA ĐƯỢC: " + msg)
    return msg


HANDLERS = {"backup": handle_backup, "restore": handle_restore, "verify": handle_verify, "check": handle_check,
            "tamper": handle_tamper}


def run_job(api, job):
    jid, jtype = job["id"], job.get("job_type")
    log.info("Nhận job #%s (%s)", jid, jtype)
    try:
        handler = HANDLERS.get(jtype)
        if handler is None:
            raise ValueError(f"Loại job không hỗ trợ: {jtype}")
        msg = handler(api, job)
        api.update(jid, status="completed", progress=100, message=msg, completed=True)
        log.info("Job #%s xong: %s", jid, msg)
    except JobCancelled:
        api.update(jid, status="cancelled", message="Đã huỷ theo yêu cầu", completed=True)
        log.info("Job #%s đã huỷ", jid)
    except Exception as e:      # noqa: BLE001 - moi loi deu bao ve server
        log.error("Job #%s lỗi: %s\n%s", jid, e, traceback.format_exc())
        api.update(jid, status="failed", message=f"Lỗi: {e}", completed=True)


def main_loop():
    if not config.AGENT_TOKEN:
        log.error("Chưa có AGENT_TOKEN. Lấy token ở trang Cài đặt trên web rồi điền vào agent/agent_config.txt")
        sys.exit(2)
    api = ServerApi(config.SERVER_URL, config.AGENT_TOKEN)
    startup, backoff = True, config.AGENT_POLL_INTERVAL
    log.info("Kết nối server %s (poll %ss)", config.SERVER_URL, config.AGENT_POLL_INTERVAL)
    while True:
        try:
            job = api.poll(startup=startup)
            if startup:
                log.info("Đã kết nối server")
            startup, backoff = False, config.AGENT_POLL_INTERVAL
            if job:
                run_job(api, job)
                continue
        except PermissionError as e:
            log.error("%s - sửa agent_config.txt", e)
            backoff = 30
        except requests.RequestException as e:
            log.warning("Mất kết nối server: %s", e)
            backoff = min(backoff * 2, 60)
        time.sleep(backoff)


def main():
    config.ensure_dirs()
    setup_logging("agent", config.LOGS_DIR)
    log.info("BACKUP AGENT %s - máy %s", config.VERSION, platform.node())
    folder_browser.start_browser_server()
    try:
        main_loop()
    except KeyboardInterrupt:
        log.info("Dừng agent")


if __name__ == "__main__":
    main()
