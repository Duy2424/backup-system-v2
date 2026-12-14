"""
Sao luu file kieu SAO CHEP ra noi chi dinh (gop y cua thay, thay cho dong goi .bkup voi phan file).

  - Nguon la THU MUC  -> ban sao luu van la thu muc:   E:\\Backup\\TaiLieu\\...
  - Nguon la FILE     -> ban sao luu van la file cung duoi:   E:\\Backup\\baocao.docx
  - Dich da co ban cu -> nguoi dung chon:
        replace : thay the ban cu (chep vao ten tam roi moi doi ten -> loi giua chung khong mat ban cu)
        new     : giu ban cu, luu ban moi them ngay gio vao ten: baocao_20261212_153000.docx
  - Mot nguon la file + dich co duoi file (vd E:\\bk\\baocao_ban_sao.docx) -> chep dung vao file do.

Khoi phuc: chep nguoc tu ban sao ve vi tri goc (hoac thu muc khac), chi ghi file thieu/khac;
xoa file thua chi khi nguoi dung bat delete_extra.
"""
import logging
import os
import secrets
import shutil
from datetime import datetime

from shared.snapshot import long_path, strip_long

log = logging.getLogger("agent.copy")

MODES = ("replace", "new")
COPY_BUF = 1024 * 1024


class CopyError(ValueError):
    """Loi do lua chon cua nguoi dung (duong dan sai, dich trung nguon...)."""


def _norm(p):
    return os.path.normcase(os.path.abspath(strip_long(p))).rstrip("\\/")


def _inside(child, parent):
    c, p = _norm(child), _norm(parent)
    return c == p or c.startswith(p + os.sep)


def _stamp(now=None):
    return (now or datetime.now()).strftime("%Y%m%d_%H%M%S")


def unique_name(folder, name, is_dir, now=None):
    """baocao.docx -> baocao_20261212_153000.docx (them _2, _3... neu van trung)."""
    stem, ext = (name, "") if is_dir else os.path.splitext(name)
    base = f"{stem}_{_stamp(now)}"
    cand, i = f"{base}{ext}", 2
    while os.path.lexists(os.path.join(folder, cand)):
        cand, i = f"{base}_{i}{ext}", i + 1
    return cand


def _looks_like_file(dest):
    return bool(os.path.splitext(dest.rstrip("\\/"))[1]) and not os.path.isdir(dest)


def plan_copy(sources, dest, mode="replace", now=None):
    """Tinh dich cho tung nguon (chua chep gi). Tra ve [{source, kind, target, existed}] va loi tung muc."""
    if mode not in MODES:
        raise CopyError(f"Chế độ không hợp lệ: {mode}")
    if not dest or not os.path.isabs(dest):
        raise CopyError("Hãy chọn nơi lưu là một đường dẫn đầy đủ, vd E:\\Backup")
    srcs = [s for s in (sources or []) if s]
    if not srcs:
        raise CopyError("Chưa chọn file hoặc thư mục nguồn")
    exact_file = len(srcs) == 1 and os.path.isfile(srcs[0]) and _looks_like_file(dest)
    if not exact_file and os.path.isfile(dest):
        raise CopyError(f"Nơi lưu {dest} là một file - hãy chọn thư mục")
    folder = os.path.dirname(dest) if exact_file else dest
    items, errors = [], []
    for s in srcs:
        s = os.path.abspath(s)
        if not os.path.exists(s):
            errors.append({"path": s, "error": "không tồn tại"})
            continue
        is_dir = os.path.isdir(s)
        if is_dir and _inside(folder, s):
            raise CopyError(f"Nơi lưu {dest} nằm bên trong thư mục nguồn {s} - hãy chọn chỗ khác")
        name = os.path.basename(dest) if exact_file else (os.path.basename(s.rstrip("\\/")) or "o_dia")
        target = os.path.join(folder, name)
        existed = os.path.lexists(target)
        if existed and mode == "new":
            target = os.path.join(folder, unique_name(folder, name, is_dir, now))
            existed = False
        if _norm(target) == _norm(s):
            raise CopyError(f"Nơi lưu trùng với chính nguồn {s} - hãy chọn thư mục khác")
        items.append({"source": s, "kind": "folder" if is_dir else "file", "target": target, "existed": existed})
    return items, errors


