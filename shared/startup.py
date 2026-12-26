"""Viec cac chuong trinh lam luc khoi dong: bao thieu thu vien, chinh cua so dong lenh, mo cong, giu rieng thu muc du lieu cua
minh."""
import contextlib
import errno
import os
import socket
import sys

BACKLOG = 1024  # so ket noi cho duoc nhan, bang mac dinh cua waitress


@contextlib.contextmanager
def installed(command):
    """Boc cac lenh import: chua chay install.bat thi noi dieu do thay vi in traceback. App quan tri chay bang pythonw,
    khong co cua so dong lenh, nen phai hien hop thoai."""
    try:
        yield
    except ImportError as e:
        if getattr(sys, "frozen", False):  # ban .exe khong co install.bat
            raise
        text = f"Thiếu thư viện {e.name}" if isinstance(e, ModuleNotFoundError) else f"Không nạp được thư viện ({e})"
        venv = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".venv", "Scripts")
        if os.path.isdir(venv) and not os.path.samefile(venv, os.path.dirname(sys.executable)):
            text += r". Hãy gõ .venv\Scripts\python thay cho python."
        else:
            text += f". Hãy chạy {command} rồi mở lại."
        if sys.stderr is None:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, "Backup System", 0x10)  # 0x10: bieu tuong loi
        sys.exit(text)


def console_font():
    """Tra ve (kernel32, cua so, CONSOLE_FONT_INFOEX), None neu chuong trinh khong co cua so dong lenh."""
    import ctypes
    from ctypes import wintypes

    class Font(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.ULONG), ("nFont", wintypes.DWORD), ("dwFontSize", wintypes._COORD),
                    ("FontFamily", wintypes.UINT), ("FontWeight", wintypes.UINT), ("FaceName", wintypes.WCHAR * 32)]
    k = ctypes.WinDLL("kernel32")
    k.CreateFileW.restype = wintypes.HANDLE
    window = wintypes.HANDLE(k.CreateFileW("CONOUT$", 0xC0000000, 3, None, 3, 0, None))  # dung ca khi output bi chuyen huong
    font = Font(cbSize=ctypes.sizeof(Font))
    return (k, window, font) if k.GetCurrentConsoleFontEx(window, False, ctypes.byref(font)) else None


def vietnamese_console():
    """In ra UTF-8, va cho cua so dong lenh hien duoc chu Viet. PowerShell mac dinh dung Lucida Console, font nay thieu qua
    nua so chu Viet co dau nen cua so day o vuong; font diem anh cu (Terminal) con mat han chu. Gap hai font do thi doi rieng
    cua so nay sang Consolas."""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace")
    found = console_font() if os.name == "nt" else None
    if found and found[2].FaceName in ("Lucida Console", "Terminal"):
        k, window, font = found
        font.FaceName, font.FontFamily, font.nFont, font.dwFontSize.X = "Consolas", 54, 0, 0  # 54: TrueType, do rong co dinh
        font.dwFontSize.Y = max(font.dwFontSize.Y, 16)
        k.SetCurrentConsoleFontEx(window, False, font)


def open_port(host, port):
    """Mo cong roi dua cac socket cho waitress.

    De waitress tu mo thi no bat SO_REUSEADDR. Tren Windows co nay cho hai chuong trinh cung giu mot cong, khong ben nao
    bao loi, con yeu cau den tay ben nao thi tuy luc."""
    try:
        return [socket.create_server(addr, family=family, backlog=BACKLOG)
                for family, *_, addr in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    except OSError as e:
        why = {errno.EADDRINUSE: "chương trình khác đang dùng cổng này",
               errno.EACCES: "chương trình khác đang giữ cổng này, hoặc Windows dành riêng nó",
               errno.EADDRNOTAVAIL: "máy này không có địa chỉ đó"}.get(e.errno, str(e))
        raise OSError(f"Không mở được cổng {port} ở {host}: {why}") from None


def hold_alone(path):
    """Giu rieng file `path` toi khi dong no hoac tien trinh tat, ke ca bi tat ngang. Tien trinh khac dang giu thi tra
    None."""
    f = open(path, "ab")
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f
