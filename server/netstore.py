"""Du lieu phan Mang tren server: profile mang, router MikroTik (mat khau SSH ma hoa AES-256-GCM), ban sao luu router."""
import base64
import difflib
import hashlib
import ipaddress
import json
import os
import re
import secrets
import sqlite3

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from shared import config, database
from shared.text import natural

PROFILE_COMPONENTS = ["ipv4", "ipv6", "firewall", "hosts", "shares", "route", "portproxy", "defender", "router", "proxy"]
MAX_STATE_BYTES = 2 * 1024 * 1024
_HOST_RE = re.compile(r"^[A-Za-z0-9.:_-]{1,253}$")
_USER_RE = re.compile(r"^[^\s\"'\\;|&<>]{1,64}$")
_ALIAS_RE = re.compile(r'^[^"&|<>^%\r\n]{1,128}$')


class InputError(ValueError):
    """Du lieu nguoi dung nhap khong hop le (server tra 400 kem thong bao nay)."""


class NameTaken(Exception):
    """Da co profile cung ten (khong phan biet hoa thuong) - server tra 409."""


def _loads(v, default=None):
    try:
        return json.loads(v) if v else default
    except (TypeError, ValueError):
        return default


# --- ma hoa mat khau router

def _key(secret):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"bks-router-pw", info=b"v1").derive(secret.encode())


def seal(plaintext, secret):
    nonce = secrets.token_bytes(12)
    ct = AESGCM(_key(secret)).encrypt(nonce, plaintext.encode("utf-8"), b"router")
    return "v1:" + base64.b64encode(nonce + ct).decode()


def unseal(token, secret):
    if not token:
        return ""
    raw = base64.b64decode(token.split(":", 1)[1])
    try:
        return AESGCM(_key(secret)).decrypt(raw[:12], raw[12:], b"router").decode("utf-8")
    except Exception:  # noqa: BLE001 - khoa server da doi
        raise InputError("Không giải mã được mật khẩu router (khoá server đã đổi?) - hãy nhập lại mật khẩu") from None


# --- profile mang

def _ip(v, label, version=4):
    try:
        a = ipaddress.ip_address(str(v).strip())
    except ValueError:
        raise InputError(f"{label} không hợp lệ: {v}") from None
    if a.version != version:
        raise InputError(f"{label} phải là địa chỉ IPv{version}: {v}")
    return str(a)


def _mask_prefix(v):
    s = str(v or "").strip().lstrip("/")
    if not s:
        return 24, "255.255.255.0"
    try:
        if s.isdigit():
            n = ipaddress.ip_network(f"0.0.0.0/{s}")
        else:
            n = ipaddress.ip_network(f"0.0.0.0/{s}")
    except ValueError:
        raise InputError(f"Subnet mask không hợp lệ: {v}") from None
    return n.prefixlen, str(n.netmask)


def _items(value, what):
    """Danh sach doi tuong tu form / file nhap: sai kieu -> bao loi nhap lieu (400), khong loi 500."""
    if value in (None, ""):
        return []
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value) or len(value) > 256:
        raise InputError(f"{what} phải là danh sách (tối đa 256 mục)")
    return value


def _metric(v, what):
    try:
        return max(1, min(int(v or 1), 9999))
    except (TypeError, ValueError):
        raise InputError(f"{what}: metric phải là số") from None


