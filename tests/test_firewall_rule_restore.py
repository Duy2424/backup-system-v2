"""Ap lai rule tuong lua: giu du pham vi, khong bao gio tao rule rong hon ban goc.

Test don vi KHONG chay lenh that (netsh bi chan). Test doc that (chi doc, can Windows) o cuoi file.
"""
import json
import os
import subprocess

import pytest

from agent import netplan, network_advanced as na, system_state, winexec

PY = r"C:\Python311\python.exe"


@pytest.fixture()
def no_real_commands(monkeypatch):
    def boom(*a, **k):
        raise AssertionError(f"Lenh that bi goi trong test: {a}")
    monkeypatch.setattr(subprocess, "run", boom)


def rule(name="python.exe", **kw):
    base = {"name": name, "direction": "Inbound", "action": "Allow", "protocol": "TCP", "localport": "Any",
            "remoteport": "Any", "profile": "Public", "enabled": True, "program": PY, "service": "",
            "localip": "Any", "remoteip": "Any", "icmp": "", "interfacetype": "All", "edge": "deferuser",
            "unsupported": "", "fmt": na.FIREWALL_RULE_FORMAT}
    base.update(kw)
    return base


def preview(fn, *args):
    with winexec.capture() as cmds:
        res = fn(*args)
    return [c for _, c in cmds], res


# --- lenh netsh giu du pham vi

def test_program_rule_stays_scoped_to_program():
    """Loi cu: rule 'cho python.exe vao' thanh 'cho moi chuong trinh vao qua TCP'."""
    cmd = na.firewall_add_command(rule())
    assert f'program="{PY}"' in cmd
    assert 'name="python.exe" dir=in action=allow protocol=tcp' in cmd
    assert "profile=public" in cmd and "edge=deferuser" in cmd


def test_every_scope_field_reaches_netsh():
    cmd = na.firewall_add_command(rule(
        "Kho noi bo", direction="Outbound", action="Block", protocol="UDP", localport="80,443",
        remoteport="1000-2000", localip="10.0.0.0/255.0.0.0", remoteip="LocalSubnet,192.168.1.5",
        interfacetype="Wireless", service="Dnscache", profile="Domain, Private", edge="deferuser"))
    for part in ('dir=out', 'action=block', 'protocol=udp', 'localport=80,443', 'remoteport=1000-2000',
                 'localip=10.0.0.0/8', 'remoteip=localsubnet,192.168.1.5', 'interfacetype=wireless',
                 'service="Dnscache"', 'profile=domain,private', f'program="{PY}"'):
        assert part in cmd, part
    assert "edge=" not in cmd  # edge chi co nghia voi rule vao


def test_icmp_and_numeric_protocols():
    assert "protocol=icmpv6:3,any" in na.firewall_add_command(rule(protocol="ICMPv6", icmp="3:*", program="", edge=""))
    assert "protocol=icmpv4:8,0" in na.firewall_add_command(rule(protocol="1", icmp="8:0", program="", edge=""))
    assert na.firewall_add_command(rule(protocol="ICMPv6", icmp="*", program="", edge="")).endswith(
        "protocol=icmpv6 profile=public")
    assert "protocol=41" in na.firewall_add_command(rule(protocol="41", program="", edge=""))
    assert "protocol=" not in na.firewall_add_command(rule(protocol="Any", program="", edge=""))
    with pytest.raises(na.RuleNotRestorable):
        na.firewall_add_command(rule(protocol="ICMPv6", icmp="3:*,4:*"))
    # Get-NetFirewallPortFilter bao LocalPort "RPC" cho rule ICMP: cong vo nghia, khong lam hong rule
    assert "localport" not in na.firewall_add_command(rule(protocol="ICMPv6", icmp="134", localport="RPC",
                                                           program="", edge=""))


def test_env_vars_in_program_expanded_unknown_rejected():
    cmd = na.firewall_add_command(rule(program=r"%SystemRoot%\system32\svchost.exe"))
    assert "%" not in cmd and os.path.expandvars(r"%SystemRoot%\system32\svchost.exe") in cmd
    with pytest.raises(ValueError):
        na.firewall_add_command(rule(program=r"%KHONG_CO_BIEN_NAY_BKS%\x.exe"))


