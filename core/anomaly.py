"""
Cong chan bat thuong truoc khi sao luu, de phat hien ransomware.

Bao dong khi file moi ~bks_canary* bi sua hoac xoa. Cung bao dong khi ti le file doi tu max_change_ratio tro len va
trong so do ti le file dang ngo (entropy tren 7,5 bit/byte, duoi .locked, .encrypted...) tu max_suspicious_ratio tro
len.
"""
import fnmatch
import math
import os
from collections import Counter

from core.errors import CoreError
from shared.snapshot import long_path
from shared.text import vn_int

CANARY_PATTERNS = ["~bks_canary*"]
COMPRESSED_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".zip", ".7z", ".rar", ".gz", ".mp4", ".mkv",
                  ".mp3", ".pdf", ".docx", ".xlsx", ".pptx", ".bak", ".trn", ".bkup", ".msi", ".exe", ".dll", ".cab"}
RANSOM_EXT = {".locked", ".encrypted", ".crypt", ".crypted", ".enc", ".lock", ".locky", ".wncry", ".ryk"}
DEFAULT = {"max_change_ratio": 0.30, "max_suspicious_ratio": 0.50, "entropy": 7.5, "sample": 65536, "min_files": 20}


class AnomalyDetected(CoreError):
    def __init__(self, report):
        super().__init__("Phát hiện bất thường, dừng sao lưu: " + "; ".join(report["reasons"]))
        self.report = report


def entropy(data):
    if not data:
        return 0.0
    n = len(data)
    return -sum(c / n * math.log2(c / n) for c in Counter(data).values())


def _is_canary(path, patterns):
    name = path.rsplit("/", 1)[-1].lower()
    return any(fnmatch.fnmatchcase(name, p.lower()) for p in patterns)


def assess(entries, parent_snap, cache, thresholds=None, canaries=None):
    """entries la cac Entry tu scanner, cache la FileCache cua snapshot cha. Tra ve bao cao dang dict."""
    t = dict(DEFAULT, **(thresholds or {}))
    pats = list(CANARY_PATTERNS) + list(canaries or [])
    files = [e for e in entries if e.type == "file"]
    prev = {e["path"]: e for e in (parent_snap or {}).get("tree", []) if e.get("type") == "file"}
    current = {e.path for e in files}
    changed = [e for e in files if e.path in prev and cache.match(e) is None]
    added = [e for e in files if e.path not in prev]
    removed = [p for p in prev if p not in current]
    reasons = []

    canary_hit = [e.path for e in changed if _is_canary(e.path, pats)] + [p for p in removed if _is_canary(p, pats)]
    if canary_hit:
        reasons.append(f"file mồi bị sửa/xoá: {', '.join(canary_hit[:5])}")

    suspicious, sampled = [], 0
    for e in changed + added:
        ext = os.path.splitext(e.path)[1].lower()
        if ext in RANSOM_EXT:
            suspicious.append(e.path)
            continue
        if ext in COMPRESSED_EXT or e.size == 0:
            continue
        try:
            with open(long_path(e.abs), "rb") as f:
                data = f.read(t["sample"])
        except OSError:
            continue
        sampled += 1
        if entropy(data) > t["entropy"]:
            suspicious.append(e.path)

    base = max(len(prev), 1)
    change_ratio = (len(changed) + len(added) + len(removed)) / base
    touched = len(changed) + len(added)
    susp_ratio = len(suspicious) / touched if touched else 0.0
    if prev and len(prev) >= t["min_files"] and change_ratio >= t["max_change_ratio"] \
            and susp_ratio >= t["max_suspicious_ratio"]:
        # Noi so file, khong noi phan tram: ma doc doi ten a.docx thanh a.docx.locked thi tinh ca file mat lan file moi,
        # ra 200%.
        what = ", ".join(f"{vn_int(len(x))} file {w}" for x, w in (
            (changed, "bị sửa"), (added, "mới"), (removed, "bị xoá hoặc đổi tên")) if x)
        reasons.append(f"{what} (bản trước có {vn_int(len(prev))} file), {susp_ratio:.0%} file sửa / mới có dấu hiệu "
                       "bị mã hoá")
    return {"alarm": bool(reasons), "reasons": reasons, "files": len(files), "changed": len(changed),
            "added": len(added), "removed": len(removed), "change_ratio": round(change_ratio, 4),
            "suspicious": len(suspicious), "suspicious_ratio": round(susp_ratio, 4), "sampled": sampled,
            "examples": suspicious[:10], "canary_hits": canary_hit}
