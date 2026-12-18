"""
Cong chan cho sao luu kieu chep file.

So danh sach file hien tai voi lan chep thanh cong truoc (luu o WORK_DIR/copy_baseline).
Thay dau hieu ransomware thi dung truoc khi chep, ban sao cu con nguyen.
"""
import hashlib
import json
import os

from core import anomaly
from core.scanner import FileCache, make_matcher, scan
from shared import config


def _dir():
    return os.path.join(config.WORK_DIR, "copy_baseline")


def _key(sources):
    norm = sorted(os.path.normcase(os.path.abspath(s)).rstrip("\\/") for s in sources if s)
    return hashlib.sha256("\n".join(norm).encode("utf-8")).hexdigest()[:24]


def _baseline_path(sources):
    return os.path.join(_dir(), _key(sources) + ".json")


def _scan(sources):
    return list(scan([os.path.abspath(s) for s in sources if s], make_matcher()))


def load_baseline(sources):
    try:
        with open(_baseline_path(sources), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_baseline(sources, entries):
    os.makedirs(_dir(), exist_ok=True)
    tree = [{"path": e.path, "type": e.type, "size": e.size, "mtime_ns": e.mtime_ns}
            for e in entries if e.type == "file"]
    tmp = _baseline_path(sources) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"tree": tree}, f)
    os.replace(tmp, _baseline_path(sources))


def _without_baseline(entries, t):
    files = [e for e in entries if e.type == "file"]
    locked = [e.path for e in files if os.path.splitext(e.path)[1].lower() in anomaly.RANSOM_EXT]
    ratio = len(locked) / len(files) if files else 0.0
    reasons = []
    if len(files) >= t["min_files"] and ratio >= t["max_change_ratio"]:
        reasons.append(f"{ratio:.0%} file có đuôi của mã độc tống tiền (.locked...)")
    return {"alarm": bool(reasons), "reasons": reasons, "files": len(files), "suspicious": len(locked),
            "examples": locked[:10], "baseline": False}


def check(sources, thresholds=None, force=False):
    """Quet nguon, so voi moc. Tra ve (bao_cao, entries). Nem anomaly.AnomalyDetected neu bat thuong
    (force: quan tri da xac nhan thay doi la co chu dich - van chep, moc moi duoc luu sau lan chep nay)."""
    t = dict(anomaly.DEFAULT, **(thresholds or {}))
    entries = _scan(sources)
    base = load_baseline(sources)
    if base is None:
        report = _without_baseline(entries, t)
    else:
        report = anomaly.assess(entries, base, FileCache(base.get("tree", [])), t)
        report["baseline"] = True
    if report["alarm"] and not force:
        raise anomaly.AnomalyDetected(report)
    return report, entries
