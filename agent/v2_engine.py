"""
Chay job tu app quan tri bang kho v2, bat bang ENGINE=v2 trong agent_config.txt.

Cau hinh he thong ghi ra v2_he_thong/system_state.json va nam cung snapshot voi du lieu.
"""
import json
import logging
import os
import platform
import shutil
import tempfile
import threading
import time
from collections import OrderedDict

from core.errors import IntegrityError, NotFound
from core.repo_http import HttpRepo
from core.repo_local import LocalRepo
from core.repository import Repository, common_parent
from agent.winexec import CaptureError
from shared import config
from shared.fileops import read_json, write_json
from shared.text import vn_mb, vn_num

log = logging.getLogger("agent.v2")
PREFIX = "v2-"
STATE_ROOT = "v2_he_thong"
BROWSE_CACHE = 2  # so danh muc snapshot giu trong bo nho, snapshot khong doi nen giu theo ID duoc
BROWSE_TTL = 600  # giay, khong ai xem nua thi bo danh muc
BROWSE_LIMIT = 2000  # so muc toi da moi trang


def _clamp(v, default, lo, hi):
    try:
        return max(lo, min(int(v), hi))
    except (TypeError, ValueError):
        return default


def _progress(cb):
    """Ham bao tien do dua cho kho: doi so byte thanh phan tram va dong chu cho `cb`."""
    def report(done, total, _msg):
        if cb:
            cb(5 + int(90 * done / total) if total else 50, f"Đã xử lý {vn_num(done / 1048576, 0)}/{vn_mb(total, 0)}")
    return report


def is_v2_name(name):
    return isinstance(name, str) and name.startswith(PREFIX) and len(name) == len(PREFIX) + 64


def via_server(repo_setting):
    """V2_REPO=server hoac de trong: gui qua proxy kho cua server, dung chung cong va khoa cua may."""
    return (repo_setting or "").strip().lower() in ("", "server")


