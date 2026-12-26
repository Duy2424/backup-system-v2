"""
Tu khoi phuc cau hinh mang khi hai may bi ngat ket noi.

Luc con goi duoc may kia, agent giu lai cau hinh mang dang tot. Mat ket noi qua lau ma cau hinh da bi doi thi tra lai ban
da giu. Van khong noi duoc thi hoan lai nhu truoc khi thu, vi loi khong nam o cau hinh cua may nay.

Chay tay (khoi_phuc_mang.bat), dung duoc ca tren may kho khong co agent:

  python -m agent.net_recovery save      ghi nhan cau hinh dang co la tot
  python -m agent.net_recovery show      da doi gi so voi ban da ghi nhan
  python -m agent.net_recovery restore   tra lai ban da ghi nhan (can Administrator)
"""
import argparse
import contextlib
import ipaddress
import json
import logging
import os
import re
import socket
import sys
import threading
import time
from urllib.parse import urlsplit

import requests

from agent import job_locks, system_state
from agent.winexec import CaptureError, ps_str, read_json, run_ps
from shared import config
from shared.fileops import write_json
from shared.fsacl import is_elevated, restrict_to_owner
from shared.startup import vietnamese_console

log = logging.getLogger("agent.net")

COMPONENTS = ["ipv4", "ipv6", "route", "hosts", "firewall", "proxy"]  # nhung phan co the cat ket noi
CHECK_EVERY = 15         # giay, nhip theo doi luc con ket noi
CHECK_DOWN = 5           # giay, nhip theo doi luc da mat ket noi
FRESH = 30               # giay, server vua tra loi trong khoang nay thi khong can hoi rieng
ASK_LINK = 20            # giay cho server hoi may kho. Phai lau hon server cho may kho (api_agent_link)
SAVE_EVERY = 10 * 60     # giay giua hai lan ghi nhan cau hinh tot
WAIT_LINK = 90           # giay cho ket noi lai sau khi tra lai cau hinh
SETTLE = 5               # giay cho card vua bat nhan dia chi
RECHECK = 5 * 60         # giay, cau hinh chua doi thi bao lau xem lai
RETRY = (30 * 60, 3600, 2 * 3600, 4 * 3600, 8 * 3600)  # nghi thua dan sau moi lan thu khong duoc, het thi thoi

_PS_CARDS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$cards = @(Get-NetAdapter)
$hops = @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' | ForEach-Object { $_.NextHop } | Where-Object { $_ -ne '0.0.0.0' } | Sort-Object -Unique)
$macs = @(foreach ($g in $hops) {
  [void](Test-Connection -ComputerName $g -Count 1 -Quiet)  # de Windows hoi lai MAC, gateway chan ping cung duoc
  Get-NetNeighbor -IPAddress $g | Where-Object { [string]$_.State -in 'Reachable', 'Stale', 'Delay', 'Probe' } |
    ForEach-Object { $_.LinkLayerAddress } })
[ordered]@{ on = @($cards | Where-Object { [string]$_.Status -ne 'Disabled' } | ForEach-Object { $_.Name })
            off = @($cards | Where-Object { [string]$_.Status -eq 'Disabled' } | ForEach-Object { $_.Name })
            up = @($cards | Where-Object { [string]$_.Status -eq 'Up' } | ForEach-Object { $_.Name })
            gateways = @($macs | Sort-Object -Unique) } | ConvertTo-Json -Compress
"""
# Nhan dung rule bang ca pham vi: rule khac cung ten khong bi dong toi
_PS_RULES = r"""
$want = @(__KEYS__)
foreach ($r in @((New-Object -ComObject HNetCfg.FwPolicy2).Rules | Where-Object { $_.Action -eq 0 })) {
  $port = $(if ($r.RemotePorts -and $r.RemotePorts -ne '*') { $r.RemotePorts } else { 'Any' })
  $ip = $(if ($r.RemoteAddresses -and $r.RemoteAddresses -ne '*') { $r.RemoteAddresses } else { 'Any' })
  if ($want -contains "$($r.Name)|$($r.Direction)|$($r.ApplicationName)|$port|$ip") { $r.Enabled = __ON__ } }
