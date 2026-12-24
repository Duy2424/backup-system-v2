"""
Sao luu bang cach chep nguyen file / thu muc ra noi nguoi dung chon.

replace: chep vao ten tam roi moi doi ten, loi giua chung khong mat ban cu.
new: giu ban cu, ban moi them ngay gio vao ten (baocao_20261212_153000.docx).
Khoi phuc chi ghi file thieu hoac khac. File thua chi bi xoa khi bat delete_extra. File dang co cua kho v2 va cua chinh
he thong thi giu nguyen.
"""
import logging
import os
import re
import shutil
import time
from datetime import datetime

from agent import job_locks
from shared import config
from shared.fileops import TMP_HEAD, copy_file, make_writable, retry_locked, temp_name, under_any
from shared.snapshot import ExcludeMatcher, is_link, is_link_path, long_path, strip_long
from shared.text import os_reason, vn_bytes, vn_int, vn_mb, vn_num

log = logging.getLogger("agent.copy")

MODES = ("replace", "new")
SKIPPED_KEPT = 100  # so muc khong doc duoc ghi kem moi ban sao, de khoi phuc khong xoa nham chung
RENAME_WAITS = (0.1, 0.3, 0.8, 2.0)  # giay; thu muc vua chep xong hay bi trinh diet virus giu trong chop mat
STALE_TMP = 24 * 3600  # giay; ban chep do cu hon the nay la cua lan chay da chet (mat dien, agent bi tat)
_LEFTOVER = re.compile(r"\..+\.bks-(tmp|old)-[0-9a-f]{6}")


class CopyError(ValueError):
    """Loi do lua chon cua nguoi dung, vd duong dan sai, dich trung nguon."""


def _norm(p):
    """Duong dan that (theo junction, o subst), de so sanh hai duong dan."""
    return os.path.normcase(strip_long(os.path.realpath(strip_long(p)))).rstrip("\\/")


def _inside(child, parent):
    c, p = _norm(child), _norm(parent)
    return c == p or c.startswith(p + os.sep)


def _names(sources):
    """Ten o noi luu cho tung (duong dan, la thu muc). Hai nguon trung ten thi them ~2, ~3 de khong de len nhau."""
    out, used = [], set()
    for path, is_dir in sources:
        base = os.path.basename(path.rstrip("\\/")) or "o_dia"
        stem, ext = (base, "") if is_dir else os.path.splitext(base)
        name, n = base, 1
        while name.lower() in used:
            n += 1
            name = f"{stem}~{n}{ext}"
        used.add(name.lower())
        out.append(name)
    return out


def _stamp(now=None):
    return (now or datetime.now()).strftime("%Y%m%d_%H%M%S")


def unique_name(folder, name, is_dir, now=None):
    """baocao.docx thanh baocao_20261212_153000.docx, van trung thi them _2, _3..."""
    stem, ext = (name, "") if is_dir else os.path.splitext(name)
    base = f"{stem}_{_stamp(now)}"
    cand, i = f"{base}{ext}", 2
    while os.path.lexists(os.path.join(folder, cand)):
        cand, i = f"{base}_{i}{ext}", i + 1
    return cand


def _looks_like_file(dest):
    return bool(os.path.splitext(dest.rstrip("\\/"))[1]) and not os.path.isdir(dest)


