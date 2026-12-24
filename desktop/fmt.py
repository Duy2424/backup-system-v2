"""Dinh dang so, ngay gio va cac nhan tieng Viet dung chung."""
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

COMPONENTS = {
    "files": ("Thư mục dữ liệu", "File trong các thư mục bạn chọn", "data"),
    "ipv4": ("IPv4", "Địa chỉ, gateway, DNS, metric, MTU", "net"),
    "ipv6": ("IPv6", "Địa chỉ, gateway, DNS, metric, MTU", "net"),
    "firewall": ("Tường lửa", "3 profile và các rule đang bật", "net"),
    "hosts": ("File hosts", "Bản ghi tên miền nội bộ", "net"),
    "shares": ("Thư mục chia sẻ", "Share SMB và quyền truy cập", "net"),
    "route": ("Định tuyến tĩnh", "Persistent route", "net"),
    "portproxy": ("Port proxy", "Chuyển tiếp cổng netsh", "net"),
    "defender": ("Windows Defender", "Trạng thái bảo vệ thời gian thực", "sys"),
    "router": ("Máy làm router", "IP forwarding, NAT, ARP tĩnh, route theo card", "net"),
    "wifi": ("Wi-Fi", "Các profile Wi-Fi đã lưu (kèm mật khẩu)", "net"),
    "proxy": ("Proxy", "Proxy WinHTTP và proxy người dùng", "net"),
}
GROUPS = (("data", "Dữ liệu"), ("net", "Cấu hình mạng"), ("sys", "Hệ thống"))

JOB_STATUS = {
    "pending": ("Đang chờ", "info"),
    "running": ("Đang chạy", "info"),
    "completed": ("Thành công", "ok"),
    "failed": ("Thất bại", "err"),
    "cancelled": ("Đã huỷ", ""),
}
JOB_TYPE = {
    "backup": "Sao lưu", "restore": "Khôi phục", "verify": "Khôi phục thử", "check": "Kiểm tra kho",
    "net_capture": "Chụp profile mạng", "net_apply": "Áp profile mạng", "router_test": "Kiểm tra router",
    "router_backup": "Sao lưu router", "router_restore": "Khôi phục router", "os_image": "Sao lưu hệ điều hành",
}
# Vang la tre muc tieu (chua qua 2 lan) hoac lan gan nhat loi. Lan gan nhat loi thi ban cu co the moi 4 gio truoc, nen
# khong ghi "Sắp quá hạn" duoc.
RPO = {"xanh": ("Đạt mục tiêu", "ok"), "vang": ("Cần chú ý", "warn"), "do": ("Quá hạn", "err")}
EVENT_KIND = {
    "backup": "Sao lưu", "restore": "Khôi phục", "anomaly": "Bất thường", "verify": "Khôi phục thử", "rpo": "RPO",
    "kho": "Kho", "test": "Tin thử", "telegram": "Telegram", "prune": "Dọn kho", "verify_sql": "CSDL",
    "router": "Router", "network": "Mạng", "cloud": "Cloud", "agent": "Máy trạm",
}
EVENT_LEVEL = {"ok": ("Ổn", "ok"), "info": ("Thông tin", "info"), "warn": ("Cảnh báo", "warn"), "err": ("Lỗi", "err")}
ACK = {"binh_thuong": "Bình thường", "su_co": "Sự cố"}
KIND = {"v2": "Kho v2", "copy": "Sao chép", "bkup": "Gói .bkup"}
DAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]


def comp_label(c):
    return COMPONENTS.get(c, (c,))[0]


def comp_summary(comps, limit=3):
    comps = comps or []
    labels = [comp_label(c) for c in comps]
    if len(comps) >= len(COMPONENTS):
        return "Toàn bộ"
    if len(labels) <= limit:
        return ", ".join(labels) or "–"
    return ", ".join(labels[:limit]) + f" +{len(labels) - limit}"


def _num(n, digits=0):
    s = f"{n:,.{digits}f}"
    return s.replace(",", "\0").replace(".", ",").replace("\0", ".")


