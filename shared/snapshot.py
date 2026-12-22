"""Quet thu muc, tao manifest va so sanh (thieu, du, khac, giong). Chi bam lai file khi size hoac mtime doi."""
import fnmatch
import hashlib
import json
import os
import re
import stat as _stat
from datetime import datetime

HASH_BUF = 1024 * 1024
KHO_FORMAT = "backup-system-v2"  # truong "format" trong file config cua kho v2
_IS_WINDOWS = os.name == "nt"
# Symlink, junction va mount point thi khong bao gio di vao: co the lap vong, sang o dia khac, hoac ra ngoai thu muc
# nguon.
# Thu muc OneDrive (reparse tag cloud) van quet binh thuong.
_LINK_TAGS = {getattr(_stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003), getattr(_stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C)}


def is_link(entry):
    """DirEntry co phai symlink hoac junction NTFS khong. Python 3.11: is_symlink() tra False voi junction."""
    if entry.is_symlink():
        return True
    try:
        return getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) in _LINK_TAGS
    except OSError:
        return False


def is_link_path(path):
    """Nhu is_link nhung nhan duong dan."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return _stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) in _LINK_TAGS


_LONG, _LONG_UNC = "\\\\?\\", "\\\\?\\UNC\\"


def long_path(p):
    """Them tien to \\\\?\\ de vuot gioi han 260 ky tu tren Windows. Da co tien to thi giu nguyen."""
    p = os.fspath(p)
    if not _IS_WINDOWS or p.startswith(_LONG):
        return p
    p = os.path.abspath(p)
    return _LONG_UNC + p[2:] if p.startswith("\\\\") else _LONG + p


def _bare(p):
    if p.startswith(_LONG_UNC):
        return "\\\\" + p[len(_LONG_UNC):]
    return p[len(_LONG):] if p.startswith(_LONG) else p


def strip_long(p):
    """Bo tien to \\\\?\\ de hien ra hoac luu lai.

    Giu tien to neu thieu no thi Windows hieu thanh file khac. Do la ten ket thuc bang dau cham hay dau cach ("bao cao."
    thanh "bao cao") va ten thiet bi ("nul"); NAS, WSL, Git Bash tao duoc nhung ten nhu vay."""
    q = _bare(p)
    return q if q == p or long_path(q) == p else p


def path_key(p):
    """De so hai duong dan co phai cung mot file: tuyet doi, bo tien to \\\\?\\, khong phan biet hoa thuong tren
    Windows."""
    p = os.fspath(p)
    return os.path.normcase(_bare(p) if p.startswith(_LONG) else os.path.abspath(p))


def tar_name(rel):
    """Ten ghi vao file tar. Ten tren NTFS co the chua nua ky tu UTF-16 (ten bi cat ngang emoji) ma tar khong nhan, nen
    doi sang dang byte tar giu nguyen duoc. real_name() doi nguoc lai."""
    return rel if rel.isascii() else rel.encode("utf-8", "surrogatepass").decode("utf-8", "surrogateescape")


def real_name(name):
    try:
        return name if name.isascii() else name.encode("utf-8", "surrogateescape").decode("utf-8", "surrogatepass")
    except UnicodeError:  # ban sao luu cu ghi ten theo cach khac
        return name


def is_kho(path):
    """path co phai thu muc goc cua mot kho v2 khong, xet theo file config ghi luc tao kho."""
    cfg_file = long_path(os.path.join(path, "config"))
    try:
        with open(cfg_file, "rb") as f:
            cfg = json.loads(f.read(65536))
        return isinstance(cfg, dict) and cfg.get("format") == KHO_FORMAT
    except (FileNotFoundError, ValueError, RecursionError):
        return False
    except OSError:
        # Co file nhung dang bi khoa hoac khong co quyen doc: xet theo thu muc con. Tuong nham mot thu muc la kho thi
        # chi thieu no trong ban sao luu, con khong nhan ra kho thi khoi phuc co the xoa het pack.
        return os.path.isfile(cfg_file) and all(os.path.isdir(long_path(os.path.join(path, d)))
                                                for d in ("keys", "packs"))


def in_kho(path, seen):
    """Thu muc path (dang path_key) la mot kho v2 hoac nam trong mot kho. seen la {thu muc: ket qua}, de moi thu muc
    chi xet mot lan."""
    below = []
    while path not in seen and not is_kho(path):
        below.append(path)
        up = os.path.dirname(path)
        if up == path:
            seen[path] = False
        path = up
    hit = seen.setdefault(path, True)
    seen.update(dict.fromkeys(below, hit))
    return hit


class ExcludeMatcher:
    """So khop glob theo ten file / thu muc, khong phan biet hoa thuong, khong so chuoi con.

    Kho v2 nam trong phan duoc chon cung bi bo qua: kho khong tu sao luu vao chinh no."""

    def __init__(self, dir_patterns=(), file_patterns=(), abs_paths=(), appdata_dir_patterns=()):
        self.dirs = [p.lower() for p in dir_patterns]
        self.files = [p.lower() for p in file_patterns]
        self.abs = {path_key(p) for p in abs_paths}
        self._abs_names = {os.path.basename(p).lower() for p in abs_paths}
        self.appdata_dirs = [p.lower() for p in appdata_dir_patterns]
        self.khos = {}  # {rel: duong dan} cua cac kho v2 da bo qua; dat None thi quet kho nhu thu muc thuong
        self._kho_dirs = {}

    @classmethod
    def from_config(cls, config):
        return cls(config.EXCLUDE_DIRS, config.EXCLUDE_FILES, config.exclude_abs_paths(),
                   getattr(config, "EXCLUDE_APPDATA_DIRS", ()))

    def skip_dir(self, name, path=None, rel=None):
        """rel = "<ten goc>/.../<name>", la duong dan cua thu muc trong phan duoc chon sao luu."""
        n = name.lower()
        if any(fnmatch.fnmatchcase(n, p) for p in self.dirs):
            return True
        if path is not None and path_key(path) in self.abs:
            return True
        # Ten bo nho dem chung chung (Temp, Cache, Packages...) chi bo qua khi nam trong mot thu muc AppData thuoc phan
        # duoc chon sao luu. Khong xet noi dat nguon, vi TEMP cua Windows cung nam trong AppData.
        if rel and self.appdata_dirs and any(fnmatch.fnmatchcase(n, p) for p in self.appdata_dirs):
            parts = rel.lower().split("/")[:-1]
            if parts:
                parts[0] = re.sub(r"~\d+$", "", parts[0])  # goc trung ten duoc dat la "AppData~2"
            return "appdata" in parts
        return False

    def skip_file(self, name, path=None):
        n = name.lower()
        if any(fnmatch.fnmatchcase(n, p) for p in self.files):
            return True
        return n in self._abs_names and path is not None and path_key(path) in self.abs

    def skip_kho(self, path, rel, items=None):
        """items la cac DirEntry vua liet ke trong thu muc path. Khong truyen thi path la nguon duoc chon, phai xet ca
        cac thu muc cha vi nguon co the nam trong kho."""
        if self.khos is None:
            return False
        if items is None:
            hit = in_kho(path_key(os.path.realpath(path)), self._kho_dirs)
        else:
            hit = any(e.name.lower() == "config" for e in items) and is_kho(path)
        if hit:
            self.khos[rel] = strip_long(path)
        return hit

    def owns(self, path):
        """File path dang co tren may va la cua chinh he thong: nam trong mot kho v2, hoac duoc neu ten trong `abs`.
        Khoi phuc phai giu nguyen no."""
        p = path_key(path)
        return (p in self.abs or in_kho(os.path.dirname(p), self._kho_dirs)) and os.path.exists(long_path(path))


def root_names(paths):
    """Ten goc cho tung duong dan. Trung ten thi them ~2, ~3 de rel path khong dung nhau."""
    seen, out = {}, []
    for p in paths:
        base = os.path.basename(os.path.normpath(p)) or os.path.splitdrive(p)[0].rstrip(":") or "root"
        n = seen.get(base.lower(), 0) + 1
        seen[base.lower()] = n
        out.append(base if n == 1 else f"{base}~{n}")
    return out


def scan_files(paths, matcher=None, on_error=None):
    """
    Sinh (rel, abs_path, stat) cho moi file thuong.

    rel = "<ten goc>/<duong dan con>", dung dau '/'. abs_path la duong dan binh thuong, khong co tien to \\\\?\\.
    """
    matcher = matcher or ExcludeMatcher()
    for base, name in zip(paths, root_names(paths)):
        if not os.path.exists(base) or matcher.skip_kho(base, name):
            continue
        if os.path.isfile(base):
            try:
                yield name, os.path.abspath(base), os.stat(long_path(base))
            except OSError as e:
                if on_error:
                    on_error(base, e)
            continue
        stack = [(long_path(base), name)]
        while stack:
            d, rel_d = stack.pop()
            try:
                with os.scandir(d) as it:
                    entries = sorted(it, key=lambda e: e.name)
            except OSError as e:
                if on_error:
                    on_error(strip_long(d), e)
                continue
            if matcher.skip_kho(d, rel_d, entries):
                continue
            subdirs = []
            for e in entries:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if not is_link(e) and not matcher.skip_dir(e.name, e.path, f"{rel_d}/{e.name}"):
                            subdirs.append((e.path, f"{rel_d}/{e.name}"))
                    elif e.is_file(follow_symlinks=False):
                        if not matcher.skip_file(e.name, e.path):
                            yield f"{rel_d}/{e.name}", strip_long(e.path), e.stat(follow_symlinks=False)
                except OSError as err:
                    if on_error:
                        on_error(strip_long(e.path), err)
            stack.extend(reversed(subdirs))


def hash_file(path, chunk_size=HASH_BUF):
    """SHA-256 (hex) cua file, None neu khong doc duoc."""
    h = hashlib.sha256()
    try:
        with open(long_path(path), "rb") as f:
            for block in iter(lambda: f.read(chunk_size), b""):
                h.update(block)
        return h.hexdigest()
    except OSError:
        return None


def create_snapshot(paths, matcher, reference=None):
    """
    Manifest cua `paths`.

    `reference` la mot snapshot khac: file co size va mtime giong trong do thi lay lai hash cu, khong doc file. Nho vay
    so sanh luc khoi phuc nhanh hon.
    """
    ref_files = (reference or {}).get("files", {})
    snap = {"created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "paths": list(paths), "files": {}}
    for rel, abs_path, st in scan_files(paths, matcher):
        ref = ref_files.get(rel)
        if ref and ref.get("size") == st.st_size and _same_mtime(ref.get("mtime"), st.st_mtime):
            digest = ref.get("hash")
        else:
            digest = hash_file(abs_path)
        snap["files"][rel] = {"abs_path": abs_path, "size": st.st_size,
                              "mtime": st.st_mtime, "hash": digest}
    snap["total_files"] = len(snap["files"])
    snap["total_size"] = sum(f["size"] for f in snap["files"].values())
    return snap


def _same_mtime(a, b):
    return a is not None and abs(float(a) - float(b)) < 1e-3


def compare_snapshots(backup_snap, current_snap):
    """
    missing   co trong ban sao luu ma may khong co: them lai
    extra     co tren may ma ban sao luu khong co: xoa neu nguoi dung chon
    modified  ca hai deu co nhung khac noi dung: ghi de
    same      giong nhau
    """
    b, c = backup_snap["files"], current_snap["files"]
    missing = sorted(set(b) - set(c))
    extra = sorted(set(c) - set(b))
    modified, same = [], []
    for rel in sorted(set(b) & set(c)):
        if b[rel].get("size") != c[rel].get("size") or b[rel].get("hash") != c[rel].get("hash"):
            modified.append(rel)
        else:
            same.append(rel)
    return {
        "missing": missing, "extra": extra, "modified": modified, "same": same,
        "summary": {"total_backup": len(b), "total_current": len(c), "to_add": len(missing),
                    "to_delete": len(extra), "to_overwrite": len(modified), "unchanged": len(same)},
    }
