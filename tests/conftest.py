"""Fixture dung chung: server that (werkzeug) chay trong thread voi thu muc tam rieng."""
import sys
import threading

import pytest
from werkzeug.serving import make_server

from shared import config, database

for _s in (sys.stdout, sys.stderr):  # in tieng Viet ra console cp1252 (Git Bash) khong loi
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def _printable(text):
    """Ten file thu co the chua nua ky tu UTF-16 (ten bi cat ngang emoji)."""
    return text.encode("utf-8", "backslashreplace").decode()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport():
    """pytest-xdist khong truyen duoc ky tu do ve tien trinh chinh: ca lan chay sap, khong biet test nao hong."""
    rep = (yield).get_result()
    rep.sections = [(title, _printable(text)) for title, text in rep.sections]
    if rep.failed and _printable(str(rep.longrepr)) != str(rep.longrepr):
        rep.longrepr = _printable(str(rep.longrepr))


def _paths(root):
    """Moi duong dan config mac dinh nam trong repo (CSDL, thu muc lam viec, agent_config.txt) -> duoi root."""
    work = root / "work"
    return {
        "WORK_DIR": work, "BACKUP_TEMP_DIR": work / "backup_temp", "RESTORE_TEMP_DIR": work / "restore_temp",
        "SNAPSHOTS_DIR": work / "snapshots", "LOGS_DIR": work / "logs", "SQL_BACKUP_TEMP": work / "sql",
        "INSTANCE_DIR": root / "instance", "STORAGE_DIR": root / "storage", "DB_PATH": root / "test.db",
        # agent trong test: khong doc / ghi agent_config.txt that cua repo
        "AGENT_CONFIG_FILE": root / "agent_config.txt",
    }


@pytest.fixture(scope="session", autouse=True)
def _session_defaults_outside_repo(tmp_path_factory):
    """Mac dinh cua ca phien test cung o thu muc tam. Luong nen con chay sau khi test xong (vd hang doi gui Telegram)
    doc config luc monkeypatch da tra ve mac dinh: khong duoc tao backup_system.db trong repo hay doc CSDL that cua
    may dev (co the co token Telegram that). Khong tra lai cuoi phien: luong nen van co the chay toi luc thoat."""
    for name, path in _paths(tmp_path_factory.mktemp("session_defaults")).items():
        setattr(config, name, str(path))
    config.AGENT_IDENTITY_FILE = None  # khoa rieng cua agent theo INSTANCE_DIR, khong theo agent_config.txt that


@pytest.fixture()
def env(tmp_path, monkeypatch):
    for name, path in _paths(tmp_path).items():
        monkeypatch.setattr(config, name, str(path))
    monkeypatch.setattr(config, "AGENT_IDENTITY_FILE", None)
    monkeypatch.setattr(config, "SECRET_KEY", "test-secret")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "admin-pass-123")
    # khong dung ma dang ky cua may dev
    monkeypatch.setattr(config, "AGENT_TOKEN", "")
    monkeypatch.delenv("BACKUP_AGENT_TOKEN", raising=False)

    # Khong goi PowerShell trong test (cham + phu thuoc may)
    from agent import system_state
    monkeypatch.setattr(system_state, "capture_system_state",
                        lambda comps=None, **kw: {"platform": "test", "hostname": "test", "components": list(comps or [])})

    from server.server import create_app
    app = create_app()
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    monkeypatch.setattr(config, "SERVER_URL", f"http://127.0.0.1:{srv.port}")

    class Env:
        pass
    e = Env()
    e.app, e.tmp, e.url = app, tmp_path, config.SERVER_URL
    e.admin = database.get_user_by_username("admin")
    yield e
    srv.shutdown()