def manual_state(data):
    """Form nhap tay tren web -> state cung dinh dang voi system_state.capture_system_state()."""
    adapters, comps = [], []
    for i, a in enumerate(_items(data.get("adapters"), "Danh sách card mạng"), 1):
        name = str(a.get("name") or "").strip()
        if not name:
            raise InputError(f"Card #{i}: chưa nhập tên card mạng (vd Ethernet0)")
        if not _ALIAS_RE.match(name):
            raise InputError(f"Card #{i}: tên card có ký tự không cho phép")
        if a.get("dhcp"):
            v4 = {"dhcp": True, "ip": None, "prefix": None, "subnet_mask": None, "gateway": None, "dns": []}
        else:
            prefix, mask = _mask_prefix(a.get("mask") or a.get("prefix"))
            v4 = {"dhcp": False, "ip": _ip(a.get("ip"), f"Card '{name}': địa chỉ IP"), "prefix": prefix, "subnet_mask": mask,
                  "gateway": _ip(a["gateway"], f"Card '{name}': gateway") if str(a.get("gateway") or "").strip() else None,
                  "dns": []}
        dns = a.get("dns") or []
        if not isinstance(dns, list):
            raise InputError(f"Card '{name}': DNS phải là danh sách địa chỉ")
        v4["dns"] = [_ip(d, f"Card '{name}': DNS") for d in dns if str(d).strip()][:4]
        adapters.append({"name": name, "mac": None, "ipv4": v4, **{k: v4[k] for k in v4}})
    if adapters:
        comps.append("ipv4")
    routes = []
    for i, r in enumerate(_items(data.get("routes"), "Danh sách route"), 1):
        dest = _ip(r.get("destination"), f"Route #{i}: đích")
        _, mask = _mask_prefix(r.get("mask") or "255.255.255.0")
        routes.append({"destination": dest, "mask": mask, "gateway": _ip(r.get("gateway"), f"Route #{i}: gateway"),
                       "metric": _metric(r.get("metric"), f"Route #{i}"), "persistent": True})
    state = {"components": comps, "adapters": adapters}
    if routes:
        comps.append("route")
        state["network_advanced"] = {"routing_table": routes}
    if not comps:
        raise InputError("Profile trống: thêm ít nhất một card mạng hoặc một route")
    return state


def clean_state(state):
    """Profile chup tu agent / nhap file: bo phan khong dung (Wi-Fi co mat khau, bang route dang chay rat dai)."""
    if not isinstance(state, dict):
        raise InputError("Nội dung profile phải là một đối tượng JSON")
    st = {k: v for k, v in state.items() if k not in ("wifi",)}
    for key, typ, what in (("adapters", list, "danh sách"), ("network_advanced", dict, "đối tượng"),
                           ("router", dict, "đối tượng")):
        if st.get(key) is not None and not isinstance(st[key], typ):
            raise InputError(f"Nội dung profile: '{key}' phải là {what} JSON")
    if any(not isinstance(a, dict) for a in st.get("adapters") or []):
        raise InputError("Nội dung profile: mỗi card mạng trong 'adapters' phải là một đối tượng JSON")
    if isinstance(st.get("router"), dict):
        st["router"] = {k: v for k, v in st["router"].items() if k != "route_print"}
    comps = [c for c in st.get("components") or [] if isinstance(c, str) and c in PROFILE_COMPONENTS] \
        if isinstance(st.get("components"), list) else []
    if not comps:  # file JSON tu 'netplan export' cu: suy ra thanh phan tu khoa co mat
        comps = [c for c in PROFILE_COMPONENTS if c in st] + (["ipv4"] if st.get("adapters") else [])
        na = st.get("network_advanced") or {}
        comps += [c for c, k in (("route", "routing_table"), ("hosts", "hosts_file"), ("shares", "network_shares"),
                                 ("portproxy", "port_proxy")) if k in na]
    st["components"] = sorted(set(comps), key=PROFILE_COMPONENTS.index)
    if not st["components"]:
        raise InputError("Không tìm thấy cấu hình mạng nào trong nội dung này")
    if len(json.dumps(st, ensure_ascii=False)) > MAX_STATE_BYTES:
        raise InputError("Profile quá lớn (tối đa 2 MB)")
    return st


def _d(v):
    return v if isinstance(v, dict) else {}


def _short(v, n=200):
    return str(v)[:n] if v is not None else None


def _l(v):
    return v if isinstance(v, list) else []


def summarize(state):
    """Tom tat de hien thi. Phong ho: profile cu / do ban loi ghi co the sai kieu - danh sach profile khong duoc loi."""
    st = _d(state)
    ads = []
    for a in _l(st.get("adapters")):
        if not isinstance(a, dict):
            continue
        v4 = _d(a.get("ipv4")) or a
        ads.append({"name": a.get("name"), "dhcp": bool(v4.get("dhcp")), "ip": v4.get("ip"),
                    "prefix": v4.get("prefix"), "gateway": v4.get("gateway"), "dns": _l(v4.get("dns"))})
    na, ro = _d(st.get("network_advanced")), _d(st.get("router"))
    return {"adapters": ads, "routes": len(_l(na.get("routing_table"))) + len(_l(ro.get("routes"))),
            "firewall_rules": len(_l(na.get("firewall_rules"))), "nat": len(_l(ro.get("nat"))),
            "forwarding_on": sum(1 for f in _l(ro.get("forwarding"))
                                 if isinstance(f, dict) and str(f.get("forwarding")).lower() == "enabled")}


