"""
Client HTTP cua API kho, cung giao dien voi LocalRepo.

Co mTLS va gioi han toc do gui. Loi mang hoac 429/5xx thi thu lai, lan sau cho lau hon lan truoc. Loi TLS thi khong thu
lai. Dang lam do ma mat ket noi thi doi noi lai duoc roi lam tiep (offline_wait).
"""
import logging
import time

import requests

from core import FORMAT_VERSION, packer
from core.backend import Backend
from core.errors import IntegrityError, NotFound, RepoError
from shared.text import server_said, tls_reason

log = logging.getLogger("core.http")
RETRY_STATUS = {429, 500, 502, 503, 504}
OFFLINE_STATUS = {502, 503, 504}  # proxy hay server dung truoc van song nhung khong goi duoc kho
OFFLINE_RETRY = 10  # giay; nghi toi da giua hai lan thu khi dang doi noi lai, day cam lai la chay tiep som
PIECE = 64 * 1024


class _LimitedBody:
    """Than request doc tung 64 KiB qua bo gioi han toc do. Co __len__ de requests gui Content-Length that (API kho bat
    buoc) thay vi Transfer-Encoding: chunked."""

    def __init__(self, data, limiter, on_send):
        self.data, self.limiter, self.on_send = data, limiter, on_send

    def __len__(self):
        return len(self.data)

    def __iter__(self):
        for i in range(0, len(self.data), PIECE):
            piece = self.data[i:i + PIECE]
            if self.on_send:
                self.on_send()
            if self.limiter:
                self.limiter.consume(len(piece))
            yield piece


