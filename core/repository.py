"""
Cac thao tac tren kho v2: init, backup, restore, snapshots, check.

Sao luu: file khong doi (cung path, size, mtime) dung lai danh sach mau cu, mau nao kho chua co moi gui. Snapshot ghi
sau cung nen mang dut giua chung thi lan sau chi gui phan con thieu.
Khoi phuc: kiem tra SHA-256 cua pack, giai ma va tinh HMAC tung mau, ghi ra file tam roi moi doi ten.
"""
import errno
import getpass
import hashlib
import json
import logging
import os
import platform
import random
import secrets
import shutil
import tempfile
import time
from collections import OrderedDict
from datetime import datetime

import zstandard

from core import FORMAT_VERSION, anomaly, packer
from core.chunker import ChunkerParams, iter_chunks
from core.crypto import Keys, key_id, make_key_file, open_key_file, sha256_hex
from core.errors import Cancelled, IntegrityError, NotFound, RepoError, WrongPassword
from core.repoconfig import parse_config
from core.scanner import FileCache, make_matcher, scan
from shared.fileops import epoch, iso_time, make_writable, replacing, set_attrs, under_any
from shared.snapshot import KHO_FORMAT, long_path, path_key, root_names, strip_long
from shared.text import fold, natural, os_reason

log = logging.getLogger("core")
_WINDOWS = os.name == "nt"
SNAP_HEADER = b"BSV2SN\x01\x00"
QUERY_BATCH = 1000
LOCATE_BATCH = 10000
PENDING_BYTES = 32 * 1024 * 1024
PACK_CACHE = 8
READ_AHEAD = 4 * 1024 * 1024   # khoi phuc tung file: tai chung toi da bay nhieu byte blob nam lien nhau
BLOB_CACHE = 32 * 1024 * 1024  # va giu lai trong RAM toi da bay nhieu


def _clean_path(p):
    """Dua ve dang duong dan trong snapshot: dung dau '/', khong co '/' o hai dau. "" la goc."""
    return str(p or "").replace("\\", "/").strip("/")


def _norm_paths(include):
    """include la None, mot chuoi hoac danh sach chuoi. Tra ve tuple duong dan, bo trung va giu thu tu."""
    if include is None or include == "":
        return ()
    items = [include] if isinstance(include, str) else list(include)
    out = [_clean_path(p) for p in items]
    if not all(out):
        raise ValueError("Mục cần khôi phục không được rỗng")
    return tuple(dict.fromkeys(out))


def _list_of(v, ok):
    return isinstance(v, list) and all(map(ok, v))


def _entry_ok(e):
    """Mot muc trong cay co dung dang Entry.to_tree ghi ra khong."""
    return (isinstance(e["path"], str) and type(e["mtime_ns"]) is int and type(e["attrs"]) is int
            and (e["type"] == "dir" and "chunks" not in e
                 or e["type"] == "file" and type(e["size"]) is int and e["size"] >= 0
                 and isinstance(e.get("sha256", ""), str) and packer.all_hex_ids(e["chunks"])))


def _snapshot_ok(snap):
    """Cac truong ma liet ke, sao luu lan sau, khoi phuc va don kho can co dung kieu khong. Thieu hoac sai kieu thi tra
    ve False, hoac nem KeyError / TypeError / ValueError.

    Snapshot da qua xac thuc AES-GCM roi, day chi phong ban loi hay may bi chiem ghi ra snapshot hong. Kho khong xoa
    duoc nen snapshot do nam lai mai, khong the de no lam ket ca kho."""
    datetime.fromisoformat(snap["time"])
    return (isinstance(snap["host"], str) and isinstance(snap.get("stats", {}), dict)
            and _list_of(snap["roots"], lambda r: isinstance(r["name"], str) and isinstance(r["source"], str))
            and _list_of(snap["tree"], _entry_ok)
            # Khoi phuc tai cho co xoa file thua dua vao ba truong nay, de khong xoa nham file chua duoc sao luu.
            and _list_of(snap.get("errors", []), lambda x: isinstance(x["path"], str))
            and type(snap.get("errors_total", 0)) is int
            and _list_of(snap.get("excludes", []), lambda p: isinstance(p, str)))


def made_at(s):
    """Khoa sap xep cua mot muc list_snapshots(): gio sao luu theo dong ho may tram. Neu no muon hon luc kho nhan qua
    mot ngay thi dong ho may tram sai, khi do lay gio kho nhan. Khong thi ban ghi "nam 2099" se mai la moi nhat."""
    t, got = epoch(s["time"]), epoch(s.get("received"))
    return got if got and t > got + 86400 else t


def _within(path, top):
    """path (da normpath) co nam trong thu muc top khong."""
    try:
        t = os.path.normcase(os.path.normpath(top))
        return os.path.commonpath([t, os.path.normcase(path)]) == t
    except ValueError:  # khac o dia
        return False


def _under_any(path, prefixes):
    """path la mot muc trong `prefixes` (set) hoac nam ben trong muc do. Chay theo do sau cua path, khong theo so
    muc."""
    while True:
        if path in prefixes:
            return True
        i = path.rfind("/")
        if i < 0:
            return False
        path = path[:i]


def common_parent(paths):
    """Thu muc cha chung sau nhat cua cac muc, "" la goc.

    Dung khi tai ve cac muc chon trong app: chon DuLieu/KeToan/a.xlsx va DuLieu/KeToan/HopDong thi cau truc duoc giu tu
    DuLieu/KeToan."""
    parents = [p.rpartition("/")[0].split("/") if "/" in p else [] for p in _norm_paths(paths)]
    out = []
    for seg in zip(*parents):
        if any(s != seg[0] for s in seg):
            break
        out.append(seg[0])
    return "/".join(out)


def now_iso():
    # Ghi ca mili giay de hai snapshot trong cung mot giay van xep dung thu tu.
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


class _Progress:
    """Goi callback(done, total, message), toi da khoang 2 lan moi giay."""

    def __init__(self, cb, total, interval=0.5):
        self.cb, self.total, self.done, self.interval, self.last = cb, total, 0, interval, 0.0

    def add(self, n, msg=""):
        self.done += n
        if self.cb and time.monotonic() - self.last >= self.interval:
            self.last = time.monotonic()
            self.cb(self.done, self.total, msg)

    def final(self, msg):
        if self.cb:
            self.cb(self.done, self.total, msg)


