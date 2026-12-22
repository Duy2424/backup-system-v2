"""Ket noi SSH toi router MikroTik: ban .backup phai tai ve DU, ket noi hong phai duoc dong."""
import base64
import io
import threading
import time

import paramiko
import pytest

from agent import mikrotik
from tests.fake_mikrotik import FakeMikroTikServer, FakeRouter


class SlowDisk(FakeRouter):
    """Router ghi file .backup cham (flash cu): file lon dan trong vai giay."""
    FULL = b"MTBKDEMO\n" + bytes(range(256)) * 400

    def handle(self, cmd, read_stdin):
        out = super().handle(cmd, read_stdin)
        if cmd.startswith("/system backup save"):
            name = next(n for n in self.files if n.endswith(".backup"))
            self.files[name] = b""

            def grow():
                for i in range(1, 9):
                    time.sleep(0.15)
                    if name in self.files:
                        self.files[name] = self.FULL[:len(self.FULL) * i // 8]
            threading.Thread(target=grow, daemon=True).start()
        return out


def test_backup_file_still_being_written_is_not_truncated():
    router = SlowDisk()
    with FakeMikroTikServer(router=router) as fake:
        r = mikrotik.backup({"host": fake.host, "port": fake.port, "username": "admin", "password": "admin123"})
        got = base64.b64decode(r["binary_b64"])
    assert len(got) == len(SlowDisk.FULL) and got == SlowDisk.FULL
    assert not [n for n in router.files if n.endswith(".backup")]  # khong de lai file tren router


def _ssh_threads():
    return [t for t in threading.enumerate() if isinstance(t, paramiko.Transport) and not t.server_mode and t.is_alive()]


@pytest.mark.parametrize("bad", [{"password": "sai"}, {"host_key": "SHA256:khac"}])
def test_failed_connection_is_closed(bad):
    """Sai mat khau / khoa SSH doi: ket noi TCP toi router phai duoc dong ngay (router chi cho vai phien SSH)."""
    with FakeMikroTikServer() as fake:
        keep = []
        for _ in range(3):
            with pytest.raises(mikrotik.RouterError) as e:
                mikrotik.MikroTik(**{"host": fake.host, "port": fake.port, "username": "admin", "password": "admin123",
                                     **bad}).connect()
            keep.append(e)  # giu traceback: bo thu gom rac khong dong ho
        end = time.monotonic() + 3
        while _ssh_threads() and time.monotonic() < end:
            time.sleep(0.05)
        assert not _ssh_threads()


def test_import_script_error_is_reported_and_file_removed():
    router = FakeRouter()
    with FakeMikroTikServer(router=router) as fake:
        with mikrotik.MikroTik(fake.host, "admin", "admin123", fake.port) as r:
            out = r.import_rsc("/ip dns\nset servers=8.8.8.8\n")
            assert "successfully" in out and mikrotik.RESTORE_RSC not in router.files
            buf = io.BytesIO()
            with pytest.raises(OSError):
                r._sftp().getfo("khong_co.backup", buf)