class V2Engine:
    def __init__(self, cfg=config, server_auth=None, server_verify=None):
        """server_auth la ham tra ve header xac thuc cua may, can khi V2_REPO=server."""
        self.cfg = cfg
        self.server_auth, self.server_verify = server_auth, server_verify
        # Viec duyet ban sao luu (kenh dieu khien) chay o luong khac voi job nen co kho va khoa rieng
        self._browse_lock = threading.Lock()
        self._browse_repo = None
        self._indexes = OrderedDict()  # {snapshot id: (luc dung gan nhat, SnapshotIndex)}

    def _limiter(self):
        if self.cfg.V2_LIMIT_SCHEDULE:
            from core.ratelimit import RateLimiter, Schedule
            return RateLimiter(Schedule.load(self.cfg.V2_LIMIT_SCHEDULE))
        return None

    def _open(self):
        c = self.cfg
        if not c.V2_PASSWORD_FILE:
            raise RuntimeError("ENGINE=v2 nhưng thiếu V2_PASSWORD_FILE (file mật khẩu kho) trong agent_config.txt")
        with open(c.V2_PASSWORD_FILE, encoding="utf-8-sig") as f:
            password = f.readline().rstrip("\r\n")
        if via_server(c.V2_REPO):
            if not self.server_auth:
                raise RuntimeError("V2_REPO=server cần agent đang kết nối server (chạy bằng python -m agent)")
            backend = HttpRepo(c.SERVER_URL.rstrip("/") + "/api/kho", headers=self.server_auth(),
                               verify=self.server_verify, limiter=self._limiter())
        elif c.V2_REPO.startswith(("http://", "https://")):
            backend = HttpRepo(c.V2_REPO, cert=c.V2_CERT or None, key=c.V2_KEY or None, ca=c.V2_CA or None,
                               limiter=self._limiter())
        else:
            backend = LocalRepo(c.V2_REPO)
        return Repository.open(backend, password)

    def repo(self):
        """Moi viec mo lai kho mot lan. Agent chay nhieu thang, giua hai lan sao luu kho co the da duoc don, tao lai hay
        doi mat khau. Dung ban mo tu truoc thi co khi sao luu bao xong ma khong ai mo duoc."""
        return self._open()

    # --- duyet ban sao luu cho app quan tri
    def _index(self, sid):
        """Danh muc cua snapshot, giu lai de lan sau duyet nhanh.

        Kho mo rieng cho viec duyet, vi Repository va Keys khong dung chung giua cac luong duoc ma job sao luu / khoi
        phuc co the dang chay song song."""
        with self._browse_lock:
            now = time.monotonic()
            for k in [k for k, (t, _) in self._indexes.items() if now - t > BROWSE_TTL]:
                del self._indexes[k]
            hit = self._indexes.pop(sid, None)
            if hit is not None:
                idx = hit[1]
            else:
                reopened = self._browse_repo is None
                while True:
                    try:
                        if self._browse_repo is None:
                            self._browse_repo = self._open()
                        idx = self._browse_repo.index(sid)
                        break
                    except Exception:
                        self._browse_repo = None
                        if reopened:
                            raise
                        reopened = True  # kho mo tu truoc da cu (vua doi khoa may, kho tao lai): mo lai mot lan
            self._indexes[sid] = (now, idx)
            while len(self._indexes) > BROWSE_CACHE:
                self._indexes.popitem(last=False)
            return idx

    def browse(self, params):
        """
        Liet ke file trong mot ban sao luu. Chi giai ma danh sach (ten, kich thuoc, ngay sua), khong doc mau du lieu
        nao.

        params: filename (v2-<id>), path ("" la goc), q (tim theo ten trong cay con), offset, limit.
        Khong co thu muc do thi tra {"error": "not_found"}, server doi thanh 404 va khong thu may khac.
        """
        p = params or {}
        name = p.get("filename") or ""
        if not is_v2_name(name):
            raise ValueError("Không phải bản sao lưu kho v2")
        idx = self._index(name[len(PREFIX):])
        q = str(p.get("q") or "").strip()
        offset = _clamp(p.get("offset"), 0, 0, 10 ** 9)
        limit = _clamp(p.get("limit"), 500, 1, BROWSE_LIMIT)
        try:
            res = idx.search(q, p.get("path"), offset, limit) if q else idx.children(p.get("path"), offset, limit)
        except NotFound as e:
            return {"error": "not_found", "message": str(e)}
        src = {r["name"]: r["source"] for r in idx.roots}
        for e in res["entries"]:
            if e["path"] in src:  # thu muc goc thi kem duong dan tren may da sao luu
                e["source"] = src[e["path"]]
            if e["path"] == STATE_ROOT or e["path"].startswith(STATE_ROOT + "/"):
                e["system"] = True  # cau hinh he thong agent tu ghi kem, khong phai du lieu nguoi dung
        res.update(snapshot=idx.sid, time=idx.time, host=idx.host)
        return res

    def _state_dir(self):
        d = os.path.join(self.cfg.WORK_DIR, STATE_ROOT)
        os.makedirs(d, exist_ok=True)
        return d

    def backup(self, paths, components, progress_cb=None, capture_state=None, force=False):
        """Tra ve payload backup_done de gui server."""
        from agent import system_state
        comps = list(components or config.BACKUP_COMPONENTS)
        want = (paths or config.DEFAULT_BACKUP_PATHS) if "files" in comps else []
        sources = [p for p in want if os.path.exists(p)]
        missing = [{"path": p, "error": "không tồn tại"} for p in want if p not in sources] if paths else []
        net = [c for c in comps if c != "files"]
        if net:
            try:
                state = (capture_state or system_state.capture_system_state)(net)
            except CaptureError as e:
                if not sources:
                    raise
                comps = ["files"]
                missing.append({"path": "cấu hình Windows", "error": e.reason})
            else:
                with open(os.path.join(self._state_dir(), "system_state.json"), "w", encoding="utf-8") as f:
                    json.dump(state, f, ensure_ascii=False)
                sources.append(self._state_dir())
        if not sources:
            raise ValueError("Không tìm thấy nguồn nào để sao lưu: " + (", ".join(map(str, want[:3])) or "chưa chọn thư mục"))

        # Nho ban truoc cua chinh may nay. Kho chung cho nhieu may, tim lai trong kho vua cham vua co the khong thay, ma
        # thieu ban truoc thi khong so sanh duoc dau hieu ma doc.
        last_file = os.path.join(self.cfg.WORK_DIR, "v2_last.json")
        last, key = read_json(last_file) or {}, "|".join([platform.node(), *map(os.path.abspath, sources)])
        res = self.repo().backup(sources, progress=_progress(progress_cb), force=force, parent_hint=last.get(key))
        last.pop(key, None)
        last[key] = res["snapshot_id"]
        try:
            write_json(last_file, dict(list(last.items())[-50:]))
        except OSError as e:
            log.warning("Không ghi được %s: %s", last_file, e)
        s = res["stats"]
        return {
            "engine": "v2", "filename": PREFIX + res["snapshot_id"], "snapshot_id": res["snapshot_id"],
            "size": s["bytes_uploaded"], "components": comps, "paths": [p for p in sources if p != self._state_dir()],
            "snapshot_summary": {"total_files": s["files"], "total_size": s["bytes"], "components": comps},
            "missing": missing, "kho_skipped": res["kho_skipped"], "unreadable": res["errors"],
            "stats": {**s, "skipped": len(res["errors"]),
                      "anomaly_alarm": bool((res.get("anomaly") or {}).get("alarm"))},
        }

    def verify(self, sample=20):
        """Khoi phuc thu vai file ngau nhien cua snapshot moi nhat va so SHA-256."""
        return self.repo().verify_restore(sample=sample, workdir=self.cfg.RESTORE_TEMP_DIR)

    def check(self, full=False, progress=None):
        """Kiem tra toan ven kho. Nhanh thi xem SHA-256 va cau truc, day du thi giai ma tung mau."""
        return self.repo().check(read_data=full, progress=progress)

    def _saved_state(self, repo, sid):
        """Cau hinh he thong nam trong ban sao luu, None neu khong co."""
        tmp = tempfile.mkdtemp(prefix="bks-state-", dir=self.cfg.RESTORE_TEMP_DIR)
        try:
            repo.restore(sid, tmp, include=f"{STATE_ROOT}/system_state.json")
            with open(os.path.join(tmp, STATE_ROOT, "system_state.json"), encoding="utf-8") as f:
                return json.load(f)
        except NotFound:
            return None
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def restore(self, name, params, progress_cb=None):
        from agent import system_state
        sid = name[len(PREFIX):]
        repo, progress = self.repo(), _progress(progress_cb)
        dry = bool(params.get("dry_run"))
        incs = params.get("include") or None
        if incs:  # tai ve cac muc chon trong app, giu cau truc tu thu muc chung cua chung
            target = params.get("target_dir")
            if not target:
                raise ValueError("Tải về từng mục cần thư mục đích")
            st = repo.restore(sid, target, include=incs, base=common_parent(incs), progress=progress, dry_run=dry)
            return {"to_add_or_overwrite": st.get("to_write", 0), "unchanged": 0, "deleted": 0,
                    "system_applied": False, "dry_run": dry, "selected": len(incs), "files": st.get("files", 0),
                    "bytes": st.get("bytes", 0), "target": os.path.abspath(target),
                    "errors": st.get("errors") or [], "errors_count": st.get("errors_count", 0)}
        damaged, system, st = None, {}, {}
        try:
            if params.get("target_dir"):
                st = repo.restore(sid, params["target_dir"], dry_run=dry, progress=progress)
            else:
                st = repo.restore(sid, in_place=True, delete_extra=bool(params.get("delete_extra")), dry_run=dry,
                                  progress=progress)
        except IntegrityError as e:  # kho hong vai file: file khac da ve, ap cau hinh he thong xong moi bao loi
            damaged = e
        if params.get("restore_system", True) and not params.get("target_dir"):
            try:
                state = self._saved_state(repo, sid)
            except IntegrityError as e:
                state, damaged = None, IntegrityError(f"{damaged}; {e}" if damaged else str(e))
            if state is not None and dry:
                system = {"system_diffs": system_state.differences(state)}
            elif state is not None:
                if progress_cb:
                    progress_cb(100, "Khôi phục dữ liệu xong, đang áp dụng cấu hình hệ thống...")
                system = {"system_applied": True, "system_left": system_state.restore_system_state(state)}
        if damaged:
            raise damaged
        return {"to_add_or_overwrite": st.get("to_write", 0), "unchanged": st.get("unchanged", 0),
                "deleted": st.get("deleted", 0), "system_applied": False, "dry_run": dry, **system,
                "errors": st.get("errors") or [], "errors_count": st.get("errors_count", 0),
                "delete_errors": st.get("delete_errors") or [], "kept_unreadable": st.get("kept_unreadable", 0),
                "delete_skipped": st.get("delete_skipped"), "kept_own": st.get("kept_own", 0),
                "write_paths": st.get("write_paths"), "delete_paths": st.get("delete_paths")}