# --- init / open

def _gone(sid):
    return NotFound(f"Kho không có snapshot {sid[:12]}. Có thể bản này đã bị dọn khỏi kho")


def init_repo(backend, password, params=ChunkerParams(), pack_target=packer.DEFAULT_TARGET, scrypt=None,
              zstd_level=3):
    """Tao kho moi. Key file ghi truoc, config ghi sau cung: co config tuc la kho dung duoc."""
    try:
        backend.get_config()
        raise RepoError(f"Kho đã tồn tại: {backend.describe()}")
    except NotFound:
        pass
    cfg = {
        "format": KHO_FORMAT, "version": FORMAT_VERSION, "repo_id": secrets.token_hex(16),
        "created": now_iso(), "chunker": params.to_dict(), "pack_target_size": int(pack_target),
        "compression": {"algorithm": "zstd", "level": int(zstd_level)}, "cipher": "AES-256-GCM",
        "chunk_id": "HMAC-SHA256", "kdf": "scrypt",
    }
    keys = Keys.generate(cfg["repo_id"])
    kf = make_key_file(keys, password, scrypt=scrypt)
    backend.put_key(key_id(kf), kf)
    backend.put_config(json.dumps(cfg, indent=1).encode("utf-8"))
    return Repository(backend, keys, cfg)