def _ok(n):
    """n co phai so huu han khong (true/false khong tinh). Ban ghi cu hay agent loi co the gui chuoi hoac vo cuc, khi do
    hien "–" chu khong lam hong ca trang."""
    return isinstance(n, (int, float)) and not isinstance(n, bool) and -1e300 < n < 1e300  # nan so voi gi cung sai


def fmt_int(n):
    return _num(n) if _ok(n) else "–"


def fmt_bytes(n):
    if not _ok(n):
        return "–"
    n = float(n)
    if n < 1024:
        return f"{_num(n)} B"
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        n /= 1024
        if n < 1024 or unit == "PB":
            return f"{_num(n, 0 if n >= 100 else 1)} {unit}"
    return "–"


def parse_iso(iso):
    """Doi chuoi ISO thanh datetime theo gio dia phuong. None neu khong co, sai dang, hoac Windows khong doi duoc (truoc
    1970, sau nam 3000)."""
    if not iso:
        return None
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone()
    except (ValueError, OSError, OverflowError):
        return None


def fmt_date(iso):
    d = parse_iso(iso)
    return d.strftime("%d/%m/%Y %H:%M") if d else (iso or "–")


def fmt_time(iso):
    d = parse_iso(iso)
    return d.strftime("%H:%M:%S") if d else "–"


_skew = timedelta()  # gio server tru gio may nay


def sync_clock(http_date, sent):
    """Nho do lech dong ho voi server: so dau Date cua cau tra loi voi `sent`, la gio may nay luc gui yeu cau.

    Moi moc gio tren man hinh la gio server. Khong bu do lech thi ban sao luu vua xong co the hien "sau 3 phút"."""
    global _skew
    try:
        _skew = parsedate_to_datetime(http_date) - sent + timedelta(seconds=1)  # Date bo phan le cua giay
    except (TypeError, ValueError):
        pass


def fmt_relative(iso, now=None):
    d = parse_iso(iso)
    if not d:
        return "–"
    now = now or datetime.now(timezone.utc) + _skew
    s = (now - d).total_seconds()
    future = s < 0
    a = abs(s)
    if a < 45:
        return "vừa xong" if not future else "trong giây lát"
    if a < 3600:
        v = f"{min(59, round(a / 60))} phút"
    elif a < 86400:
        v = f"{min(23, round(a / 3600))} giờ"
    else:
        # Tinh theo ngay tren lich, khong lam tron 24 gio: tu 20:00 thu Hai den 03:30 thu Tu la "sau 2 ngày", khong phai
        # "ngày mai"
        days = abs((d.date() - now.astimezone().date()).days)
        if days >= 7:
            return fmt_date(iso)
        if days == 1:
            return ("hôm qua, " if not future else "ngày mai, ") + d.strftime("%H:%M")
        v = f"{days} ngày"
    return f"{v} trước" if not future else f"sau {v}"


def fmt_next(iso):
    """Lan chay toi. Da toi gio ma server chua kip giao viec thi ghi "sắp chạy", khong ghi "vừa xong" hay "1 phút
    trước"."""
    d = parse_iso(iso)
    return "sắp chạy" if d and d <= datetime.now(timezone.utc) + _skew else fmt_relative(iso)


def fmt_duration(sec):
    if not _ok(sec):
        return "–"
    if 0 < sec < 0.5:
        return "dưới 1 giây"
    sec = max(0, round(sec))
    if sec < 60:
        return f"{sec} giây"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m} phút {s} giây" if s else f"{m} phút"
    hh, m = divmod(m, 60)
    if hh < 24:
        return f"{hh} giờ {m} phút" if m else f"{hh} giờ"
    d, hh = divmod(hh, 24)
    return f"{d} ngày {hh} giờ" if hh else f"{d} ngày"


def file_name(text):
    """Ten file de nghi khi luu, lay tu ten nguoi dung dat. Thay cac ky tu Windows cam, vd "Lab 1/2: chuẩn"."""
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", text).strip(" .") or "file"


def fmt_hours(h):
    if not _ok(h):
        return "–"
    if h < 1:
        return f"{round(h * 60)} phút"
    n, unit = (h, "giờ") if h < 48 else (h / 24, "ngày")
    return f"{_num(n, 1).removesuffix(',0')} {unit}"