def profile_out(p, full=False):
    st = _d(_loads(p.get("state"), {}))
    out = {"id": p["id"], "name": p["name"], "description": p.get("description") or "", "source": p["source"],
           "host": p.get("host"), "components": _l(_loads(p.get("components"), [])),
           "created_at": p.get("created_at"), "updated_at": p.get("updated_at"), "summary": summarize(st)}
    if full:
        out["state"] = st
    return out


def _by_name(r):
    """Sap ten nhu nguoi doc ("Tầng 2" truoc "Tầng 10"); ORDER BY name COLLATE NOCASE thi nguoc lai va day ten bat dau
    bang chu co dau ("Đà Nẵng") xuong cuoi danh sach."""
    return natural(r["name"]), r["name"] or "", r["id"]


def list_profiles(user_id):
    with database.get_db() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM network_profiles WHERE user_id=?", (user_id,))]
    return sorted(rows, key=_by_name)


def get_profile(pid):
    with database.get_db() as conn:
        r = conn.execute("SELECT * FROM network_profiles WHERE id=?", (pid,)).fetchone()
        return dict(r) if r else None


def name_taken(user_id, name, except_id=None):
    with database.get_db() as conn:
        r = conn.execute("SELECT id FROM network_profiles WHERE user_id=? AND name=? COLLATE NOCASE", (user_id, name)).fetchone()
    return bool(r) and r["id"] != except_id


def check_name(name):
    n = str(name or "").strip()
    if not n:
        raise InputError("Hãy đặt tên cho profile")
    if len(n) > 60:
        raise InputError("Tên profile tối đa 60 ký tự")
    return n