class Repository:
    def __init__(self, backend, keys, cfg):
        self.backend, self.keys, self.cfg = backend, keys, cfg
        self.params = ChunkerParams.from_dict(cfg["chunker"])
        self.pack_target = int(cfg.get("pack_target_size", packer.DEFAULT_TARGET))
        self.keys.set_compression(int(cfg.get("compression", {}).get("level", 3)))
        self._zc = zstandard.ZstdCompressor(level=6)
        self._zd = zstandard.ZstdDecompressor()

    @classmethod
    def open(cls, backend, password):
        cfg = parse_config(backend.get_config())
        kids = backend.list_keys()
        if not kids:
            raise RepoError("Kho không có key file nào")
        bad = []  # key file hong hoac cua kho khac: thu file sau, mot file rac khong duoc khoa ca kho
        for kid in kids:
            try:
                keys = open_key_file(backend.get_key(kid), password)
            except WrongPassword:
                continue
            except (RepoError, IntegrityError) as e:  # NotFound (vua bi xoa) cung la RepoError
                bad.append(f"{kid[:12]}: {e}")
                log.warning("Bỏ qua key file %s: %s", kid[:12], e)
                continue
            if keys.repo_id != cfg["repo_id"]:
                bad.append(f"{kid[:12]}: thuộc kho khác")
                log.warning("Bỏ qua key file %s: thuộc kho khác", kid[:12])
                continue
            return cls(backend, keys, cfg)
        if len(bad) == len(kids):
            raise RepoError("Không có key file nào dùng được: " + "; ".join(bad[:3]))
        raise WrongPassword("Sai mật khẩu (hoặc key file bị hỏng): không mở được key file nào của kho"
                            + (f" ({len(bad)} key file hỏng / lạ đã bỏ qua)" if bad else ""))

    def add_password(self, new_password, scrypt=None):
        """Them mat khau: ghi key file moi boc cung khoa chu. Kho khong xoa duoc nen mat khau cu van mo duoc kho."""
        kf = make_key_file(self.keys, new_password, scrypt=scrypt)
        self.backend.put_key(key_id(kf), kf)
        return key_id(kf)

    # --- snapshot
    def save_snapshot(self, snap):
        # surrogatepass vi ten file NTFS co the chua nua ky tu UTF-16 (ten bi cat ngang emoji). json.loads(bytes) doc
        # lai duoc.
        raw = json.dumps(snap, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "surrogatepass")
        data = SNAP_HEADER + self.keys.seal(self._zc.compress(raw), SNAP_HEADER)
        sid = sha256_hex(data)
        self.backend.put_snapshot(sid, data)
        return sid, len(data)

    def load_snapshot(self, sid):
        try:
            data = self.backend.get_snapshot(sid)
        except NotFound:
            raise _gone(sid) from None
        if sha256_hex(data) != sid:
            raise IntegrityError(f"snapshot {sid[:12]}: SHA-256 không khớp tên")
        if not data.startswith(SNAP_HEADER):
            raise IntegrityError(f"snapshot {sid[:12]}: sai header")
        z = self.keys.open(data[len(SNAP_HEADER):], SNAP_HEADER, f"snapshot {sid[:12]}")
        try:
            snap = json.loads(self._zd.decompress(z, max_output_size=512 * 1024 * 1024))
            if snap.get("version", 0) > FORMAT_VERSION:  # xet truoc: ban moi hon co the ghi khac, khong phai hong
                raise RepoError("Snapshot phiên bản mới hơn phần mềm này")
            ok = _snapshot_ok(snap)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, zstandard.ZstdError):
            ok = False
        if not ok:
            raise IntegrityError(f"snapshot {sid[:12]}: cấu trúc không hợp lệ")
        return snap

    def list_snapshots(self):
        out = []
        for s in self.backend.list_snapshots():
            try:
                snap = self.load_snapshot(s["id"])
                out.append({"id": s["id"], "time": snap["time"], "host": snap["host"], "user": snap.get("user"),
                            "sources": [r["source"] for r in snap["roots"]], "tags": snap.get("tags", []),
                            "parent": snap.get("parent"), "stats": snap.get("stats", {}), "size": s["size"],
                            "received": s.get("mtime", "")})
            except (IntegrityError, RepoError, ValueError) as e:
                out.append({"id": s["id"], "error": str(e), "time": s.get("mtime", "")})
        return sorted(out, key=made_at)

    def resolve(self, ref):
        snaps = [s for s in self.list_snapshots() if "error" not in s]
        if not snaps:
            raise NotFound("Kho chưa có snapshot nào")
        if ref in (None, "", "latest"):
            return snaps[-1]["id"]
        hits = [s["id"] for s in snaps if s["id"].startswith(ref.lower())]
        if not hits:
            raise _gone(ref)
        if len(hits) > 1:
            raise NotFound(f"Có {len(hits)} snapshot bắt đầu bằng '{ref}', hãy gõ thêm vài ký tự")
        return hits[0]

    def find_parent(self, host, sources, limit=50, hint=None):
        """Tim (id, snapshot) moi nhat cua cung may va cung danh sach nguon, None neu khong thay. Giai ma tu ban moi
        nhat va dung ngay khi gap.

        hint la ID ban sao luu truoc ma may nay con nho. Kho dung chung cho nhieu may thi ban do co the nam ngoai
        `limit` ban dau."""
        ids = [m["id"] for m in sorted(self.backend.list_snapshots(), key=lambda s: s["mtime"], reverse=True)]
        for sid in ([hint] if hint in ids else []) + ids[:limit]:
            try:
                snap = self.load_snapshot(sid)
            except (IntegrityError, RepoError, ValueError):
                continue
            if snap["host"] == host and [r["source"] for r in snap["roots"]] == sources:
                return sid, snap
        return None

    def _missing(self, ids):
        """Nhung ID trong `ids` ma kho khong co."""
        ids, out = list(ids), set()
        for i in range(0, len(ids), LOCATE_BATCH):
            out.update(self.backend.missing_chunks(ids[i:i + LOCATE_BATCH]))
        return out

    # --- backup
    def backup(self, paths, host=None, user=None, tags=(), parent="auto", excludes=(),
               progress=None, cancel=None, when=None, gate=True, thresholds=None, canaries=None, force=False,
               parent_hint=None):
        """when: gio ghi vao snapshot, mac dinh la bay gio (dat khac khi nhap du lieu cu). parent_hint: xem find_parent.

        Giu khoa dung chung cua kho suot luc chay de prune khong xoa mat pack ma ban sao luu nay dang dung lai."""
        with self.backend.shared_lock():
            return self._backup(paths, host, user, tags, parent, excludes, progress, cancel, when, gate, thresholds,
                                canaries, force, parent_hint)

    def _backup(self, paths, host, user, tags, parent, excludes, progress, cancel, when, gate, thresholds, canaries,
                force, parent_hint):
        t0 = time.perf_counter()
        sources = [os.path.abspath(p) for p in paths]
        host, user = host or platform.node(), user or getpass.getuser()
        errors = []
        matcher = make_matcher(excludes)
        entries = list(scan(sources, matcher, on_error=lambda p, e: errors.append({"path": p, "error": os_reason(e)})))
        khos = matcher.khos
        if khos:
            entries = [e for e in entries if e.path not in khos]
            log.info("Không sao lưu kho v2 nằm trong phần đã chọn: %s", ", ".join(khos.values()))
        if not entries:
            raise RepoError(f"Không có gì để sao lưu ngoài kho v2: {', '.join(khos.values())}" if khos else
                            "Không có gì để sao lưu (đường dẫn không tồn tại?)")

        parent_id, parent_snap = None, None
        if parent == "auto":
            found = self.find_parent(host, sources, hint=parent_hint)
            if found:
                parent_id, parent_snap = found
        elif parent:
            parent_id = self.resolve(parent)
            parent_snap = self.load_snapshot(parent_id)
        cache = FileCache.from_snapshot(parent_snap)

        # Cong chan bat thuong chay truoc khi doc va gui du lieu. No can snapshot cha de so sanh.
        anomaly_report = None
        if gate and parent_snap is not None:
            before = parent_snap
            if khos:  # ban truoc co the con chua kho, khong bo ra thi ca kho bi dem la vua bi xoa
                before = dict(parent_snap, tree=[e for e in parent_snap["tree"] if not _under_any(e["path"], khos)])
            anomaly_report = anomaly.assess(entries, before, cache, thresholds, canaries)
            if anomaly_report["alarm"]:
                log.error("BẤT THƯỜNG: %s", "; ".join(anomaly_report["reasons"]))
                if not force:
                    raise anomaly.AnomalyDetected(anomaly_report)

        # File khong doi thi dung lai danh sach mau cu, nhung chi khi kho con du cac mau do. Pack co the da mat vi o dia
        # loi hay trinh diet virus; thieu thi doc va gui lai file, khong ghi snapshot tro toi du lieu khong con.
        reuse = {e.path: prev for e in entries if e.type == "file" and (prev := cache.match(e))}
        lost = self._missing({h for prev in reuse.values() for h in prev.get("chunks", ())})
        if lost:
            n = len(reuse)
            reuse = {p: prev for p, prev in reuse.items() if lost.isdisjoint(prev.get("chunks", ()))}
            log.warning("Kho đã mất %d mẩu của bản sao lưu trước - đọc và gửi lại %d file", len(lost), n - len(reuse))

        st = dict(files=0, dirs=0, bytes=0, files_cached=0, files_read=0, bytes_read=0, chunks=0,
                  chunks_new=0, bytes_new=0, packs_new=0, bytes_uploaded=0)
        prog = _Progress(progress, sum(e.size for e in entries if e.type == "file" and e.path not in reuse))
        known = set()
        batch, batch_bytes = [], 0
        writer = packer.PackWriter(self.keys, self.pack_target)

        def upload_pack():
            nonlocal writer
            pid, data, ents = writer.finish()
            self.backend.put_pack(pid, data)
            st["packs_new"] += 1
            st["bytes_uploaded"] += len(data)
            log.info("Gửi pack %s: %d mẩu, %s byte (tổng đã gửi %s byte)", pid[:12], len(ents),
                     f"{len(data):,}", f"{st['bytes_uploaded']:,}")
            writer = packer.PackWriter(self.keys, self.pack_target)

        def flush():
            nonlocal batch, batch_bytes
            query, seen = [], set()
            for cid, _ in batch:
                h = cid.hex()
                if h not in known and h not in seen:
                    seen.add(h)
                    query.append(h)
            missing = set()
            for i in range(0, len(query), QUERY_BATCH):
                missing.update(self.backend.missing_chunks(query[i:i + QUERY_BATCH]))
            for cid, data in batch:
                h = cid.hex()
                if h in known:
                    continue
                known.add(h)
                if h in missing:
                    blob = self.keys.encrypt_chunk(cid, data)
                    if writer.would_overflow(len(blob)):
                        upload_pack()
                    writer.add(cid, blob, len(data))
                    st["chunks_new"] += 1
                    st["bytes_new"] += len(data)
            batch, batch_bytes = [], 0

        tree = []
        for e in entries:
            if cancel and cancel():
                raise Cancelled()
            if e.type == "dir":
                tree.append(e.to_tree())
                st["dirs"] += 1
                continue
            prev = reuse.get(e.path)
            if prev is not None:
                cached = prev.get("chunks", [])
                known.update(cached)
                item = e.to_tree(list(cached))
                if prev.get("sha256"):
                    item["sha256"] = prev["sha256"]
                tree.append(item)
                st["files"] += 1
                st["files_cached"] += 1
                st["bytes"] += e.size
                st["chunks"] += len(cached)
                continue
            ids, size, fh = [], 0, hashlib.sha256()
            try:
                with open(long_path(e.abs), "rb", buffering=0) as f:
                    for data in iter_chunks(f, self.params, size_hint=e.size):
                        cid = self.keys.chunk_id(data)
                        h = cid.hex()
                        ids.append(h)
                        size += len(data)
                        fh.update(data)
                        prog.add(len(data), e.path)
                        if h not in known:
                            batch.append((cid, data))
                            batch_bytes += len(data)
                            if len(batch) >= QUERY_BATCH or batch_bytes >= PENDING_BYTES:
                                flush()
            except OSError as err:
                errors.append({"path": e.abs, "error": os_reason(err)})
                continue
            item = e.to_tree(ids)
            item["sha256"] = fh.hexdigest()  # khoi phuc se so lai theo hash nay
            if size != e.size:
                item["size"] = size
                item["changed_during_backup"] = True
            tree.append(item)
            st["files"] += 1
            st["files_read"] += 1
            st["bytes"] += size
            st["bytes_read"] += size
            st["chunks"] += len(ids)
        flush()
        if len(writer):
            upload_pack()
        # Hoi lai kho mot lan nua truoc khi ghi snapshot, phong khi kho bi don luc dang gui do.
        lost = self._missing({h for e in tree for h in e.get("chunks", ())})
        if lost:
            raise RepoError(f"Kho vừa mất {len(lost)} mẩu trong lúc sao lưu (kho bị dọn hoặc ổ đĩa lỗi?) - không ghi bản "
                            "sao lưu thiếu dữ liệu, hãy chạy lại")

        st["seconds"] = round(time.perf_counter() - t0, 3)
        snap = {
            "version": FORMAT_VERSION, "time": when.astimezone().isoformat(timespec="milliseconds") if when else now_iso(),
            "host": host, "user": user,
            "roots": [{"name": n, "source": s} for n, s in zip(root_names(sources), sources)],
            "parent": parent_id, "tags": list(tags), "chunker": self.params.to_dict(),
            "stats": st, "tree": tree, "errors": errors[:500], "errors_total": len(errors),
        }
        if excludes:  # khoi phuc tai cho co xoa file thua phai chua nhung file nay ra
            snap["excludes"] = list(excludes)
        if anomaly_report is not None:
            snap["anomaly"] = {k: v for k, v in anomaly_report.items() if k != "examples"}
        prog.final("xong")  # cho dung cuoi cung de huy: snapshot da ghi thi ban sao luu nam trong kho roi
        sid, snap_size = self.save_snapshot(snap)
        st["bytes_uploaded"] += snap_size
        log.info("Ghi snapshot %s (%d file, mẩu mới %d/%d, %d pack mới)", sid[:12], st["files"],
                 st["chunks_new"], st["chunks"], st["packs_new"])
        st["seconds"] = round(time.perf_counter() - t0, 3)
        return {"snapshot_id": sid, "parent": parent_id, "stats": st, "errors": errors, "anomaly": anomaly_report,
                "kho_skipped": list(khos.values())}

    # --- duyet / restore
    def ls(self, snapshot_id, prefix=None):
        """Cac muc trong snapshot, loc theo dau duong dan neu can. Dung de chon file can khoi phuc."""
        tree = self.load_snapshot(snapshot_id)["tree"]
        if prefix:
            p = prefix.strip("/").replace("\\", "/")
            tree = [e for e in tree if e["path"] == p or e["path"].startswith(p + "/")]
        return [{k: e.get(k) for k in ("path", "type", "size", "mtime_ns", "sha256")} for e in tree]

    def index(self, snapshot_id):
        """Danh muc de duyet snapshot: ten, kich thuoc, ngay sua, khong kem danh sach mau. Xem SnapshotIndex."""
        return SnapshotIndex(self.load_snapshot(snapshot_id), snapshot_id)

    def restore(self, snapshot_id, target=None, include=None, progress=None, partial=None,
                in_place=False, delete_extra=False, dry_run=False, base=None):
        """
        target        khoi phuc ra thu muc nay (<target>/<ten goc>/...).
        include       chi khoi phuc cac muc nay: mot duong dan trong snapshot, vd "DuLieu/KeToan", hoac danh sach.
        base          chi dung voi target: bo phan dau `base` khi ghi, vd base="DuLieu/KeToan" thi file
                      "DuLieu/KeToan/a.xlsx" ra <target>/a.xlsx. App dung no de tai ve cac muc da chon ma khong keo
                      theo ca cay thu muc goc.
        in_place      khoi phuc ve vi tri cu (thu muc nguon ghi trong snapshot). File khong doi, tuc cung size va
                      mtime hoac cung SHA-256, thi bo qua.
        delete_extra  chi dung voi in_place: xoa file tren may ma snapshot khong co. Mac dinh tat.
        dry_run       khong ghi hay xoa gi, chi dem. Voi in_place thi ket qua co them write_paths, delete_paths la cac
                      file se ghi, se xoa.
        partial       chi tai index va cac mau can (Range), khong tai ca pack. Mac dinh bat khi co include.

        File khong ghi duoc (dang mo, het quyen) nam trong "errors" cua ket qua. Kho hong hay thieu mau thi van khoi
        phuc moi file con lanh, khong ghi file hong, roi nem IntegrityError kem ten cac file hong.
        Giu khoa dung chung suot luc doc de prune khong dong toi pack dang khoi phuc.
        """
        with self.backend.shared_lock():
            return self._restore(self.load_snapshot(snapshot_id), target, include, progress, partial, in_place,
                                 delete_extra, dry_run, base)

    def _restore(self, snap, target=None, include=None, progress=None, partial=None, in_place=False,
                 delete_extra=False, dry_run=False, base=None):
        t0 = time.perf_counter()
        if not in_place and not target:
            raise ValueError("Cần target hoặc in_place=True")
        incs = _norm_paths(include)
        inc_set = set(incs)
        base = _clean_path(base)
        if base and in_place:
            raise ValueError("base chỉ dùng khi khôi phục ra thư mục khác (target)")
        tree = snap["tree"]
        if incs:
            tree = [e for e in tree if _under_any(e["path"], inc_set)]
            present = {e["path"] for e in tree}  # thu muc cha luon co muc rieng vi scan ghi thu muc truoc noi dung
            missing = [p for p in incs if p not in present]
            if missing:
                more = f" (và {len(missing) - 1} mục khác)" if len(missing) > 1 else ""
                raise NotFound(f"Snapshot không có '{missing[0]}'{more}")
        if base:  # xet truoc khi ghi bat cu thu gi
            out = next((e["path"] for e in tree if not (e["path"].startswith(base + "/")
                                                        or (e["path"] == base and e["type"] == "dir"))), None)
            if out is not None:
                raise ValueError(f"'{out}' không nằm trong thư mục '{base}'")
        base_parts = base.split("/") if base else []
        roots = {r["name"]: r["source"] for r in snap["roots"]}
        # Ghi qua duong dan \\?\ ngay tu goc, neu khong Windows doi "bao cao." thanh "bao cao" va de len file khac.
        tops = {n: long_path(s) for n, s in roots.items()}
        target = long_path(target) if target else None

        def dest_of(path):
            parts = path.split("/")
            if any(p in ("", ".", "..") or ":" in p or "\x00" in p or (_WINDOWS and "\\" in p) for p in parts):
                raise IntegrityError(f"Đường dẫn không an toàn trong snapshot: {path!r}")
            if in_place:
                if parts[0] not in tops:
                    raise IntegrityError(f"Không rõ thư mục gốc của {path!r}")
                top, rest = tops[parts[0]], parts[1:]
            else:
                top, rest = target, parts[len(base_parts):]
            dest = os.path.normpath(os.path.join(top, *rest))
            if not _within(dest, top):
                raise IntegrityError(f"Đường dẫn trong snapshot ra ngoài thư mục đích: {path!r}")
            return dest

        # Xet het moi duong dan roi moi ghi, de snapshot bi sua (agent bi chiem) khong ghi duoc nua chung.
        dests = {e["path"]: dest_of(e["path"]) for e in tree}

        def unchanged(dest, e):
            try:
                st_ = os.stat(long_path(dest))
                if st_.st_size != e["size"]:
                    return False
                if st_.st_mtime_ns == e["mtime_ns"]:
                    return True
                if e.get("sha256"):
                    with open(long_path(dest), "rb") as f:
                        return hashlib.file_digest(f, "sha256").hexdigest() == e["sha256"]
            except OSError:  # khong co hoac dang bi khoa: coi nhu khac, loi neu co se bao o buoc ghi
                pass
            return False

        files = [e for e in tree if e["type"] == "file"]
        changed = [e for e in files if not (in_place and unchanged(dests[e["path"]], e))]
        # Ban sao luu cu co the chua ca kho va file mat khau kho. Khong ghi de len ban dang dung.
        matcher = make_matcher()
        todo = [e for e in changed if not (in_place and matcher.owns(dests[e["path"]]))]
        st = {"files": 0, "dirs": 0, "bytes": 0, "unchanged": len(files) - len(changed), "deleted": 0,
              "to_write": len(todo)}
        if len(todo) < len(changed):
            st["kept_own"] = len(changed) - len(todo)
        if dry_run and in_place:
            st["write_paths"] = [strip_long(dests[e["path"]]) for e in todo]
        ids = list(dict.fromkeys(h for e in todo for h in e["chunks"]))
        loc = {}
        for i in range(0, len(ids), LOCATE_BATCH):
            loc.update(self.backend.locate_chunks(ids[i:i + LOCATE_BATCH]))
        damaged = [{"path": e["path"], "error": "kho không còn đủ dữ liệu của file này"} for e in todo
                   if any(h not in loc for h in e["chunks"])]
        if damaged:
            gone = {d["path"] for d in damaged}
            todo = [e for e in todo if e["path"] not in gone]
        cache = _RangeFetcher(self, loc) if (partial if partial is not None else bool(incs)) else _PackCache(self)
        prog = _Progress(progress, sum(e["size"] for e in todo))

        errors = []  # file khong ghi duoc (bi khoa, het quyen...), khong dung ca lan khoi phuc
        if not dry_run:
            for e in tree:
                if e["type"] == "dir":
                    try:
                        os.makedirs(long_path(dests[e["path"]]), exist_ok=True)
                        st["dirs"] += 1
                    except OSError as ex:
                        errors.append({"path": e["path"], "error": os_reason(ex)})
            for e in todo:
                before = prog.done
                try:
                    st["bytes"] += _write_file(dests[e["path"]], e, cache, loc, prog)
                    st["files"] += 1
                    st["verified"] = st.get("verified", 0) + bool(e.get("sha256"))
                except OSError as ex:
                    if ex.errno == errno.ENOSPC:
                        raise RepoError(f"Ổ đích đầy khi ghi {strip_long(dests[e['path']])} "
                                        f"(đã khôi phục {st['files']} file)") from None
                    errors.append({"path": e["path"], "error": os_reason(ex)})
                    prog.add(e["size"] - (prog.done - before))
                except (IntegrityError, NotFound) as ex:  # NotFound: pack vua mat khoi kho
                    damaged.append({"path": e["path"], "error": str(ex)})
                    prog.add(e["size"] - (prog.done - before))
        if in_place and delete_extra and not damaged:
            self._delete_extra(snap, roots, files, incs, inc_set, dry_run, st)
        if not dry_run:
            for e in reversed(tree):  # dat mtime thu muc sau cung, vi ghi file lam no doi
                if e["type"] == "dir":
                    try:
                        os.utime(long_path(dests[e["path"]]), ns=(e["mtime_ns"], e["mtime_ns"]))
                    except (OSError, OverflowError):
                        pass
        if errors:
            st["errors"], st["errors_count"] = errors[:200], len(errors)
            log.warning("Khôi phục: %d mục lỗi (vd %s: %s)", len(errors), errors[0]["path"], errors[0]["error"])
        if damaged:
            for d in damaged[:200]:
                log.error("Không khôi phục được %s: %s", d["path"], d["error"])
            raise IntegrityError(
                f"Kho có dữ liệu hỏng: {len(damaged)} file KHÔNG khôi phục được ("
                + "; ".join(f"{d['path']}: {d['error']}" for d in damaged[:3]) + (" …" if len(damaged) > 3 else "")
                + (f"). Đã khôi phục {st['files']} file khác" if not dry_run else ")")
                + (f", {len(errors)} file không ghi được" if errors else ""))
        st.update(packs_read=cache.packs_read, bytes_downloaded=cache.bytes_read,
                  seconds=round(time.perf_counter() - t0, 3))
        prog.final("xong")
        return st

    @staticmethod
    def _delete_extra(snap, roots, files, incs, inc_set, dry_run, st):
        """Phan xoa file thua khi khoi phuc tai cho.

        Giu lai file bi loai tru luc sao luu (--exclude) va file / thu muc luc do khong doc duoc, vi snapshot khong co
        ban nao cua chung. File dang mo khong xoa duoc thi ghi vao ket qua roi lam tiep."""
        errs = snap.get("errors") or []
        if snap.get("errors_total", len(errs)) > len(errs):
            st["delete_skipped"] = (f"Không xoá file thừa: lúc sao lưu có {snap['errors_total']} mục không đọc được "
                                    f"(snapshot chỉ ghi {len(errs)}) - không phân biệt được file nào chưa được sao lưu")
            return
        # Windows coi "BaoCao.docx" va "baocao.docx" la mot file, nguoi dung co the chi doi hoa thuong sau khi sao luu.
        norm = str.lower if _WINDOWS else str
        protected = {path_key(x["path"]) for x in errs if x.get("path")}
        matcher = make_matcher(snap.get("excludes") or ())
        wanted = {norm(e["path"]) for e in files}
        inc_set = {norm(p) for p in inc_set}
        tops = {p.split("/")[0] for p in incs}
        failed = []
        for name, source in roots.items():
            if incs and name not in tops:
                continue
            # Quet rieng tung goc: scan dat ten goc theo ten thu muc, con snapshot co the ghi la "Data~2" khi trung ten.
            for cur in scan([source], matcher):
                rel = name + cur.path[len(cur.path.split("/")[0]):]
                key = norm(rel)
                if cur.type != "file" or key in wanted or (incs and not _under_any(key, inc_set)):
                    continue
                if protected and under_any(cur.abs, protected):
                    st["kept_unreadable"] = st.get("kept_unreadable", 0) + 1
                    continue
                if dry_run:
                    st.setdefault("delete_paths", []).append(cur.abs)
                else:
                    try:
                        make_writable(cur.abs)
                        os.remove(long_path(cur.abs))
                    except OSError as ex:
                        failed.append({"path": cur.abs, "error": os_reason(ex)})
                        continue
                st["deleted"] += 1
        if failed:
            st["delete_errors"] = failed[:200]

    # --- khoi phuc thu
    def _newest(self):
        """(id, snapshot) ma kho nhan sau cung. Khac resolve("latest") o cho chi giai ma vai snapshot moi nhat, khong
        phai ca kho."""
        metas, best = sorted(self.backend.list_snapshots(), key=lambda s: s["mtime"], reverse=True), None
        for i, m in enumerate(metas):
            if best and m["mtime"] != metas[i - 1]["mtime"]:
                break  # mtime chi chinh xac toi giay, cac ban cung giay thi so gio ghi ben trong
            try:
                snap = self.load_snapshot(m["id"])
            except (IntegrityError, RepoError, ValueError):
                continue
            if best is None or snap["time"] > best[1]["time"]:
                best = (m["id"], snap)
        if best is None:
            raise NotFound("Kho chưa có snapshot nào")
        return best

    def verify_restore(self, snapshot="latest", sample=30, workdir=None, seed=None):
        """Khoi phuc thu file lon nhat va `sample` file ngau nhien ra thu muc tam, so SHA-256 roi xoa di."""
        t0 = time.perf_counter()
        ok, failed, nbytes = 0, [], 0
        with self.backend.shared_lock():
            if snapshot in (None, "", "latest"):
                sid, snap = self._newest()
            else:
                sid = self.resolve(snapshot)
                snap = self.load_snapshot(sid)
            tmp = tempfile.mkdtemp(prefix="bks-verify-", dir=workdir)
            try:
                room = shutil.disk_usage(tmp).free // 2  # khong lam day o dia cua may chi de thu
                files = [e for e in snap["tree"] if e["type"] == "file" and e["size"] <= room]
                picked = sorted(files, key=lambda e: e["size"], reverse=True)[:1]
                rest = [e for e in files if e not in picked]
                picked += random.Random(seed).sample(rest, min(max(sample - 1, 0), len(rest)))
                for e in picked:
                    out = os.path.join(long_path(tmp), *e["path"].split("/"))
                    try:
                        st = self._restore(snap, tmp, include=e["path"])
                        if st.get("errors"):
                            raise RepoError(st["errors"][0]["error"])
                        with open(out, "rb") as f:
                            digest = hashlib.file_digest(f, "sha256").hexdigest()
                        if e.get("sha256") and digest != e["sha256"]:
                            raise IntegrityError("SHA-256 không khớp")
                        ok += 1
                        nbytes += e["size"]
                        make_writable(out)
                        os.remove(out)
                    except (IntegrityError, RepoError, OSError) as ex:
                        failed.append({"path": e["path"], "error": os_reason(ex)})
            finally:
                shutil.rmtree(long_path(tmp), ignore_errors=True)
        return {"result": "OK" if not failed else "LỖI", "snapshot": sid, "snapshot_time": snap["time"],
                "host": snap["host"], "checked": len(picked), "ok": ok, "failed": failed, "bytes": nbytes,
                "seconds": round(time.perf_counter() - t0, 2), "at": now_iso()}

    # --- check
    def check(self, read_data=True, progress=None):
        """Kiem tra toan bo kho. Tra ve {"packs","chunks","snapshots","errors":[...]}.

        Phai liet ke snapshot truoc pack. Viec kiem tra co the mat hang phut, ban sao luu nao ghi xong trong luc do thi
        pack cua no khong nam trong danh sach da lay, liet ke snapshot sau se bao nham "thieu mau". Snapshot luon ghi
        sau cung nen snapshot da liet ke thi pack cua no da co du.
        Giu khoa dung chung de prune khong chay giua chung."""
        with self.backend.shared_lock():
            return self._check(read_data, progress)

    def _check(self, read_data, progress):
        errors, index = [], {}
        snaps = self.backend.list_snapshots()
        try:
            packs = self.backend.list_packs()
        except NotImplementedError:
            # API kho khong liet ke duoc pack thi kiem tra cac pack ma snapshot tro toi.
            ids = set()
            for s in snaps:
                try:
                    ids.update(h for e in self.load_snapshot(s["id"])["tree"] for h in e.get("chunks", ()))
                except (IntegrityError, RepoError, ValueError):
                    pass
            ids = sorted(ids)
            packs = sorted({p for i in range(0, len(ids), LOCATE_BATCH)
                            for p in self.backend.locate_chunks(ids[i:i + LOCATE_BATCH]).values()})
        down = 0  # so pack lien tiep khong tai duoc; kho mat ket noi thi dung han, khoi thu tung pack
        for n, pid in enumerate(packs, 1):
            try:
                data, down = self.backend.get_pack(pid), 0
                for e in packer.verify_pack(data, pid, self.keys, read_data):
                    index.setdefault(e.id.hex(), pid)
            except (IntegrityError, RepoError, OSError) as ex:  # OSError: cung tu hong, file bi khoa
                errors.append(str(ex) if pid[:12] in str(ex) else f"pack {pid[:12]}: {ex}")
                down = 0 if isinstance(ex, (IntegrityError, NotFound, OSError)) else down + 1
                if down >= 3:
                    raise
            if progress:
                progress(n, len(packs), f"pack {n}/{len(packs)}")
        for s in snaps:
            try:
                snap = self.load_snapshot(s["id"])
                lost = {h for e in snap["tree"] for h in e.get("chunks", ()) if h not in index}
                if lost:
                    errors.append(f"snapshot {s['id'][:12]}: thiếu {len(lost)} mẩu")
            except (IntegrityError, RepoError, ValueError, OSError) as ex:
                errors.append(str(ex) if s["id"][:12] in str(ex) else f"snapshot {s['id'][:12]}: {ex}")
        return {"packs": len(packs), "chunks": len(index), "snapshots": len(snaps), "errors": errors}