def fmt_ratio(r):
    return f"{_num(r, 1)}×" if _ok(r) and r > 0 else "–"


def seconds_between(a, b=None):
    da = parse_iso(a)
    if not da:
        return None
    db = parse_iso(b) if b else datetime.now(timezone.utc)
    return (db - da).total_seconds() if db else None


def _named(text, name):
    """Vd 'Chup profile “Van phong”'. Khong co ten thi bo luon cap ngoac."""
    return f"{text} “{name}”" if name else text


def job_title(j):
    t, p = j.get("type"), j.get("params") or {}
    if t == "restore":
        cloud = " từ cloud" if p.get("from_cloud") else ""
        if p.get("include_count"):  # tai ve tung file / thu muc chon tu ban v2
            return f"{'Chạy thử tải về' if p.get('dry_run') else 'Tải về'} {fmt_int(p['include_count'])} mục{cloud}"
        return ("Chạy thử khôi phục" if p.get("dry_run") else "Khôi phục") + cloud
    if t == "verify":
        return _named("Khôi phục thử theo lịch", p.get("schedule_name")) if p.get("schedule_id") else "Khôi phục thử"
    if t == "check":
        return "Kiểm tra kho (đầy đủ)" if p.get("full") else "Kiểm tra kho"
    if t == "net_capture":
        return _named("Chụp profile mạng", p.get("name"))
    if t == "net_apply":
        return _named(f"{'Chạy thử' if p.get('dry_run') else 'Áp'} profile mạng", p.get("profile_name"))
    if t == "router_test":
        return f"Kiểm tra router {p.get('router_name') or ''}".strip()
    if t == "router_backup":
        return f"Sao lưu router {p.get('router_name') or ''}".strip()
    if t == "router_restore":
        return f"Khôi phục router {p.get('router_name') or ''}".strip()
    if t == "os_image":
        return JOB_TYPE[t]
    return _named("Sao lưu theo lịch", p.get("schedule_name")) if p.get("schedule_id") else "Sao lưu"


def job_machine(j):
    return j.get("claimed_by_name") or j.get("agent_name") or ("máy bất kỳ" if not j.get("agent_id") else f"máy #{j['agent_id']}")


def schedule_text(s):
    t = s.get("schedule_type")
    if t == "hourly" or t == "interval":
        return f"Mỗi {s.get('interval_hours') or 1} giờ"
    if t == "daily":
        return f"Hằng ngày lúc {s.get('time_of_day')}"
    if t == "weekly":
        dow = s.get("day_of_week") or 0
        return f"{DAYS[dow % 7]} hằng tuần lúc {s.get('time_of_day')}"
    return t or "–"


def backup_machine(b, agents):
    """Ten may cua ban sao luu, giong cot "Máy" cua bang: ten hien thi neu may con, khong thi hostname luc sao luu. Moi
    noi deu goi ham nay de hop thoai Khoi phuc / Xem file khong ghi khac ten o bang."""
    name = next((a.get("name") for a in agents or () if a.get("id") == b.get("agent_id")), None)
    return name or b.get("host") or "?"


def doing(a):
    """Cac tac vu may `a` dang chay, moi tac vu mot dong. Server ban cu chi cho biet so cua mot tac vu."""
    if a.get("running_jobs") is None:
        return [f"Tác vụ #{a['current_job']}"] if a.get("current_job") else []
    return [f"{JOB_TYPE.get(j['job_type'], j['job_type'])} #{j['id']} · {j.get('progress') or 0}%" for j in a["running_jobs"]]


def backup_line(b, agents):
    """Dong gioi thieu ban sao luu o dau hop thoai. Ban tren cloud ma server khong con ban ghi thi khong co so."""
    num = f" #{b['id']}" if b.get("id") else ""
    return f"Bản{num} · {fmt_date(b.get('created_at'))} · máy {backup_machine(b, agents)}"


def backup_api(b):
    """Dia chi API de xem va lay ban sao luu `b`. Ban chon o trang Cloud co `sid`, doc thang tren cloud."""
    return f"/api/ui/cloud/backups/{b['sid']}" if b.get("sid") else f"/api/ui/backups/{b['id']}"
