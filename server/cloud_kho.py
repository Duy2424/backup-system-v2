"""
Kho tren cloud, chi doc: agent lay mot ban sao luu ve thang tu cloud, kho tren server co mat cung lay duoc.

Tra loi dung cac duong dan cua API kho ma viec khoi phuc can, nen agent dung lai chinh doan ma khoi phuc cu. Du lieu chuyen
nguyen dang da ma hoa, server khong co mat khau kho.

Cloud khong biet mau nao nam trong pack nao, nhung cuoi moi pack co bang ma cac mau, doc vai KB la du. Ket qua giu trong
instance\\cloud_chunk_<ma>.db nen lan sau chi doc them pack moi. Xoa file do luc nao cung duoc.
"""
import hashlib
import logging
import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from core import packer
from core.errors import IntegrityError
from shared import config
from server import cloud

log = logging.getLogger("server.cloud")
TAIL = 16 * 1024  # byte; doc bay nhieu o cuoi pack la gap du bang ma cua 511 mau
FRESH = 60  # giay; danh sach pack con moi thi khong liet ke lai
BATCH = 200  # doc xong bay nhieu pack thi ghi lai mot lan
SCHEMA = """CREATE TABLE IF NOT EXISTS packs (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS chunks (id BLOB PRIMARY KEY, pack INTEGER NOT NULL) WITHOUT ROWID;"""


class CloudKho:
    def __init__(self, cli, s, path):
        self.cli, self.s, self.path = cli, s, path
        self._lock, self._listed = threading.Lock(), None  # _listed: luc liet ke pack gan nhat

    def read(self, rel, byte_range=None):
        """Cau tra loi get_object cua S3. byte_range dang "bytes=a-b" hoac "bytes=-n"."""
        return self.cli.get_object(Bucket=self.s["bucket"], Key=cloud._k(self.s, rel),
                                   **({"Range": byte_range} if byte_range else {}))

    def keys(self):
        return sorted(rel.partition("/")[2] for rel in cloud._remote_index(self.cli, self.s, "keys/")
                      if cloud.KHO_REL.fullmatch(rel))

    def locate(self, ids):
        """{mau: pack} cua nhung mau co tren cloud. Lan dau phai doc cuoi moi pack nen co the lau; dang doc ma agent thoi
        cho thi lan hoi sau doc tiep phan con lai."""
        with self._lock:
            try:
                return self._locate(list(dict.fromkeys(ids)))
            except sqlite3.OperationalError:  # dia day, file dang bi khoa: dung lai cung khong het
                raise
            except sqlite3.DatabaseError as e:
                log.warning("Chỉ mục mẩu trên cloud hỏng (%s), dựng lại", e)
                os.remove(self.path)
                self._listed = None
                return self._locate(list(dict.fromkeys(ids)))

    def _locate(self, ids):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(SCHEMA)
            fresh = self._listed is not None and time.monotonic() - self._listed < FRESH
            if fresh:
                found = self._find(db, ids)
                if len(found) == len(ids):
                    return found
            self._refresh(db)
            return self._find(db, ids)

    @staticmethod
    def _find(db, ids):
        out = {}
        for i in range(0, len(ids), 500):
            part = [bytes.fromhex(c) for c in ids[i:i + 500]]
            rows = db.execute("SELECT chunks.id, name FROM chunks JOIN packs ON packs.id = pack WHERE chunks.id IN "
                              f"({','.join('?' * len(part))})", part)
            out.update((cid.hex(), name) for cid, name in rows)
        return out

    def _refresh(self, db):
        """Doc bang ma cua nhung pack chua co trong chi muc."""
        size = {rel.rpartition("/")[2]: r["size"] for rel, r in cloud._remote_index(self.cli, self.s, "packs/").items()
                if cloud.KHO_REL.fullmatch(rel)}
        known = {name for name, in db.execute("SELECT name FROM packs")}
        if known - size.keys():  # bucket lam lai, hay pack het han khoa da bi xoa. Mau cua no co the con o pack khac
            db.executescript("DELETE FROM packs; DELETE FROM chunks;")
            known = set()
        todo = sorted(size.keys() - known)
        with ThreadPoolExecutor(max_workers=8) as ex:
            for i in range(0, len(todo), BATCH):
                part = todo[i:i + BATCH]
                for name, ids in zip(part, ex.map(lambda p: self._ids_of(p, size[p]), part)):
                    if ids:
                        n = db.execute("INSERT INTO packs (name) VALUES (?)", (name,)).lastrowid
                        db.executemany("INSERT OR IGNORE INTO chunks VALUES (?, ?)", ((c, n) for c in ids))
                db.commit()
        self._listed = time.monotonic()

    def _ids_of(self, pid, size):
        """Ma cac mau trong pack. Pack hong thi tra None, mau cua no coi nhu khong co."""
        def tail(n):
            return self.read(f"packs/{pid[:2]}/{pid}", f"bytes={max(size - n, 0)}-{size - 1}")["Body"].read()
        try:
            data = tail(TAIL) if size else b""
            _, n = packer.parse_footer(data[-packer.FOOTER.size:], size)
            need = packer.ID_LEN * n + packer.FOOTER.size
            if need > len(data):
                data = tail(need)
        except IntegrityError as e:
            log.warning("Pack %s trên cloud hỏng: %s", pid[:12], e)
            return None
        table = data[-need:-packer.FOOTER.size]
        return [table[i:i + packer.ID_LEN] for i in range(0, len(table), packer.ID_LEN)]


_open_lock = threading.Lock()
_opened = None, None  # (cau hinh, CloudKho)


def open_kho(secret):
    """CloudKho theo cau hinh dang luu. Giu lai de dung tiep: mo ket noi S3 mat vai tram ms, ma mot lan khoi phuc hoi cloud
    hang tram lan."""
    global _opened
    s = cloud.load_settings()
    where = hashlib.sha256("\n".join((s["endpoint"], s["bucket"], s["prefix"])).encode()).hexdigest()[:12]
    path = os.path.join(config.INSTANCE_DIR, f"cloud_chunk_{where}.db")
    with _open_lock:
        if _opened[0] != (path, s):
            _opened = (path, s), CloudKho(cloud._client(s, secret, timeout=60, attempts=2), s, path)
        return _opened[1]
