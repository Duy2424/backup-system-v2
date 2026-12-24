"""
Cong chan cho sao luu kieu chep file.

So danh sach file hien tai voi lan chep thanh cong truoc (luu o WORK_DIR/copy_baseline). Thay dau hieu ransomware, hoac
thu muc nguon bong nhien trong tron, thi dung truoc khi chep va ban sao cu con nguyen.
Cong nay con nho moi ban sao la cua nguon nao (WORK_DIR/copy_targets.json), de hai lich khong thay the ban sao cua nhau.
"""
import hashlib
import os
import threading
from collections import Counter

from core import anomaly
from core.scanner import FileCache, make_matcher, scan
from shared import config
from shared.fileops import read_json, write_json
from shared.snapshot import long_path, path_key, root_names


def _dir():
    return os.path.join(config.WORK_DIR, "copy_baseline")


def _key(sources):
    norm = sorted(path_key(s).rstrip("\\/") for s in sources if s)
    return hashlib.sha256("\n".join(norm).encode("utf-8")).hexdigest()[:24]


def _baseline_path(sources):
    return os.path.join(_dir(), _key(sources) + ".json")


def _scan(sources):
    matcher = make_matcher()
    matcher.khos = None  # kho v2 cung duoc chep nguyen ra noi luu nen phai xet no nhu du lieu thuong
    return list(scan([os.path.abspath(s) for s in sources if s], matcher))


def load_baseline(sources):
    return read_json(_baseline_path(sources))


def save_baseline(sources, entries):
    write_json(_baseline_path(sources), {"tree": [
        {"path": e.path, "type": e.type, "size": e.size, "mtime_ns": e.mtime_ns} for e in entries if e.type == "file"]})


def _without_baseline(entries, t):
    files = [e for e in entries if e.type == "file"]
    locked = [e.path for e in files if os.path.splitext(e.path)[1].lower() in anomaly.RANSOM_EXT]
    ratio = len(locked) / len(files) if files else 0.0
    reasons = []
    if len(files) >= t["min_files"] and ratio >= t["max_change_ratio"]:
        reasons.append(f"{ratio:.0%} file có đuôi của mã độc tống tiền (.locked...)")
    return {"alarm": bool(reasons), "reasons": reasons, "files": len(files), "suspicious": len(locked),
            "examples": locked[:10], "baseline": False}


def _emptied(sources, entries, base):
    """Thu muc nguon van con nhung khong con file nao, trong khi lan truoc co. Tra ve [(duong dan, so file lan
    truoc)]."""
    before = Counter(f["path"].split("/", 1)[0] for f in base.get("tree", []))
    now = {e.path.split("/", 1)[0] for e in entries if e.type == "file"}
    srcs = [os.path.abspath(s) for s in sources if s]
    return [(s, before[name]) for s, name in zip(srcs, root_names(srcs))
            if before[name] and name not in now and os.path.isdir(long_path(s))]


def check(sources, thresholds=None, force=False):
    """Quet nguon va so voi moc. Tra ve (bao cao, entries), bat thuong thi nem anomaly.AnomalyDetected.

    force: quan tri da xac nhan thay doi la co chu dich nen van chep, moc moi duoc luu sau lan chep nay."""
    t = dict(anomaly.DEFAULT, **(thresholds or {}))
    entries = _scan(sources)
    base = load_baseline(sources)
    if base is None:
        report = _without_baseline(entries, t)
    else:
        report = anomaly.assess(entries, base, FileCache(base.get("tree", [])), t)
        report["baseline"] = True
        for path, n in _emptied(sources, entries, base):
            report["alarm"] = True
            report["reasons"].append(f"thư mục {path} đang trống, lần trước có {n} file")
    if report["alarm"] and not force:
        raise anomaly.AnomalyDetected(report)
    return report, entries


# --- moi ban sao thuoc ve mot nguon

_targets_lock = threading.Lock()  # hai viec cung chep xong thi khong duoc ghi mat phan cua nhau


def _targets_path():
    return os.path.join(config.WORK_DIR, "copy_targets.json")


def _key_of(path):
    return path_key(path).rstrip("\\/")


def check_targets(items):
    """items la ket qua file_copy.plan_copy. Nem ValueError neu ban sao sap bi thay the la cua nguon khac.

    Chuyen nay xay ra khi hai lich chep hai thu muc trung ten vao cung noi luu: khong chan thi moi lan chay lai xoa mat
    ban sao cua nguon kia."""
    owners = read_json(_targets_path()) or {}
    for it in items:
        owner = owners.get(_key_of(it["target"]))
        if it["existed"] and isinstance(owner, str) and _key_of(owner) != _key_of(it["source"]):
            raise ValueError(f"{it['target']} đang là bản sao của {owner}, chép {it['source']} vào đó sẽ xoá mất bản này. "
                             "Chọn nơi lưu khác, hoặc đổi tên / xoá bản đó nếu không cần nữa")


def remember_targets(items):
    with _targets_lock:
        owners = {t: s for t, s in (read_json(_targets_path()) or {}).items() if os.path.exists(long_path(t))}
        owners.update((_key_of(it["target"]), it["source"]) for it in items)
        write_json(_targets_path(), owners)
