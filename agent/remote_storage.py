"""Gui va tai file .bkup voi server, truyen dan khong luu tam. Khong co ham xoa."""
import hashlib
import logging

import requests

from shared import config
from shared.text import server_said

log = logging.getLogger("agent.storage")


class StorageError(RuntimeError):
    pass


class RemoteStorageClient:
    def __init__(self, server_url, headers=None, timeout=(10, 300)):
        """headers la header xac thuc cua may (X-Agent-Id, X-Agent-Key). Server khong nhan token tai khoan o day."""
        self.server_url = server_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        if headers:
            self.session.headers.update(headers)
        if config.SERVER_CA:
            self.session.verify = False if config.SERVER_CA == "0" else config.SERVER_CA

    def _url(self, path):
        return f"{self.server_url}{path}"

    def ping(self):
        try:
            return self.session.get(self._url("/api/ping"), timeout=5).status_code == 200
        except requests.RequestException:
            return False

    def upload_stream(self, filename, chunks):
        """
        Gui cac khoi bytes tu `chunks` len /api/storage/backups/<filename>. Tra ve {"size", "sha256"} sau khi doi chieu
        voi server.
        """
        h = hashlib.sha256()
        sent = [0]

        def body():
            for c in chunks:
                if c:
                    h.update(c)
                    sent[0] += len(c)
                    yield c

        r = self.session.put(self._url(f"/api/storage/backups/{filename}"), data=body(),
                             headers={"Content-Type": "application/octet-stream"}, timeout=self.timeout)
        if r.status_code not in (200, 201):
            raise StorageError(f"Server không nhận file sao lưu ({r.status_code}): {server_said(r)}")
        info = r.json()
        if info.get("sha256") != h.hexdigest() or info.get("size") != sent[0]:
            raise StorageError("Server nhận không khớp dữ liệu đã gửi (SHA-256 hoặc dung lượng)")
        log.info("Upload xong %s (%s byte)", filename, f"{sent[0]:,}")
        return {"size": sent[0], "sha256": h.hexdigest()}

    def download_stream(self, filename):
        """Tra ve response dang stream, doc qua .raw. Dung xong nho dong lai."""
        r = self.session.get(self._url(f"/api/storage/backups/{filename}"), stream=True, timeout=self.timeout)
        if r.status_code != 200:
            why = server_said(r)
            r.close()
            raise StorageError(f"Không tải được file sao lưu ({r.status_code}): {why}")
        r.raw.decode_content = False
        return r
