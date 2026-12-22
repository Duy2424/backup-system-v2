"""
Sao luu va khoi phuc cau hinh router MikroTik qua SSH.

Moi lan lay hai ban: .rsc (/export, doc va so sanh duoc) va .backup (/system backup save, tai ve qua SFTP). Lan dau luu
van tay khoa SSH cua router, lan sau khoa doi thi tu choi ket noi.

Chay tay: python -m agent.mikrotik 192.168.88.1 admin --password ... --out cau_hinh.rsc
"""
import base64
import hashlib
import io
import logging
import re
import socket
import time
from datetime import datetime

log = logging.getLogger("agent.mikrotik")

RESTORE_RSC = "bks-restore.rsc"
RESTORE_BIN = "bks-restore.backup"
_BAD_SYNTAX = ("expected end of command", "syntax error", "bad command name")
_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class RouterError(RuntimeError):
    pass


def fingerprint(key):
    """Van tay SHA-256 kieu OpenSSH: SHA256:base64, bo dau = o cuoi."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


def parse_kv(text):
    """Doc dau ra print cua RouterOS: '  version: 7.14.2 (stable)' thanh {'version': '7.14.2 (stable)'}."""
    out = {}
    for line in (text or "").splitlines():
        k, sep, v = line.strip().partition(":")
        if sep and k and " " not in k.strip():
            out[k.strip()] = v.strip()
    return out


def strip_export_header(text):
    """Bo dong dau '# <ngay gio> by RouterOS ...' truoc khi so sanh, vi lan nao no cung doi."""
    lines = (text or "").splitlines()
    return "\n".join(l for l in lines if not re.match(r"^#\s*\S+.*by RouterOS", l))


class MikroTik:
    def __init__(self, host, username, password="", port=22, host_key=None, timeout=15):
        self.host, self.port, self.username, self.password = host, int(port or 22), username, password or ""
        self.expected_key, self.timeout = host_key or None, timeout
        self.client = None
        self.host_key = None

    # --- ket noi
    def connect(self):
        try:
            import paramiko
        except ImportError:
            raise RouterError("Thiếu thư viện paramiko trên máy agent: chạy install.bat (hoặc pip install paramiko)") from None

        class _Remember(paramiko.MissingHostKeyPolicy):
            def missing_host_key(self, client, hostname, key):
                pass  # tu kiem tra van tay ben duoi

        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(_Remember())
        try:
            c.connect(self.host, port=self.port, username=self.username, password=self.password,
                      timeout=self.timeout, banner_timeout=self.timeout, auth_timeout=self.timeout,
                      look_for_keys=False, allow_agent=False)
            self.host_key = fingerprint(c.get_transport().get_remote_server_key())
            if self.expected_key and self.host_key != self.expected_key:
                raise RouterError(f"Khoá SSH của router đã thay đổi ({self.host_key}, đã lưu {self.expected_key}). "
                                  "Nếu bạn vừa cài lại router, xoá rồi thêm lại thiết bị trong app quản trị.")
        except Exception as e:
            c.close()  # router chi cho vai phien SSH cung luc, dung de ket noi hong chiem cho
            if isinstance(e, paramiko.AuthenticationException):
                raise RouterError("Sai tên đăng nhập hoặc mật khẩu router") from None
            if isinstance(e, TimeoutError):
                raise RouterError(f"Hết thời gian chờ kết nối {self.host}:{self.port}") from None
            if isinstance(e, (OSError, paramiko.SSHException)):
                raise RouterError(f"Không kết nối được {self.host}:{self.port}: {e}") from None
            raise
        self.client = c
        return self

    def close(self):
        if self.client:
            self.client.close()
            self.client = None

    def __enter__(self):
        return self.connect()

    def __exit__(self, *exc):
        self.close()

    # --- lenh
    def run(self, cmd, stdin_data=None, timeout=120):
        log.info("router %s> %s", self.host, cmd)
        stdin, stdout, stderr = self.client.exec_command(cmd, timeout=timeout)
        if stdin_data:
            stdin.write(stdin_data)
            stdin.flush()
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        return out.replace("\r\n", "\n"), err.replace("\r\n", "\n")

    def info(self):
        res = parse_kv(self.run("/system resource print")[0])
        ident = parse_kv(self.run("/system identity print")[0])
        return {"identity": ident.get("name", ""), "version": res.get("version", ""),
                "board": res.get("board-name", ""), "architecture": res.get("architecture-name", ""),
                "uptime": res.get("uptime", ""), "host_key": self.host_key}

    def export(self):
        out, err = self.run("/export show-sensitive terse")
        if any(s in (out + err).lower() for s in _BAD_SYNTAX):  # RouterOS 6 khong co show-sensitive
            out, err = self.run("/export terse")
        if not out.strip() or any(s in out.lower() for s in _BAD_SYNTAX):
            raise RouterError(f"Router không trả về cấu hình: {(err or out).strip()[:200]}")
        return out

    def _sftp(self):
        return self.client.open_sftp()

    def _remove(self, name):
        """Xoa file tam tren router, trong do co mat khau va khoa. Mat ket noi giua chung thi thoi, giu loi goc."""
        try:
            self.run(f'/file remove "{name}"')
        except Exception as e:  # noqa: BLE001
            log.warning("Không xoá được %s trên router: %s", name, e)

    def binary_backup(self):
        name = f"bks-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        out, err = self.run(f"/system backup save name={name} dont-encrypt=yes")
        if "fail" in (out + err).lower():
            raise RouterError(f"Router không tạo được bản .backup: {(out + err).strip()[:200]}")
        name += ".backup"
        data, size, sftp = b"", -1, self._sftp()
        try:
            for _ in range(40):  # router ghi file cham: cho kich thuoc dung yen, toi da ~20 giay
                time.sleep(0.5)
                try:
                    last, size = size, sftp.stat(name).st_size
                    if not size or size != last:
                        continue
                    buf = io.BytesIO()
                    sftp.getfo(name, buf)
                    if buf.tell() == sftp.stat(name).st_size:
                        data = buf.getvalue()
                        break
                except OSError:  # chua co file, hoac file dai them giua luc tai
                    continue
        finally:
            sftp.close()
            self._remove(name)
        if not data:
            raise RouterError("Không tải được file .backup từ router qua SFTP (bật dịch vụ SSH/SFTP chưa?)")
        return data

    def upload(self, name, data):
        if not _NAME_RE.match(name):
            raise RouterError(f"Tên file không hợp lệ: {name}")
        sftp = self._sftp()
        try:
            sftp.putfo(io.BytesIO(data), name)
        finally:
            sftp.close()

    def import_rsc(self, text):
        """Nhap script .rsc vao cau hinh hien tai (gop, khong xoa cau hinh cu). Tra ve dau ra cua router."""
        self.upload(RESTORE_RSC, text.encode("utf-8"))
        try:
            out, err = self.run(f"/import file-name={RESTORE_RSC} verbose=yes", timeout=300)
        finally:
            self._remove(RESTORE_RSC)
        return (out + err).strip()

    def load_backup(self, data):
        """Nap ban .backup. Router hoi xac nhan roi khoi dong lai, mat ket noi luc nay la binh thuong."""
        self.upload(RESTORE_BIN, data)
        try:
            out, err = self.run(f'/system backup load name={RESTORE_BIN} password=""', stdin_data="y\n", timeout=30)
            return (out + err).strip() or "Router đang khởi động lại để nạp bản sao lưu"
        except (OSError, EOFError, socket.timeout) as e:
            return f"Router đang khởi động lại ({e.__class__.__name__})"


# --- tien ich cho agent

def backup(conn_params, want_binary=True, progress=None):
    """Ket noi, lay info va ban .rsc, kem .backup neu can. Tra ve dict cho server, phan nhi phan o dang base64."""
    def p(pct, msg):
        if progress:
            progress(pct, msg)
    with MikroTik(**conn_params) as r:
        p(15, "Đã kết nối router, đọc thông tin…")
        info = r.info()
        p(35, f"Router {info['identity']} (RouterOS {info['version']}): đang xuất cấu hình…")
        rsc = r.export()
        binary = b""
        if want_binary:
            p(65, "Đang tạo bản .backup và tải về qua SFTP…")
            binary = r.binary_backup()
    return {"info": info, "rsc": rsc, "binary_b64": base64.b64encode(binary).decode() if binary else "",
            "rsc_sha256": hashlib.sha256(rsc.encode()).hexdigest(),
            "binary_sha256": hashlib.sha256(binary).hexdigest() if binary else ""}


def main(argv=None):
    import argparse
    import getpass
    ap = argparse.ArgumentParser(prog="python -m agent.mikrotik", description="Xuất cấu hình MikroTik qua SSH")
    ap.add_argument("host")
    ap.add_argument("username")
    ap.add_argument("--port", type=int, default=22)
    ap.add_argument("--password")
    ap.add_argument("--out", help="ghi .rsc ra file này")
    ap.add_argument("--binary", help="ghi thêm .backup ra file này")
    a = ap.parse_args(argv)
    pw = a.password if a.password is not None else getpass.getpass("Mật khẩu router: ")
    res = backup({"host": a.host, "port": a.port, "username": a.username, "password": pw}, want_binary=bool(a.binary))
    print(res["info"])
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(res["rsc"])
    else:
        print(res["rsc"])
    if a.binary:
        with open(a.binary, "wb") as f:
            f.write(base64.b64decode(res["binary_b64"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