@pytest.mark.parametrize("bad, why", [
    ({"fmt": None}, "bản sao lưu cũ"),
    ({"unsupported": "owner"}, "chủ sở hữu"),
    ({"unsupported": "interfaces,ipsec"}, "IPsec"),
    ({"remoteip": "Intranet"}, "Intranet"),
    ({"localip": "10.0.0.0/255.0.255.0"}, "mặt nạ"),
    ({"remoteport": "RPC"}, "RPC"),
    ({"interfacetype": "Lan,Wireless"}, "loại card"),
    ({"profile": "Khac"}, "profile"),
    ({"edge": "deferapp", "program": ""}, "edge"),
    ({"name": 'x" & calc'}, "khong an toan"),
])
def test_rules_that_cannot_be_rebuilt_exactly_are_refused(bad, why):
    with pytest.raises(ValueError) as e:
        na.firewall_add_command(rule(**bad))
    assert why in str(e.value)


# --- ap lai theo nhom ten

def test_legacy_snapshot_rules_are_skipped_not_widened(no_real_commands):
    old = {k: v for k, v in rule().items() if k in ("name", "direction", "action", "protocol", "localport",
                                                   "remoteport", "profile", "enabled")}
    cmds, res = preview(na.restore_firewall_rules, [old])
    assert cmds == []  # khong xoa rule dang co, khong tao rule rong
    assert res["skipped"] and "bản sao lưu cũ" in res["skipped"][0]


def test_same_name_group_deleted_once_then_all_members_added(no_real_commands):
    grp = [rule("Tailscale-In", program="", edge="", protocol="Any", localip="100.101.102.103/255.255.255.255"),
           rule("Tailscale-In", program="", edge="", protocol="Any", localip="fd7a:115c:a1e0::1234:5678/128")]
    cmds, res = preview(na.restore_firewall_rules, grp)
    assert cmds[0] == 'netsh advfirewall firewall delete rule name="Tailscale-In"'
    assert sum("delete rule" in c for c in cmds) == 1 and len(cmds) == 3
    assert "localip=100.101.102.103/32" in cmds[1] and "localip=fd7a:115c:a1e0::1234:5678/128" in cmds[2]
    assert res["added"] == 2


def test_one_bad_member_skips_whole_group_without_deleting(no_real_commands):
    grp = [rule("App"), rule("App", unsupported="owner"), rule("Khac", program="", edge="")]
    cmds, res = preview(na.restore_firewall_rules, grp)
    assert not any('"App"' in c for c in cmds)
    assert any('name="Khac"' in c for c in cmds)
    assert len(res["skipped"]) == 1 and res["skipped"][0].startswith("App:")


def test_identical_group_on_machine_is_left_alone(no_real_commands):
    grp = [rule(), rule(protocol="UDP")]
    cmds, res = preview(na.restore_firewall_rules, grp, [rule(protocol="UDP"), rule()])
    assert cmds == [] and res["unchanged"] == 2


def test_changed_group_replaced_and_untouched_names_ignored(no_real_commands):
    backup = [rule(), rule("Khac", program="")]
    current = [rule(program=r"C:\khac\python.exe"), rule("Khac", program="")]
    cmds, _ = preview(na.restore_firewall_rules, backup, current)
    assert cmds == ['netsh advfirewall firewall delete rule name="python.exe"', na.firewall_add_command(rule())]


def test_current_rule_that_cannot_be_rebuilt_is_never_deleted(no_real_commands):
    cmds, res = preview(na.restore_firewall_rules, [rule()], [rule(unsupported="owner")])
    assert cmds == [] and "đang có trên máy" in res["skipped"][0]


def test_failed_add_puts_previous_rules_back(monkeypatch):
    calls = []

    def fake_run(cmd, timeout=60):
        calls.append(cmd)
        return ("Loi netsh", 1) if "remoteip=10.9.9.9" in cmd else ("Ok.", 0)
    monkeypatch.setattr(na, "run_cmd", fake_run)
    old = rule(remoteip="192.168.1.0/24")
    res = na.restore_firewall_rules([rule(remoteip="10.9.9.9")], [old])
    delete = 'netsh advfirewall firewall delete rule name="python.exe"'
    assert calls[0] == delete and "remoteip=10.9.9.9" in calls[1]
    assert calls[2:] == [delete, na.firewall_add_command(old)]
    assert res["failed"] == 1 and res["added"] == 0


# --- netplan va khoi phuc ban sao luu dung cung logic

