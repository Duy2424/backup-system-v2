"""
Muc luc theo ngay gio cua cac ban sao luu tren cloud.

Kho dat ten moi file theo SHA-256 nen nhin vao bucket khong biet ban nao cua ngay nao. Moi ban sao luu co them mot file
nho, vd theo-ngay/2026/12/23/10-30-05_PC-KETOAN_<12 ky tu dau cua ma>.json, chi ghi ma ban sao luu, gio va ten may. File
bi khoa nhu du lieu. Danh sach doc tu bucket nen mat CSDL cua server van xem duoc.
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import quote, unquote

from shared import database
from server import cloud
from server.routes.serializers import ts

FOLDER = "theo-ngay"
SHORT = 12  # so ky tu dau cua ma ban sao luu ghi trong ten file
NAME_BYTES = 200  # MinIO luu moi doan ten thanh mot ten file tren dia, toi da 255 byte
KEY_RE = re.compile(FOLDER + r"/(\d{4}/\d\d/\d\d/\d\d-\d\d-\d\d)_([^/]*)_([0-9a-f]{%d})\.json" % SHORT)


def day_key(when, machine, sid):
    """when la datetime co mui gio. Thu muc ngay tinh theo gio cua server, cung gio voi tren app."""
    name = b""
    for c in machine:  # chu (ke ca co dau) va so giu nguyen cho de doc, ky tu khac doi thanh %XX
        part = (c if c.isalnum() or c in "-_." else quote(c, safe="", errors="replace")).encode()
        if len(name) + len(part) > NAME_BYTES:
            break
        name += part
    return f"{FOLDER}/{when.astimezone():%Y/%m/%d/%H-%M-%S}_{name.decode()}_{sid[:SHORT]}.json"


def parse_day_key(rel):
    """Nguoc cua day_key: {"time", "machine", "short"}, None neu khong phai file theo ngay."""
    m = KEY_RE.fullmatch(rel)
    try:
        return m and {"time": datetime.strptime(m[1], "%Y/%m/%d/%H-%M-%S").astimezone(), "machine": unquote(m[2]),
                      "short": m[3]}
    except (ValueError, OverflowError, OSError):  # khong co ngay do, hoac ngoai khoang Windows doi duoc mui gio
        return None


def _known(rels):
    """{12 ky tu dau: muc}. Mot ban co the co hai file, file co ten may duoc uu tien (xem push)."""
    out = {}
    for d in filter(None, map(parse_day_key, rels)):
        if d["machine"] or d["short"] not in out:
            out[d["short"]] = d
    return out


def push(cli, s, snapshots, remote):
    """Ghi file theo ngay cho cac ban sao luu chua co. snapshots: [{"id", "mtime"}] da nam tren cloud. Tra ve so file ghi.

    Luc day len co the server chua biet ban do cua may nao: agent chua kip bao xong, hoac sao luu bang dong lenh. File da
    khoa nen khong sua duoc, lan sau biet ten may thi ghi them mot file nua."""
    known, rows, todo = _known(remote), database.v2_backups(), []
    for sn in snapshots:
        sid, row = sn["id"], rows.get(sn["id"]) or {}
        have, machine = known.get(sid[:SHORT]), row.get("host") or ""
        if have and (have["machine"] or not machine):
            continue
        try:
            when = datetime.fromisoformat(ts(row.get("created_at")) or sn.get("mtime") or "")
        except ValueError:
            when = datetime.now()
        when = when.astimezone().replace(microsecond=0)
        body = json.dumps({"sid": sid, "time": when.isoformat(), "machine": machine}, ensure_ascii=False, indent=1)
        todo.append((day_key(when, machine, sid), body.encode("utf-8", "replace")))
    with ThreadPoolExecutor(max_workers=int(s.get("workers") or 4)) as ex:
        list(ex.map(lambda t: cloud._upload(cli, s, *t, "application/json; charset=utf-8"), todo))
    return len(todo)


def of_snapshots(rels, sids):
    """Cac file theo ngay trong `rels` thuoc ve cac ban sao luu `sids`, de gia han khoa cung voi du lieu."""
    short = {sid[:SHORT] for sid in sids}
    return [rel for rel in rels if (d := parse_day_key(rel)) and d["short"] in short]


def listing(cli, s):
    """Cac ban sao luu dang co tren cloud, moi nhat truoc: [{"sid", "time", "machine"}]. Chi doc ten file tren bucket.

    Ban day len bang phan mem cu chua co file theo ngay thi tam lay luc day, khong co ten may."""
    known, out = _known(cloud._remote_index(cli, s, FOLDER + "/")), []
    for rel, r in cloud._remote_index(cli, s, "snapshots/").items():
        if cloud.KHO_REL.fullmatch(rel):
            sid = rel.partition("/")[2]
            d = known.get(sid[:SHORT]) or {"time": r["pushed"].astimezone(), "machine": ""}
            out.append({"sid": sid, "time": d["time"].isoformat(timespec="seconds"), "machine": d["machine"]})
    return sorted(out, key=lambda b: (datetime.fromisoformat(b["time"]), b["sid"]), reverse=True)


def read(secret):
    """listing cho app. Nguoi dung dang ngoi cho nen chi thu lai mot lan."""
    s = cloud.load_settings()
    cli = cloud._client(s, secret, timeout=20, attempts=2)
    try:
        return listing(cli, s)
    except Exception as e:  # noqa: BLE001
        raise cloud.CloudError(f"Không đọc được danh sách trên cloud: {cloud._err_text(e)}", 502,
                               "cloud_unreachable") from None