class SnapshotIndex:
    """
    Danh muc de duyet mot snapshot. Chi giu ten, loai, kich thuoc va ngay sua cua tung muc, bo danh sach mau va SHA-256.

    Tra loi tung thu muc mot (co phan trang) va tim theo ten. Mo danh muc can khoa cua kho vi ten file cung ma hoa,
    nhung khong doc mau du lieu nao. Noi dung chi giai ma khi tai ve.
    """

    def __init__(self, snap, sid=None):
        self.sid, self.time, self.host = sid, snap.get("time"), snap.get("host")
        self.roots = [{"name": r["name"], "source": r.get("source")} for r in snap.get("roots", [])]
        self.entries = []  # (path, name, type, size, mtime_ns) theo thu tu trong snapshot
        self._kids = {}  # {thu muc cha: [chi so trong self.entries]}, "" la goc
        self._dirs = {"": [0, 0]}  # {thu muc: [so file, tong byte]}, tinh ca cay con
        for e in snap.get("tree", []):
            path = e["path"]
            parent, _, name = path.rpartition("/")
            typ = e.get("type") or "file"
            size = int(e.get("size") or 0) if typ == "file" else 0
            self._kids.setdefault(parent, []).append(len(self.entries))
            self.entries.append((path, name, typ, size, int(e.get("mtime_ns") or 0)))
            if typ == "dir":
                self._dirs.setdefault(path, [0, 0])
            elif typ == "file":
                d = parent
                while True:
                    acc = self._dirs.setdefault(d, [0, 0])
                    acc[0] += 1
                    acc[1] += size
                    if not d:
                        break
                    d = d.rpartition("/")[0]
        self._sorted = set()  # thu muc da sap xep; mo toi dau sap toi do, khoi sap ca cay trieu file
        self._folded = None  # ten khong dau cua tung muc, lap o lan tim dau vi app hoi lai sau moi lan go

    def _item(self, i):
        path, name, typ, size, mtime_ns = self.entries[i]
        d = {"name": name, "path": path, "type": typ, "size": size, "mtime": iso_time(mtime_ns)}
        if typ == "dir":
            d["files"], d["size"] = self._dirs.get(path, (0, 0))
        return d

    def _dir(self, path):
        path = _clean_path(path)
        if path not in self._dirs:
            raise NotFound(f"Bản sao lưu không có thư mục '{path}'")
        return path

    def stats(self, path=""):
        files, size = self._dirs.get(_clean_path(path), (0, 0))
        return {"files": files, "size": size}

    def children(self, path="", offset=0, limit=500):
        """Cac muc nam ngay trong thu muc `path` ("" la goc). Thu muc dung truoc, roi xep theo ten."""
        path, ent = self._dir(path), self.entries
        if path not in self._sorted:
            self._kids[path] = sorted(self._kids.get(path, []),
                                      key=lambda i: (ent[i][2] != "dir", natural(ent[i][1]), ent[i][1]))
            self._sorted.add(path)
        kids = self._kids[path]
        return {"path": path, "entries": [self._item(i) for i in kids[offset:offset + limit]], "total": len(kids),
                "offset": offset, "limit": limit, **self.stats(path)}

    def search(self, text, path="", offset=0, limit=500):
        """Tim theo ten trong ca cay con cua `path`, khong phan biet hoa thuong va dau."""
        path = self._dir(path)
        if self._folded is None:
            self._folded = [fold(e[1]) for e in self.entries]
        needle, pre = fold(text), (path + "/" if path else "")
        hits = [i for i, name in enumerate(self._folded) if needle in name and self.entries[i][0].startswith(pre)]
        return {"path": path, "query": text, "entries": [self._item(i) for i in hits[offset:offset + limit]],
                "total": len(hits), "offset": offset, "limit": limit, **self.stats(path)}


