"""
Cau hinh chung cho server va agent. Bien moi truong duoc uu tien truoc, roi toi agent/agent_config.txt, cuoi cung la mac
dinh.

  BACKUP_HOST / BACKUP_PORT              dia chi server (mac dinh 0.0.0.0:5000)
  BACKUP_SECRET_KEY                      khoa phien (khong dat thi tu sinh)
  BACKUP_ADMIN_PASSWORD                  mat khau admin luc khoi tao, khong dat thi dung mat khau mac dinh
  BACKUP_WORK_DIR / BACKUP_STORAGE_DIR / BACKUP_DB
  BACKUP_SERVER_URL / BACKUP_AGENT_TOKEN cho agent; token o day la ma dang ky may, khong phai token tai khoan
"""
import os
import platform
import sys

# Ban dong goi (PyInstaller) lay thu muc chua .exe lam goc, agent\agent_config.txt, work\ va instance\ nam canh exe.
BASE_DIR = (os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IS_WINDOWS = platform.system() == "Windows"
VERSION = "1.7.0"


def _env(name, default=None):
    v = os.environ.get(name)
    return v if v not in (None, "") else default


def _read_kv(path):
    """Doc file dang KEY=VALUE, bo dong trong va dong bat dau bang #."""
    out = {}
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip().upper()] = v.strip()
    except OSError:
        pass
    return out


# --- thu muc / file
WORK_DIR = _env("BACKUP_WORK_DIR", os.path.join(BASE_DIR, "work"))
BACKUP_TEMP_DIR = os.path.join(WORK_DIR, "backup_temp")
RESTORE_TEMP_DIR = os.path.join(WORK_DIR, "restore_temp")
LOGS_DIR = os.path.join(WORK_DIR, "logs")
INSTANCE_DIR = _env("BACKUP_INSTANCE_DIR", os.path.join(BASE_DIR, "instance"))
STORAGE_DIR = _env("BACKUP_STORAGE_DIR", os.path.join(BASE_DIR, "storage"))
DB_PATH = _env("BACKUP_DB", os.path.join(BASE_DIR, "backup_system.db"))
DB_SYNC = _env("BACKUP_DB_SYNC", "NORMAL").upper()
if DB_SYNC not in ("OFF", "NORMAL", "FULL", "EXTRA"):
    DB_SYNC = "NORMAL"

# --- server
SERVER_HOST = _env("BACKUP_HOST", "0.0.0.0")
SERVER_PORT = int(_env("BACKUP_PORT", "5000"))
SECRET_KEY = _env("BACKUP_SECRET_KEY")  # khong dat thi server tu sinh va luu
# Hai mat khau nay chi dung khi CSDL chua co user nao. Mat khau mac dinh ghi ca trong README de tai ve la dang nhap duoc.
DEFAULT_ADMIN_PASSWORD = "anhduy7755"
ADMIN_PASSWORD = _env("BACKUP_ADMIN_PASSWORD", DEFAULT_ADMIN_PASSWORD)
COOKIE_SECURE = _env("BACKUP_COOKIE_SECURE", "0") == "1"
# Server dung sau reverse proxy: dia chi cua proxy, de lay dia chi that cua tung may trong X-Forwarded-For. Khong khai thi
# may nao cung mang dia chi cua proxy, mot may do mat khau la tat ca bi khoa dang nhap.
TRUSTED_PROXY = _env("BACKUP_TRUSTED_PROXY") or None
MAX_UPLOAD_BYTES = int(_env("BACKUP_MAX_UPLOAD_GB", "64")) * 1024 ** 3
# Agent giu long-poll khoang 20 giay moi lan. Im lang lau hon nguong nay thi coi la offline.
AGENT_ONLINE_SECONDS = int(_env("BACKUP_AGENT_ONLINE_SECONDS", "45"))
# Suc chua. waitress danh mot luong cho moi yeu cau dang xu ly, long-poll chiem luong toi khoang 20 giay.
#  - Luc ranh, agent giu mot long-poll cho ca nhan viec lan dieu khien. Dang chay viec thi giu kenh dieu khien. Agent cu
#    luon giu hai.
#  - CONNECTION_LIMIT la so ket noi TCP mo cung luc. Tren Windows, select() cua Python chi nhan 512 socket nen mac dinh
#    la 480.
#  - So long-poll giu cung luc = min(THREADS - max(LONGPOLL_RESERVE, THREADS/8), CONNECTION_LIMIT / 2), tuc 240 tren
#    Windows va 448 tren Linux. Phan con lai danh cho app quan tri va cac yeu cau ngan. Vuot nguong thi agent duoc tra
#    loi ngay (kem job neu co) va hen thu lai sau N giay bang 503 + Retry-After; may do van chay, chi nhan viec cham hon
#    vai giay.
#  - Luong dang cho chi ngu tren Condition nen khong ton CPU. 512 luong ton khoang 200 MB RAM.
SERVER_THREADS = int(_env("BACKUP_THREADS", "512"))
LONGPOLL_RESERVE = int(_env("BACKUP_LONGPOLL_RESERVE", "32"))
CONNECTION_LIMIT = int(_env("BACKUP_CONNECTION_LIMIT", "480" if sys.platform == "win32" else "2000"))

