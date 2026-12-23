"""
Ap cau hinh mang da sao luu len may khac, noi ten card va MAC co the khong con nhu cu.

  python -m agent.netplan export --out may_cu.json
  python -m agent.netplan plan  --state may_cu.json --map "Ethernet0=Ethernet 2"
  python -m agent.netplan apply --state may_cu.json --map "Ethernet0=Ethernet 2" --yes   (can Administrator)
"""
import argparse
import json
import sys
from dataclasses import dataclass, field

from agent import network_advanced, router_win, system_state, winexec
from shared.text import file_error, os_reason

NET_COMPONENTS = system_state.NETWORK_COMPONENTS


def _mac(m):
    return (m or "").replace("-", "").replace(":", "").upper()


def _match_rank(b, c, mapping):
    """Card cu `b` ghep voi card `c` cua may nay chac toi dau: 0 la chi dinh tay, 1 trung ca MAC va ten, 2 trung MAC, 3
    trung ten, None la khong ghep. Xet ca ten vi card ao Hyper-V dung chung MAC voi card that."""
    name = b["name"].lower()
    if name in mapping:
        return 0 if mapping[name].lower() == c["name"].lower() else None
    if _mac(b.get("mac")) and _mac(b.get("mac")) == _mac(c.get("mac")):
        return 1 if name == c["name"].lower() else 2
    return 3 if name == c["name"].lower() else None


def match_adapters(backup, current, mapping=None):
    """Tra ve [(card_cu, card_moi | None, cach_ghep)]. Cap chac chan nhat duoc ghep truoc, thu tu card trong ban sao luu
    khong anh huong.
    mapping: {ten card cu: ten card moi} do nguoi dung chi dinh, khong phan biet hoa thuong."""
    mapping = {k.lower(): v for k, v in (mapping or {}).items()}
    pairs = sorted((rank, i, j) for i, b in enumerate(backup) for j, c in enumerate(current)
                   if (rank := _match_rank(b, c, mapping)) is not None)
    found, taken = {}, set()
    for rank, i, j in pairs:
        if i not in found and j not in taken:
            found[i] = current[j], ("chỉ định", "MAC", "MAC", "tên")[rank]
            taken.add(j)
    wanted = {i for _, i, _ in pairs}  # co card ung nhung card do da ghep voi card khac chac hon
    return [(b, *found.get(i, (None, "trùng" if i in wanted else None))) for i, b in enumerate(backup)]


@dataclass
class Step:
    kind: str
    title: str
    changes: list = field(default_factory=list)
    commands: list = field(default_factory=list)
    run: object = None  # ham chay that, chi goi khi apply


def _preview(fn, *args):
    with winexec.capture() as cmds:
        fn(*args)
    return [c for _, c in cmds]


