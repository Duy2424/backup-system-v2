"""Route, hosts, rule tuong lua, SMB share, portproxy: doc ket qua netsh/route khi cmdlet khong dung duoc, khoi phuc va
so sanh."""
import json
import logging
import os
import re

from agent.winexec import IS_WINDOWS, run_cmd, safe_arg

log = logging.getLogger("agent.netadv")
HOSTS_PATH = r"C:\Windows\System32\drivers\etc\hosts"
FIREWALL_RULE_FORMAT = 2  # rule co du pham vi (chuong trinh, dia chi, profile...); ban chup cu khong co khoa nay
_IPV4 = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


# --- phan tich du phong

def parse_route_print(text):
    """Muc 'Persistent Routes' cua `route print -4` (ban Windows tieng Anh)."""
    routes, inside = [], False
    for line in text.splitlines():
        s = line.strip()
        if "Persistent Routes" in s:
            inside = True
            continue
        if inside:
            if s.startswith("=") and routes:
                break
            parts = s.split()
            if len(parts) >= 4 and _IPV4.match(parts[0]) and _IPV4.match(parts[1]):
                routes.append({"destination": parts[0], "mask": parts[1], "gateway": parts[2],
                               "metric": parts[3], "persistent": True})
    return routes


def parse_portproxy(text):
    """Dong du lieu cua `netsh interface portproxy show all` co 4 cot dia chi va cong."""
    out = []
    for line in text.splitlines():
        parts = line.split()
        if (len(parts) == 4 and parts[1].isdigit() and parts[3].isdigit()
                and (parts[0] == "*" or re.match(r"^[\d.:a-fA-F]+$", parts[0]))):
            out.append({"listen_address": parts[0], "listen_port": parts[1],
                        "connect_address": parts[2], "connect_port": parts[3]})
    return out


def firewall_profiles_netsh():
    """Dung khi cmdlet firewall khong chay: doc `netsh advfirewall show allprofiles`."""
    res = {p: {"enabled": False, "inbound": "Block", "outbound": "Allow"} for p in ("Domain", "Private", "Public")}
    out, _ = run_cmd("netsh advfirewall show allprofiles")
    cur = None
    for line in out.splitlines():
        s = line.strip()
        for p in res:
            if s.startswith(f"{p} Profile"):
                cur = p
        if cur and s.lower().startswith("state"):
            res[cur]["enabled"] = s.split()[-1].upper() == "ON"
        elif cur and "firewall policy" in s.lower():
            pol = s.split()[-1].lower()
            res[cur]["inbound"] = "Allow" if "allowinbound" in pol else "Block"
            res[cur]["outbound"] = "Block" if "blockoutbound" in pol else "Allow"
    return res


# --- khoi phuc

def restore_routing_table(routes):
    for r in routes:
        try:
            dest, mask, gw, metric = (safe_arg(r.get(k)) for k in ("destination", "mask", "gateway", "metric"))
        except ValueError as e:
            log.warning("Bo qua route: %s", e)
            continue
        if dest and mask and gw:
            # `route print` ghi metric tu dong bang chu ("Default", tuy ngon ngu Windows). Gap chu thi bo, de Windows tu
            # dat.
            run_cmd(f"route add {dest} mask {mask} {gw}" + (f" metric {metric}" if metric.isdigit() else "") + " -p")
            log.info("Route %s/%s -> %s", dest, mask, gw)


