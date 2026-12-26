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
import zlib
from collections import OrderedDict

from core.errors import IntegrityError, NotFound
from core.repo_http import HttpRepo
from core.repo_local import LocalRepo
from core.repository import Repository, common_parent
from agent import job_locks
from agent.winexec import CaptureError
from shared import config
from shared.fileops import read_json, write_json
from shared.text import vn_mb, vn_num

log = logging.getLogger("agent.v2")
PREFIX = "v2-"
STATE_ROOT = "v2_he_thong"
OFFLINE_WAIT = 30 * 60  # giay; dang lam do ma mat ket noi voi kho thi doi toi da ngan nay
BROWSE_CACHE = 2  # so danh muc snapshot giu trong bo nho, snapshot khong doi nen giu theo ID duoc
BROWSE_TTL = 600  # giay, khong ai xem nua thi bo danh muc
BROWSE_LIMIT = 2000  # so muc toi da moi trang


def _clamp(v, default, lo, hi):
    try:
        return max(lo, min(int(v), hi))
    except (TypeError, ValueError):
        return default


class _Rep:
    """progress_cb nho lan bao gan nhat, de dong "đang đợi nối lại" khong lam tien do nhay lui."""

    def __init__(self, cb):
        self.cb, self.last = cb or (lambda p, msg: None), (1, "Đang gửi lên kho")

    def __call__(self, p, msg):
        self.last = p, msg
        self.cb(p, msg)

    def offline(self, waited):
        minutes = int(waited // 60)
        self.cb(self.last[0], "Mất kết nối với kho, đợi nối lại rồi chạy tiếp ("
                + (f"đã đợi {minutes} phút, " if minutes else "") + f"tối đa {OFFLINE_WAIT // 60} phút)…")

    def sending(self):
        """Bi gioi han toc do thi mot pack gui ca phut. Trong luc do van bao deu, vi server tra loi lan bao nao thi moi
        cho biet nguoi dung co bam Huy hay khong."""
        self.cb(*self.last)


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
        self._browse_repo = {}  # {doc tren cloud hay khong: kho}
        self._indexes = OrderedDict()  # {snapshot id: (luc dung gan nhat, SnapshotIndex)}
        # Nhieu viec chay cung luc
        self._last_lock = threading.Lock()  # v2_last.json va chon thu muc cho cau hinh he thong
        self._limit = (None, None)  # (noi dung file lich, RateLimiter): gioi han la cua ca may, moi viec dung chung

    def _limiter(self):
        path = self.cfg.V2_LIMIT_SCHEDULE
        if not path:
            return None
        from core.ratelimit import RateLimiter, Schedule
        with self._last_lock:
            with open(path, "rb") as f:
                text = f.read()
            if self._limit[0] != text:  # viec sau doc lai file, vua sua lich thi ap ngay
                self._limit = text, RateLimiter(Schedule.load(path))
            return self._limit[1]

    def _open(self, rep=None, cloud=False):
        """rep: _Rep cua job dang chay, mat ket noi thi doi. Khong co rep la viec duyet file, nguoi dung dang ngoi cho nen
        bao loi som. cloud: mo ban sao cua kho tren cloud, server doc ho va chi cho doc."""
        c = self.cfg
        waits = {"offline_wait": OFFLINE_WAIT, "on_offline": rep.offline, "on_send": rep.sending} if rep else {}
        if not c.V2_PASSWORD_FILE:
            raise RuntimeError("ENGINE=v2 nhưng thiếu V2_PASSWORD_FILE (file mật khẩu kho) trong agent_config.txt")
        with open(c.V2_PASSWORD_FILE, encoding="utf-8-sig") as f:
            password = f.readline().rstrip("\r\n")
        if cloud or via_server(c.V2_REPO):
            if not self.server_auth:
                raise RuntimeError("V2_REPO=server và lấy từ cloud cần agent đang kết nối server (chạy bằng python -m agent)")
            backend = HttpRepo(c.SERVER_URL.rstrip("/") + ("/api/kho-cloud" if cloud else "/api/kho"),
                               headers=self.server_auth(), verify=self.server_verify, limiter=self._limiter(), **waits)
        elif c.V2_REPO.startswith(("http://", "https://")):
            backend = HttpRepo(c.V2_REPO, cert=c.V2_CERT or None, key=c.V2_KEY or None, ca=c.V2_CA or None,
                               limiter=self._limiter(), **waits)
        else:
            backend = LocalRepo(c.V2_REPO)
        return Repository.open(backend, password)

    def repo(self, rep=None, cloud=False):
        """Moi viec mo lai kho mot lan. Agent chay nhieu thang, giua hai lan sao luu kho co the da duoc don, tao lai hay
        doi mat khau. Dung ban mo tu truoc thi co khi sao luu bao xong ma khong ai mo duoc."""
        return self._open(rep or _Rep(None), cloud)

    # --- duyet ban sao luu cho app quan tri
    def _index(self, sid, cloud=False):
        """Danh muc cua snapshot, giu lai de lan sau duyet nhanh. Cung ma la cung noi dung, doc o kho hay cloud deu duoc.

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
                reopened = cloud not in self._browse_repo
                while True:
                    try:
                        if cloud not in self._browse_repo:
                            self._browse_repo[cloud] = self._open(cloud=cloud)
                        idx = self._browse_repo[cloud].index(sid)
                        break
                    except Exception:
                        self._browse_repo.pop(cloud, None)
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

        params: filename (v2-<id>), path ("" la goc), q (tim theo ten trong cay con), offset, limit, from_cloud.
        Khong co thu muc do thi tra {"error": "not_found"}, server doi thanh 404 va khong thu may khac.
        """
        p = params or {}
        name = p.get("filename") or ""
        if not is_v2_name(name):
            raise ValueError("Không phải bản sao lưu kho v2")
        idx = self._index(name[len(PREFIX):], bool(p.get("from_cloud")))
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

    def _save_state(self, state):
        """Ghi cau hinh he thong ra file de vao cung snapshot voi du lieu. Tra ve thu muc chua no.

        Hai viec cung luc chon cac muc khac nhau thi khong duoc de len file cua nhau, vi file nay duoc doc sau cung, co
        khi ca gio sau. Bo muc nao cung giu mot thu muc co dinh, neu khong lan sau khong nhan ra ban truoc."""
        comps = sorted(state.get("components") or [])
        with self._last_lock:
            d = os.path.join(self.cfg.WORK_DIR, STATE_ROOT)
            owner = read_json(os.path.join(d, "system_state.json"))
            if owner is not None and sorted(owner.get("components") or []) != comps:
                d = os.path.join(self.cfg.WORK_DIR, "cau_hinh", f"{zlib.crc32('|'.join(comps).encode()):08x}", STATE_ROOT)
            write_json(os.path.join(d, "system_state.json"), state)
        return d

    def backup(self, paths, components, progress_cb=None, capture_state=None, force=False):
        """Tra ve payload backup_done de gui server."""
        from agent import system_state
        t0 = time.perf_counter()  # core chi tinh luc ghi vao kho, chua co phan doc cau hinh Windows
        comps = list(components or config.BACKUP_COMPONENTS)
        want = (paths or config.DEFAULT_BACKUP_PATHS) if "files" in comps else []
        sources = [p for p in want if os.path.exists(p)]
        missing = [{"path": p, "error": "không tồn tại"} for p in want if p not in sources] if paths else []
        net, state_dir = [c for c in comps if c != "files"], None
        if net:
            try:
                with job_locks.system(progress_cb):
                    state = (capture_state or system_state.capture_system_state)(net)
            except CaptureError as e:
                if not sources:
                    raise
                comps = ["files"]
                missing.append({"path": "cấu hình Windows", "error": e.reason})
            else:
                state_dir = self._save_state({**state, "components": net})
                sources.append(state_dir)
        if not sources:
            raise ValueError("Không tìm thấy nguồn nào để sao lưu: " + (", ".join(map(str, want[:3])) or "chưa chọn thư mục"))

        # Nho ban truoc cua chinh may nay. Kho chung cho nhieu may, tim lai trong kho vua cham vua co the khong thay, ma
        # thieu ban truoc thi khong so sanh duoc dau hieu ma doc.
        last_file = os.path.join(self.cfg.WORK_DIR, "v2_last.json")
        key = "|".join([platform.node(), *map(os.path.abspath, sources)])
        hint = (read_json(last_file) or {}).get(key)
        rep = _Rep(progress_cb)
        res = self.repo(rep).backup(sources, progress=_progress(rep), force=force, parent_hint=hint)
        with self._last_lock:
            last = read_json(last_file) or {}  # doc lai: viec khac co the vua ghi phan cua no
            last.pop(key, None)
            last[key] = res["snapshot_id"]
            try:
                write_json(last_file, dict(list(last.items())[-50:]))
            except OSError as e:
                log.warning("Không ghi được %s: %s", last_file, e)
        s = res["stats"]
        return {
            "engine": "v2", "filename": PREFIX + res["snapshot_id"], "snapshot_id": res["snapshot_id"],
            "size": s["bytes_uploaded"], "components": comps, "paths": [p for p in sources if p != state_dir],
            "snapshot_summary": {"total_files": s["files"], "total_size": s["bytes"], "components": comps},
            "missing": missing, "kho_skipped": res["kho_skipped"], "unreadable": res["errors"],
            "stats": {**s, "seconds": round(time.perf_counter() - t0, 3), "skipped": len(res["errors"]),
                      "anomaly_alarm": bool((res.get("anomaly") or {}).get("alarm"))},
        }

    def verify(self, sample=20, progress_cb=None):
        """Khoi phuc thu vai file ngau nhien cua snapshot moi nhat va so SHA-256."""
        return self.repo(_Rep(progress_cb)).verify_restore(sample=sample, workdir=self.cfg.RESTORE_TEMP_DIR)

    def check(self, full=False, progress_cb=None):
        """Kiem tra toan ven kho. Nhanh thi xem SHA-256 va cau truc, day du thi giai ma tung mau."""
        rep = _Rep(progress_cb)
        return self.repo(rep).check(read_data=full, progress=lambda n, t, m: rep(5 + int(90 * n / t) if t else 50, m))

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

    def _restore_in_place(self, repo, sid, others, **opts):
        """Khoi phuc ve cho cu, khong dong toi file cau hinh he thong agent ghi kem (_save_state): viec sao luu dang chay co
        the con phai doc no."""
        roots = repo.load_snapshot(sid)["roots"]
        data = [r for r in roots if r["name"] != STATE_ROOT]
        if not data:
            return {}
        if len(data) < len(roots):
            opts["include"] = [r["name"] for r in data]
        rep = opts.pop("progress_cb")
        with job_locks.writing([r["source"] for r in data], rep):
            return job_locks.restore_past_locks(
                lambda: repo.restore(sid, in_place=True, progress=_progress(rep), **opts), others, rep)

    def restore(self, name, params, progress_cb=None, others=lambda: False):
        """others(): agent con viec khac dang chay khong, xem job_locks.restore_past_locks."""
        from agent import system_state
        sid, progress_cb, cloud = name[len(PREFIX):], _Rep(progress_cb), bool(params.get("from_cloud"))
        repo, progress = self.repo(progress_cb, cloud), _progress(progress_cb)
        dry = bool(params.get("dry_run"))
        incs = params.get("include") or None
        if incs:  # tai ve cac muc chon trong app, giu cau truc tu thu muc chung cua chung
            target = params.get("target_dir")
            if not target:
                raise ValueError("Tải về từng mục cần thư mục đích")
            with job_locks.writing([target], progress_cb):
                st = repo.restore(sid, target, include=incs, base=common_parent(incs), progress=progress, dry_run=dry)
            return {"to_add_or_overwrite": st.get("to_write", 0), "unchanged": 0, "deleted": 0,
                    "system_applied": False, "dry_run": dry, "selected": len(incs), "files": st.get("files", 0),
                    "bytes": st.get("bytes", 0), "target": os.path.abspath(target),
                    "errors": st.get("errors") or [], "errors_count": st.get("errors_count", 0)}
        damaged, system, st = None, {}, {}
        try:
            if params.get("target_dir"):
                with job_locks.writing([params["target_dir"]], progress_cb):
                    st = repo.restore(sid, params["target_dir"], dry_run=dry, progress=progress, partial=cloud)
            else:  # tu cloud thi chi tai cac mau can (partial), trong kho thi doc ca pack nhanh hon
                st = self._restore_in_place(repo, sid, others, delete_extra=bool(params.get("delete_extra")), dry_run=dry,
                                            progress_cb=progress_cb, partial=cloud)
        except IntegrityError as e:  # kho hong vai file: file khac da ve, ap cau hinh he thong xong moi bao loi
            damaged = e
        if params.get("restore_system", True) and not params.get("target_dir"):
            try:
                state = self._saved_state(repo, sid)
            except IntegrityError as e:
                state, damaged = None, IntegrityError(f"{damaged}; {e}" if damaged else str(e))
            if state is not None:
                with job_locks.system(progress_cb, 99):
                    if dry:
                        system = {"system_diffs": system_state.differences(state)}
                    else:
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
