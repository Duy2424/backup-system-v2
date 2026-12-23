"""
Dia chi de may khac (agent, app quan tri) noi toi server, thay cho 127.0.0.1.

Uu tien ten MagicDNS cua Tailscale vi doi IP no van giu nguyen, roi toi IP Tailscale 100.64.0.0/10, cuoi cung la IP LAN.
"""
import ipaddress
import json
import logging
import shutil
import socket
import subprocess
import time

log = logging.getLogger("server.netinfo")
TAILNET = ipaddress.ip_network("100.64.0.0/10")
_cache = {"at": 0.0, "value": None}


def _local_ipv4():
    ips = set()
    try:
        for fam, _, _, _, addr in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(addr[0])
    except OSError:
        pass
    try:  # IP cua card di ra Internet; chi chon route, khong gui goi tin nao
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith(("127.", "169.254.")))


def _tailscale_status():
    exe = shutil.which("tailscale") or shutil.which(r"C:\Program Files\Tailscale\tailscale.exe")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "status", "--json", "--peers=false"], capture_output=True, timeout=5,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            return None
        d = json.loads(r.stdout.decode("utf-8", "replace"))
        me = d.get("Self") or {}
        return {"dns_name": (me.get("DNSName") or "").rstrip(".") or None,
                "ips": [ip for ip in (me.get("TailscaleIPs") or []) if ":" not in ip],
                "backend": d.get("BackendState"), "tailnet": (d.get("CurrentTailnet") or {}).get("Name")}
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        log.debug("tailscale status lỗi: %s", e)
        return None


def server_addresses(port, scheme="http", ttl=60):
    """Tra ve {"recommended": url, "candidates": [{"url", "kind", "note"}], "tailscale": {...}|None, "hostname"}."""
    if _cache["value"] and time.monotonic() - _cache["at"] < ttl and _cache["of"] == (scheme, str(port)):
        return _cache["value"]
    host = socket.gethostname()
    ts = _tailscale_status()
    cands = []
    if ts and ts.get("dns_name"):
        cands.append({"url": f"{scheme}://{ts['dns_name']}:{port}", "kind": "tailscale-dns",
                      "note": "Tên MagicDNS của Tailscale - không đổi khi máy đổi IP (khuyên dùng)"})
    lan = []
    for ip in _local_ipv4():
        try:
            in_tail = ipaddress.ip_address(ip) in TAILNET
        except ValueError:
            continue
        if in_tail:
            cands.append({"url": f"{scheme}://{ip}:{port}", "kind": "tailscale-ip", "note": "IP Tailscale (100.x)"})
        else:
            lan.append({"url": f"{scheme}://{ip}:{port}", "kind": "lan", "note": "IP mạng LAN - chỉ dùng trong cùng mạng"})
    for ip in (ts or {}).get("ips") or []:
        if not any(c["url"] == f"{scheme}://{ip}:{port}" for c in cands):
            cands.append({"url": f"{scheme}://{ip}:{port}", "kind": "tailscale-ip", "note": "IP Tailscale (100.x)"})
    cands += lan
    cands.append({"url": f"{scheme}://{host}:{port}", "kind": "hostname", "note": "Tên máy Windows (cần DNS/NetBIOS)"})
    v = {"recommended": cands[0]["url"], "candidates": cands, "tailscale": ts, "hostname": host, "port": port}
    _cache.update(at=time.monotonic(), value=v, of=(scheme, str(port)))
    return v


def is_loopback_url(url):
    try:
        from urllib.parse import urlparse
        h = urlparse(url).hostname or ""
        return h in ("localhost", "::1") or h.startswith("127.")
    except ValueError:
        return False
