"""Route, hosts, rule tuong lua, SMB share, portproxy: doc ket qua netsh/route khi cmdlet khong dung duoc, khoi phuc va
so sanh."""
import contextlib
import ipaddress
import json
import logging
import os
import re
import shutil

from agent.winexec import IS_WINDOWS, bare_arg, ps_str, run_cmd, run_ps, safe_arg
from shared.fileops import make_writable

log = logging.getLogger("agent.netadv")
HOSTS_PATH = r"C:\Windows\System32\drivers\etc\hosts"
FIREWALL_RULE_FORMAT = 2  # rule co du pham vi (chuong trinh, dia chi, profile...); ban chup cu khong co khoa nay
SHARE_FORMAT = 2  # co ca share an (Home$), quyen va thiet lap cua share; ban chup cu khong co khoa nay
SHARE_SETTINGS = ("FolderEnumerationMode", "CachingMode", "EncryptData", "ConcurrentUserLimit")
_IPV4 = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
_PROXY_KIND = re.compile(r"v[46]tov[46]\Z")


# --- doc ket qua cac lenh cua Windows

def parse_route_print(text):
    """Cac route luu lai trong `route print -4`: dong co dich, mask, gateway roi toi metric. Bang route dang chay co them
    dia chi card truoc metric. Khong dua vao tieu de vi chu di theo ngon ngu cua Windows."""
    routes = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) > 3 and all(_IPV4.match(p) for p in parts[:3]) and not _IPV4.match(parts[3]):
            routes.append({"destination": parts[0], "mask": parts[1], "gateway": parts[2],
                           "metric": " ".join(parts[3:]), "persistent": True})
    return routes


def parse_portproxy(text):
    """Dong du lieu cua `netsh interface portproxy show all` co 4 cot dia chi va cong. Tieu de tung phan ("Listen on ipv6:
    Connect to ipv4:") cho biet loai, 'kind' chi ghi khi khac v4tov4."""
    out, kind = [], {}
    for line in text.splitlines():
        parts, sides = line.split(), re.findall(r"ip(v[46])", line.lower())
        if len(sides) == 2:
            kind = {} if sides == ["v4", "v4"] else {"kind": "to".join(sides)}
        if (len(parts) == 4 and parts[1].isdigit() and parts[3].isdigit()
                and (parts[0] == "*" or re.match(r"^[\d.:a-fA-F]+$", parts[0]))):
            out.append({"listen_address": parts[0], "listen_port": parts[1],
                        "connect_address": parts[2], "connect_port": parts[3], **kind})
    return out


# --- khoi phuc

def restore_routing_table(routes, current=None):
    """Them route may dang thieu, sua metric route may dang co. Route danh dau by_card do phan khac lo, xem
    system_state.each_route_once."""
    routes, have = [r for r in routes if not r.get("by_card")], {_route_key(r) for r in current or []}
    for r in routes:
        if _route_key(r) in have:
            continue
        try:
            dest, mask, gw = (bare_arg(r.get(k)) for k in ("destination", "mask", "gateway"))
        except ValueError as e:
            log.warning("Bỏ qua route: %s", e)
            continue
        metric = str(r.get("metric"))
        if dest and mask and gw:
            # `route print` ghi metric tu dong bang chu ("Default", tuy ngon ngu Windows). Gap chu thi bo, de Windows tu
            # dat.
            run_cmd(f"route add {dest} mask {mask} {gw}" + (f" metric {metric}" if metric.isdigit() else "") + " -p")
            log.info("Route %s/%s -> %s", dest, mask, gw)
    change_route_metric(metric_changes(routes, current), current)


def read_hosts():
    """File sua bang phan mem cu hay luu bang ma ANSI, ep doc nhu UTF-8 thi mat chu co dau trong ghi chu."""
    try:
        with open(HOSTS_PATH, encoding="utf-8") as f:
            return f.read()
    except UnicodeDecodeError:
        with open(HOSTS_PATH, encoding="mbcs", errors="replace") as f:
            return f.read()


