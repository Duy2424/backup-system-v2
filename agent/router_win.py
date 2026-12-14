"""
Sao luu / khoi phuc phan "router" cua may Windows (gop y cua thay: lam sau vao mang va router).

Thanh phan moi (them vao config.BACKUP_COMPONENTS):
  router : may Windows lam router - IP forwarding tung card (IPv4/IPv6), IPEnableRouter, NAT (New-NetNat)
           + anh xa cong tinh, ARP tinh, toan bo persistent route IPv4 + IPv6 (co ten card),
           bang dinh tuyen dang chay (route print, de doi chieu), trang thai dich vu RRAS
  wifi   : cac profile Wi-Fi (netsh wlan export, kem mat khau neu agent chay quyen Administrator)
  proxy  : proxy WinHTTP (dich vu he thong) + proxy cua nguoi dung (Internet Settings)

Ghi nhan bang MOT tien trinh PowerShell, xuat JSON UTF-8. Khoi phuc qua netsh / cmdlet,
moi gia tri lay tu ban sao luu deu qua safe_arg (chong chen lenh) hoac boc chuoi PowerShell.
"""
import json
import logging
import os
import re
import secrets
import tempfile

from agent.winexec import IS_WINDOWS, run_cmd, run_ps, safe_arg

log = logging.getLogger("agent.router")

COMPONENTS = ("router", "wifi", "proxy")
_MAC = re.compile(r"^[0-9A-Fa-f]{2}([-:][0-9A-Fa-f]{2}){5}$")
_PREFIX = re.compile(r"^[0-9A-Fa-f:.]+/\d{1,3}$")