def save_profile(user_id, name, state, source, description="", host=None, profile_id=None, rename=True):
    """rename=True (ket qua chup tu may): trung ten -> them " (2)", " (3)"...; False (tao tu app): trung -> NameTaken."""
    st = clean_state(state)
    now = database.now_iso()
    with database.get_db() as conn:
        if profile_id:
            conn.execute("UPDATE network_profiles SET state=?, components=?, source=?, host=?, updated_at=? WHERE id=?",
                         (json.dumps(st, ensure_ascii=False), json.dumps(st["components"]), source, host, now, profile_id))
            return profile_id
        # kiem tra ten + chen trong CUNG 1 giao dich ghi: truoc day 2 yeu cau cung ten cung luc (bam tao 2 lan, 2 may
        # chup cung 1 profile) deu qua buoc kiem tra roi va rang buoc UNIQUE -> loi 500 / mat ket qua chup
        conn.execute("BEGIN IMMEDIATE")
        base, i = name, 2
        while conn.execute("SELECT 1 FROM network_profiles WHERE user_id=? AND name=? COLLATE NOCASE",
                           (user_id, name)).fetchone():
            if not rename:
                raise NameTaken(name)
            name, i = f"{base} ({i})", i + 1
        cur = conn.execute(
            "INSERT INTO network_profiles (user_id, name, description, source, host, components, state, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, name, description, source, host, json.dumps(st["components"]), json.dumps(st, ensure_ascii=False), now, now))
        return cur.lastrowid


def update_profile_meta(pid, name=None, description=None):
    sets, args = [], []
    if name is not None:
        sets.append("name=?")
        args.append(name)
    if description is not None:
        sets.append("description=?")
        args.append(description)
    if sets:
        with database.get_db() as conn:
            if name is not None:  # doi ten: kiem tra trung + ghi nguyen tu (2 profile doi cung 1 ten cung luc)
                conn.execute("BEGIN IMMEDIATE")
                r = conn.execute("SELECT user_id FROM network_profiles WHERE id=?", (pid,)).fetchone()
                if r and conn.execute("SELECT 1 FROM network_profiles WHERE user_id=? AND name=? COLLATE NOCASE "
                                      "AND id<>?", (r["user_id"], name, pid)).fetchone():
                    raise NameTaken(name)
            conn.execute(f"UPDATE network_profiles SET {', '.join(sets)}, updated_at=? WHERE id=?",
                         (*args, database.now_iso(), pid))


def delete_profile(pid):
    with database.get_db() as conn:
        conn.execute("DELETE FROM network_profiles WHERE id=?", (pid,))


# --- router

def check_router_input(d, need_password=True):
    name = str(d.get("name") or "").strip()[:60]
    host = str(d.get("host") or "").strip()
    user = str(d.get("username") or "").strip()
    try:
        port = int(d.get("port") or 22)
    except (TypeError, ValueError):
        port = 0
    if not name:
        raise InputError("Hãy đặt tên cho thiết bị (vd R1 phòng lab)")
    if not _HOST_RE.match(host):
        raise InputError("Địa chỉ router không hợp lệ (IP hoặc tên máy)")
    if not 1 <= port <= 65535:
        raise InputError("Cổng SSH phải từ 1 đến 65535")
    if not _USER_RE.match(user):
        raise InputError("Tên đăng nhập router không hợp lệ")
    pw = d.get("password")
    if need_password and not pw:
        raise InputError("Hãy nhập mật khẩu SSH của router")
    if pw is not None and (not isinstance(pw, str) or len(pw) > 256):
        raise InputError("Mật khẩu không hợp lệ")
    return {"name": name, "host": host, "port": port, "username": user, "password": pw}


def router_out(r, last=None):
    return {"id": r["id"], "name": r["name"], "vendor": r["vendor"], "host": r["host"], "port": r["port"],
            "username": r["username"], "host_key": r.get("host_key"), "info": _loads(r.get("info"), {}) or {},
            "created_at": r.get("created_at"), "has_password": bool(r.get("password_sealed")),
            "last_backup": router_backup_out(last) if last else None}


def router_backup_out(b):
    return {"id": b["id"], "router_id": b["router_id"], "identity": b.get("identity"), "version": b.get("version"),
            "rsc_size": b.get("rsc_size") or 0, "bin_size": b.get("bin_size") or 0, "rsc_sha256": b.get("rsc_sha256"),
            "bin_sha256": b.get("bin_sha256"), "has_binary": bool(b.get("bin_file")), "created_at": b.get("created_at")}


def list_routers(user_id):
    with database.get_db() as conn:
        rows = sorted((dict(r) for r in conn.execute("SELECT * FROM routers WHERE user_id=?", (user_id,))),
                      key=_by_name)
        out = []
        for r in rows:
            last = conn.execute("SELECT * FROM router_backups WHERE router_id=? ORDER BY id DESC LIMIT 1", (r["id"],)).fetchone()
            out.append((r, dict(last) if last else None))
        return out


def get_router(rid):
    with database.get_db() as conn:
        r = conn.execute("SELECT * FROM routers WHERE id=?", (rid,)).fetchone()
        return dict(r) if r else None


def _name_clash(conn, user_id, name, except_id=0):
    if conn.execute("SELECT 1 FROM routers WHERE user_id=? AND name=? COLLATE NOCASE AND id<>?",
                    (user_id, name, except_id)).fetchone():
        raise InputError(f"Đã có thiết bị tên '{name}'")


def create_router(user_id, d, secret):
    with database.get_db() as conn:
        _name_clash(conn, user_id, d["name"])
        try:
            cur = conn.execute(
                "INSERT INTO routers (user_id, name, vendor, host, port, username, password_sealed, created_at)"
                " VALUES (?, ?, 'mikrotik', ?, ?, ?, ?, ?)",
                (user_id, d["name"], d["host"], d["port"], d["username"], seal(d["password"], secret),
                 database.now_iso()))
        except sqlite3.IntegrityError:  # hai yeu cau cung ten cung luc
            raise InputError(f"Đã có thiết bị tên '{d['name']}'") from None
        return cur.lastrowid


def update_router(rid, d, secret):
    r = get_router(rid)
    sets = {"name": d["name"], "host": d["host"], "port": d["port"], "username": d["username"]}
    if (r["host"], r["port"]) != (d["host"], d["port"]):
        sets["host_key"] = None  # doi dia chi -> ghi nhan lai khoa SSH
    if d.get("password"):
        sets["password_sealed"] = seal(d["password"], secret)
    with database.get_db() as conn:
        _name_clash(conn, r["user_id"], d["name"], rid)
        try:
            conn.execute(f"UPDATE routers SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), rid))
        except sqlite3.IntegrityError:
            raise InputError(f"Đã có thiết bị tên '{d['name']}'") from None


def set_router_seen(rid, info):
    """Lan ket noi thanh cong: luu thong tin + khoa SSH (lan dau)."""
    info = dict(info) if isinstance(info, dict) else {}
    hk = info.pop("host_key", None)
    hk = hk if isinstance(hk, str) and len(hk) <= 4096 else None
    with database.get_db() as conn:
        conn.execute("UPDATE routers SET info=?, host_key=COALESCE(host_key, ?) WHERE id=?",
                     (json.dumps(info, ensure_ascii=False), hk, rid))


def delete_router(rid):
    with database.get_db() as conn:
        conn.execute("DELETE FROM router_backups WHERE router_id=?", (rid,))
        conn.execute("DELETE FROM routers WHERE id=?", (rid,))


def conn_params(r, secret):
    """Thong tin ket noi gui cho agent (chi luc agent nhan job, khong luu trong bang jobs)."""
    return {"host": r["host"], "port": r["port"], "username": r["username"],
            "password": unseal(r.get("password_sealed"), secret), "host_key": r.get("host_key")}


def router_dir(user_id, rid):
    d = os.path.join(config.STORAGE_DIR, f"user_{int(user_id)}", "routers", str(int(rid)))
    os.makedirs(d, exist_ok=True)
    return d


def _write_new(path, data):
    """Kho chi them: khong bao gio ghi de file da co."""
    with open(path, "xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def save_router_backup(user_id, rid, payload):
    info = _d(payload.get("info"))
    rsc = str(payload.get("rsc") or "")
    if not rsc.strip():
        raise InputError("Agent không gửi nội dung cấu hình router")
    try:
        binary = base64.b64decode(payload["binary_b64"], validate=True) if payload.get("binary_b64") else b""
    except (TypeError, ValueError):
        raise InputError("File .backup nhận được không đúng định dạng base64") from None
    rsc_b = rsc.encode("utf-8")
    if payload.get("rsc_sha256") and hashlib.sha256(rsc_b).hexdigest() != payload["rsc_sha256"]:
        raise InputError("Cấu hình router nhận được bị hỏng (sai SHA-256)")
    if binary and payload.get("binary_sha256") and hashlib.sha256(binary).hexdigest() != payload["binary_sha256"]:
        raise InputError("File .backup nhận được bị hỏng (sai SHA-256)")
    d = router_dir(user_id, rid)
    stamp = database.now_iso()[:19].replace(":", "").replace("-", "").replace("T", "_")
    base = f"{stamp}_{secrets.token_hex(3)}"
    _write_new(os.path.join(d, base + ".rsc"), rsc_b)
    if binary:
        _write_new(os.path.join(d, base + ".backup"), binary)
    with database.get_db() as conn:
        cur = conn.execute(
            "INSERT INTO router_backups (router_id, user_id, identity, version, rsc_file, rsc_size, rsc_sha256,"
            " bin_file, bin_size, bin_sha256, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rid, user_id, _short(info.get("identity")), _short(info.get("version")), base + ".rsc", len(rsc_b),
             hashlib.sha256(rsc_b).hexdigest(), (base + ".backup") if binary else None, len(binary),
             hashlib.sha256(binary).hexdigest() if binary else None, database.now_iso()))
        bid = cur.lastrowid
    set_router_seen(rid, info)
    return bid


def list_router_backups(rid, limit=100):
    with database.get_db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM router_backups WHERE router_id=? ORDER BY id DESC LIMIT ?",
                                              (rid, limit))]