def restore_hosts_file(content):
    if not content:
        log.info("Hosts trong ban backup rong, bo qua")
        return False
    if os.path.exists(HOSTS_PATH):
        try:
            with open(HOSTS_PATH, encoding="utf-8", errors="ignore") as f:
                old = f.read()
            with open(HOSTS_PATH + ".bak", "w", encoding="utf-8") as f:
                f.write(old)
        except OSError:
            pass
    with open(HOSTS_PATH, "w", encoding="utf-8") as f:
        f.write(content)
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
        # Doi %SystemRoot%... ra duong dan that. Bien khong biet thi con dau %, safe_arg se chan.
        parts.append(f'program="{safe_arg(os.path.expandvars(program))}"')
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
        log.warning("Khong tao lai duoc %d rule '%s': %s", len(errors), name, errors[0])
        if back:
            run_cmd(delete)
            for cmd in back:
                run_cmd(cmd)
            log.warning("Tra lai %d rule '%s' nhu truoc khi ap", len(back), name)
    for s in skipped:
        log.warning("Bo qua rule tuong lua %s", s)
    log.info("Firewall rule: tao lai %d, loi %d, giu nguyen %d, bo qua %d nhom", added, failed, unchanged, len(skipped))
    return {"added": added, "failed": failed, "unchanged": unchanged, "skipped": skipped}


def _share_key(s):
    return str(s.get("name", "")).lower(), str(s.get("path", "")).rstrip("\\/").lower()


def restore_network_shares(shares, current=None):
    """Share da dung ten va thu muc (theo current) thi khong xoa roi tao lai, vi lam vay mat quyen truy cap da dat cho
    no."""
    have = {_share_key(s): str(s.get("description") or "") for s in current or []}
    restored = 0
    for s in shares:
        try:
            name, path, desc = (safe_arg(s.get(k) or "") for k in ("name", "path", "description"))
        except ValueError as e:
            log.warning("Bo qua share: %s", e)
            continue
        if not name or not path:
            continue
        old = have.get(_share_key(s))
        if old == desc:
            restored += 1
            continue
        cmd = f'net share "{name}"'
        if old is None:
            if not os.path.exists(path):
                log.warning("Bo qua share '%s': %s khong ton tai", name, path)
                continue
            run_cmd(f"{cmd} /delete /y")
            # Chia se ca o "D:\" thi dau \ cuoi phai gap doi, khong thi no nuot mat dau nhay dong.
            cmd += f'="{path}' + ('\\"' if path.endswith("\\") else '"')
        if desc or old is not None:
            cmd += f' /remark:"{desc}"'
        restored += run_cmd(cmd)[1] == 0
    log.info("SMB share: %d/%d", restored, len(shares))


def restore_port_proxy(proxies):
    for p in proxies:
        try:
            la, lp, ca, cp = (safe_arg(p.get(k)) for k in ("listen_address", "listen_port",
                                                            "connect_address", "connect_port"))
        except ValueError as e:
            log.warning("Bo qua portproxy: %s", e)
            continue
        if lp and ca and cp:
            run_cmd(f"netsh interface portproxy add v4tov4 listenaddress={la or '0.0.0.0'} listenport={lp} "
                    f"connectaddress={ca} connectport={cp}")
            log.info("Portproxy %s:%s -> %s:%s", la, lp, ca, cp)


# --- go muc co tren may ma ban sao luu khong co, de cau hinh ve dung nhu luc sao luu

def remove_extra_routes(routes, current):
    """Khong dong toi route mac dinh 0.0.0.0 vi no thuoc cau hinh IPv4 cua card.

    Lenh xoa theo dich + mask, xoa ca route persistent khong con hoat dong, nen phai chay truoc khi them lai route cua
    ban sao luu."""
    keep = {(r.get("destination"), r.get("mask"), r.get("gateway")) for r in routes}
    for r in current:
        if (r.get("destination"), r.get("mask"), r.get("gateway")) in keep or r.get("destination") == "0.0.0.0":
            continue
        try:
            dest, mask = safe_arg(r.get("destination")), safe_arg(r.get("mask"))
        except ValueError as e:
            log.warning("Bo qua route: %s", e)
            continue
        if dest and mask:
            run_cmd(f"route delete {dest} mask {mask}")
            log.info("Go route thua %s/%s -> %s", dest, mask, r.get("gateway"))


