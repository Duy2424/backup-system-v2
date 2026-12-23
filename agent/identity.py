"""
Danh tinh cua may agent: agent_uid (ngau nhien, sinh mot lan) va agent_key (server cap khi dang ky).

Lan dau, agent goi POST /api/agents/enroll bang ma dang ky o dong AGENT_TOKEN trong agent_config.txt. Ma do quan tri tao
trong app (May tram > Them may), dung mot lan va co han. Agent nhan khoa rieng cua may roi xoa ma khoi agent_config.txt,
tu do moi yeu cau dung X-Agent-Id va X-Agent-Key. May tram khong bao gio giu token tai khoan.
Go may tren app la khoa het hieu luc. File danh tinh nho dau van tay ma da dung nen agent khong tu dang ky lai bang ma
cu, muon them lai may phai co ma moi.
File danh tinh nam o INSTANCE_DIR\\agent_identity.json. Tren Windows chi Administrators va SYSTEM doc duoc.
"""
import hashlib
import json
import logging
import os
import platform
import re
import uuid

import requests

from shared import config
from shared.fileops import write_json
from shared.fsacl import is_elevated, restrict_to_owner
from shared.text import os_name, tls_reason

log = logging.getLogger("agent.identity")
ENV_CODE = "BACKUP_AGENT_TOKEN"
# Dong AGENT_TOKEN=..., khong tinh dong # chu thich. BOM (Notepad luu "UTF-8 with BOM") chi o dau file, giu trong nhom
# 1.
_CODE_LINE = re.compile(rb"^((?:\xef\xbb\xbf)?[ \t]*AGENT_TOKEN[ \t]*=)[^\r\n]*", re.MULTILINE | re.IGNORECASE)


class EnrollError(RuntimeError):
    """retry=True la loi tam thoi (mat mang, server ban), thu lai cung ma duoc. False la ma bi tu choi."""

    def __init__(self, message, retry=False):
        super().__init__(message)
        self.retry = retry


def code_fingerprint(code):
    """Dau van tay cua ma dang ky. Chi luu cai nay de nho ma da dung, khong luu ma."""
    return hashlib.sha256(str(code).strip().encode("utf-8")).hexdigest()[:16]


def current_enroll_code():
    """Ma dang ky hien tai. Uu tien bien moi truong BACKUP_AGENT_TOKEN, roi agent_config.txt, cuoi cung la gia tri luc
    khoi dong. File duoc doc lai moi lan nen quan tri dan ma moi vao la dung duoc, khong can khoi dong lai agent."""
    env = os.environ.get(ENV_CODE, "").strip()
    if env:
        return env
    return config.read_agent_config().get("AGENT_TOKEN", "").strip() or str(config.AGENT_TOKEN or "").strip()


def scrub_enroll_code(identity):
    """Luc khoi dong, xoa khoi agent_config.txt cac gia tri AGENT_TOKEN khong dung duoc nua: token tai khoan cua ban cu
    (khong co dang dk_...) va ma da dung de dang ky chinh may nay. Ma dk_ khac thi giu, co the quan tri vua dan vao de
    dang ky lai may da bi go."""
    code = current_enroll_code()
    if not code:
        return
    legacy = not code.startswith(config.ENROLL_PREFIX)
    if not legacy and code_fingerprint(code) != identity.enrolled_with:
        return
    if legacy:
        log.warning("AGENT_TOKEN là token tài khoản của bản cũ: agent không còn dùng token tài khoản (chỉ dùng mã đăng "
                    "ký %s... và khoá riêng của máy) - xoá khỏi cấu hình. Nên đổi token tài khoản ở app quản trị "
                    "(Cài đặt) vì token cũ từng nằm trên máy trạm.", config.ENROLL_PREFIX)
    forget_enroll_code()


def forget_enroll_code():
    """Dang ky xong thi xoa ma khoi agent_config.txt. Ghi de tai cho chu khong tao file moi, de giu quyen NTFS cua file
    (chi SYSTEM va Administrators). Chi doi dong AGENT_TOKEN, cac dong khac giu nguyen tung byte."""
    config.AGENT_TOKEN = ""
    if os.environ.get(ENV_CODE, "").strip():
        log.warning("Mã đăng ký đặt trong biến môi trường %s - hãy xoá biến này (agent không dùng lại mã đã dùng)",
                    ENV_CODE)
    path = config.AGENT_CONFIG_FILE
    try:
        with open(path, "r+b") as f:
            raw = f.read()
            new = _CODE_LINE.sub(rb"\1", raw)
            if new != raw:
                f.seek(0)
                f.write(new)
                f.truncate()
                f.flush()
                os.fsync(f.fileno())
                log.info("Đã xoá mã đăng ký khỏi %s (máy dùng khoá riêng từ nay)", path)
    except FileNotFoundError:
        pass
    except OSError as e:
        log.warning("Không xoá được mã đăng ký khỏi %s: %s - hãy xoá dòng AGENT_TOKEN bằng tay", path, e)


