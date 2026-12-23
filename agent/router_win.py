"""
Sao luu va khoi phuc phan router cua may Windows.

  router  IP forwarding, NAT, ARP tinh, route IPv4/IPv6, RRAS
  wifi    cac profile Wi-Fi
  proxy   proxy WinHTTP va proxy cua nguoi dung

Gia tri lay tu ban sao luu deu qua safe_arg, bare_arg hoac ps_str truoc khi dua vao lenh.
"""
import logging
import os
import re
import secrets
import tempfile
from collections import defaultdict

from agent.winexec import IS_WINDOWS, USER_HIVE, bare_arg, ps_str, read_json, run_cmd, run_ps, safe_arg

log = logging.getLogger("agent.router")

COMPONENTS = ("router", "wifi", "proxy")
_MAC = re.compile(r"[0-9A-Fa-f]{2}([-:][0-9A-Fa-f]{2}){5}\Z")
_PREFIX = re.compile(r"^[0-9A-Fa-f:.]+/\d{1,3}$")
_USER_PROXY = r"Registry::$hive\Software\Microsoft\Windows\CurrentVersion\Internet Settings"
# Cac danh sach cua phan router, moi muc nhan ra bang nhung khoa nay
ITEMS = {"nat": ("name",), "nat_static": ("nat", "protocol", "external_port", "internal_ip", "internal_port"),
         "arp_static": ("alias", "ip", "mac"), "routes": ("prefix", "next_hop", "alias")}
_TEXT = {"nat": "{name}", "nat_static": "{protocol} {external_port} tới {internal_ip}:{internal_port}",
         "arp_static": "{ip} là {mac} ({alias})", "routes": "{prefix} qua {next_hop} ({alias})"}