def remove_extra_shares(shares, current):
    """Chi bo chia se, thu muc van con. Share he thong (ten ket thuc bang $) khong co trong ban chup nen khong bi dong
    toi."""
    keep = {str(s.get("name", "")).lower() for s in shares}
    for s in current:
        try:
            name = safe_arg(s.get("name", ""))
        except ValueError as e:
            log.warning("Bo qua share: %s", e)
            continue
        if name and name.lower() not in keep:
            run_cmd(f'net share "{name}" /delete /y')
            log.info("Go share thua %s", name)


def remove_extra_port_proxy(proxies, current):
    keep = {(str(p.get("listen_address")), str(p.get("listen_port"))) for p in proxies}
    for p in current:
        if (str(p.get("listen_address")), str(p.get("listen_port"))) in keep:
            continue
        try:
            la, lp = safe_arg(p.get("listen_address")), safe_arg(p.get("listen_port"))
        except ValueError as e:
            log.warning("Bo qua portproxy: %s", e)
            continue
        if lp:
            addr = f" listenaddress={la}" if la and la != "*" else ""  # '*' nghia la luc tao khong kem listenaddress
            run_cmd(f"netsh interface portproxy delete v4tov4{addr} listenport={lp}")
            log.info("Go portproxy thua %s:%s", la, lp)


def restore_network_advanced(na, current=None):
    """Chi khoi phuc nhung khoa co trong ban sao luu.

    current la network_advanced dang co tren may, cung dinh dang ban chup. Co no thi nhom rule tuong lua giong het duoc
    de yen; route, share, portproxy ma ban sao luu khong co thi go truoc khi them lai. Khong co current thi khong go
    gi."""
    if not na:
        return
    if not IS_WINDOWS:
        log.info("(bo qua - khong phai Windows) restore network_advanced: %s", list(na))
        return
    cur = current or {}
    steps = [("routing_table", remove_extra_routes, restore_routing_table), ("hosts_file", None, restore_hosts_file),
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
                log.error("Khoi phuc %s loi: %s", key, e)


def _names(items, limit=3):
    return ", ".join(items[:limit]) + (f" và {len(items) - limit} mục nữa" if len(items) > limit else "")


def compare_network_advanced(b, c):
    """Khac biet (chuoi) theo tung muc. Chi dem so luong thi khong thay truong hop mat mot route va thua mot route."""
    diffs = []
    for key, label, text in (
            ("routing_table", "route", lambda r: f"{r.get('destination')}/{r.get('mask')} qua {r.get('gateway')}"),
            ("network_shares", "SMB share", lambda s: f"{s.get('name')} ({str(s.get('path') or '').rstrip(chr(92))})"),
            ("port_proxy", "portproxy", lambda p: f"{p.get('listen_address')}:{p.get('listen_port')} tới "
                                                  f"{p.get('connect_address')}:{p.get('connect_port')}")):
        if key not in b:
            continue
        # Windows khong phan biet hoa thuong o ten share va duong dan
        want, have = ({text(x).lower(): text(x) for x in v} for v in (b[key], c.get(key) or []))
        extra = [v for k, v in have.items() if k not in want and not k.startswith("0.0.0.0/")]  # route mac dinh cua card
        for word, items in (("Thiếu", [v for k, v in want.items() if k not in have]), ("Thừa", extra)):
            if items:
                diffs.append(f"{word} {label}: {_names(items)}")
    if b.get("firewall_rules"):
        todo, skipped, _ = plan_firewall_rules(b["firewall_rules"], c.get("firewall_rules") or [])
        names = [n for n, _, _ in todo] + [s.partition(":")[0] for s in skipped]
        if names:
            diffs.append(f"Rule tường lửa khác: {_names(names)}")
    if "hosts_file" in b and b["hosts_file"] != c.get("hosts_file", ""):
        diffs.append("File hosts đã thay đổi")
    return diffs