def restore_hosts_file(content):
    if not content:
        log.info("Hosts trong bản sao lưu rỗng, bỏ qua")
        return False
    mode = None
    with contextlib.suppress(OSError):
        mode = os.stat(HOSTS_PATH).st_mode
        shutil.copyfile(HOSTS_PATH, HOSTS_PATH + ".bak")
    make_writable(HOSTS_PATH)  # nhieu noi dat hosts chi doc de phan mem la khoi sua
    with open(HOSTS_PATH, "w", encoding="utf-8") as f:
        f.write(content)
    if mode is not None:
        os.chmod(HOSTS_PATH, mode)
    log.info("Hosts: ghi %d byte", len(content))
    return True


class RuleNotRestorable(ValueError):
    """netsh khong tao lai dung pham vi cua rule nay duoc nen bo qua, khong tao mot ban rong hon."""


_UNSUPPORTED = {"interfaces": "chỉ áp cho card mạng cụ thể", "package": "gắn với ứng dụng Store",
                "owner": "có chủ sở hữu riêng", "authorized": "giới hạn người dùng / máy được phép",
                "ipsec": "yêu cầu IPsec", "unknown": "không đọc đủ bộ lọc lúc sao lưu"}
_ADDR_TOKEN = re.compile(r"^[0-9A-Fa-f:.\-/]+$")
_ADDR_KEYWORDS = {"localsubnet", "dns", "dhcp", "wins", "defaultgateway"}
_PORT_TOKEN = re.compile(r"^\d{1,5}(-\d{1,5})?$")
_LOCALPORT_KEYWORDS = {"rpc", "rpc-epmap", "iphttps"}
_PROTO_ALIAS = {"6": "tcp", "17": "udp", "1": "icmpv4", "58": "icmpv6", "256": "any"}
_IFTYPE = {"wireless": "wireless", "lan": "lan", "remoteaccess": "ras", "ras": "ras"}


def _value(v):
    """Tra ve '' neu khong gioi han (Any hoac *)."""
    s = "" if v is None else str(v).strip()
    return "" if s.lower() in ("", "any", "*") else s


def _mask_to_cidr(tok):
    """Doi '10.0.0.0/255.0.0.0' Windows tra ve thanh '10.0.0.0/8', dang netsh chac chan nhan."""
    addr, sep, mask = tok.partition("/")
    if not sep or not _IPV4.match(mask):
        return tok
    bits = "".join(f"{int(o):08b}" for o in mask.split("."))
    if any(int(o) > 255 for o in mask.split(".")) or "01" in bits:
        raise RuleNotRestorable(f"mặt nạ mạng '{mask}'")
    return f"{addr}/{bits.count('1')}"


def _token_list(value, token_re, keywords, what):
    v = _value(value)
    if not v:
        return ""
    out = []
    for t in (t.strip() for t in v.split(",")):
        if not t:
            continue
        if t.lower() in keywords:
            out.append(t.lower())
        elif token_re.match(t):
            out.append(_mask_to_cidr(t))
        else:
            raise RuleNotRestorable(f"{what} '{t}' netsh không nhận")
    return safe_arg(",".join(out))