def get_router_backup(bid):
    with database.get_db() as conn:
        r = conn.execute("SELECT * FROM router_backups WHERE id=?", (bid,)).fetchone()
        return dict(r) if r else None


def backup_path(b, kind):
    name = b.get("rsc_file") if kind == "rsc" else b.get("bin_file")
    if not name or not re.fullmatch(r"[0-9_a-f]+\.(rsc|backup)", name):
        return None
    p = os.path.join(config.STORAGE_DIR, f"user_{int(b['user_id'])}", "routers", str(int(b["router_id"])), name)
    return p if os.path.isfile(p) else None


def read_rsc(b):
    p = backup_path(b, "rsc")
    if not p:
        return None
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


def diff_rsc(old_text, new_text, old_label, new_label):
    """So sanh 2 ban xuat (bo dong ngay gio dau file). Tra ve {added, removed, diff}."""
    from agent.mikrotik import strip_export_header
    a = strip_export_header(old_text).splitlines()
    b = strip_export_header(new_text).splitlines()
    lines = list(difflib.unified_diff(a, b, old_label, new_label, lineterm="", n=2))
    return {"added": sum(1 for l in lines if l.startswith("+") and not l.startswith("+++")),
            "removed": sum(1 for l in lines if l.startswith("-") and not l.startswith("---")),
            "diff": "\n".join(lines)}
