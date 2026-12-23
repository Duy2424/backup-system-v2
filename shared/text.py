"""Chu cho nguoi doc: so kieu Viet Nam (1.256 file, 78,0 MB), tim va sap xep ten khong dau, ten he dieu hanh."""
import errno
import platform
import re
import sys
import unicodedata

_WIN_SERVER = ((26100, 2025), (20348, 2022), (17763, 2019), (0, 2016))  # (so ban dung, nam)

_BUSY, _FULL = "đang mở ở chương trình khác", "ổ đĩa đầy"
_DENIED, _GONE = f"không có quyền, hoặc file {_BUSY}", "không thấy file hoặc thư mục"
_DISK, _SHARE = "ổ đĩa lỗi, không đọc được", "không tới được ổ mạng"
_LOGIN, _VIRUS = "sai tài khoản hoặc mật khẩu của ổ mạng", "bị phần mềm diệt virus chặn"
_ONLINE = "file chỉ nằm trên OneDrive, chưa tải về máy"
_ERRNO = {errno.EACCES: _DENIED, errno.EPERM: "không có quyền", errno.ENOSPC: _FULL, errno.ENOENT: _GONE,
          errno.EINVAL: "Windows không mở được file này (tên không hợp lệ, hoặc file chỉ nằm trên OneDrive)"}
# Ma cua Windows noi ro hon: rut o mang hay dia hong thi errno deu la EINVAL
_WINERROR = {2: _GONE, 3: _GONE, 5: _DENIED, 19: "ổ đĩa chỉ cho đọc", 21: "ổ đĩa chưa sẵn sàng", 23: _DISK, 32: _BUSY,
             33: _BUSY, 39: _FULL, 53: _SHARE, 59: _SHARE, 64: _SHARE, 67: _SHARE, 86: _LOGIN, 112: _FULL,
             123: "tên file không hợp lệ", 225: _VIRUS, 226: _VIRUS, 362: _ONLINE, 386: _ONLINE, 388: _ONLINE,
             389: _ONLINE, 395: _ONLINE, 404: _ONLINE, 1117: _DISK, 1231: _SHARE, 1260: "bị Group Policy chặn",
             1326: _LOGIN, 1392: _DISK}

# Loi bat tay HTTPS, theo cau cua OpenSSL. Loi chung chi nao cung co chu "verify failed" nen muc do xet sau cung
_TLS = (("certificate has expired", "chứng chỉ của server đã hết hạn, hoặc đồng hồ máy này chạy sai"),
        ("not yet valid", "chứng chỉ của server chưa tới ngày dùng được, hoặc đồng hồ máy này chạy sai"),
        # Caddy khong co chung chi cho ten duoc goi thi cat ngang bang "internal error"
        ("mismatch|alert internal error", "chứng chỉ không cấp cho địa chỉ này, hãy dùng đúng tên ghi trong chứng chỉ"),
        ("no certificate or crl found", "file CA phải ở dạng Base-64 (PEM)"),
        ("WRONG_VERSION_NUMBER", "cổng này không dùng HTTPS, hãy thử địa chỉ http://"),
        ("alert (certificate|bad certificate|unknown ca|handshake failure)",
         "server không nhận chứng chỉ client của máy này, hoặc máy này chưa khai chứng chỉ đó"))


def vn_int(n):
    return f"{int(n):,}".replace(",", ".")


def vn_num(x, decimals=1):
    s = f"{x:,.{decimals}f}"
    return s.replace(",", "\0").replace(".", ",").replace("\0", ".")


def vn_secs(sec):
    """Viec chay qua nhanh thi lam tron se thanh "0,0 giây" nhu chua lam gi."""
    return "dưới 0,1 giây" if sec < 0.05 else f"{vn_num(sec)} giây"


def vn_mb(nbytes, decimals=1):
    return f"{vn_num(nbytes / 1048576, decimals)} MB"


def vn_bytes(n):
    """Dung luong de doc, tu chon don vi: 512 B, 2,6 KB, 78,0 MB, 6,8 GB.

    vn_mb thi luon doi ra MB, nen chi hop voi dong tien do "da xu ly 12/345 MB" can hai so cung don vi. O cho khac, lan
    gui nho se thanh "0,0 MB" nhu khong gui gi, con kho lon thanh "12.345,6 MB"."""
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


def os_reason(e):
    """Ly do cua loi doc / ghi file bang tieng Viet. str(OSError) la tieng Anh, kem ma loi va lap lai duong dan, vd
    "[Errno 13] Permission denied: 'D:\\\\so.xlsx'". Loi khac thi giu nguyen chu."""
    if not isinstance(e, OSError):
        return str(e)
    win = getattr(e, "winerror", None)
    return (_WINERROR.get(win) if win else _ERRNO.get(e.errno)) or e.strerror or str(e)


def file_error(e, path):
    return f"{path}: {os_reason(e)}"


def tls_reason(e, ca_hint):
    """Ly do bat tay HTTPS hong. ca_hint la cach khai file CA o noi goi, chi noi khi may chua tin noi cap chung chi."""
    text = str(e)
    for words, reason in _TLS:
        if re.search(words, text):
            return reason
    return f"máy này chưa tin nơi cấp chứng chỉ của server. {ca_hint}" if "verify failed" in text else text


def server_said(r):
    """Cau bao loi trong response cua server. Khong phai JSON la do proxy dung truoc tra loi thay, chi lay cau ngan vi ca
    trang HTML cua no khong ai doc duoc."""
    try:
        return str(r.json()["message"])[:300]
    except (ValueError, KeyError, TypeError):
        pass
    if r.status_code == 413:
        return "gói dữ liệu vượt giới hạn của proxy đứng trước server, hãy nới ở proxy (nginx: client_max_body_size)"
    return r.reason or "không nói lý do"


def fold(s):
    """Bo dau va viet thuong: "Hợp đồng" thanh "hop dong", de tim khong dau."""
    s = str(s or "")
    if s.isascii():
        return s.lower()
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower().replace("đ", "d")


def natural(s):
    """Khoa sap xep ten theo cach nguoi doc: "Tầng 2" truoc "Tầng 10", khong phan biet hoa thuong, "Đà Nẵng" dung canh
    "Da Lat" chu khong xuong cuoi. ORDER BY name xep tung ky tu nen khong duoc nhu vay.

    Cat con 1000 ky tu vi int() tu choi chuoi so qua dai."""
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