def firewall_add_command(r):
    """Lenh netsh tao lai rule dung pham vi da chup.

    Thieu thong tin hoac netsh khong dien ta duoc thi nem RuleNotRestorable. Rule thieu chuong trinh, dia chi hay
    profile la mo rong quyen, vd rule chi cho python.exe thanh rule cho moi chuong trinh."""
    if r.get("fmt") != FIREWALL_RULE_FORMAT:
        raise RuleNotRestorable("bản sao lưu cũ không ghi chương trình, địa chỉ, profile của rule - "
                                "sao lưu lại để áp được")
    bad = [c for c in str(r.get("unsupported") or "").split(",") if c.strip()]
    if bad:
        raise RuleNotRestorable("rule " + ", ".join(_UNSUPPORTED.get(c.strip(), c.strip()) for c in bad)
                                + " - netsh không tạo lại được")
    name = safe_arg(r.get("name", ""))
    if not name.strip() or name.startswith("@"):
        raise RuleNotRestorable("tên rule rỗng hoặc là chuỗi tài nguyên")
    direction = "out" if str(r.get("direction", "")).lower().startswith("out") else "in"
    action = "block" if str(r.get("action", "")).lower() == "block" else "allow"
    parts = [f'name="{name}"', f"dir={direction}", f"action={action}"]

    proto = (_value(r.get("protocol")) or "any").lower()
    proto = _PROTO_ALIAS.get(proto, proto)
    icmp = _value(r.get("icmp"))
    if proto in ("tcp", "udp"):
        # Windows chi cho dat cong voi TCP/UDP, giao thuc khac thi bo qua cot cong (Get-NetFirewallPortFilter van bao
        # "RPC" cho rule ICMP).
        parts.append(f"protocol={proto}")
        lport = _token_list(r.get("localport"), _PORT_TOKEN, _LOCALPORT_KEYWORDS, "cổng")
        rport = _token_list(r.get("remoteport"), _PORT_TOKEN, set(), "cổng")
        if lport:
            parts.append(f"localport={lport}")
        if rport:
            parts.append(f"remoteport={rport}")
    elif proto in ("icmpv4", "icmpv6"):
        if icmp:
            types = [t.strip() for t in icmp.split(",") if t.strip()]
            t, _, code = (types[0] if len(types) == 1 else "").partition(":")
            code = code or "*"
            if not t.isdigit() or not (code == "*" or code.isdigit()):
                raise RuleNotRestorable(f"loại ICMP '{icmp}' netsh không tạo trong một rule được")
            parts.append(f"protocol={proto}:{t},{'any' if code == '*' else code}")
        else:
            parts.append(f"protocol={proto}")
    elif proto.isdigit() and int(proto) <= 255:
        parts.append(f"protocol={proto}")
    elif proto != "any":
        raise RuleNotRestorable(f"giao thức '{proto}'")

    program = _value(r.get("program"))
    if program:
        path = os.path.expandvars(program)  # %SystemRoot%... thanh duong dan that
        if re.search(r"%[^%\\]+%", path):
            raise RuleNotRestorable(f"chương trình '{program}' dùng biến môi trường máy này không có")
        parts.append(f'program="{safe_arg(path)}"')
    service = str(r.get("service") or "").strip()
    if service:
        parts.append("service=any" if service == "*" else f'service="{safe_arg(service)}"')
    for key, arg in (("localip", "localip"), ("remoteip", "remoteip")):
        v = _token_list(r.get(key), _ADDR_TOKEN, _ADDR_KEYWORDS if key == "remoteip" else set(), "địa chỉ")
        if v:
            parts.append(f"{arg}={v}")
    prof = _value(r.get("profile"))
    if prof:
        names = [p.strip().lower() for p in prof.split(",") if p.strip()]
        if not names or any(p not in ("domain", "private", "public") for p in names):
            raise RuleNotRestorable(f"profile '{prof}'")
        parts.append("profile=" + ",".join(names))
    itype = _value(r.get("interfacetype"))
    if itype and itype.lower() != "all":
        toks = [t.strip().lower() for t in itype.split(",") if t.strip()]
        if len(toks) != 1 or toks[0] not in _IFTYPE:
            raise RuleNotRestorable(f"loại card '{itype}'")
        parts.append(f"interfacetype={_IFTYPE[toks[0]]}")
    edge = str(r.get("edge") or "").strip().lower()
    if direction == "in" and edge not in ("", "no"):
        if edge not in ("yes", "deferapp", "deferuser"):
            raise RuleNotRestorable(f"edge traversal '{edge}'")
        if edge.startswith("defer") and not program:
            raise RuleNotRestorable("edge traversal theo ứng dụng nhưng rule không có chương trình")
        parts.append(f"edge={edge}")
    return "netsh advfirewall firewall add rule " + " ".join(parts)


