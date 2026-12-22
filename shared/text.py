"""Chu cho nguoi doc: so kieu Viet Nam (1.256 file, 78,0 MB), tim va sap xep ten khong dau, so theo gia tri, ten he dieu
hanh."""
import platform
import re
import sys
import unicodedata

_WIN_SERVER = ((26100, 2025), (20348, 2022), (17763, 2019), (0, 2016))  # so ban dung -> nam


def vn_int(n):
    return f"{int(n):,}".replace(",", ".")


def vn_num(x, decimals=1):
    s = f"{x:,.{decimals}f}"
    return s.replace(",", "\0").replace(".", ",").replace("\0", ".")


def vn_mb(nbytes, decimals=1):
    return f"{vn_num(nbytes / 1048576, decimals)} MB"


def vn_bytes(n):
    """Dung luong de doc, tu chon don vi giong app quan tri: 512 B, 2,6 KB, 78,0 MB, 6,8 GB. vn_mb luon doi ra MB:
    lan gui nho (kho v2 chi gui phan moi) thanh "0,0 MB" - tuong nhu khong gui gi - con kho lon thanh "12.345,6 MB".
    vn_mb van dung cho dong tien do "da xu ly 12/345 MB" (2 so cung don vi)."""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "?"
    if n != n or abs(n) == float("inf"):
        return "?"
    if abs(n) < 1024:
        return f"{vn_int(n)} B"
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        n /= 1024
        if abs(n) < 1024 or unit == "PB":
            return f"{vn_num(n, 0 if abs(n) >= 100 else 1)} {unit}"


def fold(s):
    """Bo dau, chu thuong: "Hợp đồng" -> "hop dong" (tim khong dau)."""
    s = str(s or "")
    if s.isascii():
        return s.lower()
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower().replace("đ", "d")


def natural(s):
    """Khoa sap xep ten nhu nguoi doc: so theo gia tri ("Tầng 2" truoc "Tầng 10"), khong phan biet hoa thuong, chu co
    dau dung canh chu goc ("Đà Nẵng" canh "Da Lat", khong bi day xuong cuoi). ORDER BY name sap tung ky tu nen
    "Tầng 10" dung truoc "Tầng 2". Cat 1000 ky tu: int() tu choi chuoi so qua dai."""
    return [int(t) if i % 2 else t for i, t in enumerate(re.split(r"(\d+)", fold(s)[:1000]))]


def os_name():
    """Vd "Windows 11 (10.0.26100)". Python 3.11 goi Windows 11 va moi Windows Server tu 2016 deu la "10"."""
    try:
        name, version = f"{platform.system()} {platform.release()}", platform.version()
        if name == "Windows 10":
            build = int(version.split(".")[2])
            if sys.getwindowsversion().product_type != 1:
                name = f"Windows Server {next(year for b, year in _WIN_SERVER if build >= b)}"
            elif build >= 22000:
                name = "Windows 11"
        return f"{name} ({version})"[:120]
    except Exception:  # noqa: BLE001
        return platform.platform()[:120]
