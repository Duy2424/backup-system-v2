"""
Khoi phuc ban .bkup. File duoc tai, giai ma va giai nen lien mach ra thu muc tam, kiem tra xong moi ghi vao du lieu
that.

Chi ghi file thieu hoac khac. Xoa file thua, khoi phuc ra thu muc khac va ap lai cau hinh he thong la tuy chon.
"""
import contextlib
import errno
import json
import logging
import os
import shutil
import tarfile
import time
from datetime import datetime

import zstandard

from shared import config
from shared.encryption_utils import open_decrypt_stream
from shared.fileops import copy_file, make_writable, replacing, retry_locked, set_attrs, under_any
from shared.snapshot import (ExcludeMatcher, compare_snapshots, create_snapshot, long_path, path_key, real_name,
                             strip_long)
from shared.text import os_reason, vn_int, vn_mb, vn_num, vn_secs
from agent import job_locks, sql_registry, system_state
from agent.remote_storage import RemoteStorageClient

log = logging.getLogger("agent.restore")

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
COPY_BUF = 1024 * 1024
HIDDEN_ATTRS = 0x1 | 0x2 | 0x4  # READONLY, HIDDEN, SYSTEM
OTHER_WINDOWS = "Registry không nhập vì bản này của một Windows khác (máy khác, hoặc Windows đã cài lại hay nâng cấp)"


class _CountingReader:
    def __init__(self, raw, on_bytes):
        self.raw, self.on_bytes = raw, on_bytes

    def read(self, n=-1):
        b = self.raw.read(n)
        self.on_bytes(len(b))
        return b


def _open_tar_stream(plain):
    """plain la BufferedReader da giai ma. Tu nhan ra zstd hay gzip (ban cu)."""
    if plain.peek(4)[:4] == ZSTD_MAGIC:
        return tarfile.open(fileobj=zstandard.ZstdDecompressor().stream_reader(plain), mode="r|")
    return tarfile.open(fileobj=plain, mode="r|*")


def _safe_dest(root, name):
    """Duong dan dich an toan: chan ../, duong dan tuyet doi va o dia. Tra ve dang \\\\?\\ de giu dung ten nhu "bao
    cao."."""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or ":" in p for p in parts):
        return None
    return os.path.join(long_path(root), *parts)


def extract_stream(tar, dest_root, dest_for=None, errors=None):
    """Giai nen tuan tu, chi lay file thuong va thu muc. Tra ve (ok, bo_qua).

    dest_for(name) cho biet duong dan dich, None la bo qua. Khong truyen thi giai nen vao dest_root.
    errors la danh sach nhan cac file khong ghi duoc (dang mo, het quyen) de lam tiep. Khong truyen thi nem loi."""
    ok = skipped = 0
    for m in tar:
        name = real_name(m.name)
        dest = dest_for(name) if dest_for else _safe_dest(dest_root, name)
        if dest is None or not (m.isfile() or m.isdir()):
            skipped += 1
            continue
        try:
            if m.isdir():
                os.makedirs(long_path(dest), exist_ok=True)
                continue
            os.makedirs(long_path(os.path.dirname(dest)), exist_ok=True)
            with replacing(dest) as out:
                shutil.copyfileobj(tar.extractfile(m), out, COPY_BUF)
        except OSError as e:
            if errors is None or e.errno == errno.ENOSPC:
                raise
            errors.append({"path": strip_long(dest), "error": os_reason(e)})
            continue
        try:
            os.utime(long_path(dest), (m.mtime, m.mtime))
        except OSError:
            pass
        ok += 1
    return ok, skipped


def _place(src, dst, info):
    """Dua file da giai nen vao cho. Loi giua chung (dia day, file dang mo) thi file dich con nguyen."""
    os.makedirs(long_path(os.path.dirname(dst)), exist_ok=True)
    make_writable(dst)
    try:
        retry_locked(os.replace, long_path(src), long_path(dst))  # cung o dia thi chi doi ten, khong chep
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        copy_file(src, dst, atomic=True)
    if info.get("mtime"):
        os.utime(long_path(dst), (info["mtime"], info["mtime"]))
    set_attrs(dst, info.get("attrs"))


