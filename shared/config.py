"""
Cau hinh chung cho server va agent. Uu tien: bien moi truong > agent/agent_config.txt > mac dinh.

  BACKUP_HOST / BACKUP_PORT              dia chi web + API (mac dinh 0.0.0.0:5000)
  BACKUP_SECRET_KEY                      khoa phien (khong dat thi tu sinh)
  BACKUP_ADMIN_PASSWORD                  mat khau admin luc khoi tao
  BACKUP_WORK_DIR / BACKUP_STORAGE_DIR / BACKUP_DB
  BACKUP_SERVER_URL / BACKUP_AGENT_TOKEN (agent; AGENT_TOKEN = MA DANG KY may, khong phai token tai khoan)
"""
import os
import platform
import sys

# ban dong goi (PyInstaller): thu muc chua .exe dong vai thu muc goc (agent\agent_config.txt, work\, instance\ nam canh exe)
BASE_DIR = (os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IS_WINDOWS = platform.system() == "Windows"
VERSION = "1.5.0"


def _env(name, default=None):
    v = os.environ.get(name)
    return v if v not in (None, "") else default


def _read_kv(path):
    """Doc file dang KEY=VALUE (bo dong trong / dong # comment)."""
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


# ===== THU MUC / FILE =====
WORK_DIR = _env("BACKUP_WORK_DIR", os.path.join(BASE_DIR, "work"))
BACKUP_TEMP_DIR = os.path.join(WORK_DIR, "backup_temp")
RESTORE_TEMP_DIR = os.path.join(WORK_DIR, "restore_temp")
SNAPSHOTS_DIR = os.path.join(WORK_DIR, "snapshots")
LOGS_DIR = os.path.join(WORK_DIR, "logs")
SQL_BACKUP_TEMP = os.path.join(WORK_DIR, "sql_backups")
INSTANCE_DIR = _env("BACKUP_INSTANCE_DIR", os.path.join(BASE_DIR, "instance"))
STORAGE_DIR = _env("BACKUP_STORAGE_DIR", os.path.join(BASE_DIR, "storage"))
DB_PATH = _env("BACKUP_DB", os.path.join(BASE_DIR, "backup_system.db"))
DB_SYNC = _env("BACKUP_DB_SYNC", "NORMAL").upper()
if DB_SYNC not in ("OFF", "NORMAL", "FULL", "EXTRA"):
    DB_SYNC = "NORMAL"

# ===== SERVER =====
SERVER_HOST = _env("BACKUP_HOST", "0.0.0.0")
SERVER_PORT = int(_env("BACKUP_PORT", "5000"))
SECRET_KEY = _env("BACKUP_SECRET_KEY")  # None -> server tu sinh va luu
ADMIN_PASSWORD = _env("BACKUP_ADMIN_PASSWORD")  # chi dung khi CSDL chua co user nao
COOKIE_SECURE = _env("BACKUP_COOKIE_SECURE", "0") == "1"
MAX_UPLOAD_BYTES = int(_env("BACKUP_MAX_UPLOAD_GB", "64")) * 1024 ** 3
# agent giu long-poll ~20 giay/lan; im lang lau hon nguong nay -> coi la offline
AGENT_ONLINE_SECONDS = int(_env("BACKUP_AGENT_ONLINE_SECONDS", "45"))
# Suc chua (waitress: moi yeu cau dang xu ly chiem 1 luong; long-poll chiem luong toi ~20 giay):
#  - agent moi khi ranh giu 1 long-poll (nhan viec + kenh dieu khien chung), dang chay viec thi giu kenh dieu khien;
#    agent cu luon giu 2
#  - CONNECTION_LIMIT: so ket noi TCP mo dong thoi. Windows: select() cua Python toi da 512 socket -> mac dinh 480
#  - long-poll dong thoi toi da = min(THREADS - max(LONGPOLL_RESERVE, THREADS/8), CONNECTION_LIMIT / 2): phan con
#    lai luon de danh cho app quan tri / yeu cau ngan; vuot nguong -> agent duoc tra loi ngay (kem job neu co) "thu
#    lai sau N giay" (503 + Retry-After) - thanh hoi ngan thay vi chiem luong / ket noi. Windows: 240 long-poll;
#    tren muc do may van chay, chi nhan viec cham hon vai giay. Linux: 448
#  - luong dang cho chi ngu tren Condition (khong ton CPU): 512 luong ~ 200 MB RAM
SERVER_THREADS = int(_env("BACKUP_THREADS", "512"))
LONGPOLL_RESERVE = int(_env("BACKUP_LONGPOLL_RESERVE", "32"))
CONNECTION_LIMIT = int(_env("BACKUP_CONNECTION_LIMIT", "480" if sys.platform == "win32" else "2000"))

# ===== AGENT =====
AGENT_CONFIG_FILE = os.path.join(BASE_DIR, "agent", "agent_config.txt")
_agent_cfg = _read_kv(AGENT_CONFIG_FILE)
SERVER_URL = _env("BACKUP_SERVER_URL", _agent_cfg.get("SERVER_URL", "http://127.0.0.1:5000")).rstrip("/")
# MA DANG KY may (dk_..., tao o app quan tri: May tram > Them may; dung 1 lan, co han). Chi dung de dang ky lan dau:
# dang ky xong agent tu xoa ma khoi agent_config.txt va tu do chi dung khoa rieng cua may (AGENT_IDENTITY_FILE).
AGENT_TOKEN = _env("BACKUP_AGENT_TOKEN", _agent_cfg.get("AGENT_TOKEN", ""))
ENROLL_PREFIX = "dk_"  # moi ma dang ky deu bat dau bang day; token tai khoan thi khong
AGENT_POLL_INTERVAL = float(_env("BACKUP_POLL_INTERVAL", _agent_cfg.get("POLL_INTERVAL", "3")))
# long-poll: server giu ket noi toi da N giay cho toi khi co viec (0 = hoi kieu cu moi POLL_INTERVAL giay)
AGENT_LONG_POLL = float(_env("BACKUP_LONG_POLL", _agent_cfg.get("LONG_POLL", "20")))
AGENT_IDENTITY_FILE = _env("BACKUP_AGENT_IDENTITY", _agent_cfg.get("IDENTITY_FILE", "")) or None  # None -> INSTANCE_DIR
# Ten hien thi cua may tren server (mac dinh = ten may Windows)
AGENT_NAME = _env("BACKUP_AGENT_NAME", _agent_cfg.get("AGENT_NAME", ""))
# HTTPS toi server: file CA (PEM) de tin chung chi tu ky; "0" = khong kiem tra (chi de thu)
SERVER_CA = _env("BACKUP_SERVER_CA", _agent_cfg.get("SERVER_CA", ""))
# (Cong duyet thu muc kieu cu 5001 - BROWSER_LEGACY/BROWSER_HOST/BROWSER_PORT - da bo: app duyet thu muc qua kenh
# dieu khien nguoc do agent tu mo ra, may tram khong mo cong nao.)


def read_agent_config():
    """Doc lai agent_config.txt ngay luc goi (agent dung de nhan ma dang ky moi khong can khoi dong lai)."""
    return _read_kv(AGENT_CONFIG_FILE)


# ===== AGENT: dong co v2 (chia mau + khu trung lap + AES-GCM) =====
# ENGINE=v2 trong agent_config.txt -> job sao luu/khoi phuc tren web chay bang core/ (kho v2).
# Mat khau kho nam o MAY AGENT (file V2_PASSWORD_FILE), server khong bao gio giu khoa.
ENGINE = _env("BACKUP_ENGINE", _agent_cfg.get("ENGINE", "v1")).lower()
V2_REPO = _env("BACKUP_V2_REPO", _agent_cfg.get("V2_REPO", ""))
V2_PASSWORD_FILE = _env("BACKUP_V2_PASSWORD_FILE", _agent_cfg.get("V2_PASSWORD_FILE", ""))
# V2_REPO=server (hoac de trong khi ENGINE=v2): gui qua proxy kho cua server, dung khoa rieng cua may
V2_CERT = _agent_cfg.get("V2_CERT", "")
V2_KEY = _agent_cfg.get("V2_KEY", "")
V2_CA = _agent_cfg.get("V2_CA", "")
V2_LIMIT_SCHEDULE = _agent_cfg.get("V2_LIMIT_SCHEDULE", "")

# ===== KHO v2 - server doc trang thai kho de hien trang Tong quan =====
# KHO_URL: API kho (mac dinh kho chay cung PC voi server: http://127.0.0.1:8080). Qua Caddy mTLS thi them cert/key/ca.
# KHO_DIR: neu dat, server doc thang thu muc kho (khong goi HTTP).
KHO_URL = _env("BACKUP_KHO_URL", "http://127.0.0.1:8080")
KHO_DIR = _env("BACKUP_KHO_DIR", "")
KHO_CERT = _env("BACKUP_KHO_CERT", "")
KHO_KEY = _env("BACKUP_KHO_KEY", "")
KHO_CA = _env("BACKUP_KHO_CA", "")

# ===== RPO: bao lau chua co ban sao luu thanh cong thi den vang / do (gio) =====
RPO_HOURS = float(_env("BACKUP_RPO_HOURS", "24"))

# ===== thong bao TELEGRAM - co the nhap trong web (Cai dat), uu tien hon bien moi truong =====
TELEGRAM_TOKEN = _env("BACKUP_TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = _env("BACKUP_TELEGRAM_CHAT_ID", "")

# ===== SAO LUU FILE KIEU SAO CHEP =====
# Thanh phan "files" khong con dong goi vao .bkup: agent chep nguyen file/thu muc ra noi nguoi dung chon.
COPY_MODES = ("replace", "new")  # replace = thay the ban cu; new = luu ban moi them ngay gio vao ten

# ===== THANH PHAN BACKUP =====
# Tick muc nao thi chi backup/restore muc do; tick het = backup toan bo.
BACKUP_COMPONENTS = [
    "ipv4",  # IPv4: dia chi, subnet mask, gateway, DNS
    "ipv6",  # IPv6: dia chi, prefix, gateway, DNS
    "firewall",  # Windows Firewall 3 profile + rules
    "hosts",  # File hosts
    "shares",  # SMB share
    "route",  # Persistent route
    "portproxy",  # netsh portproxy
    "defender",  # Windows Defender
    "router",  # May Windows lam router: IP forwarding, NAT, ARP tinh, persistent route IPv4+IPv6, RRAS
    "wifi",  # Profile Wi-Fi (netsh wlan export)
    "proxy",  # Proxy WinHTTP + proxy nguoi dung
    "files",  # Thu muc nguoi dung tu chon
]

_sample_candidates = [os.path.join(BASE_DIR, "agent", "sample_data"), os.path.join(BASE_DIR, "sample_data")]
_sample_data = next((p for p in _sample_candidates if os.path.exists(p)), _sample_candidates[0])
if IS_WINDOWS:
    DEFAULT_BACKUP_PATHS = [r"C:\Users\Administrator", r"C:\Users\Public", _sample_data]
else:
    DEFAULT_BACKUP_PATHS = [_sample_data]

# ===== SQL SERVER =====
SQL_SERVER_INSTANCE = _env("SQL_INSTANCE", "localhost")
SQL_DATABASES = []  # rong = tu dong tim

# ===== LOAI TRU =====
# Mau glob, so khop khong phan biet hoa thuong voi TEN (khong phai ca duong dan).
# Ban cu so khop CHUOI CON nen "AC" loai nham moi file co chu "ac" (contract.docx...).
# Bo qua O MOI NOI: ten rieng cua he thong / cong cu lap trinh (tao lai duoc), khong phai ten nguoi dung tu dat.
# ".git" KHONG con bi bo qua: lich su ma nguon la du lieu that.
EXCLUDE_DIRS = [
    "__pycache__", "node_modules", ".venv", "venv", ".vs",
    "$Recycle.Bin", "System Volume Information", "Windows.old", "MSOCache",
    "INetCache", "INetCookies", "Temporary Internet Files", "CryptnetUrlCache", "Code Cache", "GPUCache",
    "SquirrelTemp", "npm-cache",
]
# Ten bo nho dem chung chung: chi bo qua BEN TRONG AppData. Ngoai AppData, thu muc cung ten cua nguoi dung
# (vd D:\KeToan\Temp, E:\Kho\Packages) van duoc sao luu.
EXCLUDE_APPDATA_DIRS = [
    "Temp", "Tmp", "Cache", "CachedData", "PackageCache", "Packages", "LocalState", "pip", "CrashDumps", "WER",
]
EXCLUDE_FILES = [
    "*.tmp", "*.temp", "~$*", "pagefile.sys", "hiberfil.sys", "swapfile.sys",
    "Thumbs.db", "desktop.ini", "backup_system.db", "backup_system.db-*", "agent_config.txt",
    "*.etl", "*.evtx", "*.blf", "*.regtrans-ms", "*.LOG1", "*.LOG2",
    "NTUSER.DAT*", "UsrClass.dat*",
]


def exclude_abs_paths():
    """Thu muc du lieu cua chinh he thong (khong bao gio backup)."""
    return [WORK_DIR, STORAGE_DIR, INSTANCE_DIR]


CHUNK_SIZE = 1024 * 1024  # 1 MiB - kich thuoc khoi doc/ghi/mang


def ensure_dirs(*extra):
    for d in (WORK_DIR, BACKUP_TEMP_DIR, RESTORE_TEMP_DIR, SNAPSHOTS_DIR, LOGS_DIR,
              SQL_BACKUP_TEMP, INSTANCE_DIR, STORAGE_DIR, *extra):
        os.makedirs(d, exist_ok=True)
