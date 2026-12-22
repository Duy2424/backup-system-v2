"""Ap lai route, SMB share, portproxy = dua ve dung ban sao luu: them muc thieu, go muc co tren may ma ban sao luu
khong co. Test KHONG chay lenh that: winexec.capture() chi ghi lai lenh, subprocess bi chan."""
import ctypes
import os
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


@pytest.mark.parametrize("value", ['a"b', "a&b", "a|b", "a>b", "a%b", "a\nb", "Ethernet0\n", "Ethernet0\r"])
def test_safe_arg_refuses_characters_that_change_the_command(value):
    with pytest.raises(ValueError):
        winexec.safe_arg(value)


def test_unsafe_names_skipped_and_star_listen_address():
    with winexec.capture() as cmds:
        na.remove_extra_shares([], [{"name": 'x" & format c:'}, {"name": "Doi Test"}])
        na.remove_extra_port_proxy([], [{"listen_address": "*", "listen_port": "80"}])
    assert [c for _, c in cmds] == ['net share "Doi Test" /delete /y',
                                    "netsh interface portproxy delete v4tov4 listenport=80"]


def argv_of(cmd):
    """Chuong trinh Windows nhan duoc tham so gi tu dong lenh nay (cung cach tach nhu C runtime)."""
    n = ctypes.c_int()
    split = ctypes.windll.shell32.CommandLineToArgvW
    split.restype = ctypes.POINTER(ctypes.c_wchar_p)
    out = split(cmd, ctypes.byref(n))
    return [out[i] for i in range(n.value)]


@pytest.mark.skipif(os.name != "nt", reason="net share chi co tren Windows")
def test_share_names_with_spaces_and_drive_roots(monkeypatch, tmp_path):
    """Ten share co dau cach va share ca o dia ("D:\\"): truoc day khong co dau nhay -> "net share Du /delete" xoa NHAM
    share ten khac, va dau \\ cuoi nuot mat dau nhay dong."""
    monkeypatch.setattr(na.os.path, "exists", lambda p: True)
    with winexec.capture() as cmds:
        na.restore_network_shares([{"name": "Du Lieu", "path": str(tmp_path), "description": "Kế toán 2024"},
                                   {"name": "OD", "path": "D:\\", "description": "ca o"}])
    argv = [argv_of(c) for _, c in cmds]
    assert ["net", "share", f"Du Lieu={tmp_path}", "/remark:Kế toán 2024"] in argv
    assert ["net", "share", "OD=D:\\", "/remark:ca o"] in argv
    assert all(a[2] in ("Du Lieu", "OD") for a in argv if "/delete" in a), argv


def test_identical_share_is_left_alone(monkeypatch, tmp_path):
    """Share da dung nhu ban sao luu: khong xoa roi tao lai (tao lai lam mat quyen truy cap da dat cho share)."""
    same = {"name": "DuLieu", "path": str(tmp_path), "description": "x"}
    cur = {"network_shares": [dict(same, name="dulieu", path=str(tmp_path).upper() + "\\")]}
    cmds, _ = restore(monkeypatch, {"network_shares": [same]}, cur)
    assert not any("/delete" in c or "=" in c for c in cmds), cmds
    # chi khac mo ta: doi mo ta, van khong xoa share
    cur["network_shares"][0]["description"] = "cu"
    cmds, _ = restore(monkeypatch, {"network_shares": [same]}, cur)
    assert len(cmds) == 1 and "/remark:" in cmds[0] and "/delete" not in cmds[0], cmds


def test_route_with_automatic_metric():
    """`route print` ghi metric tu dong la chu ("Default"): "metric Default" lam lenh route add bao loi, mat route."""
    with winexec.capture() as cmds:
        na.restore_routing_table([dict(ROUTE_CU, metric=m) for m in ("Default", "Mặc định", None, "7")])
    base = "route add 10.50.0.0 mask 255.255.0.0 10.0.0.1"
    assert [c for _, c in cmds] == [f"{base} -p", f"{base} -p", f"{base} -p", f"{base} metric 7 -p"]