def plan_copy(sources, dest, mode="replace", now=None):
    """Tinh dich cho tung nguon, chua chep gi. Tra ve [{source, kind, target, existed, place}] va loi tung muc. place la
    dich chua kem ngay gio: hai viec chung mot place thi phai cho nhau."""
    if mode not in MODES:
        raise CopyError(f"Chế độ không hợp lệ: {mode}")
    if not dest or not os.path.isabs(dest):
        raise CopyError("Hãy chọn nơi lưu là một đường dẫn đầy đủ, vd E:\\Backup")
    srcs = list({_norm(s): os.path.abspath(s) for s in reversed(sources or []) if s}.values())[::-1]
    if not srcs:
        raise CopyError("Chưa chọn file hoặc thư mục nguồn")
    exact_file = len(srcs) == 1 and os.path.isfile(long_path(srcs[0])) and _looks_like_file(dest)
    if not exact_file and os.path.isfile(long_path(dest)):
        raise CopyError(f"Nơi lưu {dest} là một file - hãy chọn thư mục")
    folder = os.path.dirname(dest) if exact_file else dest
    items, errors = [], []
    # Dat ten cho ca nguon dang vang mat, vd o USB chua cam. Neu khong, ten cua no roi vao tay nguon khac va ban sao tot
    # cua no bi thay mat.
    names = [os.path.basename(dest)] if exact_file else _names([(s, os.path.isdir(long_path(s))) for s in srcs])
    for s, name in zip(srcs, names):
        if not os.path.exists(long_path(s)):
            errors.append({"path": s, "error": "không tồn tại"})
            continue
        is_dir = os.path.isdir(long_path(s))
        if is_dir and _inside(folder, s):
            raise CopyError(f"Nơi lưu {dest} nằm bên trong thư mục nguồn {s} - hãy chọn chỗ khác")
        target = place = os.path.join(folder, name)
        existed = os.path.lexists(long_path(target))
        if existed and mode == "new":
            target = os.path.join(folder, unique_name(folder, name, is_dir, now))
            existed = False
        if _norm(target) == _norm(s):
            raise CopyError(f"Nơi lưu trùng với chính nguồn {s} - hãy chọn thư mục khác")
        inner = next((x for x in srcs if existed and _inside(x, target)), None)
        if inner:  # vd chep D:\\Du_an\\Du_an ra D:\\ thi "ban cu" sap bi thay lai chinh la thu muc chua nguon
            raise CopyError(f"Nguồn {inner} nằm trong {target}, là thư mục sẽ bị thay thế - hãy chọn nơi lưu khác")
        items.append({"source": s, "kind": "folder" if is_dir else "file", "target": target, "existed": existed,
                      "place": place})
    return items, errors


def _walk_files(root, errors):
    """[(rel, abs, size)] cua moi file trong root. Khong di vao junction / symlink vi co the lap vong hoac ra ngoai thu
    muc nguon.

    errors nhan them {"path", "error", "rel"}, ca thu muc khong liet ke duoc thi kem "dir": True."""
    out, stack = [], [("", long_path(root))]
    while stack:
        rel_dir, cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as e:
            errors.append({"path": strip_long(cur), "error": os_reason(e), "rel": rel_dir, "dir": True})
            continue
        subdirs = []
        for e in entries:
            rel = os.path.join(rel_dir, e.name)
            try:
                if e.is_dir():
                    if not is_link(e):
                        subdirs.append((rel, e.path))
                    continue
                size = e.stat(follow_symlinks=False).st_size
            except OSError as err:
                errors.append({"path": strip_long(e.path), "error": os_reason(err), "rel": rel})
                continue
            out.append((rel, strip_long(e.path), size))
        stack.extend(reversed(subdirs))
    return out


def _source_failed(e, src):
    """Loi nay co phai do chinh file nguon khong (vua bi xoa, dang bi khoa, het quyen, cung tu hong, trinh diet virus
    chan). Phai thi bo qua file do. Loi khac la cua noi luu (day, bi rut): phai dung, ban cu con nguyen."""
    return isinstance(e.filename, str) and strip_long(e.filename) == strip_long(src)


class _Progress:
    def __init__(self, total, cb, start=0, span=100):
        self.total, self.cb, self.done = total, cb, 0
        self.start, self.span = start, span

    def __call__(self, n):
        self.done += n
        if self.cb:
            pct = self.start + (self.span * self.done / self.total if self.total else self.span)
            self.cb(pct, f"Đã chép {vn_num(self.done / 1048576)}/{vn_mb(self.total)}")


def discard(p):
    """Xoa file / thu muc tam, ke ca file chi-doc (Windows khong cho xoa khi con thuoc tinh do). Khong nem loi."""
    def writable_then_retry(fn, path, _exc):
        try:
            os.chmod(path, 0o700)
            fn(path)
        except OSError as e:
            log.warning("Không xoá được %s: %s", strip_long(path), e)

    lp = long_path(p)
    if os.path.isdir(lp) and not is_link_path(lp):
        shutil.rmtree(lp, onerror=writable_then_retry)
    elif os.path.lexists(lp):
        try:
            os.remove(lp)
        except OSError:
            writable_then_retry(os.remove, lp, None)