def build_plan(backup_state, current_state, mapping=None, only=None):
    comps = set(only or NET_COMPONENTS)
    steps, warnings = [], []
    matched = match_adapters(backup_state.get("adapters", []), current_state.get("adapters", []), mapping)
    if comps & {"ipv4", "ipv6"}:
        for b, c, how in matched:
            if c is None:
                warnings.append(f"Card '{b['name']}' (MAC {b.get('mac')}) không ghép được với card nào trên máy này"
                                + (" (trùng card đã ghép)" if how == "trùng" else "")
                                + ", hãy ghi tên card đích vào ô Ghép card mạng (dòng lệnh: --map)")
                continue
            target = {k: v for k, v in b.items() if not (k == "ipv4" and "ipv4" not in comps)
                      and not (k == "ipv6" and "ipv6" not in comps)}
            target["name"] = c["name"]
            if "ipv4" not in comps:
                for k in ("ip", "prefix", "subnet_mask", "gateway", "dns", "dhcp"):
                    target.pop(k, None)
            changes = system_state.card_changes(target, c, [fam for fam in ("ipv4", "ipv6") if fam in comps])
            if not changes:
                continue
            title = f"Card '{b['name']}' -> '{c['name']}' (ghép theo {how})"
            try:
                cmds = _preview(system_state.restore_network_adapter, target, c)
            except ValueError as e:  # gia tri hong hoac doc hai trong ban sao luu, safe_arg chan lai
                warnings.append(f"Bỏ qua {title}: {e}")
                continue
            steps.append(Step("adapter", title, changes, cmds,
                              (lambda t=target, now=c: system_state.restore_network_adapter(t, now))))
    if "firewall" in comps and backup_state.get("firewall"):
        diffs = system_state.firewall_changes(backup_state["firewall"], current_state.get("firewall", {}))
        if diffs:
            fw = backup_state["firewall"]
            steps.append(Step("firewall", "Tường lửa (3 profile)", diffs,
                              _preview(system_state.restore_firewall_state, fw),
                              (lambda: system_state.restore_firewall_state(fw))))
    na_b, na_c = backup_state.get("network_advanced", {}), current_state.get("network_advanced", {})
    names = {k.lower(): v for k, v in (mapping or {}).items()}
    names.update((old["name"].lower(), new["name"]) for old, new, _ in matched if new)
    br = backup_state.get("router")
    if br:
        backup_state = {**backup_state, "router": {**br, **{k: _rename_alias(br.get(k), names)
                                                            for k in ("forwarding", "arp_static", "routes")}}}
    backup_state = system_state.each_route_once(backup_state, current_state, comps)
    if "route" in comps and na_b.get("routing_table"):
        ours = [r for r in backup_state["network_advanced"]["routing_table"] if not r.get("by_card")]
        have = {(r["destination"], r["mask"], r["gateway"]) for r in na_c.get("routing_table", [])}
        add = [r for r in ours if (r["destination"], r["mask"], r["gateway"]) not in have]
        if add:
            steps.append(Step("route", f"Thêm {len(add)} persistent route",
                              [f"{r['destination']}/{r['mask']} via {r['gateway']}" for r in add],
                              _preview(network_advanced.restore_routing_table, add),
                              (lambda a=add: network_advanced.restore_routing_table(a))))
        wrong, now = network_advanced.metric_changes(ours, na_c.get("routing_table")), na_c.get("routing_table")
        if wrong:
            steps.append(Step("route", f"Đổi metric của {len(wrong)} persistent route",
                              [f"{r['destination']}/{r['mask']} via {r['gateway']}: {old['metric']} -> {r['metric']}" for r, old in wrong],
                              _preview(network_advanced.change_route_metric, wrong, now),
                              (lambda w=wrong, n=now: network_advanced.change_route_metric(w, n))))
    if "hosts" in comps and na_b.get("hosts_file") and na_b["hosts_file"] != na_c.get("hosts_file"):
        steps.append(Step("hosts", "Ghi lại file hosts (bản cũ giữ ở hosts.bak)",
                          [f"{len(na_b['hosts_file'].splitlines())} dòng"], [network_advanced.HOSTS_PATH],
                          (lambda h=na_b["hosts_file"]: network_advanced.restore_hosts_file(h))))
    for key, comp, label, fn in (
            ("network_shares", "shares", "SMB share",
             lambda v: network_advanced.restore_network_shares(v, na_c.get("network_shares"))),
            ("port_proxy", "portproxy", "portproxy", network_advanced.restore_port_proxy)):
        items = na_b.get(key) or []
        if comp in comps and items:
            now = na_c.get(key) or []
            add = network_advanced.shares_to_restore(items, now) if comp == "shares" else [x for x in items if x not in now]
            if add:
                steps.append(Step(comp, f"{label}: {len(add)} mục", [x.get("name") or str(x) for x in add[:10]],
                                  _preview(fn, add), (lambda f=fn, a=add: f(a))))
    rules = na_b.get("firewall_rules") or []
    if "firewall" in comps and rules:
        # netsh xoa rule theo ten nen phai xet ca nhom cung ten. Nhom giong het hien tai thi bo qua, nhom khong tao lai
        # dung pham vi duoc thi canh bao va de yen.
        cur = na_c.get("firewall_rules", [])
        todo, skipped, _ = network_advanced.plan_firewall_rules(rules, cur)
        warnings += [f"Bỏ qua rule tường lửa {s}" for s in skipped]
        changed = {n.lower() for n, _, _ in todo}
        add = [r for r in rules if str(r.get("name", "")).lower() in changed]
        if add:
            steps.append(Step("firewall", f"rule tường lửa: {len(add)} mục", [r.get("name") for r in add[:10]],
                              _preview(network_advanced.restore_firewall_rules, add, cur),
                              (lambda a=add, c=cur: network_advanced.restore_firewall_rules(a, c))))
    if "defender" in comps and backup_state.get("defender", {}).get("available"):
        d = backup_state["defender"]
        if d.get("realtime_enabled") != current_state.get("defender", {}).get("realtime_enabled"):
            steps.append(Step("defender", "Windows Defender", [f"realtime -> {d.get('realtime_enabled')}"],
                              ["Set-MpPreference ..."], (lambda: system_state.restore_defender_state(d))))
    steps += _router_steps(backup_state, current_state, comps)
    return steps, warnings


