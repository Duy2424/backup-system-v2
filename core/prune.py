"""
Don kho theo chinh sach giu ban, mac dinh 24 gio / 7 ngay / 4 tuan / 3 thang.

Chay tren may giu kho, sau khi tat API kho. Trinh tu: xoa snapshot het han, xoa pack khong con ai dung, chep mau con dung
trong cac pack con lai sang pack moi, roi dung lai index va kiem tra cac snapshot con giu. Xoa truoc chep sau thi o dia day
van don duoc. Bi ngat giua chung thi chi con thua vai pack mo coi.

Prune lay khoa doc quyen (core/locks.py) nen khong chay duoc khi API kho dang bat hoac dang co ban sao luu ghi thang vao
thu muc kho. Trong luc don, ban sao luu moi bi tu choi. Ke hoach lap truoc khi co khoa duoc xet lai truoc khi xoa.
"""
import os
from dataclasses import dataclass, field
from datetime import datetime

from core import packer
from core.errors import IntegrityError, RepoError
from core.locks import RepoLock
from core.repo_local import LocalRepo
from core.repository import made_at
from shared.fileops import epoch

POLICY_DEFAULT = {"hourly": 24, "daily": 7, "weekly": 4, "monthly": 3}
_BUCKET = {
    "hourly": lambda t: t.strftime("%Y-%m-%d %H"),
    "daily": lambda t: t.strftime("%Y-%m-%d"),
    "weekly": lambda t: "%d-W%02d" % t.isocalendar()[:2],
    "monthly": lambda t: t.strftime("%Y-%m"),
}


class AdminLocalRepo(LocalRepo):
    """LocalRepo co them quyen xoa. Chi cong cu don kho chay cuc bo moi duoc dung, khong bao gio qua API."""

    def _rm(self, p):
        try:
            os.chmod(p, 0o600)
            os.remove(p)
        except FileNotFoundError:
            pass

    def delete_snapshot(self, sid):
        self._rm(self.root / "snapshots" / sid)

    def clear_tmp(self):
        """File ghi do luc mat dien. Chi goi khi giu khoa doc quyen, vi luc do khong ai dang ghi."""
        for p in (self.root / "tmp").glob("*.tmp"):
            self._rm(p)

    def delete_pack(self, pid):
        self._rm(self._pack_path(pid))
        self._index = None


def select_keep(snaps, policy=None):
    """snaps lay tu Repository.list_snapshots(). Tra ve (keep: {id: [ly do]}, forget: [id])."""
    policy = POLICY_DEFAULT if policy is None else policy
    keep, groups = {}, {}
    for s in snaps:
        if "error" in s:
            keep.setdefault(s["id"], []).append("không giải mã được - không xoá")
            continue
        groups.setdefault((s["host"], tuple(s["sources"])), []).append(s)
    for items in groups.values():
        items.sort(key=made_at, reverse=True)
        keep.setdefault(items[0]["id"], []).append("mới nhất")
        # Giu ca ban ma kho nhan sau cung. May tram het pin CMOS thi dong ho lui ve nam cu, ban vua sao luu trong nhu cu
        # nhat va se bi don mat.
        last = max(items, key=lambda s: epoch(s.get("received")))
        if last is not items[0]:
            keep.setdefault(last["id"], []).append("kho nhận sau cùng")
        for rule, n in policy.items():
            if not n:
                continue
            seen = []
            for s in items:
                b = _BUCKET[rule](datetime.fromisoformat(s["time"]))
                if b in seen:
                    continue
                seen.append(b)
                keep.setdefault(s["id"], []).append(f"{rule} {b}")
                if len(seen) >= n:
                    break
    forget = [s["id"] for s in snaps if s["id"] not in keep]
    return keep, forget


@dataclass
class PrunePlan:
    keep: dict
    forget: list
    delete_packs: list = field(default_factory=list)  # khong con mau nao duoc dung
    repack: dict = field(default_factory=dict)  # {pack: [chunk id con dung]}
    bytes_free: int = 0
    bytes_repack: int = 0
    snapshots: frozenset = frozenset()  # cac snapshot co luc lap ke hoach


