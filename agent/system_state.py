"""
Chup va khoi phuc cau hinh Windows: card mang, tuong lua, Defender, route, hosts, SMB share, portproxy.

Chup bang mot tien trinh PowerShell xuat JSON UTF-8. Khoi phuc bang netsh, dau vao deu qua buoc chan chen lenh.
"""
import ipaddress
import json
import logging
import platform

from agent import network_advanced, router_win
from agent.winexec import IS_WINDOWS, run_cmd, run_ps, safe_arg

log = logging.getLogger("agent.system")

NETWORK_COMPONENTS = ["ipv4", "ipv6", "firewall", "hosts", "shares", "route", "portproxy", "defender",
                      "router", "wifi", "proxy"]


# --- chup cau hinh

_PS_CAPTURE = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$want = @(__WANT__)
$r = [ordered]@{}
if ($want -contains 'adapters') {
  # Lay hang loat roi noi theo ifIndex (Get-NetIPConfiguration -Detailed cham gap ~15 lan)
  $ads = @{}; foreach ($n in @(Get-NetAdapter)) { $ads[[int]$n.ifIndex] = $n }
  $ifs = @{}; foreach ($i in @(Get-NetIPInterface)) { $ifs["$($i.ifIndex)-$([int]$i.AddressFamily)"] = $i }
  $dns = @{}; foreach ($d in @(Get-DnsClientServerAddress)) { $dns["$($d.InterfaceIndex)-$([int]$d.AddressFamily)"] = @($d.ServerAddresses) }
  # Card rut day co the khong con route trong bang dang chay, gateway dat tay thi van nam trong PersistentStore
  $gw = @{ DestinationPrefix = '0.0.0.0/0', '::/0' }
  $gws = @{}; foreach ($g in @(Get-NetRoute @gw) + @(Get-NetRoute @gw -PolicyStore PersistentStore)) {
    $k = "$($g.ifIndex)-$([int]$g.AddressFamily)"; if (-not $gws.ContainsKey($k)) { $gws[$k] = $g.NextHop } }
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
    [void]$list.Add([ordered]@{
      name = $na.Name; mac = $na.MacAddress; status = [string]$na.Status; index = $idx
      v4_ip = $v4.IPAddress; v4_prefix = $v4.PrefixLength; v4_gateway = @($gws["$idx-2"])
      v4_dns = $dns["$idx-2"]; v4_dhcp = [string]$ifs["$idx-2"].Dhcp
      v4_manual = @($own | Where-Object { [int]$_.AddressFamily -eq 2 } | ForEach-Object { "$($_.IPAddress)/$($_.PrefixLength)" })
      v4_dns_static = [bool](Get-ItemProperty (($reg -f '') + $id)).NameServer
      v6_ip = $v6.IPAddress; v6_prefix = $v6.PrefixLength; v6_gateway = @($gws["$idx-23"])
      v6_dns = $dns["$idx-23"]; v6_dhcp = [string]$ifs["$idx-23"].Dhcp
      v6_manual = @($own | Where-Object { [int]$_.AddressFamily -eq 23 } | ForEach-Object { "$($_.IPAddress)/$($_.PrefixLength)" })
      v6_dns_static = [bool](Get-ItemProperty (($reg -f '6') + $id)).NameServer
    })
  }
  $r.adapters = $list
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
    $all = @($fw.Rules | Where-Object { $_.Enabled -and $_.Name -notlike '@*' })
    # __FWLIMIT__ ten dau (mac dinh 100), lay tron nhom cung ten: ap lai xoa theo ten roi them ca nhom
    $keep = @{}; foreach ($x in $all) { if ($keep.Count -ge __FWLIMIT__) { break }; $keep[$x.Name] = 1 }
    $r.firewall_rules = @($all | Where-Object { $keep.ContainsKey($_.Name) } | ForEach-Object {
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
  } catch {
    $r.firewall_profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore | ForEach-Object {
      [ordered]@{ name = [string]$_.Name; enabled = [string]$_.Enabled
                  inbound = [string]$_.DefaultInboundAction; outbound = [string]$_.DefaultOutboundAction } })
    $rules = @(Get-NetFirewallRule -Enabled True | Where-Object { $_.DisplayName -notlike '@*' })
    $keep = @{}; foreach ($x in $rules) { if ($keep.Count -ge __FWLIMIT__) { break }; $keep[$x.DisplayName] = 1 }
    $rules = @($rules | Where-Object { $keep.ContainsKey($_.DisplayName) })
    function Get-FwFilter($cmd) {
      $h = @{}
      try { & $cmd -All -ErrorAction Stop | ForEach-Object { $h[$_.InstanceID] = $_ } }
      catch { foreach ($f in @($rules | & $cmd)) { $h[$f.InstanceID] = $f } }
      return $h
    }
    function Join-FwList($v) { (@($v) | Where-Object { "$_" -ne '' }) -join ',' }
    $pf = Get-FwFilter 'Get-NetFirewallPortFilter'; $af = Get-FwFilter 'Get-NetFirewallAddressFilter'
    $apf = Get-FwFilter 'Get-NetFirewallApplicationFilter'; $sf = Get-FwFilter 'Get-NetFirewallServiceFilter'
    $tf = Get-FwFilter 'Get-NetFirewallInterfaceTypeFilter'; $nf = Get-FwFilter 'Get-NetFirewallInterfaceFilter'
    $sec = Get-FwFilter 'Get-NetFirewallSecurityFilter'
    $edgeMap = @{ Block = 'no'; Allow = 'yes'; DeferToApp = 'deferapp'; DeferToUser = 'deferuser' }
    $r.firewall_rules = @($rules | ForEach-Object { $id = $_.Name
      $f = $pf[$id]; $a = $af[$id]; $p = $apf[$id]; $s = $sf[$id]; $t = $tf[$id]; $i = $nf[$id]; $c = $sec[$id]
      $u = @()
      if (-not ($f -and $a -and $p -and $s -and $t -and $i -and $c)) { $u += 'unknown' }
      if ($i -and (Join-FwList $i.InterfaceAlias) -ne 'Any') { $u += 'interfaces' }
      if ($p -and $p.Package) { $u += 'package' }
      if ($_.Owner) { $u += 'owner' }
      if ($c -and ("$($c.LocalUser)" -ne 'Any' -or "$($c.RemoteUser)" -ne 'Any' -or "$($c.RemoteMachine)" -ne 'Any')) { $u += 'authorized' }
      if ($c -and "$($c.Authentication)" -ne 'NotRequired') { $u += 'ipsec' }
      [ordered]@{ Name = $_.DisplayName; Direction = [string]$_.Direction; Action = [string]$_.Action
                  Protocol = [string]$f.Protocol; LocalPort = (Join-FwList $f.LocalPort)
                  RemotePort = (Join-FwList $f.RemotePort); Profile = [string]$_.Profile
                  Program = $(if ($p -and "$($p.Program)" -ne 'Any') { [string]$p.Program } else { '' })
                  Service = $(if ($s -and "$($s.Service)" -ne 'Any') { [string]$s.Service } else { '' })
                  LocalIP = (Join-FwList $a.LocalAddress); RemoteIP = (Join-FwList $a.RemoteAddress)
                  Icmp = $(if ($f -and "$($f.IcmpType)" -ne 'Any') { Join-FwList $f.IcmpType } else { '' })
                  InterfaceType = $(if ($t) { [string]$t.InterfaceType } else { '' })
                  Edge = $(if ("$($_.Direction)" -eq 'Inbound') { $edgeMap["$($_.EdgeTraversalPolicy)"] } else { '' })
                  Unsupported = ($u -join ',') } })
  }
}
if ($want -contains 'defender') {
  try { $p = Get-MpPreference -ErrorAction Stop
        $r.defender = [ordered]@{ realtime_enabled = -not $p.DisableRealtimeMonitoring
          behavior_enabled = -not $p.DisableBehaviorMonitoring; ioav_enabled = -not $p.DisableIOAVProtection
          available = $true } }
  catch { $r.defender = @{ available = $false } }
}
if ($want -contains 'route') {
  $r.routes = @(Get-NetRoute -AddressFamily IPv4 -PolicyStore PersistentStore | ForEach-Object {
    [ordered]@{ prefix = $_.DestinationPrefix; next_hop = $_.NextHop; metric = $_.RouteMetric } })
  $r.route_print = (route print -4 | Out-String)
}
if ($want -contains 'shares') {
  $r.shares = @(Get-SmbShare | Where-Object { $_.Name -notlike '*$' } | ForEach-Object {
    [ordered]@{ Name = $_.Name; Path = $_.Path; Description = $_.Description } })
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


def detect_network_mode(ip):
    """Doan che do mang theo dai IP cua lab VMware."""
    if not ip or ip.count(".") != 3:
        return "Unknown"
    if ip.startswith(("192.168.10.", "192.168.146.", "192.168.137.")):
        return "Host-only"
    if ip.startswith("192.168.") and ip.split(".")[2] in ("80", "100", "110", "44"):
        return "NAT"
    if ip.startswith("100."):
        return "Tailscale"
    return "Unknown"


def _adapters(raw, want_v4, want_v6):
    out = []
    for a in raw or []:
        if not (a.get("v4_ip") or a.get("v6_ip") or a.get("v4_dhcp") == "Enabled"):
            continue
        v4 = {"ip": a.get("v4_ip"), "prefix": a.get("v4_prefix"),
              "subnet_mask": prefix_to_mask(a["v4_prefix"]) if a.get("v4_prefix") is not None else None,
              "gateway": (_as_list(a.get("v4_gateway")) or [None])[0], "dns": _as_list(a.get("v4_dns")),
              "dhcp": "enabled" in str(a.get("v4_dhcp", "")).lower(),
              "manual": _as_list(a.get("v4_manual")), "dns_static": bool(a.get("v4_dns_static"))}
        v6 = {"ip": a.get("v6_ip"), "prefix": a.get("v6_prefix"), "subnet_mask": None,
              "gateway": (_as_list(a.get("v6_gateway")) or [None])[0], "dns": _as_list(a.get("v6_dns")),
              "dhcp": "enabled" in str(a.get("v6_dhcp", "")).lower(),
              "manual": _as_list(a.get("v6_manual")), "dns_static": bool(a.get("v6_dns_static"))}
        item = {"name": a.get("name"), "mac": a.get("mac"), "status": a.get("status"),
                "index": a.get("index"), "mode": detect_network_mode(v4["ip"])}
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
    return res or network_advanced.firewall_profiles_netsh()


def _routes(raw_routes, route_print):
    routes, seen = [], set()
    for r in raw_routes or []:
        dest, _, plen = str(r.get("prefix", "")).partition("/")
        item = {"destination": dest, "mask": prefix_to_mask(plen or 32), "gateway": r.get("next_hop"),
                "metric": r.get("metric", 1), "persistent": True}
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
    if not IS_WINDOWS:
        return ""
    try:
        with open(network_advanced.HOSTS_PATH, encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError as e:
        log.warning("Khong doc duoc hosts: %s", e)
        return ""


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


def capture_system_state(components=None, firewall_rule_limit=100):
    """
    Chup cau hinh cua cac thanh phan duoc chon, None la tat ca. Khoa nao khong co trong ket qua nghia la thanh phan do
    khong duoc sao luu.

    firewall_rule_limit la so ten rule tuong lua toi da, moi ten lay tron nhom, None la lay het. So voi ban sao luu de
    ap lai thi phai lay het, khong thi xoa nham rule nam ngoai danh sach so sanh.
    """
    comps = [c for c in (components or NETWORK_COMPONENTS)]
    state = {"platform": platform.platform(), "hostname": platform.node(), "components": list(comps)}
    want = set()
    if "ipv4" in comps or "ipv6" in comps:
        want.add("adapters")
    for c in ("firewall", "defender", "route", "shares", "portproxy"):
        if c in comps:
            want.add(c)

    data = {}
    if want and IS_WINDOWS:
        limit = 1_000_000 if firewall_rule_limit is None else max(1, int(firewall_rule_limit))
        out, _ = run_ps(_PS_CAPTURE.replace("__WANT__", ",".join(f"'{w}'" for w in sorted(want)))
                        .replace("__FWLIMIT__", str(limit)))
        try:
            data = json.loads(out) if out.strip() else {}
        except json.JSONDecodeError:
            log.warning("Khong doc duoc JSON tu PowerShell: %s", out[:200])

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
        na["network_shares"] = [{"name": s.get("Name", ""), "path": s.get("Path", ""),
                                 "description": s.get("Description") or ""} for s in data.get("shares") or []]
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
    # fec0:0:0:ffff::1..3 la dia chi Windows tu dien khi card chua co DNS IPv6
    dns = [d for d in v.get("dns") or [] if not d.lower().startswith("fec0:0:0:ffff::")]
    return {"auto": auto, "sure": sure, "addr": [] if auto and fam == "ipv4" else addr,
            "gateway": None if auto else v.get("gateway") or None, "dns": dns if v.get("dns_static", not auto) else []}


def _addr_diff(want, have):
    """(dia chi thieu, dia chi thua) so voi ban sao luu. Khong chac thi khong coi dia chi nao la thua."""
    return ([x for x in want["addr"] if x not in have["addr"]],
            [x for x in have["addr"] if x not in want["addr"]] if want["sure"] else [])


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
                   "gateway": want["gateway"] != have["gateway"], "dns": want["dns"] != have["dns"]}
        out += [f"IPv{fam[-1]} {label}: {_show(have, key)} -> {_show(want, key)}"
                for key, label in (("auto", "DHCP"), ("addr", "địa chỉ"), ("gateway", "gateway"), ("dns", "DNS"))
                if changed[key]]
    return out


def firewall_changes(b, c):
    return [f"{prof}{label}: {_word(c.get(prof, {}).get(k))} -> {_word(want[k])}" for prof, want in b.items()
            for k, label in (("enabled", ""), ("inbound", " chiều vào"), ("outbound", " chiều ra"))
            if k in want and want[k] != c.get(prof, {}).get(k)]


def restore_network_adapter(a, current=None):
    """Dua card ve nhu ban sao luu. current la card do luc nay: co no thi chi chay lenh cho phan khac, card dang noi toi
    server khong bi dat lai vo co. Khong co thi dat lai het."""
    if not IS_WINDOWS:
        log.info("(bo qua - khong phai Windows) restore adapter %s", a.get("name"))
        return
    name = safe_arg(a.get("name"))
    if not name:
        return
    for fam, fn in (("ipv4", _restore_ipv4), ("ipv6", _restore_ipv6)):
        v = _family(a, fam)
        if not v or not (v.get("ip") or v.get("dhcp")):
            continue
        want = _own_settings(fam, v)
        for x in (*want["addr"], want["gateway"], *want["dns"]):
            safe_arg(x)  # chan truoc lenh dau tien, khong de card doi duoc nua chung
        have = _own_settings(fam, _family(current, fam) or {}) if current else None
        fn(name, want, have)
        if have is None or want["dns"] != have["dns"]:
            _restore_dns(fam, name, want)


def _restore_ipv4(name, want, have):
    if want["auto"]:
        if not have or not have["auto"]:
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
        run_cmd(f'netsh interface ipv6 delete address interface="{name}" address={safe_arg(x).partition("/")[0]}')
    for x in missing:
        run_cmd(f'netsh interface ipv6 add address interface="{name}" address={x}')
    if want["gateway"] and not (have and have["gateway"] == want["gateway"]):
        run_cmd(f'netsh interface ipv6 add route ::/0 "{name}" {want["gateway"]}')
    log.info("%s IPv6 -> %s, thua %s", name, want["addr"] or "tu dong", extra)


def _restore_dns(fam, name, want):
    # validate=no: khong co no thi netsh hoi thu tung DNS, card rut day phai cho rat lau
    first, *rest = want["dns"] or [None]
    run_cmd(f'netsh interface {fam} set dnsservers name="{name}" '
            + (f"static {first} primary validate=no" if first else "source=dhcp" if want["auto"] else "static none"))
    for i, d in enumerate(rest, 2):
        run_cmd(f'netsh interface {fam} add dnsservers name="{name}" {d} index={i} validate=no')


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
    return capture_system_state(comps, firewall_rule_limit=None) if comps else {}


def restore_system_state(state):
    """Chi khoi phuc thanh phan co trong ban sao luu.

    Ap xong thi doc lai va tra ve danh sach khac biet con lai. Netsh bi tu choi (thieu quyen quan tri), Tamper Protection
    chan, card da go ra khoi may deu khong nem loi, chi so lai moi biet."""
    current = _capture_before_restore(state)
    cards = {str(c.get("name")).lower(): c for c in current.get("adapters") or []}
    steps = []
    if "adapters" in state:
        steps += [(f"card {a.get('name')}", lambda a: restore_network_adapter(a, cards.get(str(a.get("name")).lower())), a)
                  for a in state["adapters"]]
    if "firewall" in state:
        steps.append(("firewall", restore_firewall_state, state["firewall"]))
    if "defender" in state:
        steps.append(("defender", restore_defender_state, state["defender"]))
    if state.get("network_advanced"):
        steps.append(("mạng nâng cao",
                      lambda na: network_advanced.restore_network_advanced(na, current.get("network_advanced")),
                      state["network_advanced"]))
    if any(k in state for k in router_win.COMPONENTS):
        steps.append(("router Windows", router_win.restore, state))
    for label, fn, arg in steps:
        try:
            fn(arg)
        except Exception as e:  # noqa: BLE001 - mot muc loi khong chan cac muc khac
            log.error("Khoi phuc %s loi: %s", label, e)
    if not IS_WINDOWS:
        return []
    left = compare_system_state(state, capture_system_state(state.get("components"), firewall_rule_limit=None))
    for x in left:
        log.warning("Con khac ban sao luu: %s", x)
    return left


def compare_system_state(backup_state, current_state):
    """Danh sach khac biet (chuoi) giua luc sao luu va hien tai."""
    diffs = []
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