# --- agent
AGENT_CONFIG_FILE = os.path.join(BASE_DIR, "agent", "agent_config.txt")
_agent_cfg = _read_kv(AGENT_CONFIG_FILE)
SERVER_URL = _env("BACKUP_SERVER_URL", _agent_cfg.get("SERVER_URL", "http://127.0.0.1:5000")).rstrip("/")
# Ma dang ky may (dk_..., tao trong app: May tram > Them may), dung mot lan va co han. Dang ky xong agent xoa ma khoi
# agent_config.txt, tu do chi dung khoa rieng cua may trong AGENT_IDENTITY_FILE.
AGENT_TOKEN = _env("BACKUP_AGENT_TOKEN", _agent_cfg.get("AGENT_TOKEN", ""))
ENROLL_PREFIX = "dk_"  # ma dang ky nao cung bat dau bang day, token tai khoan thi khong
AGENT_POLL_INTERVAL = float(_env("BACKUP_POLL_INTERVAL", _agent_cfg.get("POLL_INTERVAL", "3")))
# Long-poll: server giu ket noi toi da N giay cho toi khi co viec. 0 la hoi moi POLL_INTERVAL giay.
AGENT_LONG_POLL = float(_env("BACKUP_LONG_POLL", _agent_cfg.get("LONG_POLL", "20")))
# So giay mat ket noi thi tu tra lai cau hinh mang da ghi nhan luc con noi duoc (agent/net_recovery.py), 0 la tat
AUTO_NET_RECOVERY = float(_env("BACKUP_AUTO_NET_RECOVERY", _agent_cfg.get("AUTO_NET_RECOVERY", "120")))
AGENT_IDENTITY_FILE = _env("BACKUP_AGENT_IDENTITY", _agent_cfg.get("IDENTITY_FILE", "")) or None  # None: INSTANCE_DIR
# Ten hien thi cua may tren server, de trong thi lay ten may Windows
AGENT_NAME = _env("BACKUP_AGENT_NAME", _agent_cfg.get("AGENT_NAME", ""))
# HTTPS toi server: file CA (PEM) de tin chung chi tu ky. "0" la khong kiem tra, chi de thu.
SERVER_CA = _env("BACKUP_SERVER_CA", _agent_cfg.get("SERVER_CA", ""))


def read_agent_config():
    """Doc lai agent_config.txt ngay luc goi, de agent nhan ma dang ky moi ma khong phai khoi dong lai."""
    return _read_kv(AGENT_CONFIG_FILE)


# --- agent: dong co v2 (chia mau, khu trung lap, AES-GCM)
# ENGINE=v2 trong agent_config.txt thi job sao luu / khoi phuc tu app chay bang core/ (kho v2).
# Mat khau kho nam o may agent (file V2_PASSWORD_FILE), server khong bao gio giu khoa.
ENGINE = _env("BACKUP_ENGINE", _agent_cfg.get("ENGINE", "v1")).lower()
V2_REPO = _env("BACKUP_V2_REPO", _agent_cfg.get("V2_REPO", ""))
V2_PASSWORD_FILE = _env("BACKUP_V2_PASSWORD_FILE", _agent_cfg.get("V2_PASSWORD_FILE", ""))
# V2_REPO=server, hoac de trong khi ENGINE=v2: gui qua proxy kho cua server, dung khoa rieng cua may.
V2_CERT = _agent_cfg.get("V2_CERT", "")
V2_KEY = _agent_cfg.get("V2_KEY", "")
V2_CA = _agent_cfg.get("V2_CA", "")
V2_LIMIT_SCHEDULE = _agent_cfg.get("V2_LIMIT_SCHEDULE", "")

# --- kho v2: server doc trang thai kho cho trang Tong quan
# KHO_URL la API kho, mac dinh kho chay cung may voi server. Di qua Caddy mTLS thi them cert, key, ca.
# KHO_DIR neu co dat thi server doc thang thu muc kho, khong goi HTTP.
KHO_URL = _env("BACKUP_KHO_URL", "http://127.0.0.1:8080")
KHO_DIR = _env("BACKUP_KHO_DIR", "")
KHO_CERT = _env("BACKUP_KHO_CERT", "")
KHO_KEY = _env("BACKUP_KHO_KEY", "")
KHO_CA = _env("BACKUP_KHO_CA", "")