def plan_prune(repo, policy=None, repack_threshold=0.3):
    if not isinstance(repo.backend, LocalRepo):
        raise RepoError("Dọn kho chỉ chạy cục bộ trên máy giữ kho (--repo là thư mục), không qua API")
    snaps = repo.list_snapshots()
    keep, forget = select_keep(snaps, policy)
    used, unreadable = set(), []
    for sid in keep:
        try:
            used.update(h for e in repo.load_snapshot(sid)["tree"] for h in e.get("chunks", ()))
        except (IntegrityError, RepoError, ValueError) as e:
            unreadable.append(f"{sid[:12]}: {e}")
    if unreadable:
        # Snapshot duoc giu nhung khong biet no can mau nao, vd do ban phan mem moi hon ghi. Don tiep se xoa mat pack
        # cua no, nen dung han o day.
        raise RepoError(
            f"Dừng dọn kho: không đọc được {len(unreadable)} snapshot ({'; '.join(unreadable[:3])}) nên không biết "
            "chúng cần mẩu dữ liệu nào - dọn lúc này có thể xoá dữ liệu của chúng. Snapshot phiên bản mới hơn: nâng "
            "cấp phần mềm trên máy giữ kho rồi dọn lại. Snapshot hỏng thật (lệnh check báo lỗi): chuyển file "
            "snapshots/<id> ra khỏi kho rồi chạy lại.")
    plan = PrunePlan(keep, forget, snapshots=frozenset(s["id"] for s in snaps))
    be = repo.backend
    for pid in be.list_packs():
        path = be._pack_path(pid)
        ids = be._ids_of_pack(path)
        live = [i for i in ids if i in used]
        size = path.stat().st_size
        if not live:
            plan.delete_packs.append(pid)
            plan.bytes_free += size
        elif 1 - len(live) / len(ids) >= repack_threshold:
            plan.repack[pid] = live
            plan.bytes_repack += size
    return plan


def run_prune(repo, plan, log=print):
    """Thuc hien plan (nen xem chay thu truoc). Tra ve so byte da giai phong."""
    be = repo.backend
    if not isinstance(be, AdminLocalRepo):
        be = AdminLocalRepo(be.root)
        repo.backend = be
    lock = RepoLock(be.root, exclusive=True).acquire()
    try:
        now = frozenset(s["id"] for s in be.list_snapshots())
        if now != plan.snapshots:
            raise RepoError("Kho đã có snapshot mới từ lúc lập kế hoạch dọn - chạy lại lệnh dọn kho")
        be.clear_tmp()
        be._index = None
        before = sum(be._pack_path(p).stat().st_size for p in be.list_packs())
        # 1. Xoa snapshot het han, roi cac pack chi rieng chung dung
        for sid in plan.forget:
            be.delete_snapshot(sid)
            log(f"Xoá snapshot {sid[:12]}")
        for pid in plan.delete_packs:
            be.delete_pack(pid)
        # 2. Chep blob con dung sang pack moi roi xoa pack cu. Blob giu nguyen, chi ma hoa lai index.
        for pid, live in plan.repack.items():
            data = be.get_pack(pid)
            entries = {e.id.hex(): e for e in packer.verify_pack(data, pid, repo.keys, read_data=False)}
            w = packer.PackWriter(repo.keys, repo.pack_target)
            for h in live:
                e = entries[h]
                if w.would_overflow(e.length):
                    new_id, new_data, _ = w.finish()
                    be.put_pack(new_id, new_data)
                    w = packer.PackWriter(repo.keys, repo.pack_target)
                w.add(e.id, packer.blob_of(data, e), e.raw_length)
            new_id, new_data, _ = w.finish()
            be.put_pack(new_id, new_data)
            be._rm(be._pack_path(pid))  # khong goi delete_pack, vi no bat put_pack doc lai index cua ca kho
            log(f"Chép lại pack {pid[:12]}: giữ {len(live)} mẩu -> {new_id[:12]}")
        log(f"Xoá {len(plan.delete_packs) + len(plan.repack)} pack")
        # 3. Kiem tra lai. Van dang giu khoa doc quyen nen goi ban kiem tra khong lay khoa dung chung.
        be._index = None
        rep = repo._check(read_data=False, progress=None)
        if rep["errors"]:
            raise IntegrityError("SAU KHI DỌN KHO CÓ LỖI - dừng mọi thao tác, kiểm tra ngay: " + "; ".join(rep["errors"][:5]))
    finally:
        lock.release()
    after = sum(be._pack_path(p).stat().st_size for p in be.list_packs())
    return before - after
