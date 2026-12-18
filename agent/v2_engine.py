"""
Chay job web bang kho v2 (bat bang ENGINE=v2 trong agent_config.txt).

Cau hinh he thong ghi ra v2_he_thong/system_state.json, nam cung snapshot voi du lieu.
"""
import json
import logging
import os
import shutil
import tempfile
import threading
import time
from collections import OrderedDict

from core.errors import NotFound
from core.repo_http import HttpRepo
from core.repo_local import LocalRepo
from core.repository import Repository, common_parent
from shared import config

log = logging.getLogger("agent.v2")
PREFIX = "v2-"
STATE_ROOT = "v2_he_thong"
BROWSE_CACHE = 2  # so danh muc snapshot giu trong bo nho (snapshot bat bien theo ID)
BROWSE_TTL = 600  # giay khong ai xem thi bo danh muc
BROWSE_LIMIT = 2000  # muc toi da moi trang


def _clamp(v, default, lo, hi):
    try:
        return max(lo, min(int(v), hi))
    except (TypeError, ValueError):
        return default


def is_v2_name(name):
    return isinstance(name, str) and name.startswith(PREFIX) and len(name) == len(PREFIX) + 64


def via_server(repo_setting):
    """V2_REPO=server (hoac de trong): gui qua proxy kho cua server - 1 cong, xac thuc bang khoa cua may."""
    return (repo_setting or "").strip().lower() in ("", "server")


