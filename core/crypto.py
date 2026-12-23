"""
Khoa va ma hoa.

  chunk_id  = HMAC-SHA256(id_key, plaintext)
  payload   = type (0x00 raw | 0x01 zstd) || data        chi dung zstd khi nen xong nho hon
  blob      = nonce(12) || AES-256-GCM(enc_key, nonce, payload, AAD = chunk_id) || tag(16)
  key file  = JSON; scrypt(mat khau) ra KEK, KEK boc {"repo_id","enc_key","id_key"} bang AES-GCM
"""
import base64
import getpass
import hashlib
import hmac
import json
import os
import platform
from datetime import datetime

import zstandard
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from core.errors import IntegrityError, RepoError, WrongPassword

KEYFILE_AAD = b"BSV2KEY\x01"
TYPE_RAW, TYPE_ZSTD = 0, 1
NONCE, TAG = 12, 16
SCRYPT_DEFAULT = {"n": 2 ** 15, "r": 8, "p": 1}
ZSTD_LEVEL = 3


def _b64(b):
    return base64.b64encode(b).decode("ascii")


def _unb64(s):
    return base64.b64decode(s.encode("ascii"), validate=True)


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


class Keys:
    """Khoa chu cua kho va cac thao tac ma hoa. Moi thread phai dung mot Keys rieng."""

    def __init__(self, enc_key, id_key, repo_id, compress=True, zstd_level=ZSTD_LEVEL):
        if len(enc_key) != 32 or len(id_key) != 32:
            raise ValueError("enc_key và id_key phải dài 32 byte")
        self.enc_key, self.id_key, self.repo_id = enc_key, id_key, repo_id
        self._aead = AESGCM(enc_key)
        self.compress = compress
        self._zc = zstandard.ZstdCompressor(level=zstd_level)
        self._zd = zstandard.ZstdDecompressor()

    def set_compression(self, level):
        """0 la khong nen, 1 den 22 la muc zstd (lay theo config cua kho)."""
        self.compress = level > 0
        self._zc = zstandard.ZstdCompressor(level=max(int(level), 1))

    @classmethod
    def generate(cls, repo_id):
        return cls(os.urandom(32), os.urandom(32), repo_id)

    # --- chung
    def seal(self, plaintext, aad):
        nonce = os.urandom(NONCE)
        return nonce + self._aead.encrypt(nonce, plaintext, aad)

    def open(self, data, aad, what="dữ liệu"):
        if len(data) < NONCE + TAG:
            raise IntegrityError(f"{what}: quá ngắn")
        try:
            return self._aead.decrypt(data[:NONCE], data[NONCE:], aad)
        except InvalidTag:
            raise IntegrityError(f"{what}: không xác thực được (bị sửa/hỏng hoặc sai khoá)") from None

    # --- mau
    def chunk_id(self, data):
        return hmac.new(self.id_key, data, hashlib.sha256).digest()

    def encrypt_chunk(self, cid, data):
        payload = None
        if self.compress and len(data) >= 64:
            z = self._zc.compress(data)
            if len(z) < len(data):
                payload = bytes([TYPE_ZSTD]) + z
        if payload is None:
            payload = bytes([TYPE_RAW]) + data
        return self.seal(payload, cid)

    def decrypt_chunk(self, cid, blob, raw_length=None):
        payload = self.open(blob, cid, f"mẩu {cid.hex()[:12]}")
        kind, body = payload[0], payload[1:]
        if kind == TYPE_RAW:
            data = body
        elif kind == TYPE_ZSTD:
            try:
                data = self._zd.decompress(body, max_output_size=raw_length or 0)
            except zstandard.ZstdError as e:
                raise IntegrityError(f"mẩu {cid.hex()[:12]}: giải nén lỗi: {e}") from None
        else:
            raise IntegrityError(f"mẩu {cid.hex()[:12]}: kiểu payload lạ {kind}")
        if raw_length is not None and len(data) != raw_length:
            raise IntegrityError(f"mẩu {cid.hex()[:12]}: sai độ dài")
        if not hmac.compare_digest(self.chunk_id(data), cid):
            raise IntegrityError(f"mẩu {cid.hex()[:12]}: HMAC không khớp chunk ID")
        return data


