"""
Duyet thu muc cua may agent cho app quan tri - goi qua kenh dieu khien nguoc (agent.control: fs.quick, fs.list).

Cong HTTP 5001 kieu cu (server goi vao agent, xac thuc bang token tai khoan) da bo: may tram khong mo cong nao va
khong giu token tai khoan.
"""
import logging
import os
import platform
import string
from datetime import datetime

log = logging.getLogger("agent.browser")
IS_WINDOWS = platform.system() == "Windows"
MAX_FILES = 200
_HIDDEN_SYSTEM = 0x2 | 0x4  # FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM


def get_drives():
    if not IS_WINDOWS:
        return ["/"]
    return [f"{c}:\\" for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")]


def get_quick_picks():
    if not IS_WINDOWS:
        return [{"name": p, "path": p, "icon": "folder"} for p in ("/home", "/tmp") if os.path.isdir(p)]
    home = os.environ.get("USERPROFILE", r"C:\Users\Administrator")
    cands = [("Desktop", os.path.join(home, "Desktop"), "desktop"),
             ("Documents", os.path.join(home, "Documents"), "doc"),
             ("Downloads", os.path.join(home, "Downloads"), "download"),
             ("Pictures", os.path.join(home, "Pictures"), "image"),
             ("Thư mục người dùng", home, "user"),
             ("Public", r"C:\Users\Public", "users")]
    picks = [{"name": n, "path": p, "icon": i} for n, p, i in cands if os.path.isdir(p)]
    picks += [{"name": f"Ổ {d[0]}:", "path": d, "icon": "drive"} for d in get_drives()]
    return picks


def _protected(e):
    """Windows: muc vua an vua he thong ($RECYCLE.BIN, System Volume Information, pagefile.sys, desktop.ini) - Explorer
    luon an, khong ai chon de sao luu / luu vao. Muc chi an (AppData, ProgramData) van hien."""
    if not IS_WINDOWS:
        return False
    attrs = getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0)  # Windows: co san, khong doc them dia
    return attrs & _HIDDEN_SYSTEM == _HIDDEN_SYSTEM


def _mtime(st):
    """Ngay sua (gio dia phuong, ISO) cho cot "Ngay sua" cua hop chon thu muc; loi thi bo qua."""
    try:
        return datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return None


def list_directory(path):
    if not path:
        if IS_WINDOWS:
            return {"current": "", "parent": None, "files": [],
                    "folders": [{"name": d, "path": d, "is_drive": True} for d in get_drives()]}
        path = "/"
    path = os.path.normpath(path)
    if IS_WINDOWS and path[1:2] == ":":
        path = path[0].upper() + path[1:]  # go "d:/ketoan" -> hien "D:\ketoan" nhu Explorer
    if not os.path.isdir(path):
        return {"error": f"Không phải thư mục hoặc không tồn tại: {path}"}
    folders, files, more = [], [], 0
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    if _protected(e):
                        continue
                    if e.is_dir(follow_symlinks=False):  # Windows: stat cua DirEntry co san, khong ton them lan doc
                        folders.append({"name": e.name, "path": e.path, "is_drive": False,
                                        "mtime": _mtime(e.stat(follow_symlinks=False))})
                    elif e.is_file(follow_symlinks=False):
                        if len(files) >= MAX_FILES:
                            more += 1
                            continue
                        st = e.stat(follow_symlinks=False)
                        files.append({"name": e.name, "path": e.path, "size": st.st_size, "mtime": _mtime(st)})
                except OSError:
                    continue
    except PermissionError:
        return {"error": "Không có quyền truy cập thư mục này"}
    except OSError as e:
        return {"error": str(e)}
    folders.sort(key=lambda x: x["name"].lower())
    files.sort(key=lambda x: x["name"].lower())
    parent = os.path.dirname(path.rstrip("\\/"))
    if IS_WINDOWS and len(path) <= 3:
        parent = ""
    return {"current": path, "parent": parent if parent != path else None, "folders": folders, "files": files,
            "more_files": more}  # so file khong gui (qua MAX_FILES) - hop chon bao "chi hien N file dau"