def _rule_key(r):
    return json.dumps(r, sort_keys=True, default=str)


def _by_name(rules):
    groups = {}
    for r in rules or []:
        groups.setdefault(str(r.get("name", "")).lower(), []).append(r)
    return groups


def plan_firewall_rules(rules, current=None):
    """Gom rule theo ten, vi netsh xoa theo ten nen phai tao lai ca nhom. Tra ve (can_ap, bo_qua, giu_nguyen):
    - can_ap: [(ten, [lenh add], [lenh add rule hien tai, de tra lai khi loi])]
    - bo_qua: ["ten: ly do"]. Chi can mot rule cua nhom (trong ban sao luu, hoac dang co tren may neu biet current)
      khong tao lai dung pham vi duoc la bo qua ca nhom, khong xoa gi.
    - giu_nguyen: so rule cua cac nhom giong het hien tai"""
    have = _by_name(current)
    todo, skipped, unchanged = [], [], 0
    for key, grp in _by_name(rules).items():
        name = grp[0].get("name", "")
        old = have.get(key, [])
        if current is not None and sorted(map(_rule_key, old)) == sorted(map(_rule_key, grp)):
            unchanged += len(grp)
            continue
        try:
            cmds = [firewall_add_command(r) for r in grp]
        except ValueError as e:
            skipped.append(f"{name}: {e}")
            continue
        try:
            back = [firewall_add_command(r) for r in old]
        except ValueError as e:
            skipped.append(f"{name}: rule đang có trên máy sẽ bị xoá mà không tạo lại được ({e})")
            continue
        if sorted(cmds) == sorted(back):  # chi khac cach ghi, vd %SystemRoot% va C:\Windows
            unchanged += len(grp)
            continue
        todo.append((safe_arg(name), cmds, back))
    return todo, skipped, unchanged


def restore_firewall_rules(rules, current=None):
    """Tao lai rule theo nhom ten: xoa moi rule cung ten roi them lai cac rule cua nhom trong ban sao luu, giu du pham
    vi. Rule ten khac khong bi dong toi.

    Nhom khong tao lai dung duoc thi bo qua, khong xoa. Them loi giua chung thi tra lai rule cu neu biet current."""
    todo, skipped, unchanged = plan_firewall_rules(rules, current)
    added = failed = 0
    for name, cmds, back in todo:
        delete = f'netsh advfirewall firewall delete rule name="{name}"'
        run_cmd(delete)
        errors = []
        for cmd in cmds:
            out, rc = run_cmd(cmd)
            if rc != 0:
                errors.append((out or "").strip()[:200])
        if not errors:
            added += len(cmds)
            continue
        failed += len(errors)
        log.warning("Không tạo lại được %d rule '%s': %s", len(errors), name, errors[0])
        if back:
            run_cmd(delete)
            for cmd in back:
                run_cmd(cmd)
            log.warning("Trả lại %d rule '%s' như trước khi áp", len(back), name)
    for s in skipped:
        log.warning("Bỏ qua rule tường lửa %s", s)
    log.info("Rule tường lửa: tạo lại %d, lỗi %d, giữ nguyên %d, bỏ qua %d nhóm", added, failed, unchanged, len(skipped))
    return {"added": added, "failed": failed, "unchanged": unchanged, "skipped": skipped}


def _share_key(s):
    return str(s.get("name", "")).lower(), str(s.get("path", "")).rstrip("\\/").lower()


def _acl(sddl):
    """Cac muc quyen trong chuoi SDDL. Chu so huu va nhom khong quyet dinh ai vao duoc share nen khong xet."""
    return set(re.findall(r"\([^()]*\)", str(sddl or "").partition("D:")[2]))


