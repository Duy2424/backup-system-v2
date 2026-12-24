"""Thao tac file dung chung cho cac cach sao luu va khoi phuc: ten tam, thay file, thuoc tinh Windows, file JSON nho."""
import contextlib
import json
import logging
import os
import re
import secrets
import shutil
import stat
import threading
import time
import zlib
from datetime import datetime

from shared.snapshot import long_path, path_key

log = logging.getLogger("shared.fileops")
COPY_BUF = 1024 * 1024
TMP_HEAD = 60  # so ky tu dau cua ten that duoc giu trong ten tam
_ATTR_MASK = 0x1 | 0x2 | 0x4 | 0x20 | 0x2000  # READONLY HIDDEN SYSTEM ARCHIVE NOT_CONTENT_INDEXED
_IMAGE_TARGET = re.compile(r'[A-Z]:|\\\\[^\\:*?"<>|\x00-\x1f]+(\\[^\\:*?"<>|\x00-\x1f]+)+')


def temp_name(target, kind=None):
    """Ten tam nam canh `target`, cung o dia nen xong chi viec doi ten. NTFS cho ten toi da 255 ky tu nen chi giu phan
    dau cua ten that.

    Khong truyen kind thi ten co dinh theo target. Bi ngat giua chung thi lan ghi sau dung lai file do, khong de rac don
    lai (config.EXCLUDE_FILES bo qua *.bks-part khi sao luu)."""
    folder, name = os.path.split(target)
    tail = f"{kind}-{secrets.token_hex(3)}" if kind else f"{zlib.crc32(name.encode('utf-8', 'surrogatepass')):08x}.bks-part"
    return os.path.join(folder, f".{name[:TMP_HEAD]}.{tail}")


def make_writable(path):
    """Bo thuoc tinh chi-doc, vi Windows khong cho xoa hay ghi de file chi-doc. Khong nem loi."""
    p = long_path(path)
    try:
        mode = os.stat(p).st_mode
        if stat.S_ISREG(mode) and not mode & stat.S_IWRITE:
            os.chmod(p, stat.S_IMODE(mode) | stat.S_IWRITE)
    except OSError:
        pass


def set_attrs(path, attrs):
    """Dat lai cac thuoc tinh chi-doc, an, he thong... da ghi luc sao luu (chi Windows)."""
    if os.name == "nt" and attrs:
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(long_path(path), (attrs & _ATTR_MASK) or 0x80)


def retry_locked(fn, src, dst, waits=(0.1, 0.3)):
    """os.rename / os.replace, thu lai khi Windows tu choi vi co chuong trinh dang mo file. Trinh diet virus va bo lap
    chi muc hay mo file vua ghi trong chop mat. Van bi giu thi nem loi nhu thuong."""
    for w in waits:
        try:
            return fn(src, dst)
        except PermissionError:
            time.sleep(w)
    return fn(src, dst)


@contextlib.contextmanager
def replacing(dest):
    """Mo file de ghi noi dung moi cho `dest`. Ghi ra ten tam, xong xuoi moi thay file dich. Loi hay bi tat ngang giua
    chung thi file dich van la ban cu, khong co file cut nao mang ten that."""
    tmp = temp_name(dest)
    try:
        make_writable(tmp)  # con sot tu lan bi ngat
        with open(long_path(tmp), "wb") as out:
            yield out
        make_writable(dest)
        retry_locked(os.replace, long_path(tmp), long_path(dest))
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(long_path(tmp))
        raise


def copy_file(src, dst, on_bytes=None, atomic=False):
    """Chep mot file kem ngay gio. on_bytes(n) duoc goi sau moi khoi de bao tien do, nem ngoai le trong do la huy.

    atomic: ghi ra file tam canh dich roi moi thay the, bi ngat giua chung thi dich van la ban cu.
    Loi doc nguon luon kem ten file nguon (e.filename), de phan biet voi loi ghi o noi luu."""
    os.makedirs(os.path.dirname(long_path(dst)), exist_ok=True)
    out = temp_name(dst) if atomic else dst
    try:
        if atomic:
            make_writable(out)  # con sot tu lan bi ngat ngay truoc khi doi ten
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
        except OSError as e:  # NAS khong cho dat ngay gio, noi dung van dung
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
    """path hoac mot thu muc cha cua no co nam trong `tops` (tap path_key) khong."""
    p = path_key(path)
    while p not in tops:
        parent = os.path.dirname(p)
        if parent == p:
            return False
        p = parent
    return True


def image_target(text):
    """Noi luu anh he dieu hanh, dua ve mot cach viet: "E:" hoac \\\\may\\thu muc. Sai thi nem ValueError."""
    t = text.strip().replace("/", "\\").rstrip("\\") if isinstance(text, str) else ""
    t = t.upper() if len(t) == 2 else t
    if not _IMAGE_TARGET.fullmatch(t):
        raise ValueError("Nơi lưu phải là một ổ đĩa (vd E:) hoặc thư mục chia sẻ (vd \\\\nas\\saoluu)")
    return t


def iso_time(ns):
    """Doi ngay sua (st_mtime_ns) sang ISO theo gio dia phuong. None neu khong co hoac khong doi duoc: Windows bao loi
    voi ngay truoc 02/01/1970 (kho chep bang cong cu lam mat ngay gio) va sau nam 3000."""
    try:
        return datetime.fromtimestamp(ns / 1e9).astimezone().isoformat(timespec="seconds") if ns else None
    except (OverflowError, OSError, ValueError):
        return None


def epoch(iso):
    """Nguoc cua iso_time: chuoi ISO ra giay, so sanh duoc ca khi khac mui gio. Khong co hoac khong doc duoc thi tra
    0."""
    try:
        return datetime.fromisoformat(iso).timestamp()
    except (TypeError, ValueError, OSError, OverflowError):
        return 0.0


def read_json(path):
    """dict trong file JSON. None neu khong co file, file hong, hoac noi dung khong phai dict."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


_json_lock = threading.Lock()  # hai luong cung ghi mot file thi cung dung mot ten tam


def write_json(path, value, indent=None):
    """Ghi file tam va fsync roi moi thay file cu, de mat dien giua chung khong de lai file rong."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with _json_lock:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(value, f, indent=indent)
            f.flush()
            os.fsync(f.fileno())
        retry_locked(os.replace, tmp, path)
