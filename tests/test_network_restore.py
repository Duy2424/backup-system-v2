"""Ap lai route, SMB share, portproxy = dua ve dung ban sao luu: them muc thieu, go muc co tren may ma ban sao luu
khong co. Test KHONG chay lenh that: winexec.capture() chi ghi lai lenh, subprocess bi chan."""
import subprocess

import pytest

from agent import network_advanced as na, system_state, winexec

ROUTE_CU = {"destination": "10.50.0.0", "mask": "255.255.0.0", "gateway": "10.0.0.1", "metric": "1", "persistent": True}
ROUTE_DOI = {"destination": "10.123.0.0", "mask": "255.255.0.0", "gateway": "192.168.10.1", "metric": "1",
             "persistent": True}
ROUTE_MAC_DINH = {"destination": "0.0.0.0", "mask": "0.0.0.0", "gateway": "192.168.10.1", "metric": "Default",
                  "persistent": True}
PP_CU = {"listen_address": "0.0.0.0", "listen_port": "8443", "connect_address": "127.0.0.1", "connect_port": "8080"}
PP_DOI = {"listen_address": "0.0.0.0", "listen_port": "9090", "connect_address": "127.0.0.1", "connect_port": "8080"}


@pytest.fixture(autouse=True)
def no_real_commands(monkeypatch):
    def boom(*a, **k):
        raise AssertionError(f"Lenh that bi goi trong test: {a}")
    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(na, "IS_WINDOWS", True)


def restore(monkeypatch, backup_na, current_na):
    seen = []

    def fake_capture(components=None, firewall_rule_limit=100):
        seen.append((components, firewall_rule_limit))
        return {"network_advanced": current_na}
    monkeypatch.setattr(system_state, "capture_system_state", fake_capture)
    with winexec.capture() as cmds:
        system_state.restore_system_state({"network_advanced": backup_na})
    return [c for _, c in cmds], seen


def test_extra_route_share_portproxy_removed_before_backup_items_added(monkeypatch, tmp_path):
    backup = {"routing_table": [ROUTE_CU], "port_proxy": [PP_CU],
              "network_shares": [{"name": "DuLieu", "path": str(tmp_path), "description": ""}]}
    current = {"routing_table": [ROUTE_CU, ROUTE_DOI, ROUTE_MAC_DINH], "port_proxy": [PP_CU, PP_DOI],
               "network_shares": [{"name": "dulieu", "path": str(tmp_path)}, {"name": "DoiTestShare", "path": r"C:\D"}]}
    cmds, seen = restore(monkeypatch, backup, current)
    assert seen == [(["route", "shares", "portproxy"], None)]
    assert "route delete 10.123.0.0 mask 255.255.0.0" in cmds
    assert not any(c.startswith(("route delete 0.0.0.0", "route delete 10.50.0.0")) for c in cmds)
    assert 'net share "DoiTestShare" /delete /y' in cmds
    assert not any(c.lower().startswith('net share "dulieu"') for c in cmds)  # ten share khong phan biet hoa thuong
    assert "netsh interface portproxy delete v4tov4 listenaddress=0.0.0.0 listenport=9090" in cmds
    assert not any("delete" in c and "listenport=8443" in c for c in cmds)
    assert cmds.index("route delete 10.123.0.0 mask 255.255.0.0") < cmds.index(
        "route add 10.50.0.0 mask 255.255.0.0 10.0.0.1 metric 1 -p")


def test_backup_without_any_route_removes_route_added_later(monkeypatch):
    """Dung canh demo: ban sao luu khong co route nao, doi_7_route.bat them 1 route -> ap lai thi route do bi go.
    Thanh phan khong co trong ban sao luu (share, portproxy) thi khong doc, khong dong toi."""
    cmds, seen = restore(monkeypatch, {"routing_table": []},
                         {"routing_table": [ROUTE_DOI], "network_shares": [{"name": "X", "path": r"C:\X"}],
                          "port_proxy": [PP_DOI]})
    assert seen == [(["route"], None)]
    assert cmds == ["route delete 10.123.0.0 mask 255.255.0.0"]


def test_nothing_removed_when_current_state_unreadable(monkeypatch):
    """Doc cau hinh hien tai loi (PowerShell hong -> danh sach rong) thi khong go gi, chi them lai."""
    cmds, _ = restore(monkeypatch, {"routing_table": [ROUTE_CU], "network_shares": [], "port_proxy": []}, {})
    assert cmds == ["route add 10.50.0.0 mask 255.255.0.0 10.0.0.1 metric 1 -p"]


def test_unsafe_names_skipped_and_star_listen_address():
    with winexec.capture() as cmds:
        na.remove_extra_shares([], [{"name": 'x" & format c:'}, {"name": "Doi Test"}])
        na.remove_extra_port_proxy([], [{"listen_address": "*", "listen_port": "80"}])
    assert [c for _, c in cmds] == ['net share "Doi Test" /delete /y',
                                    "netsh interface portproxy delete v4tov4 listenport=80"]