def _walk_files(root, errors):
    """[(rel, abs, size)] cua moi file trong root (khong theo symlink)."""
    out = []

    def onerror(e):
        errors.append({"path": getattr(e, "filename", root), "error": str(e)})

    lp = long_path(root)
    for cur, dirs, files in os.walk(lp, onerror=onerror):
        dirs.sort()
        for n in sorted(files):
            p = os.path.join(cur, n)
            try:
                st = os.stat(p, follow_symlinks=False)
            except OSError as e:
                errors.append({"path": strip_long(p), "error": str(e)})
                continue
            out.append((os.path.relpath(p, lp), strip_long(p), st.st_size))
    return out


def _copy_file(src, dst, on_bytes):
    os.makedirs(os.path.dirname(long_path(dst)), exist_ok=True)
    with open(long_path(src), "rb") as fi, open(long_path(dst), "wb") as fo:
        while True:
            b = fi.read(COPY_BUF)
            if not b:
                break
            fo.write(b)
            on_bytes(len(b))
    shutil.copystat(long_path(src), long_path(dst))


class _Progress:
    def __init__(self, total, cb, start=0, span=100):
        self.total, self.cb, self.done = total, cb, 0
        self.start, self.span = start, span

    def __call__(self, n):
        self.done += n
        if self.cb:
            pct = self.start + (self.span * self.done / self.total if self.total else self.span)
            self.cb(pct, f"Đã chép {self.done / 1048576:,.1f}/{self.total / 1048576:,.1f} MB")


def _rmtree(p):
    shutil.rmtree(long_path(p), ignore_errors=True)


def copy_to_destination(sources, dest, mode="replace", progress_cb=None, now=None):
    """
    Chep tung nguon ra dest. progress_cb(pct, msg) co the nem ngoai le (Huy) -> don file tam, ban cu con nguyen.
    Tra ve {dest, mode, items:[{source, kind, target, replaced, files, bytes}], files, bytes, skipped:[...]}
    """
    items, skipped = plan_copy(sources, dest, mode, now)
    os.makedirs(long_path(os.path.dirname(items[0]["target"]) if items else dest), exist_ok=True)
    work = []
    for it in items:
        files = _walk_files(it["source"], skipped) if it["kind"] == "folder" else \
            [("", it["source"], os.path.getsize(it["source"]))]
        work.append((it, files))
    total = sum(sz for _, files in work for *_, sz in files)
    prog = _Progress(total, progress_cb, 2, 96)
    if progress_cb:
        progress_cb(1, f"Chép {len(items)} mục ({total / 1048576:,.1f} MB) vào {dest}"
                       f" - {'thay thế bản cũ' if mode == 'replace' else 'lưu thành bản mới'}")
    out, n_files, n_bytes = [], 0, 0
    for it, files in work:
        folder, name = os.path.split(it["target"])
        tmp = os.path.join(folder, f".{name}.bks-tmp-{secrets.token_hex(3)}")
        copied, cbytes = 0, 0
        try:
            if it["kind"] == "folder":
                os.makedirs(long_path(tmp), exist_ok=True)
                for rel, src, size in files:
                    try:
                        _copy_file(src, os.path.join(tmp, rel), prog)
                    except PermissionError as e:
                        skipped.append({"path": src, "error": str(e)})
                        prog(size)
                        continue
                    except OSError as e:
                        if getattr(e, "winerror", None) in (32, 33):      # file dang bi khoa
                            skipped.append({"path": src, "error": str(e)})
                            prog(size)
                            continue
                        raise
                    copied += 1
                    cbytes += size
            else:
                _copy_file(it["source"], tmp, prog)
                copied, cbytes = 1, files[0][2]
            # Thay the: doi ten ban cu sang ten tam -> dua ban moi vao -> xoa ban cu
            old = None
            if os.path.lexists(it["target"]):
                if it["kind"] == "file" and os.path.isfile(it["target"]):
                    os.replace(long_path(tmp), long_path(it["target"]))
                else:
                    old = os.path.join(folder, f".{name}.bks-old-{secrets.token_hex(3)}")
                    os.rename(long_path(it["target"]), long_path(old))
                    os.rename(long_path(tmp), long_path(it["target"]))
            else:
                os.rename(long_path(tmp), long_path(it["target"]))
            if old:
                if os.path.isdir(old):
                    _rmtree(old)
                else:
                    os.remove(long_path(old))
        except BaseException:
            if os.path.isdir(long_path(tmp)):
                _rmtree(tmp)
            elif os.path.exists(long_path(tmp)):
                os.remove(long_path(tmp))
            raise
        log.info("Chép %s -> %s (%d file)", it["source"], it["target"], copied)
        out.append({"source": it["source"], "kind": it["kind"], "target": it["target"],
                    "replaced": bool(it["existed"]), "files": copied, "bytes": cbytes})
        n_files += copied
        n_bytes += cbytes
    if progress_cb:
        progress_cb(99, f"Đã chép {n_files} file vào {dest}")
    return {"dest": dest, "mode": mode, "items": out, "files": n_files, "bytes": n_bytes, "skipped": skipped[:500]}


