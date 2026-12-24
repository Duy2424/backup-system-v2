"""
Sao luu ca he dieu hanh bang wbadmin co san trong Windows: tao anh nhung o may can de khoi dong, luu ra o khac hoac thu
muc chia se. Dung lai bang System Image Recovery trong Windows Recovery, luc do khong can agent hay server.

wbadmin.exe chi ra lenh va in tien do, dich vu wbengine cua Windows moi ghi anh. Tat wbadmin.exe thi no van ghi tiep,
muon huy phai goi `wbadmin stop job`.
"""
import contextlib
import ctypes
import logging
import os
import platform
import queue
import re
import shutil
import subprocess
import threading
import time

from shared.fileops import image_target
from shared.fsacl import is_elevated
from shared.text import os_reason

log = logging.getLogger("agent.os_image")
WBADMIN = [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wbadmin.exe")]
MAX_SHARE = 110  # ky tu, duong dan mang dai hon thi wbadmin khong nhan
STOP_WAIT = 120  # giay cho Windows dung han sau khi huy

# "Creating a backup of volume (C:), copied (34%)." Chi dua vao ten o va so %, vi cau chu doi theo ngon ngu cua Windows
_PERCENT, _VOLUME = re.compile(r"(\d{1,3})\s*%"), re.compile(r"\(([A-Za-z]:)\)")


def _names():
    """Ten may nay. Ten dai hon 15 ky tu thi hai cach doc ra khac nhau, khong ro wbadmin dung cach nao."""
    return [n for n in (os.environ.get("COMPUTERNAME"), platform.node()) if n]


def _root(drive):
    return drive + "\\"


def _filesystem(drive):
    """Dinh dang cua o, rong neu khong co o do hoac o dang khoa."""
    name = ctypes.create_unicode_buffer(32)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(drive + "\\", None, 0, None, None, None, name, len(name))
    return name.value if ok else ""


def _place(target):
    """Tra ve (noi luu dua cho wbadmin, thu muc se chua WindowsImageBackup, thu muc vua tao rieng cho lan nay)."""
    target = image_target(target)
    if len(target) == 2:
        if target == os.environ.get("SystemDrive", "C:").upper():
            raise ValueError(f"Ổ {target} chứa Windows nên không lưu ảnh của chính nó được, hãy chọn ổ khác")
        fs = _filesystem(target)
        if not fs:
            raise ValueError(f"Không thấy ổ {target} trên máy này")
        if fs not in ("NTFS", "ReFS"):
            raise ValueError(f"Ổ {target} đang định dạng {fs}, Windows chỉ lưu ảnh lên ổ NTFS hoặc ReFS")
        return target, _root(target), None
    # Tren thu muc chia se, Windows ghi de anh cu cua cung may, hong giua chung la mat ca hai. Moi lan mot thu muc rieng
    folder = os.path.join(target, f"{_names()[0]}_{time.strftime('%Y-%m-%d_%H-%M-%S')}")
    if len(folder) > MAX_SHARE:
        raise ValueError(f"Đường dẫn {folder} dài hơn {MAX_SHARE} ký tự, Windows không nhận. Hãy chọn thư mục ngắn hơn")
    try:
        os.mkdir(folder)
    except OSError as e:
        raise RuntimeError(f"Không ghi được vào {target} bằng tài khoản đang chạy agent: {os_reason(e)}") from None
    return folder, folder, folder


def _stop(p):
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run([*WBADMIN, "stop", "job", "-quiet"], capture_output=True, timeout=STOP_WAIT)
        p.wait(STOP_WAIT)
    if p.poll() is None:
        log.warning("Windows chưa dừng hẳn việc tạo ảnh sau %s giây", STOP_WAIT)
        p.kill()


def _run(place, rep, said):
    p = subprocess.Popen([*WBADMIN, "start", "backup", f"-backupTarget:{place}", "-allCritical", "-quiet"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         errors="replace")
    lines, start = queue.Queue(), time.monotonic()

    def read():
        for text in p.stdout:
            lines.put(text.strip())
        lines.put(None)
    threading.Thread(target=read, daemon=True).start()
    system = os.environ.get("SystemDrive", "C:").upper()
    pct, now = 1, "Windows đang chuẩn bị tạo ảnh…"
    try:
        while True:
            mins = int((time.monotonic() - start) // 60)
            rep(pct, now + (f" (đã chạy {mins} phút)" if mins else ""))  # nem JobCancelled neu nguoi dung huy
            try:
                line = lines.get(timeout=1)
            except queue.Empty:
                continue
            if line is None:
                return p.wait()
            done = _PERCENT.search(line)
            if done:
                drive = (_VOLUME.search(line) or ["", ""])[1].upper()
                now = f"Windows đang tạo ảnh ổ {drive} {done[1]}%" if drive else "Windows đang tạo ảnh phân vùng khởi động"
                if drive == system:  # cac phan vung khac nho, thanh tien do chi theo o Windows
                    pct = min(max(int(done[1]), 1), 99)
            elif line and line not in said[-1:]:
                said.append(line)
    except BaseException:
        _stop(p)
        raise


def _image(root):
    """(thu muc anh cua may nay, tong so byte cac o dia ao trong do)."""
    base = os.path.join(root, "WindowsImageBackup")
    for folder in (os.path.join(base, n) for n in _names()):
        disks = [os.path.join(top, f) for top, _, files in os.walk(folder) for f in files
                 if f.lower().endswith((".vhd", ".vhdx"))]
        if disks:
            return folder, sum(map(os.path.getsize, disks))
    return base, 0


def _why(said):
    """Phan tom tat wbadmin in sau dong gach ngang. Khong co thi lay ba dong cuoi."""
    cut = max((i for i, s in enumerate(said) if s and not s.strip("-")), default=len(said) - 4)
    return " ".join(dict.fromkeys(said[max(cut + 1, 0):]))[:400] or "không rõ lý do"


def _clean(folder):
    """Don anh do cua lan nay. Windows vua dung co the con giu file them vai giay."""
    for _ in range(10):
        shutil.rmtree(folder, ignore_errors=True)
        if not os.path.exists(folder):
            return
        time.sleep(1)
    log.warning("Chưa xoá được ảnh dở ở %s, hãy xoá tay", folder)


def create(target, rep, said):
    """Tao anh, tra ve (thu muc chua anh, so byte). target la "E:" hoac \\\\may\\thu muc; said nhan nhung dong wbadmin in
    ra, tru cac dong tien do."""
    if not is_elevated():
        raise RuntimeError("Agent không có quyền quản trị nên Windows không cho tạo ảnh hệ điều hành")
    if not os.path.isfile(WBADMIN[0]):
        raise RuntimeError("Máy này không có lệnh wbadmin. Windows Server phải bật thêm tính năng Windows Server Backup")
    place, root, own = _place(target)
    try:
        code = _run(place, rep, said)
        if code:
            raise RuntimeError(f"Windows không tạo được ảnh hệ điều hành: {_why(said)}")
        folder, size = _image(root)
        if not size:
            raise RuntimeError(f"wbadmin báo xong nhưng không thấy file ảnh của máy này trong {folder}")
        return folder, size
    except BaseException:
        if own:
            _clean(own)
        raise
