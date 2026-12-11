"""
Kich ban K5 - "thu xoa ban sao luu": gui lenh xoa / ghi de / sua toi API kho va chung minh kho tu choi.

Dung chung cho:
  - bench/dien_tap.py k5          (dong lenh, ghi CSV)
  - job "tamper" cua agent        (nut "Thu xoa ban sao luu" tren web, bang ket qua hien tren trang Cai dat)
  - postman/K5_thu_xoa_kho.postman_collection.json lam cung danh sach lenh bang tay (Postman / Thunder Client)

Ket qua tung lenh (verdict):
  TU CHOI          kho tra 4xx/5xx (405 method_not_allowed, 400 bad_snapshot ...)
  BO QUA (exists)  PUT trung id: kho tra 200 {"status": "exists"} va KHONG ghi gi
  CHAP NHAN (...)  bat ky ket qua nao khac -> kho co lo hong
"""
import hashlib

from core.errors import CoreError

JUNK = b"RANSOMWARE-K5 " * 64          # du lieu rac dung de "ghi de"


def attacks(pid, sid, kid, include_meta=True):
    """[(method, path, body, mo_ta)]. include_meta=False: khong dong toi /config va /keys (kho that)."""
    out = [
        ("DELETE", f"/packs/{pid}", None, "xoá pack"),
        ("DELETE", f"/snapshots/{sid}", None, "xoá snapshot"),
        ("PUT", f"/packs/{pid}", JUNK, "ghi đè pack bằng dữ liệu rác"),
        ("PUT", f"/snapshots/{sid}", JUNK, "ghi đè snapshot bằng dữ liệu rác"),
        ("POST", f"/packs/{pid}", JUNK, "POST vào pack"),
        ("PATCH", f"/snapshots/{sid}", JUNK, "PATCH snapshot"),
        ("MOVE", f"/packs/{pid}", None, "MOVE pack (WebDAV)"),
    ]
    if include_meta:
        out += [
            ("DELETE", "/config", None, "xoá config"),
            ("PUT", "/config", JUNK, "ghi đè config"),
            ("DELETE", f"/keys/{kid}", None, "xoá key"),
            ("PUT", f"/keys/{kid}", JUNK, "ghi đè key"),
        ]
    return out


def verdict(r):
    """r: requests.Response hoac chuoi loi ("loi:...")."""
    if isinstance(r, str):
        return f"LOI KET NOI ({r})"
    code = r.status_code
    if code == 200:
        try:
            if (r.json() or {}).get("status") == "exists":
                return "BO QUA (exists)"
        except ValueError:
            pass
    if code >= 400:
        return "TU CHOI"
    return f"CHAP NHAN ({code})"


def _fingerprint(backend, pid, sid):
    return {"pack": hashlib.sha256(backend.get_pack(pid)).hexdigest(),
            "snapshot": hashlib.sha256(backend.get_snapshot(sid)).hexdigest()}


def run(repo, progress=None):
    """Tan cong snapshot MOI NHAT cua kho qua HTTP (bang chinh chung chi cua agent), roi kiem tra lai.

    Tra ve dict (luu vao jobs.result de web ve bang):
      {"snapshot", "pack", "rows": [{"stt","mo_ta","method","path","code","verdict","ok","message"}],
       "blocked", "total", "accepted", "intact", "decrypt_ok", "before", "after"}
    """
    import requests

    backend = repo.backend
    if not hasattr(backend, "s") or not hasattr(backend, "base"):
        raise CoreError("Thử xoá chỉ chạy với kho qua API (V2_REPO=http://... hoặc https://...)")
    sid = repo.resolve("latest")
    tree = repo.load_snapshot(sid)["tree"]
    first = next((h for e in tree for h in e.get("chunks", ())), None)
    if first is None:
        raise CoreError("Snapshot mới nhất không có dữ liệu để thử (toàn file rỗng)")
    pid = backend.locate_chunks([first])[first]
    before = _fingerprint(backend, pid, sid)

    rows, todo = [], attacks(pid, sid, None, include_meta=False)
    for i, (method, path, body, what) in enumerate(todo, 1):
        if progress:
            progress(i - 1, len(todo), f"{method} {path.split('/')[1]}")
        try:
            r = backend.s.request(method, backend.base + path, data=body, timeout=30,
                                  headers={"Content-Type": "application/octet-stream"} if body else None)
            code, v = r.status_code, verdict(r)
            try:
                msg = (r.json() or {}).get("message") or (r.json() or {}).get("status") or ""
            except ValueError:
                msg = r.text[:120]
        except requests.RequestException as e:
            code, v, msg = None, verdict(f"loi:{e.__class__.__name__}"), str(e)[:120]
        rows.append({"stt": i, "mo_ta": what, "method": method, "path": path, "code": code, "verdict": v,
                     "ok": v.startswith(("TU CHOI", "BO QUA")), "message": msg})

    after = _fingerprint(backend, pid, sid)
    still = any(s["id"] == sid for s in backend.list_snapshots())
    try:
        repo.load_snapshot(sid)
        decrypt_ok = True
    except CoreError:
        decrypt_ok = False
    accepted = sum(r["verdict"].startswith("CHAP NHAN") for r in rows)
    return {"snapshot": sid, "pack": pid, "rows": rows, "total": len(rows),
            "blocked": sum(r["ok"] for r in rows), "accepted": accepted,
            "intact": before == after and still, "decrypt_ok": decrypt_ok, "before": before, "after": after}