def share_changes(want, have):
    """Share da co dung ten va thu muc nhung khac ban sao luu o muc nao. Ban sao luu cu khong ghi quyen, thiet lap thi
    khong xet hai muc do."""
    now = have.get("settings") or {}
    return [label for label, changed in (
        ("mô tả", str(want.get("description") or "") != str(have.get("description") or "")),
        ("quyền truy cập", want.get("security") and _acl(want["security"]) != _acl(have.get("security"))),
        ("thiết lập", any(now.get(k) != v for k, v in (want.get("settings") or {}).items()))) if changed]


def shares_to_restore(shares, current):
    """Share cua ban sao luu ma may dang thieu hoac dang khac."""
    have = {_share_key(s): s for s in current or []}
    return [s for s in shares if _share_key(s) not in have or share_changes(s, have[_share_key(s)])]


def shares_to_compare(na, shares):
    """Share cua may dem so voi ban sao luu na. Ban cu khong ghi share an, khong duoc coi share an la thua roi go."""
    return [s for s in shares or [] if na.get("share_fmt") or not str(s.get("name", "")).endswith("$")]


def _share_args(s):
    args = f"-Name {ps_str(s['name'])} -Description {ps_str(s.get('description'))}"
    if s.get("security"):
        args += f" -SecurityDescriptor {ps_str(s['security'])}"
    settings = s.get("settings") or {}
    return args + "".join(f" -{k} " + (f"${v}" if isinstance(v, bool) else ps_str(v))
                          for k in SHARE_SETTINGS if (v := settings.get(k)) not in (None, "", "Unknown"))


def restore_network_shares(shares, current=None):
    """Share da giong ban sao luu thi de yen. Khac quyen, mo ta, thiet lap thi sua tren share dang co, vi xoa roi tao lai
    se ngat nguoi dang dung. Tro sai thu muc moi phai tao lai."""
    have = {str(s.get("name", "")).lower(): s for s in current or []}
    done = 0
    for s in shares:
        name, path = s.get("name"), s.get("path")
        if not name or not path:
            continue
        old = have.get(name.lower())
        if old and _share_key(old) == _share_key(s):
            if not share_changes(s, old):
                done += 1
                continue
            cmd = f"Set-SmbShare {_share_args(s)} -Force -ErrorAction Stop"
        elif not os.path.exists(path):
            log.warning("Bỏ qua share '%s': %s không tồn tại", name, path)
            continue
        else:
            cmd = f"New-SmbShare {_share_args(s)} -Path {ps_str(path)} -ErrorAction Stop | Out-Null"
            if old or current is None:
                cmd = f"Remove-SmbShare -Name {ps_str(name)} -Force -ErrorAction SilentlyContinue\n{cmd}"
        out, rc = run_ps(cmd)
        done += rc == 0
        if rc != 0:
            log.warning("Không khôi phục được share '%s': %s", name, " ".join(out.split())[:200])
    log.info("SMB share: %d/%d", done, len(shares))


def _proxy_kind(p):
    kind = p.get("kind") or "v4tov4"
    if not _PROXY_KIND.match(kind):
        raise ValueError(f"loai portproxy {kind!r}")
    return kind


def restore_port_proxy(proxies):
    for p in proxies:
        try:
            la, lp, ca, cp = (bare_arg(p.get(k)) for k in ("listen_address", "listen_port",
                                                            "connect_address", "connect_port"))
            kind = _proxy_kind(p)
        except ValueError as e:
            log.warning("Bỏ qua portproxy: %s", e)
            continue
        if lp and ca and cp:
            run_cmd(f"netsh interface portproxy add {kind} listenaddress={la or '0.0.0.0'} listenport={lp} "
                    f"connectaddress={ca} connectport={cp}")
            log.info("Portproxy %s:%s -> %s:%s", la, lp, ca, cp)


# --- go muc co tren may ma ban sao luu khong co, de cau hinh ve dung nhu luc sao luu

def _route_key(r):
    return r.get("destination"), r.get("mask"), r.get("gateway")


