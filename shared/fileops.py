"""Thao tac file dung chung cho cac cach sao luu / khoi phuc: ten tam, thay file, thuoc tinh Windows, file JSON nho."""
import json
import logging
import os
import secrets
import shutil
import stat
import time
import zlib
from datetime import datetime

from shared.snapshot import long_path, path_key

log = logging.getLogger("shared.fileops")
COPY_BUF = 1024 * 1024
TMP_HEAD = 60  # so ky tu dau cua ten that giu trong ten tam
_ATTR_MASK = 0x1 | 0x2 | 0x4 | 0x20 | 0x2000  # READONLY HIDDEN SYSTEM ARCHIVE NOT_CONTENT_INDEXED


def temp_name(target, kind=None):
    """Ten tam canh `target` (cung o dia: xong thi doi ten). NTFS cho ten toi da 255 ky tu nen chi giu phan dau ten that.
    Khong co kind: ten co dinh theo target - bi ngat giua chung thi lan ghi sau dung lai, khong de rac cong don
    (config.EXCLUDE_FILES: khong sao luu *.bks-part)."""
    folder, name = os.path.split(target)
    tail = f"{kind}-{secrets.token_hex(3)}" if kind else f"{zlib.crc32(name.encode('utf-8', 'surrogatepass')):08x}.bks-part"
    return os.path.join(folder, f".{name[:TMP_HEAD]}.{tail}")


def make_writable(path):
    """Bo thuoc tinh chi-doc: Windows khong cho xoa hay doi ten de len file chi-doc. Khong nem loi."""
    p = long_path(path)
    try:
        mode = os.stat(p).st_mode
        if stat.S_ISREG(mode) and not mode & stat.S_IWRITE:
            os.chmod(p, stat.S_IMODE(mode) | stat.S_IWRITE)
    except OSError:
        pass


def set_attrs(path, attrs):
    """Dat lai thuoc tinh chi-doc / an / he thong... ghi luc sao luu (chi Windows)."""
    if os.name == "nt" and attrs:
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(long_path(path), (attrs & _ATTR_MASK) or 0x80)


def retry_locked(fn, src, dst, waits=(0.1, 0.3)):
    """os.rename / os.replace, thu lai khi Windows tu choi vi co chuong trinh dang mo (trinh diet virus, lap chi muc
    mo file vua ghi trong chop mat). Van bi giu thi nem loi nhu thuong."""
    for w in waits:
        try:
            return fn(src, dst)
        except PermissionError:
            time.sleep(w)
    return fn(src, dst)


def copy_file(src, dst, on_bytes=None, atomic=False):
    """Chep 1 file kem ngay gio. on_bytes(n): goi sau moi khoi (bao tien do; nem ngoai le = huy).
    atomic: ghi ra file tam canh dich roi moi thay the - bi ngat giua chung thi dich con nguyen ban cu.
    Loi doc nguon luon kem ten file nguon (e.filename), de phan biet voi loi ghi o noi luu."""
    os.makedirs(os.path.dirname(long_path(dst)), exist_ok=True)
    out = temp_name(dst) if atomic else dst
    try:
        if atomic:
            make_writable(out)  # con lai tu lan bi ngat dung truoc khi doi ten
        with open(long_path(src), "rb") as fi, open(long_path(out), "wb") as fo:
            while True:
                try:
                    b = fi.read(COPY_BUF)
                except OSError as e:  # vung bi khoa, cung tu hong, o mang rot
                    e.filename = src
                    raise
                if not b:
                    break
                fo.write(b)
                if on_bytes:
                    on_bytes(len(b))
        try:
            shutil.copystat(long_path(src), long_path(out))
        except OSError as e:  # NAS khong cho dat ngay gio: noi dung van dung
            log.debug("Không chép được ngày giờ của %s: %s", src, e)
        if atomic:
            make_writable(dst)
            retry_locked(os.replace, long_path(out), long_path(dst))
    except BaseException:
        if atomic:
            try:
                os.remove(long_path(out))
            except OSError:
                pass
        raise


def under_any(path, tops):
    """path, hoac mot thu muc cha cua no, nam trong `tops` (tap path_key)."""
    p = path_key(path)
    while p not in tops:
        parent = os.path.dirname(p)
        if parent == p:
            return False
        p = parent
    return True


def iso_time(ns):
    """Ngay sua (st_mtime_ns) -> ISO gio dia phuong. None neu khong co hoac khong doi duoc: Windows bao loi voi ngay truoc
    02/01/1970 (kho chep bang cong cu lam mat ngay gio) va sau nam 3000."""
    try:
        return datetime.fromtimestamp(ns / 1e9).astimezone().isoformat(timespec="seconds") if ns else None
    except (OverflowError, OSError, ValueError):
        return None


def epoch(iso):
    """Nguoc cua iso_time: chuoi ISO -> giay, so sanh dung ca khi khac mui gio. 0 neu khong co hoac khong doc duoc."""
    try:
        return datetime.fromisoformat(iso).timestamp()
    except (TypeError, ValueError, OSError, OverflowError):
        return 0.0


def read_json(path):
    """dict trong file JSON; None neu khong co, hong hoac khong phai dict."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def write_json(path, value, indent=None):
    """Ghi file tam + fsync roi moi thay file cu: mat dien giua chung khong de lai file rong."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=indent)
        f.flush()
        os.fsync(f.fileno())
    retry_locked(os.replace, tmp, path)