"""


# --- ban cau hinh tot

def good_path():
    return os.path.join(config.INSTANCE_DIR, "mang_tot.json")


def snapshot():
    """Cau hinh mang luc nay. on, off, up la ten cac card dang bat, dang bi tat, dang noi. gateways la dia chi MAC cua cac
    gateway dang tra loi, de biet may co con o mang cu khong."""
    return {"time": int(time.time()), "state": system_state.capture_system_state(COMPONENTS), **read_json(_PS_CARDS)}


def save_good(snap):
    write_json(good_path(), snap)
    restrict_to_owner(good_path())


def load_good():
    try:
        with open(good_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def moved(good, now):
    """May da sang mang khac (mang laptop ve nha): co gateway tra loi nhung khong phai gateway da biet."""
    return bool(good["gateways"] and now["gateways"]) and not set(good["gateways"]) & set(now["gateways"])


# --- so sanh voi ban tot

def _target(url):
    """May dang mat lien lac, de chi sua nhung gi co the chan duong toi do."""
    u = urlsplit(url)
    port, ips = u.port or (443 if u.scheme == "https" else 80), set()
    with contextlib.suppress(OSError, ValueError):  # DNS dang hong thi khong biet dia chi
        ips = {ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(u.hostname, port, type=socket.SOCK_STREAM)}
    return {"host": u.hostname, "ips": ips, "port": port}


def _covers_port(ports, port):
    """ports nhu trong rule tuong lua: Any, 443, 5000-5100, hoac nhieu muc cach nhau dau phay."""
    for x in ports.split(","):
        lo, _, hi = x.strip().partition("-")
        if x.strip() == "Any" or lo.isdigit() and int(lo) <= port <= int(hi or lo):
            return True
    return False


def _covers_ip(addresses, ips):
    for x in addresses.split(","):
        lo, _, hi = x.strip().partition("-")
        try:
            nets = (ipaddress.summarize_address_range(ipaddress.ip_address(lo), ipaddress.ip_address(hi)) if hi
                    else [ipaddress.ip_network(lo, strict=False)])
        except (ValueError, TypeError):  # Any, LocalSubnet, DefaultGateway...: khong chac thi coi la co
            return True
        if any(ip in n for n in nets for ip in ips):
            return True
    return False


def _blocks(rule, target):
    """Rule chieu ra nay co chan chinh chuong trinh nay goi toi target khong."""
    mine = {"", "python.exe", "pythonw.exe", os.path.basename(sys.executable).lower()}
    return (rule["direction"] == "Outbound" and rule["protocol"] in ("TCP", "Any") and rule["service"] in ("", "*")
            and os.path.basename(rule["program"]).lower() in mine
            and _covers_port(rule["remoteport"], target["port"]) and _covers_ip(rule["remoteip"], target["ips"]))


def _new_blocks(good, now, target):
    """Rule chan dang bat ma ban tot khong co."""
    def rules(snap):
        return [r for r in snap["state"]["network_advanced"]["firewall_rules"] if r["action"] == "Block"]
    old = rules(good)
    # Chi so cac truong co o ca hai ben: ban agent moi ghi them truong thi rule cu khong thanh rule moi
    return [r for r in rules(now) if not any(all(r[k] == o[k] for k in r.keys() & o.keys()) for o in old)
            and (target is None or _blocks(r, target))]


def _open_outbound(good, now):
    """Profile tuong lua dang chan moi ket noi di ra ma truoc day khong chan. Chi mo chieu ra, khong tat tuong lua."""
    def blocked(v):
        return v["enabled"] and v["outbound"] == "Block"
    return {p: {**v, "outbound": "Allow"} for p, v in now.items() if blocked(v) and not blocked(good.get(p) or v)}


def _hosts_for(host, good, now):
    """File hosts dang co, rieng cac dong noi ve host thi lay theo ban tot."""
    def about(line):
        return host.lower() in line.partition("#")[0].lower().split()[1:]
    want, have = ([x for x in text.splitlines() if about(x)] for text in (good, now))
    return now if want == have else "\n".join([x for x in now.splitlines() if not about(x)] + want) + "\n"


def _adapters(snap):
    """Card cua ban chup, them card dang noi ma khong con dia chi nao va da tat DHCP: ban chup bo qua card do. Card khong
    noi thi thoi, vi card ao cua VPN da ngat cung nhu vay."""
    seen, blank = snap["state"]["adapters"], {"metric": 0}
    return seen + [{"name": n, "ipv4": blank, "ipv6": blank} for n in snap["up"] if n not in {a["name"] for a in seen}]


def plan(good, now, target=None):
    """Nhung gi can lam de ve lai ban tot. target la may dang mat lien lac: chi lay phan co the chan duong toi do. Khong
    co target thi lay het.

    Tra ve {text: tung khac biet, want: cau hinh can ap, back: phan do luc nay, rules: rule chan moi can tat}."""
    old, cur = good["state"], {**now["state"], "adapters": _adapters(now)}
    old_na, cur_na = old["network_advanced"], cur["network_advanced"]
    here = {a["name"] for a in cur["adapters"]}  # card ao cua VPN, WSL luc co luc khong, vang thi thoi
    parts = [(["ipv4", "ipv6", "route"], {"adapters": [a for a in old["adapters"] if a["name"] in here],
                                          "network_advanced": {"routing_table": old_na["routing_table"]}}),
             (["proxy"], {"proxy": old["proxy"]})]
    if target:
        parts += [(["firewall"], {"firewall": _open_outbound(old["firewall"], cur["firewall"])}),
                  (["hosts"], {"network_advanced": {"hosts_file": _hosts_for(target["host"], old_na["hosts_file"],
                                                                             cur_na["hosts_file"])}})]
    else:
        parts += [(["firewall"], {"firewall": old["firewall"],
                                  "network_advanced": {"firewall_rules": old_na["firewall_rules"]}}),
                  (["hosts"], {"network_advanced": {"hosts_file": old_na["hosts_file"]}})]
    text, want, back = [], {"components": [], "network_advanced": {}}, {"network_advanced": {}}
    for comps, part in parts:
        diff = system_state.compare_system_state(part, cur)
        if not diff:
            continue
        text += diff
        want["components"] += comps
        for k, v in part.items():
            if k == "network_advanced":
                want[k].update(v)
                back[k].update({x: cur_na[x] for x in v})
            else:
                want[k] = v
                back[k] = {p: cur[k][p] for p in v} if k == "firewall" else cur[k]
    if want.get("adapters") == []:
        del want["adapters"], back["adapters"]
    rules = _new_blocks(good, now, target)
    text += [f"Rule chặn mới: {r['name']}" for r in rules]
    return {"text": text, "want": want, "back": {**back, "components": want["components"]}, "rules": rules}


def _disabled(good, now):
    return [n for n in now["off"] if n in good["on"]]


def changes(good, now, target=None):
    """Khac biet so voi ban tot, moi muc mot dong."""
    return [f"Card '{n}' bị tắt" for n in _disabled(good, now)] + plan(good, now, target)["text"]


# --- tra lai

def _switch_cards(names, on):
    for n in names:
        run_ps(f"{'Enable' if on else 'Disable'}-NetAdapter -Name {ps_str(n)} -Confirm:$false")


def _switch_rules(rules, on):
    keys = [ps_str("|".join((r["name"], "2" if r["direction"] == "Outbound" else "1", r["program"], r["remoteport"],
                             r["remoteip"]))) for r in rules]
    for i in range(0, len(keys), 40):  # dong lenh Windows co gioi han do dai
        run_ps(_PS_RULES.replace("__KEYS__", ", ".join(keys[i:i + 40])).replace("__ON__", "$true" if on else "$false"))


def _after_enabling(cards):
    """Card bi tat thi Windows khong cho biet dia chi. Bat len, cho no nhan cau hinh roi chup lai."""
    for _ in range(4):
        time.sleep(SETTLE)
        now = snapshot()
        if set(cards) <= {a["name"] for a in now["state"]["adapters"]}:
            break
    return now


def apply(good, now, target=None):
    """Dua may ve ban tot. Tra ve (nhung gi da doi, ham hoan lai nhu truoc khi goi)."""
    cards = _disabled(good, now)
    _switch_cards(cards, True)
    try:
        if cards:
            now = _after_enabling(cards)
        p = plan(good, now, target)
    except CaptureError:
        _switch_cards(cards, False)
        raise
    _switch_rules(p["rules"], False)
    if p["want"]["components"]:
        system_state.restore_system_state(p["want"])

    def undo():
        if p["back"]["components"]:
            system_state.restore_system_state(p["back"])
        _switch_rules(p["rules"], True)
        _switch_cards(cards, False)
    return [f"Card '{n}' bị tắt" for n in cards] + p["text"], undo


# --- theo doi va tu sua

def _is_here(url):
    host = urlsplit(url).hostname or ""
    return host == "localhost" or host == "::1" or bool(re.match(r"127\.", host))


class NetRecovery:
    """Theo doi duong toi server. Server chay ngay tren may nay thi theo doi duong tu server toi may kho."""

    def __init__(self, api, after=None):
        self.api = api
        self.after = max(30, config.AUTO_NET_RECOVERY if after is None else after)  # giay mat ket noi thi bat dau sua
        self.clock = time.monotonic
        self.url = None         # may dang theo doi
        self.last = None        # nhip truoc
        self.down_since = None
        self.saved = None       # lan gan nhat ghi nhan ban tot
        self.draft = None       # ban vua chup, goi duoc may kia them lan nua moi tinh la tot
        self.report = None      # viec da sua, cho gui len server
        self._reset()

    def _reset(self):
        self.down_since, self.tried, self.next_try = None, 0, 0

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="net-recovery").start()

    def _loop(self):
        while True:
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - loi la khong duoc lam mat viec theo doi
                log.exception("Theo dõi kết nối lỗi")
            time.sleep(CHECK_EVERY if self.down_since is None else CHECK_DOWN)

    def _ask(self, method, path, payload=None, timeout=5):
        """(ma HTTP, cau tra loi JSON) cua server, (None, None) neu khong goi duoc. Moi lan mot ket noi moi, vi ket noi cu
        khong cho biet gi ve cau hinh vua doi."""
        try:
            r = requests.request(method, self.api.url + path, json=payload, headers=self.api.auth_headers(),
                                 verify=self.api.s.verify, timeout=timeout)
            return r.status_code, r.json()
        except (requests.RequestException, ValueError):  # ValueError: khong phai JSON, vd trang loi cua proxy
            return None, None

    def reach(self):
        """True la goi duoc may kia, False la khong, None la khong co may nao khac de theo doi."""
        if not _is_here(self.api.url):
            self.url = self.api.url
            if self.draft is None and time.monotonic() - self.api.last_ok < FRESH:
                return True
            return self._ask("GET", "/api/ping")[0] == 200
        code, link = self._ask("GET", "/api/agent/link", timeout=ASK_LINK)
        self.url = link.get("kho") if code == 200 else None  # server tat hoac ban cu thi khong biet gi ve may kho
        return bool(link.get("ok")) if self.url else None

    def tick(self):
        if self.last is not None and self.clock() - self.last > 60:  # may vua ngu day, mang chua kip len
            self.down_since = self.draft = None
        up = self.reach()
        if up:
            self._reset()
            self._keep()
            self._send_report()
        else:
            self.draft = None
            if up is None:
                self._reset()
            elif self.down_since is None:
                self.down_since = self.clock()
            elif self.clock() - self.down_since >= self.after and self.clock() >= self.next_try:
                self._recover()
        self.last = self.clock()

    def _keep(self):
        if self.draft:
            save_good(self.draft)
            self.draft, self.saved = None, self.clock()
        elif self.saved is None or self.clock() - self.saved >= SAVE_EVERY:
            with job_locks.try_system() as free:
                if free:
                    self.draft = snapshot()

    def _recover(self):
        good = load_good()
        if not good:
            log.warning("Mất kết nối tới %s nhưng chưa ghi nhận được cấu hình mạng tốt nào", self.url)
            self.next_try = self.clock() + RECHECK
            return
        with job_locks.try_system() as free:
            if not free:
                return  # viec khac dang doi cau hinh, nhip sau xem lai
            now, target = snapshot(), _target(self.url)
            todo = changes(good, now, target)
            if not todo or moved(good, now):
                log.info("Mất kết nối tới %s nhưng %s nên không sửa", self.url,
                         "máy đang ở mạng khác" if todo else "cấu hình mạng của máy này không đổi")
                self.next_try = self.clock() + RECHECK
                return
            if not is_elevated():
                log.warning("Cấu hình mạng đã bị đổi (%s) nhưng agent không có quyền Administrator để sửa. Chạy "
                            "khoi_phuc_mang.bat", "; ".join(todo))
                self.next_try = self.clock() + RETRY[0]
                return
            log.warning("Mất kết nối tới %s, trả lại cấu hình mạng: %s", self.url, "; ".join(todo))
            done, undo = apply(good, now, target)
            if self._linked():
                log.warning("Đã nối lại được %s", self.url)
                self.report = {"offline_seconds": int(self.clock() - self.down_since), "changes": done}
                self._reset()
                return
            undo()
        wait = RETRY[self.tried] if self.tried < len(RETRY) else None
        self.next_try, self.tried = self.clock() + wait if wait else float("inf"), self.tried + 1
        log.warning("Vẫn chưa nối được nên đã hoàn lại cấu hình như trước khi thử. %s",
                    f"Thử lại sau {wait // 60} phút" if wait else "Không tự thử nữa cho tới khi có kết nối")

    def _linked(self):
        end = time.monotonic() + WAIT_LINK
        while not self.reach():
            if time.monotonic() >= end:
                return False
            time.sleep(min(3, WAIT_LINK))
        return True

    def _send_report(self):
        if self.report and (self._ask("POST", "/api/agent/net_recovery", self.report)[0] or 500) < 500:
            self.report = None  # 404 la server ban cu, khong co muc nay


# --- chay tay

def _when(snap):
    return time.strftime("%H:%M ngày %d/%m/%Y", time.localtime(snap["time"]))


def main(argv=None):
    vietnamese_console()
    ap = argparse.ArgumentParser(prog="python -m agent.net_recovery")
    ap.add_argument("cmd", choices=("save", "show", "restore"), help="ghi nhận cấu hình đang tốt, xem đã đổi gì, trả lại")
    ap.add_argument("--yes", action="store_true", help="trả lại luôn, không hỏi")
    a = ap.parse_args(argv)
    try:
        return _run(a)
    except CaptureError as e:
        ap.error(str(e))
    except OSError as e:
        ap.error(f"không ghi được {good_path()}: {e.strerror}")


def _run(a):
    if a.cmd == "save":
        snap = snapshot()
        save_good(snap)
        print(f"Đã ghi nhận cấu hình mạng lúc {_when(snap)}: {len(snap['on'])} card đang bật.")
        return 0
    good = load_good()
    if not good and os.path.exists(good_path()) and not is_elevated():
        print("Cần chạy bằng quyền Administrator mới đọc được cấu hình đã ghi nhận.")
        return 1
    if not good:
        print("Máy này chưa ghi nhận cấu hình mạng nào. Lúc hai máy đang nối được với nhau, hãy ghi nhận trước.")
        return 1
    now = snapshot()
    todo = changes(good, now)
    print(f"So với cấu hình ghi nhận lúc {_when(good)}:")
    print("\n".join(f"  {x}" for x in todo) or "  không có gì khác")
    if a.cmd == "show" or not todo:
        return 0
    if not is_elevated():
        print("Cần chạy bằng quyền Administrator mới trả lại được.")
        return 1
    if not a.yes and input("Trả lại cấu hình đã ghi nhận? (c = có): ").strip().lower() not in ("c", "co", "có", "y"):
        print("Không đổi gì.")
        return 1
    apply(good, now)
    left = changes(good, snapshot())
    print("\n".join(["Chưa trả lại được:"] + [f"  {x}" for x in left]) if left else "Đã trả lại xong.")
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