def _keep_previous(it, rel, tmp):
    """Muc nay lan nay khong doc duoc: dua ban cua lan sao luu truoc sang ban moi, co the la mot file hoac ca thu muc
    con. Khong giu duoc thi nem loi, vi thay ban cu luc nay la mat ban tot cuoi cung."""
    prev = os.path.join(long_path(it["target"]), rel)
    if not it["existed"] or not os.path.exists(long_path(prev)):
        return
    if os.path.isdir(long_path(prev)):
        errs = []
        todo = [(os.path.join(rel, r), p) for r, p, _ in _walk_files(prev, errs)]
        if errs:
            raise OSError(f"Không đọc được bản sao cũ {errs[0]['path']}: {errs[0]['error']}")
    else:
        todo = [(rel, prev)]
    for r, p in todo:
        out = os.path.join(tmp, r)
        os.makedirs(long_path(os.path.dirname(out)), exist_ok=True)
        try:
            os.link(long_path(p), long_path(out))  # hard link nen khong ton cho, khong phai chep lai
        except OSError:  # o dia khong co hard link (exFAT, o mang)
            copy_file(p, out)


def _clean_leftovers(folder, items):
    """Don do con sot khi lan truoc bi tat ngang (mat dien, agent bi dung).

    Bi tat dung luc doi ten thi ban cu con nam o ten tam, tra no ve cho. Con lai la ban chep do hoac ban cu da bi thay,
    xoa di de moi lan mat dien khong ton them mot ban."""
    try:
        found = [n for n in os.listdir(long_path(folder)) if _LEFTOVER.fullmatch(n)]
    except OSError:
        return
    ours = {os.path.basename(it["target"])[:TMP_HEAD].lower(): it for it in items}
    busy = found and job_locks.others_writing(folder, [it["place"] for it in items])
    for n in found:
        p, head = os.path.join(folder, n), n.rsplit(".bks-", 1)[0][1:]
        it = ours.get(head.lower())
        if busy and (it is None or len(head) >= TMP_HEAD):
            continue  # co the la file viec khac dang chep, dang doi ten
        try:
            if ".bks-old-" in n:
                if it is None and len(head) >= TMP_HEAD:
                    continue  # ten da bi cat, khong biet la ban cu cua muc nao nen khong dong toi
                target = it["target"] if it else os.path.join(folder, head)
                if not os.path.lexists(long_path(target)):
                    os.rename(long_path(p), long_path(target))
                    log.warning("Trả lại bản sao cũ %s (lần trước bị ngắt giữa chừng)", target)
                    if it:
                        it["existed"] = True
                    continue
            elif time.time() - os.stat(long_path(p)).st_mtime < STALE_TMP:
                continue  # co the la may khac dang chep vao cung noi luu
            log.info("Dọn bản chép dở của lần chạy bị ngắt: %s", p)
            discard(p)
        except OSError as e:
            log.warning("Không dọn được %s: %s", p, e)


def _put_in_place(tmp, it):
    """Dua ban vua chep xong vao cho. Ban cu chi bi xoa khi ban moi da nam dung cho, loi giua chung thi tra lai."""
    target = it["target"]
    if not os.path.lexists(long_path(target)):
        retry_locked(os.rename, long_path(tmp), long_path(target), waits=RENAME_WAITS)
        return
    if it["kind"] == "file" and os.path.isfile(long_path(target)):
        make_writable(target)
        retry_locked(os.replace, long_path(tmp), long_path(target), waits=RENAME_WAITS)
        return
    old = temp_name(target, "bks-old")
    retry_locked(os.rename, long_path(target), long_path(old), waits=RENAME_WAITS)
    try:
        retry_locked(os.rename, long_path(tmp), long_path(target), waits=RENAME_WAITS)
    except BaseException:
        try:
            os.rename(long_path(old), long_path(target))
        except OSError as e:
            log.error("Không trả lại được bản cũ %s -> %s: %s", old, target, e)
        raise
    discard(old)


def _copy_item(it, files, errs, tmp, prog):
    """Chep mot muc ra ten tam. files la ket qua _walk_files, errs la cac muc khong doc duoc (them vao tai cho).

    Tra ve (so file, so byte). None nghia la khong doc duoc gi tu nguon, khi do phai giu nguyen ban cu."""
    if any(e.get("dir") and not e["rel"] for e in errs):
        return None  # khong liet ke duoc chinh thu muc nguon
    copied = cbytes = 0
    if it["kind"] == "folder":
        os.makedirs(long_path(tmp), exist_ok=True)
        for e in errs:
            _keep_previous(it, e["rel"], tmp)
    for rel, src, size in files:
        try:
            copy_file(src, os.path.join(tmp, rel) if rel else tmp, prog)
        except OSError as e:
            if not _source_failed(e, src):
                raise
            errs.append({"path": src, "error": os_reason(e), "rel": rel})
            prog(size)
            if rel:
                discard(os.path.join(tmp, rel))  # phan da chep do
                if not isinstance(e, FileNotFoundError):  # file da bi xoa thi ban moi khong co no
                    _keep_previous(it, rel, tmp)
            continue
        copied += 1
        cbytes += size
    if errs and not os.path.exists(long_path(it["source"])):
        errs.append({"path": it["source"], "error": "nguồn biến mất khi đang chép (ổ bị rút, mạng rớt?)", "rel": ""})
        return None
    return None if errs and not copied else (copied, cbytes)