# --- RPO: qua bao nhieu gio chua co ban sao luu thanh cong thi doi sang vang, do
RPO_HOURS = float(_env("BACKUP_RPO_HOURS", "24"))

# --- Telegram: nhap trong app (Cai dat) thi duoc uu tien hon bien moi truong
TELEGRAM_TOKEN = _env("BACKUP_TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = _env("BACKUP_TELEGRAM_CHAT_ID", "")

# --- sao luu kieu chep file: thanh phan "files" duoc agent chep nguyen ra noi nguoi dung chon
COPY_MODES = ("replace", "new")  # replace: thay ban cu; new: luu ban moi, ten kem ngay gio

# --- thanh phan sao luu: tick muc nao thi sao luu / khoi phuc muc do
BACKUP_COMPONENTS = [
    "ipv4",  # IPv4: dia chi, subnet mask, gateway, DNS
    "ipv6",  # IPv6: dia chi, prefix, gateway, DNS
    "firewall",  # Windows Firewall: 3 profile va cac rule
    "hosts",  # File hosts
    "shares",  # SMB share
    "route",  # Persistent route
    "portproxy",  # netsh portproxy
    "defender",  # Windows Defender
    "router",  # may Windows lam router: IP forwarding, NAT, ARP tinh, persistent route IPv4 va IPv6, RRAS
    "wifi",  # Profile Wi-Fi (netsh wlan export)
    "proxy",  # proxy WinHTTP va proxy cua nguoi dung
    "files",  # thu muc nguoi dung tu chon
]

if IS_WINDOWS:
    DEFAULT_BACKUP_PATHS = [r"C:\Users\Administrator", r"C:\Users\Public"]
else:
    DEFAULT_BACKUP_PATHS = [os.path.expanduser("~")]

# --- SQL Server
# De rong thi lay moi instance dang chay tren may. SQL_INSTANCE la ten cu cua bien nay.
SQL_SERVER_INSTANCE = _env("BACKUP_SQL_INSTANCE", _env("SQL_INSTANCE", ""))

# --- loai tru
# Mau glob, so voi ten (khong phai ca duong dan), khong phan biet hoa thuong. Khong so theo chuoi con vi "AC" se loai
# nham moi file co chu "ac" nhu contract.docx.
# Danh sach nay ap dung o moi noi, nen chi gom ten rieng cua he thong va cong cu lap trinh, xoa roi tao lai duoc. ".git"
# khong nam trong day vi lich su ma nguon la du lieu that.
EXCLUDE_DIRS = [
    "__pycache__", "node_modules", ".venv", "venv", ".vs",
    "$Recycle.Bin", "System Volume Information", "Windows.old", "MSOCache",
    "INetCache", "INetCookies", "Temporary Internet Files", "CryptnetUrlCache", "Code Cache", "GPUCache",
    "SquirrelTemp", "npm-cache",
]
# Ten bo nho dem chung chung thi chi bo qua ben trong AppData. O cho khac, thu muc trung ten cua nguoi dung, vd
# D:\KeToan\Temp hay E:\Kho\Packages, van duoc sao luu.
EXCLUDE_APPDATA_DIRS = [
    "Temp", "Tmp", "Cache", "CachedData", "PackageCache", "Packages", "LocalState", "pip", "CrashDumps", "WER",
]
EXCLUDE_FILES = [
    "*.tmp", "*.temp", "*.bks-part", "~$*", "pagefile.sys", "hiberfil.sys", "swapfile.sys",
    "Thumbs.db", "desktop.ini", "backup_system.db", "backup_system.db-*", "agent_config.txt",
    "*.etl", "*.evtx", "*.blf", "*.regtrans-ms", "*.LOG1", "*.LOG2",
    "NTUSER.DAT*", "UsrClass.dat*",
]


def exclude_abs_paths():
    """Thu muc du lieu cua chinh he thong, file mat khau kho va khoa rieng cua may: khong bao gio sao luu."""
    return [WORK_DIR, STORAGE_DIR, INSTANCE_DIR, *filter(None, (V2_PASSWORD_FILE, V2_KEY, AGENT_IDENTITY_FILE))]


def ensure_dirs(*extra):
    for d in (WORK_DIR, BACKUP_TEMP_DIR, RESTORE_TEMP_DIR, LOGS_DIR, INSTANCE_DIR, STORAGE_DIR, *extra):
        os.makedirs(d, exist_ok=True)