def _write_file(dest, e, cache, loc, prog):
    """Khoi phuc mot file, kich thuoc va SHA-256 dung moi thay file dich. Tra ve so byte."""
    size, fh = 0, hashlib.sha256()
    os.makedirs(long_path(os.path.dirname(dest)), exist_ok=True)
    with replacing(dest) as out:
        for h in e["chunks"]:
            data = cache.chunk(h, loc[h])
            out.write(data)
            fh.update(data)
            size += len(data)
            prog.add(len(data), e["path"])
        if size != e["size"]:
            raise IntegrityError(f"kích thước khôi phục {size} != {e['size']}")
        if e.get("sha256") and fh.hexdigest() != e["sha256"]:
            raise IntegrityError("SHA-256 sau khôi phục không khớp lúc sao lưu")
    try:
        os.utime(long_path(dest), ns=(e["mtime_ns"], e["mtime_ns"]))
    except (OSError, OverflowError) as ex:  # noi dung dung roi, chi thieu ngay sua (o mang khong cho dat, ngay vo ly)
        log.debug("Không đặt được ngày sửa của %s: %s", dest, ex)
    set_attrs(dest, e.get("attrs", 0))
    return size


class _PackCache:
    """LRU giu vai pack da kiem tra SHA-256 va giai ma index."""

    def __init__(self, repo, size=PACK_CACHE):
        self.repo, self.size = repo, size
        self._lru = OrderedDict()
        self._bad = {}  # {pack hong: thong bao}, de khoi tai lai cho tung file nam trong no
        self.packs_read = self.bytes_read = 0

    def _load(self, pack_id):
        if pack_id in self._bad:
            raise IntegrityError(self._bad[pack_id])
        try:
            data = self.repo.backend.get_pack(pack_id)
            self.packs_read += 1
            self.bytes_read += len(data)
            if hashlib.sha256(data).hexdigest() != pack_id:
                raise IntegrityError(f"pack {pack_id[:12]}: SHA-256 không khớp tên (pack bị sửa/hỏng)")
            return data, {e.id.hex(): e for e in packer.read_index(self.repo.keys, data)}
        except (IntegrityError, NotFound) as ex:
            self._bad[pack_id] = str(ex)
            raise

    def chunk(self, cid_hex, pack_id):
        item = self._lru.get(pack_id)
        if item is None:
            item = self._load(pack_id)
            self._lru[pack_id] = item
            if len(self._lru) > self.size:
                self._lru.popitem(last=False)
        else:
            self._lru.move_to_end(pack_id)
        data, entries = item
        e = entries.get(cid_hex)
        if e is None:
            raise IntegrityError(f"pack {pack_id[:12]} không chứa mẩu {cid_hex[:12]}")
        return self.repo.keys.decrypt_chunk(e.id, packer.blob_of(data, e), e.raw_length)


