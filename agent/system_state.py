"""
Chup va khoi phuc cau hinh Windows: card mang, tuong lua, Defender, route, hosts, SMB share, portproxy.

Chup bang mot tien trinh PowerShell xuat JSON UTF-8. Khoi phuc bang netsh, dau vao deu qua buoc chan chen lenh.
"""
import ipaddress
import json
import logging
import platform

from agent import network_advanced, router_win
from agent.winexec import IS_WINDOWS, CaptureError, bare_arg, ps_str, read_json, run_cmd, run_ps, safe_arg
from shared.text import os_reason

log = logging.getLogger("agent.system")

NETWORK_COMPONENTS = ["ipv4", "ipv6", "firewall", "hosts", "shares", "route", "portproxy", "defender",
                      "router", "wifi", "proxy"]


# --- chup cau hinh

_PS_CAPTURE = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$want = @(__WANT__)
$r = [ordered]@{ failed = @() }
if ($want -contains 'adapters') {
  # Lay hang loat roi noi theo ifIndex (Get-NetIPConfiguration -Detailed cham gap ~15 lan)
  $ads = @{}; foreach ($n in @(Get-NetAdapter)) { $ads[[int]$n.ifIndex] = $n }
  $ifs = @{}; foreach ($i in @(Get-NetIPInterface)) { $ifs["$($i.ifIndex)-$([int]$i.AddressFamily)"] = $i }
  $dns = @{}; foreach ($d in @(Get-DnsClientServerAddress)) { $dns["$($d.InterfaceIndex)-$([int]$d.AddressFamily)"] = @($d.ServerAddresses) }
  # Card rut day co the khong con route trong bang dang chay, gateway dat tay thi van nam trong PersistentStore
  $gw = @{ DestinationPrefix = '0.0.0.0/0', '::/0' }
  $gws = @{}; foreach ($g in @(Get-NetRoute @gw) + @(Get-NetRoute @gw -PolicyStore PersistentStore)) {
    $k = "$($g.ifIndex)-$([int]$g.AddressFamily)"; if (-not $gws.ContainsKey($k)) { $gws[$k] = $g.NextHop } }
  $kept = @{}; foreach ($g in @(Get-NetRoute -DestinationPrefix '::/0' -PolicyStore PersistentStore)) { $kept[[int]$g.ifIndex] = $g.NextHop }
  $ips = @(Get-NetIPAddress | Where-Object { $ads.ContainsKey([int]$_.InterfaceIndex) })
  $list = New-Object System.Collections.ArrayList
  # Lay ca card chua co dia chi: vua chuyen ve DHCP thi vai giay sau moi duoc cap
  foreach ($idx in @($ads.Keys | Where-Object { $ifs["$_-2"] -or $ifs["$_-23"] } | Sort-Object)) {
    $na = $ads[$idx]
    $v4 = $ips | Where-Object { $_.InterfaceIndex -eq $idx -and [int]$_.AddressFamily -eq 2 } | Select-Object -First 1
    $v6 = $ips | Where-Object { $_.InterfaceIndex -eq $idx -and [int]$_.AddressFamily -eq 23 -and
                                $_.IPAddress -notlike 'fe80*' -and [string]$_.SuffixOrigin -ne 'Random' } | Select-Object -First 1
    # Dia chi va DNS dat tay: khoi phuc chi dat lai phan nay, phan con lai do DHCP hay router cap
    $own = @($ips | Where-Object { $_.InterfaceIndex -eq $idx -and $_.IPAddress -notlike 'fe80*' -and
                                   [string]$_.PrefixOrigin -eq 'Manual' })
    $reg = 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip{0}\Parameters\Interfaces\' ; $id = $na.InterfaceGuid
    $i4 = $ifs["$idx-2"]; $i6 = $ifs["$idx-23"]
    [void]$list.Add([ordered]@{
      name = $na.Name; mac = $na.MacAddress; status = [string]$na.Status; index = $idx
      v4_ip = $v4.IPAddress; v4_prefix = $v4.PrefixLength; v4_gateway = @($gws["$idx-2"])
      v4_dns = $dns["$idx-2"]; v4_dhcp = [string]$i4.Dhcp; v4_mtu = $i4.NlMtu
      v4_metric = $(if ([string]$i4.AutomaticMetric -eq 'Disabled') { $i4.InterfaceMetric } else { 0 })
      v4_manual = @($own | Where-Object { [int]$_.AddressFamily -eq 2 } | ForEach-Object { "$($_.IPAddress)/$($_.PrefixLength)" })
      v4_dns_static = [bool](Get-ItemProperty (($reg -f '') + $id)).NameServer
      v6_ip = $v6.IPAddress; v6_prefix = $v6.PrefixLength; v6_gateway = @($gws["$idx-23"]); v6_gateway_manual = $kept[$idx]
      v6_dns = $dns["$idx-23"]; v6_dhcp = [string]$i6.Dhcp
      v6_metric = $(if ([string]$i6.AutomaticMetric -eq 'Disabled') { $i6.InterfaceMetric } else { 0 })
      v6_manual = @($own | Where-Object { [int]$_.AddressFamily -eq 23 } | ForEach-Object { "$($_.IPAddress)/$($_.PrefixLength)" })
      v6_dns_static = [bool](Get-ItemProperty (($reg -f '6') + $id)).NameServer
    })
  }
  $r.adapters = $list
  if (-not $list.Count -or -not $ifs.Count) { $r.failed += 'Windows không trả về card mạng nào' }
}
if ($want -contains 'firewall') {
  try {
    # COM FwPolicy2: khong can nap module NetSecurity (~4 s) va doc duoc ca khi khong la admin
    $fw = New-Object -ComObject HNetCfg.FwPolicy2 -ErrorAction Stop
    $r.firewall_profiles = @(foreach ($p in @(@('Domain', 1), @('Private', 2), @('Public', 4))) {
      [ordered]@{ name = $p[0]; enabled = [string]$fw.FirewallEnabled($p[1])
        inbound = $(if ($fw.DefaultInboundAction($p[1]) -eq 1) { 'Allow' } else { 'Block' })
        outbound = $(if ($fw.DefaultOutboundAction($p[1]) -eq 0) { 'Block' } else { 'Allow' }) } })
    $proto = @{ 1 = 'ICMPv4'; 6 = 'TCP'; 17 = 'UDP'; 58 = 'ICMPv6'; 256 = 'Any' }
    $edge = @('no', 'yes', 'deferapp', 'deferuser')
    $r.firewall_rules = @($fw.Rules | Where-Object { $_.Enabled -and $_.Name -notlike '@*' } | ForEach-Object {
        $pr = @(); if ($_.Profiles -band 1) { $pr += 'Domain' }; if ($_.Profiles -band 2) { $pr += 'Private' }; if ($_.Profiles -band 4) { $pr += 'Public' }
        # Thuoc tinh netsh khong tao lai duoc: rule do bi bo qua khi ap lai (khong tao ban rong hon)
        $u = @()
        if ($_.Interfaces) { $u += 'interfaces' }
        if ($_.LocalAppPackageId) { $u += 'package' }
        if ($_.LocalUserOwner) { $u += 'owner' }
        if ($_.LocalUserAuthorizedList -or $_.RemoteUserAuthorizedList -or $_.RemoteMachineAuthorizedList) { $u += 'authorized' }
        if ($_.SecureFlags) { $u += 'ipsec' }
        [ordered]@{ Name = $_.Name; Direction = $(if ($_.Direction -eq 2) { 'Outbound' } else { 'Inbound' })
          Action = $(if ($_.Action -eq 1) { 'Allow' } else { 'Block' })
          Protocol = $(if ($proto.ContainsKey([int]$_.Protocol)) { $proto[[int]$_.Protocol] } else { [string]$_.Protocol })
          LocalPort = $(if ($_.LocalPorts -and $_.LocalPorts -ne '*') { $_.LocalPorts } else { 'Any' })
          RemotePort = $(if ($_.RemotePorts -and $_.RemotePorts -ne '*') { $_.RemotePorts } else { 'Any' })
          Profile = $(if ($pr.Count -eq 3 -or $pr.Count -eq 0) { 'Any' } else { $pr -join ', ' })
          Program = [string]$_.ApplicationName; Service = [string]$_.serviceName
          LocalIP = $(if ($_.LocalAddresses -and $_.LocalAddresses -ne '*') { $_.LocalAddresses } else { 'Any' })
          RemoteIP = $(if ($_.RemoteAddresses -and $_.RemoteAddresses -ne '*') { $_.RemoteAddresses } else { 'Any' })
          Icmp = $(if ($_.IcmpTypesAndCodes -and $_.IcmpTypesAndCodes -ne '*') { [string]$_.IcmpTypesAndCodes } else { '' })
          InterfaceType = [string]$_.InterfaceTypes
          Edge = $(if ($_.Direction -eq 1) { $edge[[int]$_.EdgeTraversalOptions] } else { '' })
          Unsupported = ($u -join ',') } })
  } catch { if ([string](Get-Service MpsSvc).Status -eq 'Running') { $r.failed += "tường lửa: $_" } }
}
if ($want -contains 'defender') {
  try { $p = Get-MpPreference -ErrorAction Stop
        $r.defender = [ordered]@{ realtime_enabled = -not $p.DisableRealtimeMonitoring
          behavior_enabled = -not $p.DisableBehaviorMonitoring; ioav_enabled = -not $p.DisableIOAVProtection
          available = $true } }
  catch { $r.defender = @{ available = $false } }
}
if ($want -contains 'route') {
  $r.routes = @(Get-NetRoute -AddressFamily IPv4 -PolicyStore PersistentStore -ErrorVariable bad | ForEach-Object {
    [ordered]@{ prefix = $_.DestinationPrefix; next_hop = $_.NextHop; metric = $_.RouteMetric; alias = $_.InterfaceAlias } })
  if ($bad -and $bad[0].CategoryInfo.Category -ne 'ObjectNotFound') { $r.failed += "route: $($bad[0])" }
  $r.route_print = (route print -4 | Out-String)
}
if ($want -contains 'shares') {
  try {
    # Lay ca share an nhu Home$, chi bo thu Windows tu quan ly: C$, ADMIN$, may in, thu muc cua vai tro Domain Controller
    $r.shares = @(Get-SmbShare -ErrorAction Stop | Where-Object { -not $_.Special -and
        [string]$_.ShareType -eq 'FileSystemDirectory' -and $_.Name -notin 'print$', 'SYSVOL', 'NETLOGON' } | ForEach-Object {
      [ordered]@{ Name = $_.Name; Path = $_.Path; Description = $_.Description; Security = $_.SecurityDescriptor
        Settings = [ordered]@{ FolderEnumerationMode = [string]$_.FolderEnumerationMode; CachingMode = [string]$_.CachingMode
          EncryptData = [bool]$_.EncryptData; ConcurrentUserLimit = [int]$_.ConcurrentUserLimit } } })
  } catch { if ([string](Get-Service LanmanServer).Status -eq 'Running') { $r.failed += "SMB share: $_" } }
}
if ($want -contains 'portproxy') { $r.portproxy_text = (netsh interface portproxy show all | Out-String) }
$r | ConvertTo-Json -Depth 6 -Compress
"""


def _as_list(x):
    if isinstance(x, list):
        return [v for v in x if v]
    return [x] if x else []


def prefix_to_mask(prefix):
    try:
        p = int(prefix)
        m = (0xFFFFFFFF << (32 - p)) & 0xFFFFFFFF
        return ".".join(str((m >> s) & 0xFF) for s in (24, 16, 8, 0))
    except (TypeError, ValueError):
        return "255.255.255.0"


def _adapters(raw, want_v4, want_v6):
    out = []
    for a in raw or []:
        if not (a.get("v4_ip") or a.get("v6_ip") or a.get("v4_dhcp") == "Enabled"):
            continue
        v4 = {"ip": a.get("v4_ip"), "prefix": a.get("v4_prefix"),
              "subnet_mask": prefix_to_mask(a["v4_prefix"]) if a.get("v4_prefix") is not None else None,
              "gateway": (_as_list(a.get("v4_gateway")) or [None])[0], "dns": _as_list(a.get("v4_dns")),
              "dhcp": "enabled" in str(a.get("v4_dhcp", "")).lower(),
              "manual": _as_list(a.get("v4_manual")), "dns_static": bool(a.get("v4_dns_static")),
              "metric": a.get("v4_metric") or 0, "mtu": a.get("v4_mtu")}
        v6 = {"ip": a.get("v6_ip"), "prefix": a.get("v6_prefix"), "subnet_mask": None,
              "gateway": (_as_list(a.get("v6_gateway")) or [None])[0], "gateway_manual": a.get("v6_gateway_manual"),
              "dns": _as_list(a.get("v6_dns")),
              "dhcp": "enabled" in str(a.get("v6_dhcp", "")).lower(),
              "manual": _as_list(a.get("v6_manual")), "dns_static": bool(a.get("v6_dns_static")),
              "metric": a.get("v6_metric") or 0}
        item = {"name": a.get("name"), "mac": a.get("mac"), "status": a.get("status"), "index": a.get("index")}
        if want_v4:
            item["ipv4"] = v4
            # Ghi them IPv4 o cap goc cho phan khoi phuc / so sanh van doc theo dinh dang cu
            item.update({k: v4[k] for k in ("ip", "prefix", "subnet_mask", "gateway", "dns", "dhcp")})
        if want_v6:
            item["ipv6"] = v6
        out.append(item)
    return out


def _firewall_profiles(raw):
    res = {}
    for p in raw or []:
        name = p.get("name")
        if name not in ("Domain", "Private", "Public"):
            continue
        en = str(p.get("enabled", "")).lower()
        inbound = p.get("inbound") if p.get("inbound") in ("Block", "Allow") else "Block"
        outbound = p.get("outbound") if p.get("outbound") in ("Block", "Allow") else "Allow"
        res[name] = {"enabled": en in ("true", "1", "notconfigured"), "inbound": inbound, "outbound": outbound}
    return res


def _routes(raw_routes, route_print):
    routes, seen = [], set()
    for r in raw_routes or []:
        dest, _, plen = str(r.get("prefix", "")).partition("/")
        item = {"destination": dest, "mask": prefix_to_mask(plen or 32), "gateway": r.get("next_hop"),
                "metric": r.get("metric", 1), "persistent": True, "alias": r.get("alias")}
        key = (item["destination"], item["mask"], item["gateway"])
        if dest and key not in seen:
            seen.add(key)
            routes.append(item)
    for item in network_advanced.parse_route_print(route_print or ""):
        key = (item["destination"], item["mask"], item["gateway"])
        if key not in seen:
            seen.add(key)
            routes.append(item)
    return routes


def _read_hosts():
    try:
        return network_advanced.read_hosts()
    except FileNotFoundError:
        return ""
    except OSError as e:
        raise CaptureError(f"hosts: {os_reason(e)}") from e


def _firewall_rule(r):
    """Doi rule PowerShell tra ve sang dang luu.

    Giu du pham vi (chuong trinh, dich vu, dia chi, profile, ICMP...) de luc ap lai khong ra rule rong hon ban goc.
    'fmt' danh dau ban chup co pham vi, ban cu khong co thi khong ap lai."""
    def s(key, default=""):
        v = r.get(key)
        return default if v is None or v == "" else str(v)
    return {"name": s("Name"), "direction": s("Direction"), "action": s("Action"), "protocol": s("Protocol"),
            "localport": s("LocalPort", "Any"), "remoteport": s("RemotePort", "Any"), "profile": s("Profile", "Any"),
            "enabled": True, "program": s("Program"), "service": s("Service"), "localip": s("LocalIP", "Any"),
            "remoteip": s("RemoteIP", "Any"), "icmp": s("Icmp"), "interfacetype": s("InterfaceType", "All"),
            "edge": s("Edge"), "unsupported": s("Unsupported"), "fmt": network_advanced.FIREWALL_RULE_FORMAT}


def capture_system_state(components=None):
    """Chup cau hinh cua cac thanh phan duoc chon, None la tat ca. Khoa nao khong co trong ket qua nghia la thanh phan do
    khong duoc sao luu. Khong doc duoc thi nem CaptureError."""
    comps = list(components or NETWORK_COMPONENTS)
    state = {"platform": platform.platform(), "hostname": platform.node(), "components": comps}
    want = set()
    if "ipv4" in comps or "ipv6" in comps:
        want.add("adapters")
    for c in ("firewall", "defender", "route", "shares", "portproxy"):
        if c in comps:
            want.add(c)

    data = {}
    if want and IS_WINDOWS:
        data = read_json(_PS_CAPTURE.replace("__WANT__", ",".join(f"'{w}'" for w in sorted(want))))

    if "adapters" in want:
        state["adapters"] = _adapters(data.get("adapters"), "ipv4" in comps, "ipv6" in comps)
    if "firewall" in comps:
        state["firewall"] = _firewall_profiles(data.get("firewall_profiles"))
    if "defender" in comps:
        state["defender"] = data.get("defender") or {"available": False}

    na = {}
    if "route" in comps:
        na["routing_table"] = _routes(data.get("routes"), data.get("route_print"))
    if "hosts" in comps:
        na["hosts_file"] = _read_hosts()
    if "firewall" in comps:
        na["firewall_rules"] = [_firewall_rule(r) for r in data.get("firewall_rules") or []]
    if "shares" in comps:
        na["share_fmt"] = network_advanced.SHARE_FORMAT
        na["network_shares"] = [{"name": s.get("Name", ""), "path": s.get("Path", ""), "description": s.get("Description") or "",
                                 "security": s.get("Security"), "settings": s.get("Settings")} for s in data.get("shares") or []]
    if "portproxy" in comps:
        na["port_proxy"] = network_advanced.parse_portproxy(data.get("portproxy_text") or "")
    if na:
        state["network_advanced"] = na
    # router, wifi, proxy dung mot tien trinh PowerShell rieng, chi chay khi duoc chon
    state.update(router_win.capture(comps))
    return state


# --- khoi phuc

def _family(a, fam):
    v = a.get(fam)
    if v is None and fam == "ipv4" and a.get("ip") is not None:  # dinh dang cu ghi IPv4 thang o card
        v = {k: a.get(k) for k in ("ip", "prefix", "gateway", "dns", "dhcp", "subnet_mask")}
    # Dat IP tay luc card dang rut day thi Windows van ghi DHCP bat, nhin dia chi moi biet
    if fam == "ipv4" and v and v.get("dhcp") and v.get("manual") and a.get("status") != "Up":
        v = {**v, "dhcp": False, "still_dhcp": True}
    return v


def _own_settings(fam, v):
    """Phan dat tay cua card. Dia chi, gateway, DNS do DHCP hay router cap thi khong tinh vi moi lan cap mot khac.

    'sure' la ban chup co ghi dia chi nao dat tay. Ban sao luu cu va profile go tay khong ghi, phai suy tu 'dhcp'."""
    auto, sure = bool(v.get("dhcp")), "manual" in v
    if sure:
        addr = v["manual"]
    elif auto or not v.get("ip") or v["ip"].lower().startswith("fe80"):
        addr = []
    else:
        prefix = v.get("prefix")
        if prefix is None:
            try:
                prefix = ipaddress.ip_network(f"0.0.0.0/{v.get('subnet_mask')}").prefixlen
            except ValueError:
                prefix = 24 if fam == "ipv4" else 64
        addr = [f"{v['ip']}/{prefix}"]
    # Card IPv6 ghi DHCP bat ca khi gateway dat tay, nen gateway do duoc ghi rieng. Ban sao luu cu khong co muc nay.
    gateway = v.get("gateway_manual", None if auto else v.get("gateway")) or None
    # fec0:0:0:ffff::1..3 la dia chi Windows tu dien khi card chua co DNS IPv6
    dns = [d for d in v.get("dns") or [] if not d.lower().startswith("fec0:0:0:ffff::")]
    return {"auto": auto, "sure": sure, "still_dhcp": "still_dhcp" in v, "addr": [] if auto and fam == "ipv4" else addr,
            "gateway": gateway, "knows_gateway": fam == "ipv4" or not auto or "gateway_manual" in v,
            "dns": dns if v.get("dns_static", not auto) else [], "metric": v.get("metric"), "mtu": v.get("mtu")}


def _addr_diff(want, have):
    """(dia chi thieu, dia chi thua) so voi ban sao luu. Khong chac thi khong coi dia chi nao la thua."""
    return ([x for x in want["addr"] if x not in have["addr"]],
            [x for x in have["addr"] if x not in want["addr"]] if want["sure"] else [])


def _link_diff(want, have):
    """Metric (0 la tu dong) va MTU khac ban sao luu. Ban sao luu cu khong ghi thi khong xet."""
    return {k: want[k] for k in ("metric", "mtu") if want[k] is not None and have.get(k) != want[k]}


def _word(v):
    return {True: "bật", False: "tắt", None: "không có"}.get(v, v)


def _show(side, key):
    v = side[key]
    if key == "auto":
        return _word(v)
    return (", ".join(v) if isinstance(v, list) else v) or ("tự động" if side["auto"] else "không có")


def card_changes(b, c, families=("ipv4", "ipv6")):
    """Khac biet (chuoi) giua card trong ban sao luu va card hien tai, chi xet phan dat tay."""
    out = []
    for fam in families:
        v = _family(b, fam)
        if not v:
            continue
        want, have = _own_settings(fam, v), _own_settings(fam, _family(c, fam) or {})
        switched = want["auto"] != have["auto"]
        changed = {"auto": switched, "addr": switched or any(_addr_diff(want, have)),
                   "gateway": want["knows_gateway"] and want["gateway"] != have["gateway"], "dns": want["dns"] != have["dns"]}
        out += [f"IPv{fam[-1]} {label}: {_show(have, key)} -> {_show(want, key)}"
                for key, label in (("auto", "DHCP"), ("addr", "địa chỉ"), ("gateway", "gateway"), ("dns", "DNS"))
                if changed[key]]
        out += [f"IPv{fam[-1]} {label}: {have[key] or 'tự động'} -> {want[key] or 'tự động'}"
                for key, label in (("metric", "metric"), ("mtu", "MTU")) if key in _link_diff(want, have)]
    return out


def firewall_changes(b, c):
    return [f"{prof}{label}: {_word(c.get(prof, {}).get(k))} -> {_word(want[k])}" for prof, want in b.items()
            for k, label in (("enabled", ""), ("inbound", " chiều vào"), ("outbound", " chiều ra"))
            if k in want and want[k] != c.get(prof, {}).get(k)]


def restore_network_adapter(a, current=None):
    """Dua card ve nhu ban sao luu. current la card do luc nay: co no thi chi chay lenh cho phan khac, card dang noi toi
    server khong bi dat lai vo co. Khong co thi dat lai het."""
    if not IS_WINDOWS:
        log.info("Không phải Windows, bỏ qua khôi phục card %s", a.get("name"))
        return
    name = safe_arg(a.get("name"))
    if not name:
        return
    for fam, fn in (("ipv4", _restore_ipv4), ("ipv6", _restore_ipv6)):
        v = _family(a, fam)
        if not v or not (v.get("ip") or v.get("dhcp") or "manual" in v):  # ban cu khong ghi 'manual' thi khong biet gi de go
            continue
        want = _own_settings(fam, v)
        for x in (*want["addr"], want["gateway"], *want["dns"]):
            bare_arg(x)  # chan truoc lenh dau tien, khong de card doi duoc nua chung
        have = _own_settings(fam, _family(current, fam) or {}) if current else None
        fn(name, want, have)
        if have is None or want["dns"] != have["dns"]:
            _restore_dns(fam, name, want)
        _restore_link(fam, a["name"], _link_diff(want, have or {}))


def _restore_ipv4(name, want, have):
    if want["auto"]:
        if have and have["still_dhcp"]:  # voi Windows card da la DHCP, "source=dhcp" khong go dia chi dat tay
            for x in have["addr"]:
                run_cmd(f'netsh interface ipv4 delete address name="{name}" address={bare_arg(x).partition("/")[0]} gateway=all')
            log.info("%s IPv4 -> DHCP, gỡ %s", name, have["addr"])
        elif not have or not have["auto"]:
            run_cmd(f'netsh interface ipv4 set address name="{name}" source=dhcp')
            log.info("%s IPv4 -> DHCP", name)
        return
    if have and not have["auto"] and want["gateway"] == have["gateway"] and not any(_addr_diff(want, have)):
        return
    # "set address" xoa het dia chi cu, nen dia chi thu hai tro di phai them lai
    for i, x in enumerate(want["addr"]):
        ip, _, prefix = x.partition("/")
        head = f'netsh interface ipv4 add address name="{name}"' if i else f'netsh interface ipv4 set address name="{name}" static'
        run_cmd(f"{head} {ip} {prefix_to_mask(prefix)}" + (f" {want['gateway']} 1" if want["gateway"] and not i else ""))
    log.info("%s IPv4 -> %s gw=%s", name, want["addr"], want["gateway"])


def _restore_ipv6(name, want, have):
    if want["auto"] and not (have and have["auto"]):
        run_cmd(f'netsh interface ipv6 set interface "{name}" routerdiscovery=enabled')
    # "set address" chi sua dia chi da co, them moi phai dung "add address"
    missing, extra = _addr_diff(want, have) if have else (want["addr"], [])
    for x in extra:
        run_cmd(f'netsh interface ipv6 delete address interface="{name}" address={bare_arg(x).partition("/")[0]}')
    for x in missing:
        run_cmd(f'netsh interface ipv6 add address interface="{name}" address={x}')
    old = have["gateway"] if have else None
    if want["knows_gateway"] and want["gateway"] != old:
        if old:
            run_cmd(f'netsh interface ipv6 delete route ::/0 "{name}" {bare_arg(old)}')
        if want["gateway"]:
            run_cmd(f'netsh interface ipv6 add route ::/0 "{name}" {want["gateway"]}')
    log.info("%s IPv6 -> %s, thừa %s", name, want["addr"] or "tự động", extra)


def _restore_dns(fam, name, want):
    # validate=no: khong co no thi netsh hoi thu tung DNS, card rut day phai cho rat lau
    first, *rest = want["dns"] or [None]
    run_cmd(f'netsh interface {fam} set dnsservers name="{name}" '
            + (f"static {first} primary validate=no" if first else "source=dhcp" if want["auto"] else "static none"))
    for i, d in enumerate(rest, 2):
        run_cmd(f'netsh interface {fam} add dnsservers name="{name}" {d} index={i} validate=no')


def _restore_link(fam, name, diff):
    args = f"-InterfaceMetric {int(diff['metric'])}" if diff.get("metric") else "-AutomaticMetric Enabled" if "metric" in diff else ""
    if diff.get("mtu"):
        args += f" -NlMtuBytes {int(diff['mtu'])}"
    if args:
        run_ps(f"Set-NetIPInterface -InterfaceAlias {ps_str(name)} -AddressFamily IPv{fam[-1]} {args.strip()}")
        log.info("%s IPv%s %s", name, fam[-1], args.strip())


def restore_firewall_state(fw):
    if not IS_WINDOWS:
        return True
    for prof, s in fw.items():
        p = {"Domain": "domain", "Private": "private", "Public": "public"}.get(prof)
        if not p:
            continue
        run_cmd(f"netsh advfirewall set {p}profile state {'on' if s.get('enabled') else 'off'}")
        inbound = "block" if str(s.get("inbound", "Block")).lower() == "block" else "allow"
        outbound = "block" if str(s.get("outbound", "Allow")).lower() == "block" else "allow"
        run_cmd(f"netsh advfirewall set {p}profile firewallpolicy {inbound}inbound,{outbound}outbound")
        log.info("Firewall %s -> %s", prof, "on" if s.get("enabled") else "off")
    return True


def restore_defender_state(d):
    if not IS_WINDOWS or not d.get("available"):
        return True
    flag = {True: "$false", False: "$true"}
    script = (f"Set-MpPreference -DisableRealtimeMonitoring {flag[bool(d.get('realtime_enabled'))]} -ErrorAction SilentlyContinue;"
              f"Set-MpPreference -DisableBehaviorMonitoring {flag[bool(d.get('behavior_enabled'))]} -ErrorAction SilentlyContinue;"
              f"Set-MpPreference -DisableIOAVProtection {flag[bool(d.get('ioav_enabled'))]} -ErrorAction SilentlyContinue")
    run_ps(script)
    log.info("Defender -> realtime=%s", d.get("realtime_enabled"))
    return True


def _capture_before_restore(state):
    """Doc cau hinh dang co, cung dinh dang ban chup, de chi ap phan khac: card va nhom rule tuong lua khong doi thi de
    yen; route, share, portproxy ma ban sao luu khong co thi go."""
    na = state.get("network_advanced") or {}
    comps = [c for c, key in (("route", "routing_table"), ("shares", "network_shares"), ("portproxy", "port_proxy"))
             if key in na]
    if na.get("firewall_rules"):
        comps.append("firewall")
    if state.get("adapters"):
        comps += ["ipv4", "ipv6"]
    if state.get("router"):
        comps.append("router")
    try:
        return capture_system_state(comps) if comps else {}
    except CaptureError as e:
        log.warning("%s. Vẫn áp bản sao lưu, không gỡ mục thừa", e)
        return {}


def each_route_once(state, current, comps=("ipv4", "ipv6", "route", "router")):
    """Ban sao luu voi moi route chi con o mot phan.

    Windows giu gateway dat tay cua card nhu mot persistent route, con phan router chup lai ca nhung route cua phan route.
    De nguyen thi mot thay doi hien ba lan, va lenh them route chay ca cho route vua duoc dat. Route co o phan khac roi thi
    danh dau by_card trong bang route. Card khong con tren may thi de phan route lo, vi phan router them route theo ten
    card."""
    na, router = state.get("network_advanced") or {}, state.get("router") or {}

    def key(r):
        return str(r.get("prefix") or network_advanced.route_prefix(r)), str(r.get("next_hop") or r.get("gateway"))
    gateways = {("0.0.0.0/0" if fam == "ipv4" else "::/0", str(_own_settings(fam, v)["gateway"]))
                for a in state.get("adapters") or [] for fam in ("ipv4", "ipv6") if fam in comps and (v := _family(a, fam))}
    table = {key(r) for r in na.get("routing_table") or []} if "route" in comps else set()
    cards = {f.get("alias") for f in (current.get("router") or {}).get("forwarding") or []}
    routes = [r for r in router.get("routes") or []
              if key(r) not in gateways and (r.get("alias") in cards or key(r) not in table)] if "router" in comps else []
    elsewhere = gateways | {key(r) for r in routes}
    state = dict(state)
    if "routing_table" in na:
        state["network_advanced"] = {**na, "routing_table": [dict(r, by_card=True) if key(r) in elsewhere else r
                                                             for r in na["routing_table"]]}
    if "routes" in router:
        state["router"] = {**router, "routes": routes}
    return state


def restore_system_state(state):
    """Chi khoi phuc thanh phan co trong ban sao luu.

    Ap xong thi doc lai va tra ve danh sach khac biet con lai. Netsh bi tu choi (thieu quyen quan tri), Tamper Protection
    chan, card da go ra khoi may deu khong nem loi, chi so lai moi biet."""
    if IS_WINDOWS and state.get("adapters") == []:
        # Ban cu gap PowerShell loi van ghi: khong card, khong share, tuong lua tat. Ap vao la go sach va tat tuong lua.
        return ["Bản sao lưu không có card mạng nào vì lúc đó không đọc được cấu hình Windows, nên không áp cấu hình"]
    current = _capture_before_restore(state)
    want = each_route_once(state, current)
    cards = {str(c.get("name")).lower(): c for c in current.get("adapters") or []}
    steps = []
    if "adapters" in want:
        steps += [(f"card {a.get('name')}", lambda a: restore_network_adapter(a, cards.get(str(a.get("name")).lower())), a)
                  for a in want["adapters"]]
    if "firewall" in want:
        steps.append(("firewall", restore_firewall_state, want["firewall"]))
    if "defender" in want:
        steps.append(("defender", restore_defender_state, want["defender"]))
    # Phan router di truoc vi no them route theo ten card. `route add` cua phan sau doi gateway phai toi duoc luc do.
    if any(k in want for k in router_win.COMPONENTS):
        steps.append(("router Windows", lambda s: router_win.restore(s, current), want))
    if want.get("network_advanced"):
        steps.append(("mạng nâng cao",
                      lambda na: network_advanced.restore_network_advanced(na, current.get("network_advanced")),
                      want["network_advanced"]))
    for label, fn, arg in steps:
        try:
            fn(arg)
        except Exception as e:  # noqa: BLE001 - mot muc loi khong chan cac muc khac
            log.error("Khôi phục %s lỗi: %s", label, e)
    left = differences(state) if IS_WINDOWS else []
    for x in left:
        log.warning("Còn khác bản sao lưu: %s", x)
    return left


def differences(state):
    """Khac biet giua ban sao luu va may luc nay. Khong doc duoc may thi tra ve ly do: phan file van phai chay tiep."""
    try:
        return compare_system_state(state, capture_system_state(state.get("components")))
    except CaptureError as e:
        return [str(e)]


def compare_system_state(backup_state, current_state):
    """Danh sach khac biet (chuoi) giua luc sao luu va hien tai, moi muc mot dong."""
    backup_state, diffs = each_route_once(backup_state, current_state), []
    cur = {str(a.get("name")).lower(): a for a in current_state.get("adapters", [])}
    for b in backup_state.get("adapters", []):
        c = cur.get(str(b.get("name")).lower())
        diffs += [f"Card '{b.get('name')}' {x}" for x in (card_changes(b, c) if c else ["không còn tồn tại"])]
    diffs += [f"Firewall {x}" for x in firewall_changes(backup_state.get("firewall", {}), current_state.get("firewall", {}))]
    if backup_state.get("defender", {}).get("available"):
        bd, cd = backup_state["defender"], current_state.get("defender", {})
        for k, label in (("realtime_enabled", "realtime"), ("behavior_enabled", "behavior"), ("ioav_enabled", "IOAV")):
            if bd.get(k) != cd.get(k):
                diffs.append(f"Defender {label}: {_word(cd.get(k))} -> {_word(bd.get(k))}")
    if backup_state.get("network_advanced") and current_state.get("network_advanced"):
        diffs += network_advanced.compare_network_advanced(backup_state["network_advanced"],
                                                           current_state["network_advanced"])
    diffs += router_win.compare(backup_state, current_state)
    return diffs


if __name__ == "__main__":
    import sys
    import time
    t = time.perf_counter()
    st = capture_system_state(sys.argv[1:] or None)
    print(json.dumps(st, indent=2, ensure_ascii=False, default=str))
    print(f"# {time.perf_counter() - t:.2f} s", file=sys.stderr)