def _rename_alias(items, names):
    """Doi ten card trong forwarding/ARP/route sang ten card moi da ghep."""
    return [dict(x, alias=names.get(str(x.get("alias")).lower(), x.get("alias"))) for x in items or []]


def _router_steps(b, c, comps):
    """Buoc ap cho router (forwarding, NAT, ARP, route IPv4 va IPv6), Wi-Fi, proxy. Chi lay phan khac hien tai."""
    steps = []
    if "router" in comps and b.get("router"):
        br, cr = b["router"], c.get("router") or {}
        cur_f = {(f.get("alias"), f.get("family")): str(f.get("forwarding", "")).lower() for f in cr.get("forwarding") or []}
        fwd = [f for f in br.get("forwarding") or []
               if cur_f.get((f.get("alias"), f.get("family"))) not in (None, str(f.get("forwarding", "")).lower())]
        sub = {"forwarding": fwd}
        if int(br.get("ip_enable_router") or 0) != int(cr.get("ip_enable_router") or 0):
            sub["ip_enable_router"] = br.get("ip_enable_router")
        changes = [f"{f['family'].upper()} '{f['alias']}': forwarding -> {f.get('forwarding')}" for f in fwd]
        if "ip_enable_router" in sub:
            changes.append(f"IPEnableRouter -> {sub['ip_enable_router']}")
        if fwd or "ip_enable_router" in sub:
            steps.append(Step("router", "Định tuyến: IP forwarding", changes,
                              _preview(router_win.restore_forwarding, sub),
                              (lambda s=sub: router_win.restore_forwarding(s))))
        for key, title, fn in (
                ("nat", "NAT (New-NetNat)", lambda v: router_win.restore_nat(v, cr)),
                ("nat_static", "Ánh xạ cổng NAT", lambda v: router_win.restore_nat(v, cr)),
                ("arp_static", "ARP tĩnh", router_win.restore_arp),
                ("routes", "Persistent route IPv4 + IPv6 (theo card)", lambda v: router_win.restore_routes(v, cr))):
            add = router_win.lacking(key, br.get(key), cr.get(key))
            if key == "routes":
                add += [r for r, _ in router_win.metric_changes(br[key], cr.get(key))]
            if not add:
                continue
            sub = {key: add}
            label = [router_win.describe(key, x) + (f" metric {x['metric']}" if x.get("metric") else "") for x in add]
            steps.append(Step("router", f"{title}: {len(add)} mục", label, _preview(fn, sub), (lambda f=fn, s=sub: f(s))))
    if "wifi" in comps and b.get("wifi"):
        have = {w.get("name") for w in c.get("wifi") or []}
        add = [w for w in b["wifi"] if w.get("name") not in have]
        if add:
            steps.append(Step("wifi", f"Wi-Fi: thêm {len(add)} profile",
                              [f"{w['name']}" + ("" if w.get("has_key") else " (không có mật khẩu)") for w in add],
                              [f'netsh wlan add profile filename="<{w["name"]}.xml>" user=all' for w in add],
                              (lambda a=add: router_win.restore_wifi(a))))
    p = b.get("proxy") if "proxy" in comps else None
    changes = router_win.compare({"proxy": p}, c) if p else []
    if changes:
        steps.append(Step("proxy", "Proxy", changes, _preview(router_win.restore_proxy, p), (lambda: router_win.restore_proxy(p))))
    return steps


