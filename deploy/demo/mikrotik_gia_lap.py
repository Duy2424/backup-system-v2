"""
Router MikroTik GIA LAP - may chu SSH + SFTP that (paramiko) tra loi cac lenh RouterOS ma agent dung.
Dung de chay test va DEMO khi khong co router/CHR that.

  python deploy\\demo\\mikrotik_gia_lap.py --port 2222 --user admin --password admin123
  -> tren web: Mang > Router MikroTik > Them thiet bi: 127.0.0.1, cong 2222, admin / admin123

Ho tro: /system resource print, /system identity print, /export [show-sensitive] terse,
/system backup save|load, /import file-name=..., /file remove, SFTP doc/ghi file.
--ros6 : gia lap RouterOS 6 (khong co show-sensitive -> agent phai tu lui ve /export terse).
Cau hinh giu trong RAM (tat la mat).
"""
import argparse
import os
import re
import socket
import threading
import time
from datetime import datetime

import paramiko

DEFAULT_CONFIG = """/interface bridge
add name=bridge-lan
/interface ethernet
set [ find default-name=ether1 ] comment=WAN
/ip pool
add name=dhcp-lan ranges=192.168.88.10-192.168.88.254
/ip dhcp-server
add address-pool=dhcp-lan interface=bridge-lan name=dhcp1
/ip address
add address=192.168.88.1/24 interface=bridge-lan network=192.168.88.0
/ip dhcp-client
add interface=ether1
/ip firewall nat
add action=masquerade chain=srcnat out-interface=ether1
/ip route
add dst-address=10.10.0.0/16 gateway=192.168.88.254
/system identity
set name=R1-HUTECH
/user
add group=full name=backup password=Bk@2026"""


class FakeRouter:
    def __init__(self, identity="R1-HUTECH", version="7.14.2 (stable)", config=DEFAULT_CONFIG, ros6=False):
        self.identity, self.version, self.ros6 = identity, ("6.49.10 (long-term)" if ros6 else version), ros6
        self.config = config
        self.files = {}
        self.log = []                      # cac lenh da nhan (de test kiem tra)
        self.reboots = 0
        self.lock = threading.Lock()

    def _sync_identity(self):
        found = re.search(r"/system identity\s*\n\s*set name=(\S+)", self.config)
        if found:
            self.identity = found.group(1)

    def _export(self, sensitive):
        lines = self.config.splitlines()
        if not sensitive:
            lines = [re.sub(r"password=\S+", "", l).rstrip() for l in lines]
        head = f"# {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} by RouterOS {self.version.split()[0]}\n# software id = DEMO-0000\n#\n"
        return head + "\n".join(lines) + "\n"

    def handle(self, cmd, read_stdin):
        with self.lock:
            self.log.append(cmd)
            c = cmd.strip()
            if c == "/system resource print":
                return (f"                   uptime: 3d4h12m\n                  version: {self.version}\n"
                        "               board-name: CHR\n        architecture-name: x86_64\n")
            if c == "/system identity print":
                return f"  name: {self.identity}\n"
            if c == "/export show-sensitive terse":
                if self.ros6:
                    return "expected end of command (line 1 column 9)\n"
                return self._export(True)
            if c in ("/export terse", "/export"):
                return self._export(not self.ros6)
            m = re.fullmatch(r"/system backup save name=(\S+) dont-encrypt=yes", c)
            if m:
                self.files[m.group(1) + ".backup"] = b"MTBKDEMO\n" + self.config.encode()
                return "Configuration backup saved\n"
            m = re.fullmatch(r'/file remove "?([^"]+)"?', c)
            if m:
                self.files.pop(m.group(1), None)
                return ""
            m = re.fullmatch(r"/import file-name=(\S+)(?: verbose=yes)?", c)
            if m:
                data = self.files.get(m.group(1))
                if data is None:
                    return "failure: no such file\n"
                body = [l for l in data.decode().splitlines() if l.strip() and not l.startswith("#")]
                self.config = "\n".join(body)
                self._sync_identity()
                return "\nScript file loaded and executed successfully\n"
            m = re.fullmatch(r'/system backup load name=(\S+) password=""', c)
            if m:
                data = self.files.get(m.group(1))
                if not data or not data.startswith(b"MTBKDEMO\n"):
                    return "failure: file is not a backup\n"
                ans = read_stdin()
                if not ans.lower().startswith("y"):
                    return "Restore and reboot? [y/N]: \naborted\n"
                self.config = data[len(b"MTBKDEMO\n"):].decode()
                self._sync_identity()
                self.reboots += 1
                return "Restore and reboot? [y/N]: \nconfiguration restored, rebooting...\n"
            return f"bad command name {c.split()[0] if c else ''} (line 1 column 1)\n"


# ------------------------------------------------------------------ SFTP trong RAM