class V2Engine:
    def __init__(self, cfg=config, server_auth=None, server_verify=None):
        """server_auth: ham tra ve header xac thuc cua may (dung khi V2_REPO=server)."""
        self.cfg = cfg
        self.server_auth, self.server_verify = server_auth, server_verify
        self._repo = None
        # duyet ban sao luu (kenh dieu khien) chay o luong khac voi job: kho rieng + khoa rieng
        self._browse_lock = threading.Lock()
        self._browse_repo = None
        self._indexes = OrderedDict()  # snapshot id -> (luc dung gan nhat, SnapshotIndex)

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
        if self._repo is None:
            self._repo = self._open()
        return self._repo

    # --- duyet ban sao luu cho app quan tri
    def _index(self, sid):
        """Danh muc snapshot. Kho mo rieng cho viec duyet: Repository / Keys khong dung chung giua cac luong (job sao
        luu / khoi phuc co the dang chay song song); snapshot bat bien nen giu danh muc lai de duyet nhanh."""
        with self._browse_lock:
            now = time.monotonic()
            for k in [k for k, (t, _) in self._indexes.items() if now - t > BROWSE_TTL]:
                del self._indexes[k]
            hit = self._indexes.pop(sid, None)
            if hit is not None:
                idx = hit[1]
            else:
                try:
                    if self._browse_repo is None:
                        self._browse_repo = self._open()
                    idx = self._browse_repo.index(sid)
                except Exception:
                    self._browse_repo = None  # mo lai lan sau (vd vua doi khoa may / mat ket noi kho)
                    raise
            self._indexes[sid] = (now, idx)
            while len(self._indexes) > BROWSE_CACHE:
                self._indexes.popitem(last=False)
            return idx

    def browse(self, params):
        """
        Liet ke file trong mot ban sao luu: CHI giai ma danh sach (ten, kich thuoc, ngay sua), khong doc mau du lieu
        nao. params: filename (v2-<id>), path ("" = goc), q (tim theo ten trong cay con), offset, limit.
        Thu muc khong co -> {"error": "not_found"} (server tra 404, khong thu may khac).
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
            if e["path"] in src:  # thu muc goc: kem duong dan tren may da sao luu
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
        """Tra ve payload backup_done cho server."""
        from agent import system_state
        comps = list(components or config.BACKUP_COMPONENTS)
        sources = [p for p in (paths or config.DEFAULT_BACKUP_PATHS) if os.path.exists(p)] if "files" in comps else []
        net = [c for c in comps if c != "files"]
        if net:
            state = (capture_state or system_state.capture_system_state)(net)
            with open(os.path.join(self._state_dir(), "system_state.json"), "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False)
            sources.append(self._state_dir())
        if not sources:
            raise ValueError("Không có thư mục nào tồn tại để sao lưu")

        def progress(done, total, msg):
            if progress_cb:
                progress_cb(5 + int(90 * done / total) if total else 50, f"v2: {done / 1048576:,.0f}/{total / 1048576:,.0f} MB")

        res = self.repo().backup(sources, progress=progress, force=force)
        s = res["stats"]
        return {
            "engine": "v2", "filename": PREFIX + res["snapshot_id"], "snapshot_id": res["snapshot_id"],
            "size": s["bytes_uploaded"], "components": comps, "paths": [p for p in sources if p != self._state_dir()],
            "snapshot_summary": {"total_files": s["files"], "total_size": s["bytes"], "components": comps},
            "stats": {**s, "skipped": len(res["errors"]),
                      "anomaly_alarm": bool((res.get("anomaly") or {}).get("alarm"))},
        }

    def verify(self, sample=20):
        """Khoi phuc thu vai file ngau nhien cua snapshot moi nhat, so SHA-256."""
        return self.repo().verify_restore(sample=sample, workdir=self.cfg.WORK_DIR)

    def check(self, full=False, progress=None):
        """Kiem tra toan ven kho: nhanh (SHA-256 + cau truc) hoac day du (giai ma tung mau)."""
        return self.repo().check(read_data=full, progress=progress)

    def restore(self, name, params, progress_cb=None):
        from agent import system_state
        sid = name[len(PREFIX):]
        repo = self.repo()

        def progress(done, total, msg):
            if progress_cb:
                progress_cb(5 + int(90 * done / total) if total else 50, f"v2: {done / 1048576:,.0f}/{total / 1048576:,.0f} MB")

        dry = bool(params.get("dry_run"))
        incs = params.get("include") or None
        if incs:  # tai ve cac muc chon trong app: ghi vao thu muc dich, giu cau truc tu thu muc chung cua cac muc
            target = params.get("target_dir")
            if not target:
                raise ValueError("Tải về từng mục cần thư mục đích")
            st = repo.restore(sid, target, include=incs, base=common_parent(incs), progress=progress, dry_run=dry)
            return {"to_add_or_overwrite": st.get("to_write", 0), "unchanged": 0, "deleted": 0,
                    "system_applied": False, "dry_run": dry, "selected": len(incs), "files": st.get("files", 0),
                    "bytes": st.get("bytes", 0), "target": os.path.abspath(target),
                    "errors": st.get("errors") or [], "errors_count": st.get("errors_count", 0)}
        if params.get("target_dir"):
            st = repo.restore(sid, params["target_dir"], progress=progress) if not dry else {"to_write": 0}
        else:
            st = repo.restore(sid, in_place=True, delete_extra=bool(params.get("delete_extra")), dry_run=dry,
                              progress=progress)
        applied = False
        if params.get("restore_system", True) and not params.get("target_dir") and not dry:
            snap = repo.load_snapshot(sid)
            if any(e["path"] == f"{STATE_ROOT}/system_state.json" for e in snap["tree"]):
                tmp = tempfile.mkdtemp(prefix="bks-state-")
                try:
                    repo.restore(sid, tmp, include=f"{STATE_ROOT}/system_state.json")
                    with open(os.path.join(tmp, STATE_ROOT, "system_state.json"), encoding="utf-8") as f:
                        state = json.load(f)
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
                if progress_cb:
                    progress_cb(100, "Khôi phục dữ liệu xong, đang áp dụng cấu hình hệ thống...")
                system_state.restore_system_state(state)
                applied = True
        return {"to_add_or_overwrite": st.get("to_write", 0), "unchanged": st.get("unchanged", 0),
                "deleted": st.get("deleted", 0), "system_applied": applied, "dry_run": dry,
                "errors": st.get("errors") or [], "errors_count": st.get("errors_count", 0),
                "delete_errors": st.get("delete_errors") or [], "kept_unreadable": st.get("kept_unreadable", 0),
                "delete_skipped": st.get("delete_skipped")}