_OFFLINE = (("10061", "server chưa chạy, sai cổng, hoặc bị tường lửa chặn"),  # ma loi cua Windows
            ("getaddrinfo", "không tìm thấy tên máy này, xem lại SERVER_URL hoặc Tailscale"),
            ("10051|10065", "máy này không có đường tới server, xem lại mạng hoặc Tailscale"),
            ("10053|10054|RemoteDisconnected", "kết nối bị ngắt giữa chừng"))


def offline_reason(e, server_url):
    """Vi sao khong goi duoc server va viec can lam. str(e) cua requests la mot dong dai toan ten lop Python."""
    text = str(e)
    if isinstance(e, requests.exceptions.SSLError):
        return tls_reason(e, f"Khai file CA của công ty ở SERVER_CA trong {config.AGENT_CONFIG_FILE} rồi chạy lại agent.")
    if isinstance(e, requests.Timeout):
        hint = ". Server không dùng HTTPS thì SERVER_URL phải là http://" if server_url.startswith("https://") else ""
        return f"server không trả lời kịp{hint}"
    return next((reason for codes, reason in _OFFLINE if re.search(codes, text)), text)


def identity_path():
    return config.AGENT_IDENTITY_FILE or os.path.join(config.INSTANCE_DIR, "agent_identity.json")


class Identity:
    def __init__(self, path=None):
        self.path = path or identity_path()
        self.agent_uid = None
        self.agent_key = None
        self.agent_id = None
        self.server = None
        self.enrolled_with = None  # dau van tay ma da dung de dang ky, khong bao gio dang ky lai bang ma do
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            if not isinstance(d, dict) or not isinstance(d.get("agent_uid"), str):
                raise ValueError("không phải danh tính của agent")
            self.agent_uid = d["agent_uid"]
            self.agent_key = d.get("agent_key")
            self.agent_id = d.get("agent_id")
            self.server = d.get("server_url")
            self.enrolled_with = d.get("enrolled_with")
        except FileNotFoundError:
            pass
        except PermissionError:
            # Khong tu sinh danh tinh moi, vi se thanh mot may thua tren server va mat lien ket voi lich su sao luu
            raise EnrollError(f"Không đọc được {self.path} - chạy agent bằng tài khoản SYSTEM/Administrator "
                              f"(cài dịch vụ bằng deploy\\agent\\cai_dat_agent.ps1)") from None
        except (OSError, ValueError) as e:
            log.warning("File danh tính hỏng (%s) - tạo danh tính mới, máy sẽ đăng ký lại", e)
        if not self.agent_uid:
            self.agent_uid = str(uuid.uuid4())
            self.save()

    def save(self):
        write_json(self.path, {"agent_uid": self.agent_uid, "agent_key": self.agent_key, "agent_id": self.agent_id,
                               "server_url": self.server, "enrolled_with": self.enrolled_with,
                               "hostname": platform.node()}, indent=2)
        restrict_to_owner(self.path)

    @property
    def enrolled(self):
        return bool(self.agent_key)

    def headers(self):
        """Header xac thuc cho moi yeu cau toi server va proxy kho. Chua dang ky thi rong."""
        if self.enrolled:
            return {"X-Agent-Id": self.agent_uid, "X-Agent-Key": self.agent_key}
        return {}

    def enroll(self, server_url, code, session=None, verify=True):
        """Dang ky may voi server bang ma dang ky. Loi thi nem EnrollError voi thong bao tieng Viet, .retry=True neu la
        loi tam thoi (mat mang, server ban) va thu lai cung ma duoc."""
        code = str(code or "").strip()
        if not code:
            raise EnrollError("Chưa có mã đăng ký - tạo ở app quản trị: Máy trạm > Thêm máy")
        s = session or requests
        body = {"agent_uid": self.agent_uid, "hostname": config.AGENT_NAME or platform.node(),
                "platform": platform.platform()[:120], "version": config.VERSION, "engine": config.ENGINE,
                "elevated": is_elevated(), "os": os_name()}
        try:
            r = s.post(f"{server_url.rstrip('/')}/api/agents/enroll", json=body, timeout=20, verify=verify,
                       headers={"X-Enroll-Token": code})
        except requests.RequestException as e:
            raise EnrollError(f"Không kết nối được server {server_url}: {offline_reason(e, server_url)}",
                              retry=True) from None
        try:
            d = r.json()
        except ValueError:
            d = {}
        if r.status_code != 201:
            if r.status_code == 404:
                raise EnrollError("Server không có API đăng ký máy - cập nhật server lên cùng phiên bản với agent")
            raise EnrollError(d.get("message") or f"Server trả {r.status_code}",
                              retry=r.status_code == 429 or r.status_code >= 500)
        self.agent_key, self.agent_id, self.server = d["agent_key"], d["agent_id"], server_url
        self.enrolled_with = code_fingerprint(code)
        self.save()
        log.info("Đã đăng ký máy với server %s: #%s '%s'", server_url, self.agent_id, d.get("name"))
        return d