# --- key file

def _kek(password, salt, n, r, p):
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(password.encode("utf-8"))


def make_key_file(keys, password, scrypt=None, host=None, user=None):
    """Noi dung key file (JSON): khoa chu duoc boc bang mat khau."""
    if not password:
        raise ValueError("Mật khẩu không được rỗng")
    params = dict(SCRYPT_DEFAULT, **(scrypt or {}))
    salt, nonce = os.urandom(16), os.urandom(NONCE)
    inner = json.dumps({"repo_id": keys.repo_id, "enc_key": _b64(keys.enc_key),
                        "id_key": _b64(keys.id_key)}).encode("utf-8")
    wrapped = AESGCM(_kek(password, salt, **params)).encrypt(nonce, inner, KEYFILE_AAD)
    doc = {
        "version": 1,
        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
        "host": host or platform.node(),
        "user": user or getpass.getuser(),
        "kdf": {"name": "scrypt", **params, "salt": _b64(salt)},
        "wrap": {"cipher": "AES-256-GCM", "nonce": _b64(nonce), "data": _b64(wrapped)},
    }
    return json.dumps(doc, indent=1).encode("utf-8")


# Gioi han tham so scrypt doc tu key file. Key file nam trong kho, ai ghi duoc kho deu them duoc. Mot file dat n = 2^30
# se bat moi may mo kho cap phat hang tram GB va chay hang gio.
SCRYPT_MAX = {"n": 2 ** 20, "r": 32, "p": 16}


def _key_doc(data):
    """Kiem tra khung key file, chua can mat khau. Tra ve (n, r, p, salt, nonce, wrapped), file hong thi nem
    RepoError."""
    try:
        doc = json.loads(data.decode("utf-8"))
        kdf, wrap = doc["kdf"], doc["wrap"]
        if doc.get("version") != 1 or kdf.get("name") != "scrypt" or wrap.get("cipher") != "AES-256-GCM":
            raise RepoError("Key file phiên bản/thuật toán không hỗ trợ")
        n, r, p = (int(kdf[k]) for k in ("n", "r", "p"))
        if not (2 <= n <= SCRYPT_MAX["n"] and n & (n - 1) == 0 and 1 <= r <= SCRYPT_MAX["r"]
                and 1 <= p <= SCRYPT_MAX["p"]):
            raise ValueError(f"tham số scrypt ngoài giới hạn (n={n}, r={r}, p={p})")
        salt, nonce, wrapped = _unb64(kdf["salt"]), _unb64(wrap["nonce"]), _unb64(wrap["data"])
        if not 16 <= len(salt) <= 64 or len(nonce) != NONCE or not TAG < len(wrapped) <= 4096:
            raise ValueError("kích thước salt / nonce / dữ liệu sai")
    except RepoError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError) as e:
        raise RepoError(f"Key file hỏng: {e}") from None
    return n, r, p, salt, nonce, wrapped


def check_key_file(data):
    """Dich vu kho goi truoc khi luu, de khong nhan file khong phai key file (nem RepoError)."""
    _key_doc(data)


def open_key_file(data, password, compress=True):
    """Mo key file. Sai mat khau nem WrongPassword, file hong nem RepoError."""
    n, r, p, salt, nonce, wrapped = _key_doc(data)
    kek = _kek(password, salt, n, r, p)
    try:
        inner = AESGCM(kek).decrypt(nonce, wrapped, KEYFILE_AAD)
    except InvalidTag:
        raise WrongPassword("Sai mật khẩu") from None
    try:
        inner = json.loads(inner)
        return Keys(_unb64(inner["enc_key"]), _unb64(inner["id_key"]), inner["repo_id"], compress=compress)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
        raise RepoError(f"Key file hỏng: {e}") from None


def key_id(data):
    return sha256_hex(data)