def test_netplan_warns_on_legacy_and_plans_only_changed_groups(no_real_commands):
    legacy = {"name": "Cu", "direction": "Inbound", "action": "Allow", "protocol": "TCP", "localport": "Any",
              "remoteport": "Any", "profile": "Any", "enabled": True}
    same = rule("Giong", program="")
    backup = {"network_advanced": {"firewall_rules": [legacy, same, rule()]}}
    current = {"network_advanced": {"firewall_rules": [same, rule(program=r"C:\khac.exe")]}}
    steps, warns = netplan.build_plan(backup, current, only=["firewall"])
    fw = [s for s in steps if s.kind == "firewall"]
    assert len(fw) == 1 and fw[0].changes == ["python.exe"]
    assert fw[0].commands == ['netsh advfirewall firewall delete rule name="python.exe"', na.firewall_add_command(rule())]
    assert any("Cu:" in w and "bản sao lưu cũ" in w for w in warns)


def test_backup_restore_reads_all_current_rules_and_skips_identical(monkeypatch, no_real_commands):
    seen = {}

    def fake_capture(components=None, firewall_rule_limit=100):
        seen["args"] = (components, firewall_rule_limit)
        return {"network_advanced": {"firewall_rules": [rule()]}}
    monkeypatch.setattr(system_state, "capture_system_state", fake_capture)
    cmds, _ = preview(system_state.restore_system_state, {"network_advanced": {"firewall_rules": [rule()]}})
    assert seen["args"] == (["firewall"], None)  # doc DU rule de khong xoa nham
    assert not any("advfirewall" in c for c in cmds)


def test_capture_maps_powershell_fields():
    r = system_state._firewall_rule({"Name": "python.exe", "Direction": "Inbound", "Action": "Allow",
                                     "Protocol": "TCP", "LocalPort": "Any", "RemotePort": None, "Profile": "Public",
                                     "Program": PY, "Service": "", "LocalIP": None, "RemoteIP": "LocalSubnet",
                                     "Icmp": "", "InterfaceType": "", "Edge": "deferuser", "Unsupported": ""})
    assert r == rule(remoteip="LocalSubnet")


# --- doc that (chi doc tuong lua, khong doi gi)

windows_only = pytest.mark.skipif(not winexec.IS_WINDOWS, reason="can Windows")


@windows_only
def test_real_capture_keeps_scope_and_plans_nothing_against_itself():
    rules = system_state.capture_system_state(["firewall"])["network_advanced"]["firewall_rules"]
    assert rules and all(r["fmt"] == na.FIREWALL_RULE_FORMAT for r in rules)
    names = {r["name"].lower() for r in rules}
    assert len(names) <= 100
    full = system_state.capture_system_state(["firewall"], firewall_rule_limit=None)["network_advanced"]["firewall_rules"]
    for n in names:  # khong cat ngang nhom cung ten
        assert sum(r["name"].lower() == n for r in rules) == sum(r["name"].lower() == n for r in full)
    todo, skipped, unchanged = na.plan_firewall_rules(rules, full)
    assert todo == [] and skipped == [] and unchanged == len(rules)
    todo, _, _ = na.plan_firewall_rules(rules)
    by_name = {}
    for r in rules:
        by_name.setdefault(r["name"].lower(), []).append(r)
    for name, cmds, _ in todo:
        for r, c in zip(by_name[name.lower()], cmds):
            if r["program"]:
                assert 'program="' in c, c
            if r["remoteip"] not in ("Any", ""):
                assert "remoteip=" in c, c
            if r["profile"] not in ("Any", ""):
                assert "profile=" in c, c


@windows_only
def test_real_fallback_capture_without_com_has_same_fields():
    ps = (system_state._PS_CAPTURE.replace("New-Object -ComObject HNetCfg.FwPolicy2 -ErrorAction Stop", "throw 'x'")
          .replace("__WANT__", "'firewall'").replace("__FWLIMIT__", "15"))
    out, rc = winexec.run_ps(ps, timeout=300)
    assert rc == 0, out[-500:]
    rules = [system_state._firewall_rule(r) for r in json.loads(out)["firewall_rules"]]
    assert rules
    assert {"program", "remoteip", "localip", "service", "edge", "unsupported"} <= set(rules[0])
    assert not any("unknown" in r["unsupported"] for r in rules)  # doc du bo loc
    na.plan_firewall_rules(rules)  # khong nem loi