class _RangeFetcher:
    """Khoi phuc tung file: doc duoi pack de lay index roi chi tai cac blob can (Range), khong tai ca pack. Blob can
    dung nam lien nhau thi tai chung mot lan, thu muc nhieu file nho khoi phai goi kho cho tung file.

    Index (ke ca bang ID) xac thuc bang GCM, blob xac thuc bang GCM va HMAC, file so SHA-256."""

    def __init__(self, repo, loc):
        self.repo, self.loc = repo, loc  # loc: {mau se dung: pack}
        self._index = {}  # {pack: (cac muc theo vi tri, {mau: thu tu})}
        self._seen = set()  # mau da tai roi thi khong tai kem lan nua
        self._blobs, self._held = OrderedDict(), 0  # {mau: (muc, blob)}, toi da BLOB_CACHE byte, day thi bo cai cu nhat
        self.packs_read = self.bytes_read = 0

    def _entries(self, pack_id):
        if pack_id not in self._index:
            b = self.repo.backend
            foot = b.get_pack_tail(pack_id, packer.FOOTER.size)
            index_len, n = packer.parse_footer(foot)
            tail = b.get_pack_tail(pack_id, packer.tail_size(index_len, n))
            self.bytes_read += len(foot) + len(tail)
            entries = packer.read_index_from_tail(self.repo.keys, tail)
            self._index[pack_id] = entries, {e.id.hex(): i for i, e in enumerate(entries)}
            self.packs_read += 1
        return self._index[pack_id]

    def _load(self, cid_hex, pack_id):
        """Tai mau nay, kem cac mau nam ngay sau no ma con can va chua tai."""
        entries, order = self._entries(pack_id)
        if cid_hex not in order:
            raise IntegrityError(f"pack {pack_id[:12]} không chứa mẩu {cid_hex[:12]}")
        i = order[cid_hex]
        start, run = entries[i].offset, [(cid_hex, entries[i])]
        for e in entries[i + 1:]:
            h = e.id.hex()
            if h in self._seen or self.loc.get(h) != pack_id or e.offset + e.length - start > READ_AHEAD:
                break
            run.append((h, e))
        data = self.repo.backend.get_pack(pack_id, start, run[-1][1].offset + run[-1][1].length)
        self.bytes_read += len(data)
        for h, e in run:
            blob = data[e.offset - start:e.offset - start + e.length]
            self._blobs[h] = e, blob
            self._held += len(blob)
            self._seen.add(h)

    def chunk(self, cid_hex, pack_id):
        if cid_hex not in self._blobs:
            self._load(cid_hex, pack_id)
        self._blobs.move_to_end(cid_hex)
        e, blob = self._blobs[cid_hex]
        while self._held > BLOB_CACHE:
            self._held -= len(self._blobs.popitem(last=False)[1][1])
        return self.repo.keys.decrypt_chunk(e.id, blob, e.raw_length)