class HttpRepo(Backend):
    def __init__(self, base_url, cert=None, key=None, ca=None, timeout=(10, 120), retries=6,
                 backoff=1.0, limiter=None, sleep=time.sleep, headers=None, verify=None,
                 offline_wait=0, on_offline=None, on_send=None):
        """headers: them header xac thuc, vd X-Agent-Id va X-Agent-Key khi di qua proxy kho cua server.
        verify: False hoac duong dan file CA cho HTTPS tu ky. ca= van dung cho mTLS.
        offline_wait: da goi duoc kho roi moi mat ket noi thi doi toi ngan nay giay. Chua goi duoc lan nao thi co the la
        khai sai dia chi, van bao loi sau `retries` lan nhu thuong.
        on_offline(so giay da doi): goi truoc moi lan thu lai trong luc doi, nem loi thi thoi doi.
        on_send(): goi truoc moi 64 KiB gui di, nem loi thi bo do lan gui do."""
        self.base = base_url.rstrip("/")
        self.timeout, self.retries, self.backoff = timeout, retries, backoff
        self.limiter, self.sleep = limiter, sleep
        self.offline_wait, self.on_offline, self.on_send = offline_wait, on_offline, on_send
        self.reached, self.lost_at = False, None  # da goi duoc kho chua; mat ket noi tu luc nao
        self.s = requests.Session()
        self.s.headers["User-Agent"] = f"backup-system-v2/{FORMAT_VERSION}"
        if headers:
            self.s.headers.update(headers)
        if cert:
            self.s.cert = (cert, key) if key else cert
        if ca:
            self.s.verify = ca
        elif verify is not None:
            self.s.verify = verify
        self.bytes_sent = 0

    def describe(self):
        return self.base

    # --- goi va thu lai
    @staticmethod
    def _code(r):
        try:
            return r.json().get("error", "")
        except (ValueError, AttributeError):  # khong phai JSON, hoac JSON khong phai object (proxy tra loi thay)
            return ""

    def _error(self, r):
        code = self._code(r)
        text = f"{r.request.method} {r.url} -> {r.status_code} {code}: {server_said(r)}"
        if r.status_code == 404:
            return NotFound(text)
        if r.status_code == 400 and code in ("hash_mismatch", "bad_pack", "bad_snapshot"):
            return IntegrityError(text)
        if r.status_code in (401, 403):
            return RepoError(f"Bị từ chối ({text}) - kiểm tra chứng chỉ client / quyền truy cập")
        return RepoError(text)

    def _wait_for_link(self, last):
        """Mat ket noi giua chung. Tra ve so giay nghi truoc khi thu lai. Doi het gio thi nem loi, loi goi sau cung nem ngay
        chu khong doi lai tu dau."""
        now = time.monotonic()
        if self.lost_at is None:
            self.lost_at = now
            log.warning("Mất kết nối với kho (%s), đợi nối lại tối đa %d phút", last, self.offline_wait // 60)
        waited = now - self.lost_at
        if waited >= self.offline_wait:
            raise RepoError(f"Mất kết nối với kho quá {self.offline_wait / 60:g} phút ({last}). "
                            "Chạy lại thì chỉ làm phần còn thiếu")
        if self.on_offline:
            self.on_offline(waited)
        return min(self.backoff * (1 + waited / 4), OFFLINE_RETRY)

    def _req(self, method, path, ok=(200,), body=None, json_body=None, headers=None):
        url, attempt, ask = self.base + path, 0, False
        while True:
            offline = True
            try:
                if ask:
                    r = self.s.request("GET", self.base + "/health", timeout=self.timeout)
                else:
                    data = body() if callable(body) else body
                    r = self.s.request(method, url, data=data, json=json_body, headers=headers, timeout=self.timeout)
            except requests.exceptions.SSLError as e:
                raise RepoError(f"Lỗi HTTPS với {self.base}: {tls_reason(e, 'Xem lại file CA đã khai.')}") from None
            except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError,
                    requests.exceptions.ContentDecodingError) as e:  # ke ca khi dut luc dang nhan do
                last = f"mất kết nối: {e.__class__.__name__}"
            else:
                last = f"HTTP {r.status_code}"
                offline = r.status_code in OFFLINE_STATUS and self._code(r) != "no_kho"
                if ask and not offline:
                    ask = False
                    continue
                if not offline:
                    if self.lost_at is not None:
                        log.info("Đã nối lại với kho sau %.0f giây", time.monotonic() - self.lost_at)
                    self.reached, self.lost_at = True, None
                if r.status_code in ok:
                    return r
                if r.status_code not in RETRY_STATUS:
                    raise self._error(r)
            if offline and self.reached and self.offline_wait:
                # Gioi han toc do thi gui lai ca pack mat ca phut moi biet kho chua len, nen hoi mot cau ngan truoc
                ask = body is not None
                self.sleep(self._wait_for_link(last))
                continue
            if attempt == self.retries:
                raise RepoError(f"{method} {path}: thất bại sau {self.retries + 1} lần thử ({last})")
            delay = min(self.backoff * (2 ** attempt), 60)
            attempt += 1
            log.warning("%s %s lỗi (%s) - thử lại sau %.1f s (lần %d/%d)", method, path, last, delay,
                        attempt, self.retries)
            self.sleep(delay)

    def _field(self, r, key, kind=list):
        """Lay truong `key` trong JSON tra ve. Proxy chen trang HTML hay JSON sai khung thi nem RepoError cho ro, khong
        de ValueError / KeyError lot ra ngoai."""
        try:
            value = r.json()[key]
        except (ValueError, KeyError, TypeError):
            raise RepoError(f"{r.request.method} {r.url}: phản hồi không phải JSON của API kho (thiếu '{key}') - "
                            "kiểm tra địa chỉ kho / proxy đứng trước") from None
        if not isinstance(value, kind):
            raise RepoError(f"{r.request.method} {r.url}: '{key}' sai kiểu")
        return value

    def _put_bytes(self, path, data):
        r = self._req("PUT", path, ok=(200, 201), body=lambda: _LimitedBody(data, self.limiter, self.on_send),
                      headers={"Content-Type": "application/octet-stream"})
        self.bytes_sent += len(data)
        try:
            status = (r.json() or {}).get("status")
        except (ValueError, AttributeError):
            status = None
        return status if status in ("created", "exists") else ("created" if r.status_code == 201 else "exists")

    # --- bon lenh chinh
    def missing_chunks(self, ids):
        ids = list(ids)
        if not ids:
            return []
        return self._field(self._req("POST", "/chunks/missing", json_body={"ids": ids}), "missing")

    def put_pack(self, pack_id, data):
        if not packer.is_hex_id(pack_id):
            raise RepoError(f"pack_id không hợp lệ: {pack_id!r}")
        return self._put_bytes(f"/packs/{pack_id}", data)

    def get_pack(self, pack_id, start=None, end=None):
        headers = None
        if start is not None:
            headers = {"Range": f"bytes={start}-" + ("" if end is None else str(end - 1))}
        r = self._req("GET", f"/packs/{pack_id}", ok=(200, 206), headers=headers)
        if start is not None and r.status_code == 200:  # server hoac proxy bo qua Range, tra ca file: tu cat lay
            return r.content[start:end]
        return r.content

    def get_pack_tail(self, pack_id, n):
        r = self._req("GET", f"/packs/{pack_id}", ok=(200, 206), headers={"Range": f"bytes=-{int(n)}"})
        return r.content[-n:]  # server khong ho tro Range (tra 200) van dung

    def put_snapshot(self, snapshot_id, data):
        return self._put_bytes(f"/snapshots/{snapshot_id}", data)

    # --- cac lenh doc khac
    def list_snapshots(self):
        return self._field(self._req("GET", "/snapshots"), "snapshots")

    def get_snapshot(self, snapshot_id):
        return self._req("GET", f"/snapshots/{snapshot_id}").content

    def locate_chunks(self, ids):
        ids = list(ids)
        if not ids:
            return {}
        return self._field(self._req("POST", "/chunks/locate", json_body={"ids": ids}), "locations", dict)

    def get_config(self):
        return self._req("GET", "/config").content

    def put_config(self, data):
        return self._put_bytes("/config", data)

    def list_keys(self):
        return self._field(self._req("GET", "/keys"), "keys")

    def get_key(self, key_id):
        return self._req("GET", f"/keys/{key_id}").content

    def put_key(self, key_id, data):
        return self._put_bytes(f"/keys/{key_id}", data)

    def list_packs(self):
        """Kho ban cu chua co GET /packs thi nem NotImplementedError, check se di cach khac."""
        try:
            return self._field(self._req("GET", "/packs"), "packs")
        except NotFound:
            raise NotImplementedError("Kho chưa hỗ trợ liệt kê pack") from None