def copy_to_destination(sources, dest, mode="replace", progress_cb=None, now=None):
    """
    Chep tung nguon ra dest.

    progress_cb(pct, msg) co the nem ngoai le (Huy), khi do don file tam va ban cu con nguyen. Nguon khong doc duoc thi
    giu ban cu cua no roi chep tiep nguon khac. Khong chep duoc gi thi nem CopyError.
    Tra ve {dest, mode, items:[{source, kind, target, replaced, files, bytes, skipped}], files, bytes, skipped:[...],
    failed:[nguon khong co trong ban sao nay]}
    """
    items, skipped = plan_copy(sources, dest, mode, now)
    failed = list(skipped)
    if items:
        folder = os.path.dirname(items[0]["target"])
        os.makedirs(long_path(folder), exist_ok=True)
        _clean_leftovers(folder, items)
    work = []
    for it in items:
        errs = []
        if it["kind"] == "folder":
            files = _walk_files(it["source"], errs)
        else:
            try:
                files = [("", it["source"], os.path.getsize(long_path(it["source"])))]
            except OSError as e:  # file vua bi xoa sau khi lap ke hoach
                skipped.append({"path": it["source"], "error": os_reason(e)})
                failed.append(skipped[-1])
                continue
        work.append((it, files, errs))
    total = sum(sz for _, files, _ in work for *_, sz in files)
    prog = _Progress(total, progress_cb, 2, 96)
    if progress_cb:
        progress_cb(1, f"Chép {len(items)} mục ({vn_bytes(total)}) vào {dest}"
                       f" - {'thay thế bản cũ' if mode == 'replace' else 'lưu thành bản mới'}")
    out, n_files, n_bytes = [], 0, 0
    for it, files, errs in work:
        tmp = long_path(temp_name(it["target"], "bks-tmp"))  # dang \\?\ de ten nhu "bao cao.", "nul" chep dung file
        try:
            done = _copy_item(it, files, errs, tmp, prog)
            if done:
                with job_locks.swapping(it["target"], progress_cb, 97):
                    _put_in_place(tmp, it)
        finally:
            discard(tmp)  # loi, huy hoac khong doc duoc nguon; chep xong thi ten tam khong con
        skipped += [{"path": e["path"], "error": e["error"]} for e in errs]
        if not done:
            failed.append({"path": it["source"], "error": errs[-1]["error"]})
            log.warning("Không chép được %s: %s", it["source"], errs[-1]["error"])
            continue
        copied, cbytes = done
        log.info("Chép %s -> %s (%d file)", it["source"], it["target"], copied)
        item = {"source": it["source"], "kind": it["kind"], "target": it["target"], "replaced": bool(it["existed"]),
                "files": copied, "bytes": cbytes, "skipped": [e["rel"] for e in errs[:SKIPPED_KEPT]]}
        if len(errs) > SKIPPED_KEPT:
            item["skipped_more"] = True
        out.append(item)
        n_files += copied
        n_bytes += cbytes
    if skipped and not out:
        raise CopyError("Không sao lưu được mục nào - " + "; ".join(f"{e['path']}: {e['error']}" for e in skipped[:3]))
    if progress_cb:
        progress_cb(99, f"Đã chép {vn_int(n_files)} file vào {dest}")
    return {"dest": dest, "mode": mode, "items": out, "files": n_files, "bytes": n_bytes, "skipped": skipped,
            "failed": failed}


# --- khoi phuc

def _same(a_size, a_mtime, b_path):
    try:
        st = os.stat(long_path(b_path))
    except OSError:
        return False
    return st.st_size == a_size and abs(st.st_mtime - a_mtime) < 2.0