class _Handle(paramiko.SFTPHandle):
    def __init__(self, router, name, flags, data):
        super().__init__(flags)
        self.router, self.name, self.buf = router, name, bytearray(data)
        self.writing = bool(flags & (os.O_WRONLY | os.O_RDWR))

    def read(self, offset, length):
        return bytes(self.buf[offset:offset + length])

    def write(self, offset, data):
        if len(self.buf) < offset:
            self.buf.extend(b"\0" * (offset - len(self.buf)))
        self.buf[offset:offset + len(data)] = data
        return paramiko.SFTP_OK

    def stat(self):
        a = paramiko.SFTPAttributes()
        a.st_size, a.st_mode = len(self.buf), 0o100644
        return a

    def close(self):
        if self.writing:
            with self.router.lock:
                self.router.files[self.name] = bytes(self.buf)
        super().close()


class _Sftp(paramiko.SFTPServerInterface):
    def __init__(self, server, *a, **kw):
        super().__init__(server, *a, **kw)
        self.router = server.router

    @staticmethod
    def _name(path):
        return path.replace("\\", "/").lstrip("/")

    def _attr(self, name):
        data = self.router.files.get(name)
        if data is None:
            return paramiko.SFTP_NO_SUCH_FILE
        a = paramiko.SFTPAttributes()
        a.filename, a.st_size, a.st_mode, a.st_mtime = name, len(data), 0o100644, int(time.time())
        return a

    def open(self, path, flags, attr):
        name = self._name(path)
        if flags & (os.O_WRONLY | os.O_RDWR):
            return _Handle(self.router, name, flags, b"" if flags & os.O_TRUNC else self.router.files.get(name, b""))
        if name not in self.router.files:
            return paramiko.SFTP_NO_SUCH_FILE
        return _Handle(self.router, name, flags, self.router.files[name])

    def stat(self, path):
        return self._attr(self._name(path))

    lstat = stat

    def remove(self, path):
        return paramiko.SFTP_OK if self.router.files.pop(self._name(path), None) is not None else paramiko.SFTP_NO_SUCH_FILE

    def list_folder(self, path):
        return [self._attr(n) for n in sorted(self.router.files)]

    def canonicalize(self, path):
        return "/" + self._name(path)


# ------------------------------------------------------------------ SSH

class _Server(paramiko.ServerInterface):
    def __init__(self, router, user, password):
        self.router, self.user, self.password = router, user, password

    def get_allowed_auths(self, username):
        return "password"

    def check_auth_password(self, username, password):
        ok = username == self.user and password == self.password
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_exec_request(self, channel, command):
        cmd = command.decode("utf-8", errors="replace") if isinstance(command, bytes) else command

        def run():
            def read_stdin():
                channel.settimeout(5)
                try:
                    return channel.recv(64).decode(errors="replace")
                except socket.timeout:
                    return ""
            time.sleep(0.05)                # de paramiko gui xong "exec OK" truoc khi tra du lieu / dong kenh
            try:
                out = self.router.handle(cmd, read_stdin)
                channel.sendall(out.replace("\n", "\r\n").encode())
                channel.send_exit_status(0)
            finally:
                channel.close()
        threading.Thread(target=run, daemon=True).start()
        return True


class FakeMikroTikServer:
    """Chay nen tren 127.0.0.1:<port> (port=0 -> tu chon). Dung trong test: with FakeMikroTikServer() as s: s.port"""

    def __init__(self, host="127.0.0.1", port=0, user="admin", password="admin123", router=None, key=None):
        self.router = router or FakeRouter()
        self.user, self.password = user, password
        self.key = key or paramiko.RSAKey.generate(2048)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, port))
        self.sock.listen(8)
        self.host, self.port = host, self.sock.getsockname()[1]
        self._stop = False
        self._transports = []

    def _serve(self, conn):
        t = paramiko.Transport(conn)
        self._transports.append(t)
        t.add_server_key(self.key)
        t.set_subsystem_handler("sftp", paramiko.SFTPServer, _Sftp)
        try:
            t.start_server(server=_Server(self.router, self.user, self.password))
        except (paramiko.SSHException, EOFError, OSError):
            return
        chans = []          # giu tham chieu: Channel bi thu gom rac se tu dong dong
        while t.is_active() and not self._stop:
            ch = t.accept(1)
            if ch is not None:
                chans = [c for c in chans if not c.closed] + [ch]

    def _loop(self):
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="fake-mikrotik").start()
        return self

    def stop(self):
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass
        for t in self._transports:
            t.close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Router MikroTik giả lập (SSH + SFTP) cho demo")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2222)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="admin123")
    ap.add_argument("--ros6", action="store_true", help="giả lập RouterOS 6")
    a = ap.parse_args(argv)
    srv = FakeMikroTikServer(a.host, a.port, a.user, a.password, FakeRouter(ros6=a.ros6)).start()
    print(f"Router MikroTik giả lập đang nghe {srv.host}:{srv.port} - đăng nhập {a.user} / {a.password}")
    print("Ctrl+C để dừng.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.stop()


if __name__ == "__main__":
    main()
