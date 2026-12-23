"""
Client API cua app quan tri, dang nhap bang phien (cookie) kem ma CSRF.

Moi luong cua QThreadPool co requests.Session rieng nhung dung chung mot hu cookie nen goi song song an toan, vd trang
Tong quan dang tu lam moi trong khi hop thoai duyet thu muc cho may agent tra loi.
"""
import threading
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests
from requests.cookies import RequestsCookieJar

from desktop import fmt
from shared import config
from shared.text import tls_reason

UA = f"BackupConsole/{config.VERSION}"


class ApiError(Exception):
    def __init__(self, status, message, code=""):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code or ""

    def __str__(self):
        return self.message


def normalize_url(url):
    """Them http:// neu thieu va bo / cuoi, vd '100.64.1.2:5000' thanh 'http://100.64.1.2:5000'. Sai dang thi nem
    ValueError kem thong bao tieng Viet."""
    u = (url or "").strip()
    if not u:
        raise ValueError("Nhập địa chỉ server, vd http://may-chu.tailnet.ts.net:5000")
    if "://" not in u:
        u = "http://" + u
    try:
        p = urlsplit(u)
        ok = p.scheme in ("http", "https") and p.hostname and p.port != 0  # cong go sai thi doc p.port la nem ValueError
    except ValueError:
        ok = False
    if not ok:
        raise ValueError("Địa chỉ server dạng http://ten-may:5000 hoặc https://backup.congty.vn")
    return u.rstrip("/")


class Api:
    def __init__(self, base_url, verify=True, timeout=20):
        self.base = normalize_url(base_url)
        self.verify = verify  # True, False, hoac duong dan CA khi Caddy tu ky
        self.timeout = timeout
        self.jar = RequestsCookieJar()
        self.csrf = ""
        self.session_info = None
        self.on_auth_lost = None  # goi khi server tra 401 (phien het han), app hien lai hop dang nhap
        self._local = threading.local()

    # --- thong tin phien
    @property
    def user(self):
        return (self.session_info or {}).get("user") or {}

    @property
    def is_admin(self):
        return self.user.get("role") == "admin"

    @property
    def host(self):
        return urlsplit(self.base).netloc

    # --- goi API
    def _session(self):
        s = getattr(self._local, "s", None)
        if s is None:
            s = requests.Session()
            s.cookies = self.jar
            s.headers.update({"User-Agent": UA, "Accept": "application/json"})
            self._local.s = s
        s.verify = self.verify
        return s

    def request(self, method, path, json=None, params=None, timeout=None, raw=False):
        url = self.base + path
        headers = {}
        if method != "GET":
            headers["X-CSRF-Token"] = self.csrf
        sent = datetime.now(timezone.utc)
        try:
            r = self._session().request(method, url, json=json, params=params, headers=headers,
                                        timeout=timeout or self.timeout)
        except requests.exceptions.SSLError as e:
            why = tls_reason(e, "Chọn file CA của server ở màn hình đăng nhập.")
            raise ApiError(0, f"Lỗi HTTPS với {self.host}: {why}", "tls") from None
        except requests.exceptions.Timeout:
            # Server chi noi HTTP nhan duoc loi chao TLS thi im lang cho tiep, nen go nham https:// cung thanh het gio
            hint = "" if self.csrf or self.base.startswith("http://") else ". Server không dùng HTTPS thì hãy gõ http://"
            raise ApiError(0, f"Server {self.host} không trả lời kịp (quá {timeout or self.timeout} giây){hint}",
                           "timeout") from None
        except requests.exceptions.RequestException:
            raise ApiError(0, f"Không kết nối được server {self.host}. Kiểm tra mạng / Tailscale "
                              "(máy này đã đăng nhập cùng tailnet chưa?).", "network") from None
        fmt.sync_clock(r.headers.get("Date"), sent)
        if raw:
            if not r.ok:
                raise self._error(r, path)
            return r
        try:
            data = r.json()
        except ValueError:
            data = None
        if not r.ok:
            raise self._error(r, path, data)
        if not isinstance(data, dict) and r.content.strip():
            # Tra 200 ma khong phai JSON object la dia chi tro nham sang web khac: trang dang nhap Wi-Fi, trang quan tri
            # router, proxy... Coi nhu {} thi app se bao da ket noi roi trang nao cung trong tron.
            raise ApiError(0, f"{self.host} không phải server sao lưu (trả về trang web khác thay vì dữ liệu). "
                              "Kiểm tra lại địa chỉ / cổng, hoặc mạng đang yêu cầu đăng nhập Wi-Fi.", "not_api")
        return data if data is not None else {}

    def _error(self, r, path, data=None):
        if data is None:
            try:
                data = r.json()
            except ValueError:
                data = {}
        data = data if isinstance(data, dict) else {}
        err = ApiError(r.status_code, data.get("message") or f"Lỗi máy chủ ({r.status_code})", data.get("error"))
        if r.status_code == 401 and path not in ("/api/ui/login", "/api/ui/session") and self.on_auth_lost:
            self.on_auth_lost()
        return err

    def get(self, path, params=None, timeout=None):
        return self.request("GET", path, params=params, timeout=timeout)

    def post(self, path, json=None, timeout=None):
        return self.request("POST", path, json=json if json is not None else {}, timeout=timeout)

    def patch(self, path, json=None):
        return self.request("PATCH", path, json=json or {})

    def delete(self, path):
        return self.request("DELETE", path)

    # --- phien
    def ping(self):
        return self.get("/api/ping", timeout=8)

    def login(self, username, password):
        d = self.post("/api/ui/login", {"username": username, "password": password})
        if not d.get("csrf"):  # server sao luu luon tra csrf; thieu la server khac, hoac ban qua cu
            raise ApiError(0, f"{self.host} không trả lời như server sao lưu - kiểm tra lại địa chỉ / cổng", "not_api")
        self.csrf, self.session_info = d.get("csrf", ""), d
        return d

    def logout(self):
        try:
            self.post("/api/ui/logout")
        except ApiError:
            pass
        self.jar.clear()
        self.csrf, self.session_info = "", None