def _extra_files(backup_snap, extra, current):
    """Chon trong `extra` (rel co tren may, khong co trong ban sao luu) nhung file duoc xoa. Tra ve (rel duoc xoa, so
    file giu lai, ly do khong xoa gi hoac None).

    File hay thu muc khong doc duoc luc sao luu thi giu lai, vi .bkup khong co ban nao cua chung. Ten chi khac chu hoa /
    thuong la cung mot file."""
    skipped = backup_snap.get("skipped") or []
    if backup_snap.get("skipped_total", 0) > len(skipped) or ("skipped_total" not in backup_snap and len(skipped) >= 500):
        return [], len(extra), "không xoá file thừa vì lúc sao lưu có quá nhiều file không đọc được"
    kept = {path_key(x["path"]) for x in skipped if x.get("path")}
    known = {os.path.normcase(rel) for rel in backup_snap["files"]}
    gone = [rel for rel in extra if os.path.normcase(rel) not in known and not under_any(current[rel]["abs_path"], kept)]
    return gone, len(extra) - len(gone), None


def perform_restore(user, backup_filename, progress_cb=None, dry_run=False, delete_extra=False,
                    target_dir=None, restore_system=True):
    """
    Tra ve {success, dry_run, target, compare_result, system_diffs, system_applied, system_left (khac biet con lai sau
    khi ap cau hinh he thong), components, backup_date}. Neu co thi kem errors va errors_count (file khong ghi duoc),
    delete_errors, kept_unreadable, delete_skipped (xem _extra_files), databases (so file .bak trong target), va khi chay
    thu tai cho la write_paths, delete_paths (cac file se ghi, se xoa).

    progress_cb(percent, message) co the nem JobCancelled.
    """
    def progress(p, m):
        if progress_cb:
            progress_cb(int(p), m)
        log.info("[%3d%%] %s", int(p), m)

    restore_system = restore_system and not target_dir
    t0 = time.perf_counter()
    work_dir = os.path.join(config.RESTORE_TEMP_DIR, f"restore_{datetime.now():%Y%m%d_%H%M%S_%f}")
    extract_dir = os.path.join(work_dir, "x")
    os.makedirs(extract_dir, exist_ok=True)
    errors, notes, locks = [], {}, contextlib.ExitStack()
    try:
        if target_dir:
            locks.enter_context(job_locks.writing([target_dir], progress_cb))
        # 1. Tai, giai ma, giai nen
        progress(2, f"Đang tải {backup_filename} ...")
        client = RemoteStorageClient(config.SERVER_URL, headers=user.get("_auth_headers"))
        resp = client.download_stream(backup_filename)
        total = int(resp.headers.get("Content-Length") or 0)
        got = [0]
        last = [0.0]

        def on_bytes(n):
            got[0] += n
            now = time.monotonic()
            if total and now - last[0] >= 0.5:
                last[0] = now
                progress(3 + 57 * got[0] / total,
                         f"Đã tải và giải mã {vn_num(got[0] / 1048576, 0)}/{vn_mb(total, 0)}")

        def dest_for(name):
            # Khoi phuc ra thu muc khac thi ghi thang _data/... va _sql/... vao dich, khong qua thu muc tam
            top, _, rest = name.partition("/")
            if target_dir and top == "_sql" and rest:
                notes["databases"] = notes.get("databases", 0) + 1
                return None if dry_run else _safe_dest(target_dir, name)
            if target_dir and top == "_data" and rest:
                return None if dry_run else _safe_dest(target_dir, rest)
            return _safe_dest(extract_dir, name)

        try:
            plain = open_decrypt_stream(_CountingReader(resp.raw, on_bytes), user["encryption_key"])
            with _open_tar_stream(plain) as tar:
                n_ok, n_skip = extract_stream(tar, extract_dir, dest_for, errors if target_dir else None)
        finally:
            resp.close()
        progress(60, f"Giải nén và xác thực xong: {vn_int(n_ok)} mục" + (f", bỏ qua {n_skip}" if n_skip else ""))

        # 2. Metadata
        def load_meta(name, required=False):
            # Doc dang byte vi ten file trong danh muc co the chua nua ky tu UTF-16
            p = os.path.join(extract_dir, "_meta", name)
            if not required and not os.path.exists(p):
                return None
            with open(p, "rb") as f:
                return json.load(f)

        metadata = load_meta("metadata.json", required=True)
        if not target_dir:
            locks.enter_context(job_locks.writing(metadata.get("paths") or [], progress_cb))
        components = metadata.get("components")
        backup_state = load_meta("system_state.json") or {}
        backup_snap = load_meta("snapshot.json") if components is None or "files" in components else None

        compare_result = {"missing": [], "extra": [], "modified": [], "same": [],
                          "summary": {"total_backup": 0, "total_current": 0, "to_add": 0,
                                      "to_delete": 0, "to_overwrite": 0, "unchanged": 0}}
        data_dir = os.path.join(extract_dir, "_data")

        # 3a. Khoi phuc ra thu muc khac: du lieu da nam o dich tu luc giai nen
        if target_dir and backup_snap is not None:
            if not dry_run:
                for rel in backup_snap.get("partial") or []:  # luc sao luu chi doc duoc mot phan, khong giao file hong
                    dest = _safe_dest(target_dir, rel)
                    if dest and os.path.isfile(long_path(dest)):
                        os.remove(long_path(dest))
                for rel, info in backup_snap["files"].items():
                    set_attrs(_safe_dest(target_dir, rel) or target_dir, info.get("attrs", 0) & HIDDEN_ATTRS)
            n_done = len(backup_snap["files"]) - len(errors)
            progress(65, f"Đã khôi phục {vn_int(n_done)} file vào {target_dir}")
            compare_result["summary"].update(total_backup=len(backup_snap["files"]), to_add=n_done)
            sys_diffs = []
        else:
            # 3b. So sanh voi hien tai
            current_snap = None
            if backup_snap is not None:
                progress(65, "Đang so sánh với dữ liệu hiện tại...")
                matcher = ExcludeMatcher.from_config(config)
                current_snap = create_snapshot(metadata.get("paths", []), matcher=matcher, reference=backup_snap)
                compare_result = compare_snapshots(backup_snap, current_snap)
                s = compare_result["summary"]
                # Kho v2 va file mat khau kho khong co trong current_snap nen bi tinh la thieu. Dang co tren may thi
                # giu nguyen, khong ghi de.
                lost = [rel for rel in compare_result["missing"]
                        if not matcher.owns(backup_snap["files"][rel].get("abs_path") or rel)]
                notes["kept_own"] = len(compare_result["missing"]) - len(lost)
                compare_result["missing"], s["to_add"] = lost, len(lost)
                if delete_extra:
                    gone, n_kept, why = _extra_files(backup_snap, compare_result["extra"], current_snap["files"])
                    compare_result["extra"], s["to_delete"] = gone, len(gone)
                    notes.update({"delete_skipped": why} if why else {"kept_unreadable": n_kept})
                    if dry_run:
                        notes["delete_paths"] = [current_snap["files"][rel]["abs_path"] for rel in gone]
                if dry_run:
                    notes["write_paths"] = [backup_snap["files"][rel].get("abs_path") or rel
                                            for rel in compare_result["modified"] + lost]
                progress(72, f"So sánh: thêm {vn_int(s['to_add'])}, ghi đè {vn_int(s['to_overwrite'])}, "
                             f"thừa {vn_int(s['to_delete'])}, giữ nguyên {vn_int(s['unchanged'])}")
            sys_diffs = []
            databases = sql_registry.saved_databases(os.path.join(extract_dir, "_sql")) if restore_system else []
            reg_dir = os.path.join(extract_dir, "_registry")
            has_registry = restore_system and os.path.isdir(reg_dir)
            same_windows = has_registry and sql_registry.same_windows(metadata, backup_state)
            if restore_system and dry_run:
                sys_diffs = [f"CSDL {sql_registry.database_label(i, db)} sẽ bị ghi đè" for i, db, _ in databases]
                if has_registry:
                    sys_diffs.append("Registry sẽ được nhập lại" if same_windows else OTHER_WINDOWS)
                if backup_state:
                    with job_locks.system(progress_cb, 80):
                        sys_diffs += system_state.differences(backup_state)

            if not dry_run:
                left = notes["system_left"] = []
                for instance, db, bak in databases:
                    name = f"CSDL {sql_registry.database_label(instance, db)}"
                    progress(75, f"Khôi phục {name}")
                    why = sql_registry.restore_sql_database(instance, db, bak)
                    if why:
                        left.append(f"{name} không khôi phục được ({why})")
                if has_registry:
                    progress(78, "Khôi phục Windows Registry")
                    with job_locks.system(progress_cb, 78):
                        left += sql_registry.restore_registry(reg_dir) if same_windows else [OTHER_WINDOWS]

                if backup_snap is not None and current_snap is not None:
                    if delete_extra:
                        progress(80, f"Xoá {vn_int(len(compare_result['extra']))} file thừa")
                        for rel in compare_result["extra"]:
                            p = current_snap["files"][rel]["abs_path"]
                            try:
                                make_writable(p)
                                os.remove(long_path(p))
                            except OSError as e:
                                log.warning("Không xoá được %s: %s", p, e)
                                notes.setdefault("delete_errors", []).append({"path": p, "error": os_reason(e)})
                    todo = compare_result["modified"] + compare_result["missing"]
                    progress(85, f"Ghi {vn_int(len(todo))} file")
                    for rel in todo:
                        info = backup_snap["files"][rel]
                        src = _safe_dest(data_dir, rel)
                        try:
                            if not info.get("abs_path") or not src or not os.path.exists(src):
                                raise OSError("bản sao lưu không có dữ liệu của file này")
                            _place(src, info["abs_path"], info)
                        except OSError as e:
                            if e.errno == errno.ENOSPC:
                                raise
                            log.warning("Không ghi được %s: %s", info.get("abs_path") or rel, e)
                            errors.append({"path": info.get("abs_path") or rel, "error": os_reason(e)})

        secs = time.perf_counter() - t0
        if dry_run:
            progress(100, "Chạy thử xong (không thay đổi gì)")
        else:
            # Bao 100% truoc khi doi mang, vi doi IP hay tuong lua co the cat ket noi toi server. Co file loi thi chua
            # bao xong, agent se bao that bai kem ten file.
            progress(99 if errors else 100, f"Khôi phục xong trong {vn_secs(secs)}" +
                     (", đang áp dụng cấu hình hệ thống..." if backup_state and restore_system else ""))
            if backup_state and restore_system:
                notes["system_applied"] = True
                with job_locks.system(progress_cb, 99):
                    left = system_state.restore_system_state(backup_state)
                notes["system_left"] = notes.get("system_left", []) + (left or [])

        if errors:
            notes.update(errors=errors[:200], errors_count=len(errors))
        return {"success": not errors, "dry_run": dry_run, "target": target_dir, "compare_result": compare_result,
                "system_diffs": sys_diffs, "components": components,
                "backup_date": metadata.get("created_at"), **notes}
    finally:
        locks.close()
        shutil.rmtree(long_path(work_dir), ignore_errors=True)