_PS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$want = @(__WANT__)
$r = [ordered]@{}
$alias = @{}; foreach ($n in @(Get-NetAdapter)) { $alias[[int]$n.ifIndex] = $n.Name }
if ($want -contains 'router') {
  $r.forwarding = @(Get-NetIPInterface | Where-Object { $alias.ContainsKey([int]$_.ifIndex) } | ForEach-Object {
    [ordered]@{ alias = $_.InterfaceAlias; family = $(if ([int]$_.AddressFamily -eq 23) { 'ipv6' } else { 'ipv4' })
                forwarding = [string]$_.Forwarding; metric = $_.InterfaceMetric } })
  $r.ip_enable_router = [int](Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters').IPEnableRouter
  $r.nat = @(Get-NetNat | ForEach-Object { [ordered]@{ name = $_.Name
    internal_prefix = $_.InternalIPInterfaceAddressPrefix; external_prefix = $_.ExternalIPInterfaceAddressPrefix } })
  $r.nat_static = @(Get-NetNatStaticMapping | ForEach-Object { [ordered]@{ nat = $_.NatName; protocol = [string]$_.Protocol
    external_ip = $_.ExternalIPAddress; external_port = $_.ExternalPort; internal_ip = $_.InternalIPAddress; internal_port = $_.InternalPort } })
  $r.arp_static = @(Get-NetNeighbor -AddressFamily IPv4 -State Permanent | Where-Object {
      $alias.ContainsKey([int]$_.ifIndex) -and $_.LinkLayerAddress -match '^[0-9A-F]{2}(-[0-9A-F]{2}){5}$' -and
      $_.LinkLayerAddress -notmatch '^(00-00-00-00-00-00|FF-FF-FF-FF-FF-FF|01-00-5E-.*)$' -and
      $_.IPAddress -notmatch '^(22[4-9]|23\d|255)\.' -and $_.IPAddress -notlike '*.255' } | ForEach-Object {
    [ordered]@{ alias = $alias[[int]$_.ifIndex]; ip = $_.IPAddress; mac = $_.LinkLayerAddress } })
  $r.routes = @(Get-NetRoute -PolicyStore PersistentStore | ForEach-Object { [ordered]@{
    family = $(if ([int]$_.AddressFamily -eq 23) { 'ipv6' } else { 'ipv4' }); prefix = $_.DestinationPrefix
    next_hop = $_.NextHop; metric = $_.RouteMetric; alias = $alias[[int]$_.ifIndex] } })
  $r.route_print = (route print | Out-String)
  $svc = Get-Service RemoteAccess; $r.rras = $(if ($svc) { [string]$svc.Status } else { 'NotInstalled' })
}
if ($want -contains 'wifi') {
  $tmp = Join-Path $env:TEMP ('bks-wlan-' + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $tmp | Out-Null
  netsh wlan export profile key=clear folder="$tmp" | Out-Null
  $r.wifi = @(Get-ChildItem -Path $tmp -Filter *.xml | ForEach-Object {
    $x = Get-Content -LiteralPath $_.FullName -Raw -Encoding UTF8
    $doc = [xml]$x
    [ordered]@{ name = [string]$doc.WLANProfile.name; ssid = [string]$doc.WLANProfile.SSIDConfig.SSID.name
      auth = [string]$doc.WLANProfile.MSM.security.authEncryption.authentication
      has_key = [bool]$doc.WLANProfile.MSM.security.sharedKey.keyMaterial; xml = $x } })
  Remove-Item -LiteralPath $tmp -Recurse -Force
}
if ($want -contains 'proxy') {
  $r.winhttp_text = (netsh winhttp show proxy | Out-String)
  $is = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
  $r.user_proxy = [ordered]@{ enable = [int]$is.ProxyEnable; server = [string]$is.ProxyServer
                              override = [string]$is.ProxyOverride; autoconfig = [string]$is.AutoConfigURL }
}
$r | ConvertTo-Json -Depth 6 -Compress
"""


def _list(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def parse_winhttp(text):
    """`netsh winhttp show proxy` -> {direct, server, bypass} (ban tieng Anh; khong khop -> coi la truy cap thang)."""
    m = re.search(r"Proxy Server\(s\)\s*:\s*(\S.*)", text or "")
    if not m:
        return {"direct": True, "server": "", "bypass": ""}
    b = re.search(r"Bypass List\s*:\s*(\S.*)", text or "")
    bypass = b.group(1).strip() if b else ""
    return {"direct": False, "server": m.group(1).strip(), "bypass": "" if bypass.startswith("(none)") else bypass}


def capture(components):
    """Tra ve {router?, wifi?, proxy?} cho cac thanh phan duoc chon."""
    want = [c for c in COMPONENTS if c in (components or ())]
    if not want:
        return {}
    data = {}
    if IS_WINDOWS:
        out, _ = run_ps(_PS.replace("__WANT__", ",".join(f"'{w}'" for w in want)))
        try:
            data = json.loads(out) if out.strip() else {}
        except json.JSONDecodeError:
            log.warning("Khong doc duoc JSON router tu PowerShell: %s", out[:200])
    res = {}
    if "router" in want:
        res["router"] = {
            "forwarding": [f for f in _list(data.get("forwarding")) if f.get("alias")],
            "ip_enable_router": int(data.get("ip_enable_router") or 0),
            "nat": _list(data.get("nat")),
            "nat_static": _list(data.get("nat_static")),
            "arp_static": _list(data.get("arp_static")),
            "routes": [r for r in _list(data.get("routes")) if r.get("prefix")],
            "route_print": data.get("route_print") or "",
            "rras": data.get("rras") or "Unknown",
        }
    if "wifi" in want:
        res["wifi"] = [w for w in _list(data.get("wifi")) if w.get("name") and w.get("xml")]
    if "proxy" in want:
        up = data.get("user_proxy") or {}
        res["proxy"] = {"winhttp": parse_winhttp(data.get("winhttp_text")),
                        "user": {"enable": int(up.get("enable") or 0), "server": up.get("server") or "",
                                 "override": up.get("override") or "", "autoconfig": up.get("autoconfig") or ""}}
    return res


# ===================================================================== khoi phuc

def _ps_str(s):
    """Chuoi PowerShell boc nhay don (khong mo rong bien)."""
    return "'" + str(s if s is not None else "").replace("'", "''") + "'"


def restore_forwarding(router):
    n = 0
    for f in router.get("forwarding") or []:
        try:
            alias = safe_arg(f.get("alias"))
            fam = "ipv6" if f.get("family") == "ipv6" else "ipv4"
        except ValueError as e:
            log.warning("Bo qua forwarding: %s", e)
            continue
        state = "enabled" if str(f.get("forwarding", "")).lower() in ("enabled", "1", "true") else "disabled"
        run_cmd(f'netsh interface {fam} set interface "{alias}" forwarding={state}')
        n += 1
    if "ip_enable_router" in router:
        v = 1 if int(router.get("ip_enable_router") or 0) else 0
        run_cmd(f"reg add HKLM\\SYSTEM\\CurrentControlSet\\Services\\Tcpip\\Parameters /v IPEnableRouter /t REG_DWORD /d {v} /f")
    log.info("Forwarding: %d card, IPEnableRouter=%s", n, router.get("ip_enable_router"))


def restore_nat(router, current=None):
    have = {x.get("name") for x in (current or {}).get("nat") or []}
    for nat in router.get("nat") or []:
        name, prefix = str(nat.get("name") or ""), str(nat.get("internal_prefix") or "")
        if not name or not _PREFIX.match(prefix) or name in have:
            continue
        run_ps(f"New-NetNat -Name {_ps_str(name)} -InternalIPInterfaceAddressPrefix {_ps_str(prefix)} -ErrorAction Stop")
        log.info("NAT %s (%s)", name, prefix)
    have_m = {(m.get("nat"), str(m.get("protocol")), str(m.get("external_port"))) for m in (current or {}).get("nat_static") or []}
    for m in router.get("nat_static") or []:
        key = (m.get("nat"), str(m.get("protocol")), str(m.get("external_port")))
        if key in have_m or not m.get("nat"):
            continue
        proto = "UDP" if str(m.get("protocol")).upper() == "UDP" else "TCP"
        try:
            ep, ip_, port = int(m.get("external_port")), safe_arg(m.get("internal_ip")), int(m.get("internal_port"))
        except (TypeError, ValueError):
            continue
        run_ps(f"Add-NetNatStaticMapping -NatName {_ps_str(m['nat'])} -Protocol {proto} "
               f"-ExternalIPAddress {_ps_str(m.get('external_ip') or '0.0.0.0')} -ExternalPort {ep} "
               f"-InternalIPAddress {_ps_str(ip_)} -InternalPort {port} -ErrorAction Stop")


def restore_arp(router):
    for a in router.get("arp_static") or []:
        try:
            alias, ip_, mac = safe_arg(a.get("alias")), safe_arg(a.get("ip")), str(a.get("mac") or "")
        except ValueError:
            continue
        if alias and ip_ and _MAC.match(mac):
            run_cmd(f'netsh interface ipv4 add neighbors "{alias}" {ip_} {mac.replace(":", "-")}')


def restore_routes(router, current=None):
    have = {(r.get("prefix"), r.get("next_hop"), r.get("alias")) for r in (current or {}).get("routes") or []}
    for r in router.get("routes") or []:
        if (r.get("prefix"), r.get("next_hop"), r.get("alias")) in have:
            continue
        try:
            fam = "ipv6" if r.get("family") == "ipv6" else "ipv4"
            prefix, alias, nh = safe_arg(r.get("prefix")), safe_arg(r.get("alias")), safe_arg(r.get("next_hop") or "")
            metric = int(r.get("metric") or 1)
        except (ValueError, TypeError):
            continue
        if not _PREFIX.match(prefix) or not alias:
            continue
        cmd = f'netsh interface {fam} add route {prefix} "{alias}"'
        if nh and nh not in ("0.0.0.0", "::"):
            cmd += f" {nh}"
        run_cmd(cmd + f" metric={metric} store=persistent")


def restore_router(router, current=None):
    if not router:
        return
    if not IS_WINDOWS:
        log.info("(bo qua - khong phai Windows) restore router")
        return
    for label, fn in (("forwarding", lambda: restore_forwarding(router)),
                      ("nat", lambda: restore_nat(router, current)),
                      ("arp", lambda: restore_arp(router)),
                      ("routes", lambda: restore_routes(router, current))):
        try:
            fn()
        except Exception as e:      # noqa: BLE001
            log.error("Khoi phuc router/%s loi: %s", label, e)


def restore_wifi(profiles):
    n = 0
    for p in profiles or []:
        xml = p.get("xml") or ""
        if "<WLANProfile" not in xml:
            continue
        path = os.path.join(tempfile.gettempdir(), f"bks-wlan-{secrets.token_hex(4)}.xml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(xml)
        try:
            _, rc = run_cmd(f'netsh wlan add profile filename="{path}" user=all')
            n += rc == 0
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
    log.info("Wi-Fi profile: %d/%d", n, len(profiles or []))


def restore_proxy(proxy):
    if not proxy:
        return
    w = proxy.get("winhttp") or {}
    if w.get("direct", True) or not w.get("server"):
        run_cmd("netsh winhttp reset proxy")
    else:
        try:
            cmd = f'netsh winhttp set proxy proxy-server="{safe_arg(w["server"])}"'
            if w.get("bypass"):
                cmd += f' bypass-list="{safe_arg(w["bypass"])}"'
            run_cmd(cmd)
        except ValueError as e:
            log.warning("Bo qua WinHTTP proxy: %s", e)
    u = proxy.get("user")
    if u:
        key = "'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings'"
        script = [f"Set-ItemProperty -Path {key} -Name ProxyEnable -Value {1 if u.get('enable') else 0} -Type DWord"]
        for name, k in (("ProxyServer", "server"), ("ProxyOverride", "override"), ("AutoConfigURL", "autoconfig")):
            if u.get(k):
                script.append(f"Set-ItemProperty -Path {key} -Name {name} -Value {_ps_str(u[k])}")
            else:
                script.append(f"Remove-ItemProperty -Path {key} -Name {name} -ErrorAction SilentlyContinue")
        run_ps(";".join(script))
    log.info("Proxy: winhttp=%s, user=%s", "thẳng" if w.get("direct", True) else w.get("server"),
             (u or {}).get("server") if (u or {}).get("enable") else "tắt")


def restore(state, current=None):
    """Khoi phuc cac khoa router/wifi/proxy CO trong state."""
    current = current or {}
    if not IS_WINDOWS:
        log.info("(bo qua - khong phai Windows) restore %s", [k for k in COMPONENTS if k in state])
        return
    for key, fn in (("router", lambda v: restore_router(v, current.get("router"))),
                    ("wifi", restore_wifi), ("proxy", restore_proxy)):
        if key in state:
            try:
                fn(state[key])
            except Exception as e:      # noqa: BLE001
                log.error("Khoi phuc %s loi: %s", key, e)


# ===================================================================== so sanh

def _fwd_map(router):
    return {(f.get("alias"), f.get("family")): str(f.get("forwarding", "")).lower() for f in (router or {}).get("forwarding") or []}


def compare(b, c):
    """Khac biet (chuoi) giua ban sao luu b va hien tai c, chi cho khoa co trong b."""
    diffs = []
    if "router" in b:
        br, cr = b["router"] or {}, c.get("router") or {}
        cf = _fwd_map(cr)
        for k, v in _fwd_map(br).items():
            if k in cf and cf[k] != v:
                diffs.append(f"Forwarding {k[1].upper()} '{k[0]}': {cf[k]} -> {v}")
        if int(br.get("ip_enable_router") or 0) != int(cr.get("ip_enable_router") or 0):
            diffs.append(f"IPEnableRouter: {cr.get('ip_enable_router')} -> {br.get('ip_enable_router')}")
        missing = {n.get("name") for n in br.get("nat") or []} - {n.get("name") for n in cr.get("nat") or []}
        if missing:
            diffs.append(f"Thiếu NAT: {', '.join(sorted(map(str, missing)))}")
        for key, label, ident in (("nat_static", "ánh xạ cổng NAT", ("nat", "protocol", "external_port")),
                                  ("arp_static", "ARP tĩnh", ("alias", "ip")),
                                  ("routes", "persistent route", ("prefix", "next_hop", "alias"))):
            have = {tuple(str(x.get(i)) for i in ident) for x in cr.get(key) or []}
            miss = [x for x in br.get(key) or [] if tuple(str(x.get(i)) for i in ident) not in have]
            if miss:
                diffs.append(f"Thiếu {len(miss)} {label}")
    if "wifi" in b:
        miss = {w.get("name") for w in b["wifi"] or []} - {w.get("name") for w in c.get("wifi") or []}
        if miss:
            diffs.append(f"Thiếu Wi-Fi profile: {', '.join(sorted(map(str, miss)))}")
    if "proxy" in b:
        bp, cp = b["proxy"] or {}, c.get("proxy") or {}
        if (bp.get("winhttp") or {}) != (cp.get("winhttp") or {}):
            diffs.append("Proxy WinHTTP khác")
        if (bp.get("user") or {}) != (cp.get("user") or {}):
            diffs.append("Proxy người dùng khác")
    return diffs