def render(steps, warnings):
    lines = []
    for i, s in enumerate(steps, 1):
        lines.append(f"[{i}] {s.title}")
        lines += [f"      {c}" for c in s.changes]
        lines += [f"      > {c}" for c in s.commands]
    lines += [f"CẢNH BÁO: {w}" for w in warnings]
    if not steps:
        lines.append("Không có gì khác biệt cần áp.")
    return "\n".join(lines)


def apply(steps, log=print):
    for i, s in enumerate(steps, 1):
        log(f"Áp [{i}] {s.title}")
        try:
            s.run()
        except Exception as e:  # noqa: BLE001 - mot buoc loi khong chan buoc khac
            log(f"  LỖI: {os_reason(e)}")


def read_state(path):
    """Doc ban chup cua lenh export, system_state.json trong ban sao luu, hoac profile luu ra file tu app. Khong phai cac
    loai do thi tra ve None."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (ValueError, RecursionError):  # khong phai JSON, khong phai UTF-8, long qua sau
        return None
    if isinstance(data, dict) and "name" in data and "state" in data:
        data = data["state"]
    known = {"adapters", "firewall", "defender", "network_advanced", "router", "wifi", "proxy"}
    return data if isinstance(data, dict) and known & data.keys() else None


def main(argv=None):
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="python -m agent.netplan")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="ghi nhận cấu hình máy này ra JSON (chỉ đọc)")
    e.add_argument("--out", required=True)
    for name in ("plan", "apply"):
        p = sub.add_parser(name, help="xem trước" if name == "plan" else "áp thật (cần --yes, quyền Administrator)")
        p.add_argument("--state", required=True, help="JSON từ 'export' hoặc _meta/system_state.json của bản sao lưu")
        p.add_argument("--map", action="append", default=[], help='"Tên card cũ=Tên card mới", lặp lại được')
        p.add_argument("--only", help="chỉ các thành phần, vd ipv4,route")
        if name == "apply":
            p.add_argument("--yes", action="store_true", help="xác nhận áp thật")
    a = ap.parse_args(argv)
    try:
        return _run(a, ap.error)
    except OSError as e:
        ap.error(file_error(e, e.filename))
    except winexec.CaptureError as e:
        ap.error(str(e))


def _run(a, refuse):
    if a.cmd == "export":
        st = system_state.capture_system_state()
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
        print(f"Đã ghi {a.out}: {len(st.get('adapters', []))} card mạng")
        return 0
    only = [c.strip() for c in a.only.split(",")] if a.only else None
    if wrong := [c for c in only or () if c not in NET_COMPONENTS]:
        refuse(f"--only không có thành phần {', '.join(wrong)}. Chọn trong: {', '.join(NET_COMPONENTS)}")
    if any("=" not in m for m in a.map):
        refuse('--map ghi theo dạng "Tên card cũ=Tên card mới"')
    mapping = dict(m.split("=", 1) for m in a.map)
    backup = read_state(a.state)
    if backup is None:
        refuse(f"{a.state} không phải file cấu hình mạng")
    steps, warnings = build_plan(backup, system_state.capture_system_state(only), mapping, only)
    print(render(steps, warnings))
    if a.cmd == "apply":
        if not a.yes:
            print("\nChưa áp. Kiểm tra kế hoạch trên rồi chạy lại với --yes.")
            return 1
        apply(steps)
        # Windows tu choi thi khong nem loi: doc lai may, buoc nao con trong ke hoach la chua ap duoc
        left, _ = build_plan(backup, system_state.capture_system_state(only), mapping, only)
        for s in left:
            print(f"CHƯA ÁP ĐƯỢC: {s.title}")
        return 1 if left else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