_PS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$want = @(__WANT__)
$r = [ordered]@{ failed = @() }
$alias = @{}; foreach ($n in @(Get-NetAdapter)) { $alias[[int]$n.ifIndex] = $n.Name }
if ($want -contains 'router') {
  $r.forwarding = @(Get-NetIPInterface | Where-Object { $alias.ContainsKey([int]$_.ifIndex) } | ForEach-Object {
    [ordered]@{ alias = $_.InterfaceAlias; family = $(if ([int]$_.AddressFamily -eq 23) { 'ipv6' } else { 'ipv4' })
                forwarding = [string]$_.Forwarding } })
  if (-not $r.forwarding.Count) { $r.failed += 'Windows không trả về card mạng nào' }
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
  $r.routes = @(Get-NetRoute -PolicyStore PersistentStore -ErrorVariable bad | ForEach-Object { [ordered]@{
    family = $(if ([int]$_.AddressFamily -eq 23) { 'ipv6' } else { 'ipv4' }); prefix = $_.DestinationPrefix
    next_hop = $_.NextHop; metric = $_.RouteMetric; alias = $alias[[int]$_.ifIndex] } })
  if ($bad -and $bad[0].CategoryInfo.Category -ne 'ObjectNotFound') { $r.failed += "route: $($bad[0])" }
  $r.route_print = (route print | Out-String)
  $svc = Get-Service RemoteAccess; $r.rras = $(if ($svc) { [string]$svc.Status } else { 'NotInstalled' })
}
if ($want -contains 'wifi') {
  $tmp = Join-Path $env:TEMP ('bks-wlan-' + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $tmp | Out-Null
  netsh wlan export profile key=clear folder="$tmp" | Out-Null
  $r.wifi = @(Get-ChildItem -Path $tmp -Filter *.xml | ForEach-Object {
    $x = [IO.File]::ReadAllText($_.FullName)  # Get-Content kem thuoc tinh PSPath, ConvertTo-Json doi chuoi thanh doi tuong
    $doc = [xml]$x
    [ordered]@{ name = [string]$doc.WLANProfile.name; ssid = [string]$doc.WLANProfile.SSIDConfig.SSID.name
      auth = [string]$doc.WLANProfile.MSM.security.authEncryption.authentication
      has_key = [bool]$doc.WLANProfile.MSM.security.sharedKey.keyMaterial; xml = $x } })
  Remove-Item -LiteralPath $tmp -Recurse -Force
}
if ($want -contains 'proxy') {
  $r.winhttp_text = (netsh winhttp show proxy | Out-String)
  if ($LASTEXITCODE) { $r.failed += 'proxy WinHTTP' }
  __HIVE__
  if ($hive) {
    $is = Get-ItemProperty "__PROXY__"
    $r.user_proxy = [ordered]@{ enable = [int]$is.ProxyEnable; server = [string]$is.ProxyServer
                                override = [string]$is.ProxyOverride; autoconfig = [string]$is.AutoConfigURL }
  }
}
$r | ConvertTo-Json -Depth 6 -Compress
""".replace("__HIVE__", USER_HIVE).replace("__PROXY__", _USER_PROXY)


def _list(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def parse_winhttp(text):
    """Doc `netsh winhttp show proxy` thanh {direct, server, bypass}. Chu di theo ngon ngu cua Windows nen chi dua vao vi
    tri: dong "nhan : gia tri" dau la proxy, dong sau la danh sach bo qua, "(none)" la khong co. Khong co dong nao la truy
    cap thang."""
    server, bypass = (re.findall(r"^[ \t]+[^:\r\n]+:[ \t]+(\S.*?)\s*$", text or "", re.MULTILINE) + ["", ""])[:2]
    return {"direct": not server, "server": server, "bypass": "" if bypass.startswith("(") else bypass}


def capture(components):
    """Tra ve {router?, wifi?, proxy?} cho cac thanh phan duoc chon."""
    want = [c for c in COMPONENTS if c in (components or ())]
    if not want:
        return {}
    data = read_json(_PS.replace("__WANT__", ",".join(f"'{w}'" for w in want))) if IS_WINDOWS else {}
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
        up = data.get("user_proxy")
        res["proxy"] = {"winhttp": parse_winhttp(data.get("winhttp_text")),
                        "user": up and {"enable": int(up.get("enable") or 0), "server": up.get("server") or "",
                                        "override": up.get("override") or "", "autoconfig": up.get("autoconfig") or ""}}
    return res


def _ident(key, x):
    return tuple(str(x.get(k)) for k in ITEMS[key])


def describe(key, x):
    """Mot dong de nguoi doc nhan ra dung muc nay."""
    return _TEXT[key].format_map(defaultdict(str, x))


def lacking(key, want, have):
    """Cac muc cua ban sao luu ma may dang khong co dung nhu vay."""
    seen = {_ident(key, x) for x in have or []}
    return [x for x in want or [] if _ident(key, x) not in seen]


# --- khoi phuc

def restore_forwarding(router):
    n = 0
    for f in router.get("forwarding") or []:
        try:
            alias = safe_arg(f.get("alias"))
            fam = "ipv6" if f.get("family") == "ipv6" else "ipv4"
        except ValueError as e:
            log.warning("Bỏ qua forwarding: %s", e)
            continue
        state = "enabled" if str(f.get("forwarding", "")).lower() in ("enabled", "1", "true") else "disabled"
        run_cmd(f'netsh interface {fam} set interface "{alias}" forwarding={state}')
        n += 1
    if "ip_enable_router" in router:
        v = 1 if int(router.get("ip_enable_router") or 0) else 0
        run_cmd(f"reg add HKLM\\SYSTEM\\CurrentControlSet\\Services\\Tcpip\\Parameters /v IPEnableRouter /t REG_DWORD /d {v} /f")
    log.info("Forwarding: %d card, IPEnableRouter=%s", n, router.get("ip_enable_router"))


def restore_nat(router, current=None):
    current = current or {}
    have = {x.get("name") for x in current.get("nat") or []}
    for nat in router.get("nat") or []:
        name, prefix = str(nat.get("name") or ""), str(nat.get("internal_prefix") or "")
        if not name or not _PREFIX.match(prefix) or name in have:
            continue
        run_ps(f"New-NetNat -Name {ps_str(name)} -InternalIPInterfaceAddressPrefix {ps_str(prefix)} -ErrorAction Stop")
        log.info("NAT %s (%s)", name, prefix)
    used = {_ident("nat_static", m)[:3] for m in current.get("nat_static") or []}
    for m in lacking("nat_static", router.get("nat_static"), current.get("nat_static")):
        if not m.get("nat"):
            continue
        proto = "UDP" if str(m.get("protocol")).upper() == "UDP" else "TCP"
        try:
            ep, port = int(m.get("external_port")), int(m.get("internal_port"))
        except (TypeError, ValueError):
            continue
        if _ident("nat_static", m)[:3] in used:  # cong ngoai dang tro toi may khac
            run_ps(f"Get-NetNatStaticMapping -NatName {ps_str(m['nat'])} | Where-Object {{ $_.ExternalPort -eq {ep} -and "
                   f"[string]$_.Protocol -eq '{proto}' }} | Remove-NetNatStaticMapping -Confirm:$false -ErrorAction Stop")
        run_ps(f"Add-NetNatStaticMapping -NatName {ps_str(m['nat'])} -Protocol {proto} "
               f"-ExternalIPAddress {ps_str(m.get('external_ip') or '0.0.0.0')} -ExternalPort {ep} "
               f"-InternalIPAddress {ps_str(m.get('internal_ip'))} -InternalPort {port} -ErrorAction Stop")


def restore_arp(router):
    for a in router.get("arp_static") or []:
        try:
            alias, ip_, mac = safe_arg(a.get("alias")), bare_arg(a.get("ip")), str(a.get("mac") or "")
        except ValueError:
            continue
        if alias and ip_ and _MAC.match(mac):
            run_cmd(f'netsh interface ipv4 set neighbors "{alias}" {ip_} {mac.replace(":", "-")}')


def metric_changes(want, have):
    """[(route can co, metric dang co)] cua cac route da co tren may ma metric khac ban sao luu. Route mac dinh di theo
    gateway cua card nen khong xet."""
    now = {_ident("routes", r): r.get("metric") for r in have or []}
    return [(r, now[_ident("routes", r)]) for r in want or [] if str(r.get("prefix")) not in ("0.0.0.0/0", "::/0")
            and _ident("routes", r) in now and str(now[_ident("routes", r)]) != str(r.get("metric"))]


def extra_routes(want, have):
    """Route IPv6 luu tren may ma ban sao luu khong co. IPv4 thuoc phan route, route mac dinh di theo gateway cua card."""
    return [r for r in lacking("routes", have, want)
            if r.get("family") == "ipv6" and r.get("prefix") != "::/0" and r.get("alias")]


def remove_extra_routes(router, current):
    if "routes" not in router:
        return
    for r in extra_routes(router["routes"], (current or {}).get("routes")):
        run_cmd(f'netsh interface ipv6 delete route {bare_arg(r["prefix"])} "{safe_arg(r["alias"])}" {bare_arg(r.get("next_hop"))}')
        log.info("Gỡ route thừa %s qua %s", r["prefix"], r.get("next_hop"))


def restore_routes(router, current=None):
    want, have = router.get("routes"), (current or {}).get("routes")
    todo = [("add", r) for r in lacking("routes", want, have)] + [("set", r) for r, _ in metric_changes(want, have)]
    for verb, r in todo:
        try:
            fam = "ipv6" if r.get("family") == "ipv6" else "ipv4"
            prefix, alias, nh = bare_arg(r.get("prefix")), safe_arg(r.get("alias")), bare_arg(r.get("next_hop"))
            metric = int(r.get("metric") or 1)
        except (ValueError, TypeError):
            continue
        if not _PREFIX.match(prefix) or not alias:
            continue
        cmd = f'netsh interface {fam} {verb} route {prefix} "{alias}"'
        if nh and nh not in ("0.0.0.0", "::"):
            cmd += f" {nh}"
        run_cmd(cmd + f" metric={metric} store=persistent")


def restore_router(router, current=None):
    if not router:
        return
    if not IS_WINDOWS:
        log.info("Không phải Windows, bỏ qua khôi phục router")
        return
    for label, fn in (("forwarding", lambda: restore_forwarding(router)),
                      ("nat", lambda: restore_nat(router, current)),
                      ("arp", lambda: restore_arp(router)),
                      ("routes thua", lambda: remove_extra_routes(router, current)),
                      ("routes", lambda: restore_routes(router, current))):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            log.error("Khôi phục router/%s lỗi: %s", label, e)


def restore_wifi(profiles):
    n = 0
    for p in profiles or []:
        xml = p.get("xml") or ""
        if isinstance(xml, dict):  # ban sao luu cu ghi {"value": "<xml>", "PSPath": ...}
            xml = str(xml.get("value") or "")
        if "<WLANProfile" not in xml:
            continue
        path = os.path.join(tempfile.gettempdir(), f"bks-wlan-{secrets.token_hex(4)}.xml")
        with open(path, "w", encoding="utf-8", newline="") as f:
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
            log.warning("Bỏ qua WinHTTP proxy: %s", e)
    u = proxy.get("user")
    if u:
        script = [f"Set-ItemProperty -Path $key -Name ProxyEnable -Value {1 if u.get('enable') else 0} -Type DWord"]
        for name, k in (("ProxyServer", "server"), ("ProxyOverride", "override"), ("AutoConfigURL", "autoconfig")):
            if u.get(k):
                script.append(f"Set-ItemProperty -Path $key -Name {name} -Value {ps_str(u[k])}")
            else:
                script.append(f"Remove-ItemProperty -Path $key -Name {name} -ErrorAction SilentlyContinue")
        run_ps(f'{USER_HIVE}\nif ($hive) {{ $key = "{_USER_PROXY}"\n' + "\n".join(script) + " }")
    log.info("Proxy: winhttp=%s, user=%s", "thẳng" if w.get("direct", True) else w.get("server"),
             (u or {}).get("server") if (u or {}).get("enable") else "tắt")


def restore(state, current=None):
    """Khoi phuc cac khoa router, wifi, proxy co trong state."""
    current = current or {}
    if not IS_WINDOWS:
        log.info("Không phải Windows, bỏ qua khôi phục %s", [k for k in COMPONENTS if k in state])
        return
    for key, fn in (("router", lambda v: restore_router(v, current.get("router"))),
                    ("wifi", restore_wifi), ("proxy", restore_proxy)):
        if key in state:
            try:
                fn(state[key])
            except Exception as e:  # noqa: BLE001
                log.error("Khôi phục %s lỗi: %s", key, e)


# --- so sanh

def _fwd_map(router):
    return {(f.get("alias"), f.get("family")): str(f.get("forwarding", "")).lower() for f in (router or {}).get("forwarding") or []}


def _proxy_text(p):
    if p is None:
        return "không có ai đăng nhập"
    on = p.get("enable", not p.get("direct", True))
    skip = p.get("bypass") or p.get("override")
    return ", ".join([f"{'bật' if on else 'tắt'} {p.get('server') or ''}".strip()] + ([f"bỏ qua {skip}"] if skip else [])
                     + ([f"tự động theo {p['autoconfig']}"] if p.get("autoconfig") else []))


def compare(b, c):
    """Cac khac biet (chuoi) giua ban sao luu b va hien tai c, chi xet khoa co trong b."""
    diffs = []
    if "router" in b:
        br, cr = b["router"] or {}, c.get("router") or {}
        cf = _fwd_map(cr)
        for k, v in _fwd_map(br).items():
            if k in cf and cf[k] != v:
                diffs.append(f"Forwarding {k[1].upper()} '{k[0]}': {cf[k]} -> {v}")
        if int(br.get("ip_enable_router") or 0) != int(cr.get("ip_enable_router") or 0):
            diffs.append(f"IPEnableRouter: {cr.get('ip_enable_router')} -> {br.get('ip_enable_router')}")
        for key, label in (("nat", "NAT"), ("nat_static", "ánh xạ cổng NAT"), ("arp_static", "ARP tĩnh"), ("routes", "route")):
            diffs += [f"Thiếu {label}: {describe(key, x)}" for x in lacking(key, br.get(key), cr.get(key))]
        diffs += [f"Thừa route IPv6: {r['prefix']} qua {r['next_hop']}"
                  for r in (extra_routes(br["routes"], cr.get("routes")) if "routes" in br else [])]
        diffs += [f"Route {r['prefix']} qua {r['next_hop']}: metric {now} -> {r.get('metric')}"
                  for r, now in metric_changes(br.get("routes"), cr.get("routes"))]
    if "wifi" in b:
        miss = {w.get("name") for w in b["wifi"] or []} - {w.get("name") for w in c.get("wifi") or []}
        diffs += [f"Thiếu Wi-Fi profile: {n}" for n in sorted(map(str, miss))]
    if "proxy" in b:
        bp, cp = b["proxy"] or {}, c.get("proxy") or {}
        want, have = bp.get("winhttp") or {}, cp.get("winhttp") or {}
        if want != have:
            diffs.append(f"Proxy WinHTTP: {_proxy_text(have)} -> {_proxy_text(want)}")
        if bp.get("user") and bp["user"] != cp.get("user"):
            diffs.append(f"Proxy người dùng: {_proxy_text(cp.get('user'))} -> {_proxy_text(bp['user'])}")
    return diffs