# ===================================================================== khoi phuc

def _same(a_size, a_mtime, b_path):
    try:
        st = os.stat(long_path(b_path))
    except OSError:
        return False
    return st.st_size == a_size and abs(st.st_mtime - a_mtime) < 2.0


def restore_copies(items, target_dir=None, delete_extra=False, dry_run=False, progress_cb=None):
    """
    Chep nguoc ban sao ve. items = danh sach 'items' luc sao luu.
    Tra ve summary {to_add, to_overwrite, to_delete, unchanged, missing:[...]}.
    """
    plan, missing, deletes = [], [], []
    for it in items or []:
        src_root = it.get("target")
        if not src_root or not os.path.exists(src_root):
            missing.append(src_root or "?")
            continue
        name = os.path.basename(str(it.get("source", "")).rstrip("\\/")) or os.path.basename(src_root)
        dst_root = os.path.join(target_dir, name) if target_dir else it["source"]
        if it.get("kind") == "folder":
            errs = []
            have = set()
            for rel, src, size in _walk_files(src_root, errs):
                have.add(os.path.normcase(rel))
                dst = os.path.join(dst_root, rel)
                st = os.stat(long_path(src))
                if not os.path.exists(long_path(dst)):
                    plan.append(("add", src, dst, size))
                elif not _same(st.st_size, st.st_mtime, dst):
                    plan.append(("overwrite", src, dst, size))
                else:
                    plan.append(("same", src, dst, size))
            if delete_extra and os.path.isdir(dst_root):
                for rel, path, _ in _walk_files(dst_root, errs):
                    if os.path.normcase(rel) not in have:
                        deletes.append(path)
        else:
            st = os.stat(long_path(src_root))
            if not os.path.exists(long_path(dst_root)):
                plan.append(("add", src_root, dst_root, st.st_size))
            elif not _same(st.st_size, st.st_mtime, dst_root):
                plan.append(("overwrite", src_root, dst_root, st.st_size))
            else:
                plan.append(("same", src_root, dst_root, st.st_size))
    summary = {"to_add": sum(1 for p in plan if p[0] == "add"),
               "to_overwrite": sum(1 for p in plan if p[0] == "overwrite"),
               "unchanged": sum(1 for p in plan if p[0] == "same"),
               "to_delete": len(deletes), "missing": missing}
    if dry_run:
        return summary
    todo = [p for p in plan if p[0] != "same"]
    prog = _Progress(sum(p[3] for p in todo), progress_cb, 5, 90)
    for _, src, dst, _size in todo:
        _copy_file(src, dst, prog)
    for p in deletes:
        try:
            os.remove(long_path(p))
        except OSError as e:
            log.warning("Không xoá được %s: %s", p, e)
    return summary
