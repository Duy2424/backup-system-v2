"""
Danh tinh cua may agent: agent_uid (ngau nhien, sinh 1 lan) + agent_key (server cap khi dang ky).

  Lan dau: agent goi POST /api/agents/enroll bang AGENT_TOKEN (token tai khoan) -> nhan khoa rieng cua may.
  Tu do moi request dung X-Agent-Id + X-Agent-Key; quan tri khoa / go tung may tren app ma khong anh huong may khac.
File danh tinh nam o INSTANCE_DIR\\agent_identity.json, Windows: chi Administrators + SYSTEM doc duoc.
"""
import ctypes
import json
import logging
import os
import platform
import subprocess
import uuid

import requests

from shared import config

log = logging.getLogger("agent.identity")


class EnrollError(RuntimeError):
    pass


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
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            self.agent_uid = d.get("agent_uid")
            self.agent_key = d.get("agent_key")
            self.agent_id = d.get("agent_id")
            self.server = d.get("server_url")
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
                       "server_url": self.server, "hostname": platform.node()}, f, indent=2)
        os.replace(tmp, self.path)
        _restrict(self.path)

    @property
    def enrolled(self):
        return bool(self.agent_key)

    def headers(self):
        """Header xac thuc cho moi request toi server (va proxy kho)."""
        if self.enrolled:
            return {"X-Agent-Id": self.agent_uid, "X-Agent-Key": self.agent_key}
        return {"X-Auth-Token": config.AGENT_TOKEN} if config.AGENT_TOKEN else {}

    def forget_key(self):
        self.agent_key = None
        self.agent_id = None
        self.save()

    def enroll(self, server_url, token, session=None, verify=True):
        """Dang ky may voi server bang token tai khoan. Loi -> EnrollError (thong bao tieng Viet)."""
        if not token:
            raise EnrollError("Chưa có AGENT_TOKEN để đăng ký máy - lấy ở app quản trị: Máy trạm > Thêm máy")
        s = session or requests
        body = {"agent_uid": self.agent_uid, "hostname": config.AGENT_NAME or platform.node(),
                "platform": platform.platform()[:120], "version": config.VERSION, "engine": config.ENGINE,
                "elevated": is_elevated(), "os": os_name()}
        try:
            r = s.post(f"{server_url.rstrip('/')}/api/agents/enroll", json=body, timeout=20, verify=verify,
                       headers={"X-Auth-Token": token})
        except requests.RequestException as e:
            raise EnrollError(f"Không kết nối được server {server_url}: {e.__class__.__name__}") from None
        try:
            d = r.json()
        except ValueError:
            d = {}
        if r.status_code != 201:
            raise EnrollError(d.get("message") or f"Server trả {r.status_code}")
        self.agent_key, self.agent_id, self.server = d["agent_key"], d["agent_id"], server_url
        self.save()
        log.info("Đã đăng ký máy với server %s: #%s '%s'", server_url, self.agent_id, d.get("name"))
        return d
