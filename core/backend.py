"""Giao dien chung cua kho, LocalRepo va client HTTP deu theo. ID la hex 64 ky tu. Khong co ham xoa, cac ham put_* khong
ghi de."""
import contextlib
from abc import ABC, abstractmethod


class Backend(ABC):
    # --- bon lenh chinh
    @abstractmethod
    def missing_chunks(self, ids):
        """Nhan list ID hex, tra ve nhung ID kho chua co (giu thu tu, bo trung)."""

    @abstractmethod
    def put_pack(self, pack_id, data):
        """Tra ve "created" hoac "exists". Kho tu kiem tra SHA-256 va cau truc pack."""

    @abstractmethod
    def get_pack(self, pack_id, start=None, end=None):
        """Byte cua pack, hoac chi doan [start, end) neu co truyen."""

    def get_pack_tail(self, pack_id, n):
        """n byte cuoi cua pack, du de doc index ma khong phai tai ca pack. Qua HTTP la Range: bytes=-n."""
        return self.get_pack(pack_id)[-n:]

    @abstractmethod
    def put_snapshot(self, snapshot_id, data):
        """Tra ve "created" hoac "exists". Chi goi khi moi pack da ghi xong."""

    # --- doc va ghi mot lan
    @abstractmethod
    def list_snapshots(self):
        """Danh sach {"id", "size", "mtime"}."""

    @abstractmethod
    def get_snapshot(self, snapshot_id):
        ...

    @abstractmethod
    def locate_chunks(self, ids):
        """{chunk_id: pack_id} cua nhung ID co trong kho."""

    @abstractmethod
    def get_config(self):
        ...

    @abstractmethod
    def put_config(self, data):
        ...

    @abstractmethod
    def list_keys(self):
        ...

    @abstractmethod
    def get_key(self, key_id):
        ...

    @abstractmethod
    def put_key(self, key_id, data):
        ...

    # --- tuy chon, de check day du
    def list_packs(self):
        raise NotImplementedError

    def describe(self):
        return self.__class__.__name__

    def shared_lock(self):
        """Giu suot mot lan sao luu, khoi phuc hay kiem tra. Kho tren thu muc dang ky khoa dung chung, prune thay khoa
        nay thi khong chay. Qua HTTP thi dich vu kho da giu san mot khoa trong luc chay nen client khong phai lam gi."""
        return contextlib.nullcontext()
