"""
Danh tinh cua may agent: agent_uid (ngau nhien, sinh 1 lan) + agent_key (server cap khi dang ky).

  Lan dau: agent goi POST /api/agents/enroll bang MA DANG KY (dong AGENT_TOKEN trong agent_config.txt - tao o app quan
  tri: May tram > Them may; dung 1 lan, co han) -> nhan khoa rieng cua may, roi tu xoa ma khoi agent_config.txt.
  Tu do moi request dung X-Agent-Id + X-Agent-Key. May tram khong bao gio giu token tai khoan.
  Go may tren app = khoa het hieu luc; agent KHONG tu dang ky lai bang ma cu (identity nho dau van tay ma da dung) -
  muon them lai may can ma dang ky moi.
File danh tinh nam o INSTANCE_DIR\\agent_identity.json, Windows: chi Administrators + SYSTEM doc duoc.
"""
import ctypes
import hashlib
import json
import logging
import os
import platform
import re
import subprocess
import uuid

import requests

from shared import config

log = logging.getLogger("agent.identity")
ENV_CODE = "BACKUP_AGENT_TOKEN"
# dong AGENT_TOKEN=... (khong dong # comment). BOM (Notepad luu "UTF-8 with BOM") chi o dau file: giu trong nhom 1
_CODE_LINE = re.compile(rb"^((?:\xef\xbb\xbf)?[ \t]*AGENT_TOKEN[ \t]*=)[^\r\n]*", re.MULTILINE | re.IGNORECASE)


class EnrollError(RuntimeError):
    """retry=True: loi tam thoi (mat mang, server ban / loi) - thu lai cung ma. False: ma bi tu choi."""

    def __init__(self, message, retry=False):
        super().__init__(message)
        self.retry = retry


def code_fingerprint(code):
    """Dau van tay cua ma dang ky (khong luu ma): nho ma da dung de khong bao gio dang ky lai bang ma do."""
    return hashlib.sha256(str(code).strip().encode("utf-8")).hexdigest()[:16]


def current_enroll_code():
    """Ma dang ky hien tai: bien moi truong BACKUP_AGENT_TOKEN > agent_config.txt (doc lai moi lan - quan tri dan ma
    moi vao la dung duoc, khong can khoi dong lai agent) > gia tri luc khoi dong."""
    env = os.environ.get(ENV_CODE, "").strip()
    if env:
        return env
    return config.read_agent_config().get("AGENT_TOKEN", "").strip() or str(config.AGENT_TOKEN or "").strip()


def scrub_enroll_code(identity):
    """Luc khoi dong: xoa khoi agent_config.txt cac gia tri AGENT_TOKEN se khong bao gio dung nua - token tai khoan cua
    ban cu (khong phai ma dk_...) va ma da dung de dang ky chinh may nay. Ma dk_ khac (quan tri vua dan de dang ky lai
    may da bi go) thi giu nguyen."""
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
    """Dang ky xong: xoa ma khoi agent_config.txt. Ghi de TAI CHO (khong tao file moi) de giu nguyen quyen NTFS cua
    file (chi SYSTEM + Administrators); chi doi dong AGENT_TOKEN, moi dong khac giu nguyen tung byte."""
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


def identity_path():
    return config.AGENT_IDENTITY_FILE or os.path.join(config.INSTANCE_DIR, "agent_identity.json")


def is_elevated():
    if not config.IS_WINDOWS:
        return hasattr(os, "geteuid") and os.geteuid() == 0
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def os_name():
    try:
        return f"{platform.system()} {platform.release()} ({platform.version()})"[:120]
    except Exception:  # noqa: BLE001
        return platform.platform()[:120]


def _current_sid():
    """SID cua tai khoan dang chay agent (vd khi chay tay khong nang quyen). Khong lay duoc -> None."""
    try:
        out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        sid = out.strip().rsplit(",", 1)[-1].strip().strip('"')
        return sid if sid.startswith("S-1-") else None
    except (OSError, subprocess.SubprocessError):
        return None


def _restrict(path):
    """Chi Administrators + SYSTEM (+ chinh tai khoan dang chay, neu khong nang quyen) doc duoc file khoa.
    Admin chay khong nang quyen (UAC) thi nhom Administrators chi o dang deny-only -> phai cap rieng cho
    tai khoan do, neu khong agent ghi duoc nhung doc lai khong duoc. Loi -> bo qua (van chay)."""
    if not config.IS_WINDOWS:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return
    grants = ["*S-1-5-32-544:F", "*S-1-5-18:F"]
    if not is_elevated():
        sid = _current_sid()
        if sid and sid != "S-1-5-18":
            grants.append(f"*{sid}:F")
    try:
        subprocess.run(["icacls", path, "/inheritance:r", "/grant:r", *grants],
                       capture_output=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        pass


class Identity:
    def __init__(self, path=None):
        self.path = path or identity_path()
        self.agent_uid = None
        self.agent_key = None
        self.agent_id = None
        self.server = None
        self.enrolled_with = None  # dau van tay ma dang ky da dung (khong luu ma): khong bao gio dang ky lai bang ma do
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            self.agent_uid = d.get("agent_uid")
            self.agent_key = d.get("agent_key")
            self.agent_id = d.get("agent_id")
            self.server = d.get("server_url")
            self.enrolled_with = d.get("enrolled_with")
        except FileNotFoundError:
            pass
        except PermissionError:
            # KHONG tu sinh danh tinh moi: se thanh 1 may "ma" tren server va mat lien ket voi lich su sao luu
            raise EnrollError(f"Không đọc được {self.path} - chạy agent bằng tài khoản SYSTEM/Administrator "
                              f"(cài dịch vụ bằng deploy\\agent\\cai_dat_agent.ps1)") from None
        except (OSError, ValueError) as e:
            log.warning("File danh tính hỏng (%s) - tạo danh tính mới, máy sẽ đăng ký lại", e)
        if not self.agent_uid:
            self.agent_uid = str(uuid.uuid4())
            self.save()

    def save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"agent_uid": self.agent_uid, "agent_key": self.agent_key, "agent_id": self.agent_id,
                       "server_url": self.server, "enrolled_with": self.enrolled_with, "hostname": platform.node()},
                      f, indent=2)
        os.replace(tmp, self.path)
        _restrict(self.path)

    @property
    def enrolled(self):
        return bool(self.agent_key)

    def headers(self):
        """Header xac thuc cho moi request toi server (va proxy kho). Chua dang ky: khong co gi."""
        if self.enrolled:
            return {"X-Agent-Id": self.agent_uid, "X-Agent-Key": self.agent_key}
        return {}

    def forget_key(self):
        self.agent_key = None
        self.agent_id = None
        self.save()

    def enroll(self, server_url, code, session=None, verify=True):
        """Dang ky may voi server bang ma dang ky. Loi -> EnrollError (thong bao tieng Viet; .retry=True: loi tam
        thoi - mat mang, server ban/loi - thu lai cung ma duoc)."""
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
            raise EnrollError(f"Không kết nối được server {server_url}: {e.__class__.__name__}", retry=True) from None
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