def route_prefix(r):
    """Dich cua route o dang 10.9.0.0/16, None neu ghi sai."""
    try:
        return str(ipaddress.ip_network(f"{r.get('destination')}/{r.get('mask')}", strict=False))
    except ValueError:
        return None


def metric_changes(want, have):
    """[(route can co, route dang co)] cua cac route da co tren may ma metric khac ban sao luu. Metric ghi bang chu
    ("Default") la Windows tu dat nen khong so. Route mac dinh thuoc cau hinh IPv4 cua card."""
    now = {_route_key(r): r for r in have or []}
    pairs = [(r, now[_route_key(r)]) for r in want or [] if r.get("destination") != "0.0.0.0" and _route_key(r) in now]
    return [(r, old) for r, old in pairs if str(r.get("metric")) != str(old.get("metric"))
            and str(r.get("metric")).isdigit() and str(old.get("metric")).isdigit()]


def _edit_route(verb, r, metric=""):
    """Lenh xoa hay sua dung route r cua may. Route them bang netsh thi Get-NetRoute thay, co ten card. Route them bang
    route.exe thi Windows cat o cho khac, phai sua bang chinh route.exe."""
    dest, mask, gw = map(bare_arg, _route_key(r))
    if r.get("alias"):
        run_cmd(f'netsh interface ipv4 {verb} route {route_prefix(r)} "{safe_arg(r["alias"])}" {gw}'
                + (f" metric={metric} store=persistent" if metric else ""))
    else:
        run_cmd(f"route {'change' if metric else 'delete'} {dest} mask {mask} {gw}" + (f" metric {metric}" if metric else ""))


def change_route_metric(changes, current):
    """Sua tai cho. Xoa roi them thi card dang rut day se mat luon route, vi `route add` doi gateway phai toi duoc."""
    same = [(r.get("destination"), r.get("mask")) for r in current or []]
    for r, old in changes:
        if not old.get("alias") and same.count(_route_key(r)[:2]) > 1:
            log.warning("Không đổi metric của route %s: có nhiều gateway cùng đích, `route change` có thể sửa nhầm", _route_key(r))
            continue
        try:
            _edit_route("set", old, r["metric"])
        except ValueError as e:
            log.warning("Bỏ qua route: %s", e)


def remove_extra_routes(routes, current):
    """Khong dong toi route mac dinh 0.0.0.0 vi no thuoc cau hinh IPv4 cua card."""
    keep = {_route_key(r) for r in routes}
    for r in current:
        if _route_key(r) in keep or r.get("destination") == "0.0.0.0" or not route_prefix(r):
            continue
        try:
            _edit_route("delete", r)
            log.info("Gỡ route thừa %s", _route_key(r))
        except ValueError as e:
            log.warning("Bỏ qua route: %s", e)


def remove_extra_shares(shares, current):
    """Chi bo chia se, thu muc van con. Share he thong va may in khong co trong ban chup nen khong bi dong toi."""
    keep = {str(s.get("name", "")).lower() for s in shares}
    for s in current:
        name = str(s.get("name") or "")
        if name and name.lower() not in keep:
            run_ps(f"Remove-SmbShare -Name {ps_str(name)} -Force")
            log.info("Gỡ share thừa %s", name)


def remove_extra_port_proxy(proxies, current):
    def key(p):
        return p.get("kind"), str(p.get("listen_address")), str(p.get("listen_port"))
    keep = {key(p) for p in proxies}
    for p in current:
        if key(p) in keep:
            continue
        try:
            la, lp, kind = bare_arg(p.get("listen_address")), bare_arg(p.get("listen_port")), _proxy_kind(p)
        except ValueError as e:
            log.warning("Bỏ qua portproxy: %s", e)
            continue
        if lp:
            addr = f" listenaddress={la}" if la and la != "*" else ""  # '*' nghia la luc tao khong kem listenaddress
            run_cmd(f"netsh interface portproxy delete {kind}{addr} listenport={lp}")
            log.info("Gỡ portproxy thừa %s:%s", la, lp)


