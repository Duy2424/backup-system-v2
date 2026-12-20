"""Dinh dang so kieu Viet Nam cho thong bao hien tren web: 1.256 file, 78,0 MB."""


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