def _extra_files(it, dst_root, have, errs):
    """File co o may that ma khong co trong ban sao. Tra ve (danh sach, ly do khong xoa hoac None). Khong chac file nao
    da duoc sao luu thi khong xoa gi."""
    if errs:
        return [], f"giữ lại file thừa vì không đọc hết được bản sao {it['target']}"
    if it.get("skipped_more"):
        return [], "giữ lại file thừa vì lúc sao lưu có quá nhiều file không đọc được"
    kept = [os.path.normcase(r) for r in it.get("skipped") or [] if isinstance(r, str) and r]
    out = []
    for rel, path, _ in _walk_files(dst_root, []):
        r = os.path.normcase(rel)
        if r not in have and not any(r == k or r.startswith(k + os.sep) for k in kept):
            out.append(path)
    return out, None


def restore_copies(items, target_dir=None, delete_extra=False, dry_run=False, progress_cb=None):
    """
    Chep nguoc ban sao ve. items la danh sach 'items' luc sao luu.

    Tra ve summary {to_add, to_overwrite, to_delete, unchanged, missing:[...]}, neu co thi kem errors, delete_errors,
    delete_skipped (ly do khong xoa file thua) va kept_own (so file giu nguyen vi la cua kho v2 hoac cua he thong).
    Chay thu tai cho thi them write_paths, delete_paths la cac file se ghi, se xoa.
    """
    items = items or []
    matcher = ExcludeMatcher.from_config(config)

    def ours(path):
        return matcher.owns(path) or under_any(path, matcher.abs)

    names = _names([(str(it.get("source") or it.get("target") or "?"), it.get("kind") == "folder") for it in items])
    plan, missing, deletes, errors, keep_why, n_own = [], [], [], [], None, 0
    for it, name in zip(items, names):
        src_root = it.get("target")
        if not src_root or not os.path.exists(long_path(src_root)):
            missing.append(src_root or "?")
            continue
        dst_root = long_path(os.path.join(target_dir, name) if target_dir else it["source"])
        errs, have = [], set()
        files = _walk_files(src_root, errs) if it.get("kind") == "folder" else [("", src_root, 0)]
        for rel, src, size in files:
            have.add(os.path.normcase(rel))
            dst = os.path.join(dst_root, rel) if rel else dst_root
            try:
                st = os.stat(long_path(src))
            except OSError as e:
                errs.append({"path": src, "error": os_reason(e)})
                continue
            what = ("add" if not os.path.exists(long_path(dst))
                    else "same" if _same(st.st_size, st.st_mtime, dst) else "own" if ours(dst) else "overwrite")
            plan.append((what, src, dst, st.st_size))
        errors += [{"path": e["path"], "error": e["error"]} for e in errs]
        if delete_extra and it.get("kind") == "folder" and os.path.isdir(long_path(dst_root)):
            extra, why = _extra_files(it, dst_root, have, errs)
            gone = [p for p in extra if not ours(p)]
            n_own += len(extra) - len(gone)
            deletes += gone
            keep_why = keep_why or why
    summary = {"to_add": sum(1 for p in plan if p[0] == "add"),
               "to_overwrite": sum(1 for p in plan if p[0] == "overwrite"),
               "unchanged": sum(1 for p in plan if p[0] == "same"),
               "to_delete": len(deletes), "missing": missing}
    if keep_why:
        summary["delete_skipped"] = keep_why
    n_own += sum(1 for p in plan if p[0] == "own")
    if n_own:
        summary["kept_own"] = n_own
    todo = [p for p in plan if p[0] in ("add", "overwrite")]
    if dry_run and not target_dir:
        summary.update(write_paths=[strip_long(p[2]) for p in todo], delete_paths=[strip_long(p) for p in deletes])
    if not dry_run:
        prog = _Progress(sum(p[3] for p in todo), progress_cb, 5, 90)
        for _, src, dst, size in todo:
            try:
                copy_file(src, dst, prog, atomic=True)  # ngat giua chung thi file dich van la ban cu
            except OSError as e:  # mot file loi (dang mo, het quyen...) khong dung ca lan khoi phuc
                errors.append({"path": strip_long(dst), "error": os_reason(e)})
                prog(size)
        for p in deletes:
            try:
                make_writable(p)
                os.remove(long_path(p))
            except OSError as e:
                log.warning("Không xoá được %s: %s", p, e)
                summary.setdefault("delete_errors", []).append({"path": p, "error": os_reason(e)})
    if errors:
        summary["errors"] = errors[:200]
        summary["errors_count"] = len(errors)
    return summary