def restore_network_advanced(na, current=None):
    """Chi khoi phuc nhung khoa co trong ban sao luu.

    current la network_advanced dang co tren may, cung dinh dang ban chup. Co no thi nhom rule tuong lua giong het duoc
    de yen; route, share, portproxy ma ban sao luu khong co thi go truoc khi them lai. Khong co current thi khong go
    gi."""
    if not na:
        return
    if not IS_WINDOWS:
        log.info("Không phải Windows, bỏ qua khôi phục %s", list(na))
        return
    cur = dict(current or {})
    if "network_shares" in cur:
        cur["network_shares"] = shares_to_compare(na, cur["network_shares"])
    steps = [("routing_table", remove_extra_routes, lambda v: restore_routing_table(v, cur.get("routing_table"))),
             ("hosts_file", None, restore_hosts_file),
             ("firewall_rules", None, lambda rules: restore_firewall_rules(rules, cur.get("firewall_rules"))),
             ("network_shares", remove_extra_shares, lambda v: restore_network_shares(v, cur.get("network_shares"))),
             ("port_proxy", remove_extra_port_proxy, restore_port_proxy)]
    for key, remove_extra, fn in steps:
        if key in na:
            try:
                if remove_extra and cur.get(key):
                    remove_extra(na[key], cur[key])
                fn(na[key])
            except Exception as e:  # noqa: BLE001
                log.error("Khôi phục %s lỗi: %s", key, e)


def compare_network_advanced(b, c):
    """Khac biet (chuoi), moi muc mot dong. Chi dem so luong thi khong thay truong hop mat mot route va thua mot
    route."""
    diffs = []
    for key, label, text in (
            ("routing_table", "route", lambda r: f"{r.get('destination')}/{r.get('mask')} qua {r.get('gateway')}"),
            ("network_shares", "SMB share", lambda s: f"{s.get('name')} ({str(s.get('path') or '').rstrip(chr(92))})"),
            ("port_proxy", "portproxy", lambda p: f"{p.get('listen_address')}:{p.get('listen_port')} tới "
                                                  f"{p.get('connect_address')}:{p.get('connect_port')}"
                                                  + (f" ({p['kind']})" if p.get("kind") else ""))):
        if key not in b:
            continue
        now = shares_to_compare(b, c.get(key)) if key == "network_shares" else c.get(key) or []
        # Windows khong phan biet hoa thuong o ten share va duong dan
        want, have = ({text(x).lower(): x for x in v} for v in (b[key], now))
        diffs += [f"Thiếu {label}: {text(x)}" for k, x in want.items() if k not in have and not x.get("by_card")]
        diffs += [f"Thừa {label}: {text(x)}" for k, x in have.items()
                  if k not in want and not k.startswith("0.0.0.0/")]  # route mac dinh cua card
    ours = [r for r in b.get("routing_table") or [] if not r.get("by_card")]
    diffs += [f"Route {r['destination']}/{r['mask']} qua {r['gateway']}: metric {old['metric']} -> {r['metric']}"
              for r, old in metric_changes(ours, c.get("routing_table"))]
    have = {_share_key(s): s for s in c.get("network_shares") or []}
    diffs += [f"SMB share {s['name']}: khác {', '.join(what)}" for s in b.get("network_shares") or []
              if _share_key(s) in have and (what := share_changes(s, have[_share_key(s)]))]
    if b.get("firewall_rules"):
        todo, skipped, _ = plan_firewall_rules(b["firewall_rules"], c.get("firewall_rules") or [])
        diffs += [f"Rule tường lửa khác: {n}" for n in [n for n, _, _ in todo] + [s.partition(":")[0] for s in skipped]]
    if "hosts_file" in b and b["hosts_file"] != c.get("hosts_file", ""):
        diffs.append("File hosts đã thay đổi")
    return diffs
