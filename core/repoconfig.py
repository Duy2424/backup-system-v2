"""Doc config cua kho (file `config`, JSON, ghi mot lan) va kiem tra khung truoc khi dung.

File hong, thieu truong, sai kieu hay gia tri vo ly deu thanh RepoError co thong bao ro, khong de KeyError / TypeError
tran ra ngoai. Kich thuoc mau va pack cung bi gioi han, de config la khong lam tran bo nho may doc.
"""
import json

from core import FORMAT_VERSION
from core.chunker import ChunkerParams
from core.errors import RepoError
from core.packer import DEFAULT_TARGET, MAX_PACK_SIZE

CONFIG_FORMAT = "backup-system-v2"


def parse_config(data, allow_newer=False):
    """Doi bytes thanh dict da kiem tra. allow_newer: chi xet khung, de dich vu kho luu duoc config cua ban phan mem moi
    hon."""
    try:
        cfg = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError) as e:  # RecursionError: JSON long nhau qua sau
        raise RepoError(f"Config của kho hỏng: {e}") from None
    if not isinstance(cfg, dict) or cfg.get("format") != CONFIG_FORMAT:
        raise RepoError("Không phải kho backup-system-v2 (config sai định dạng)")
    version = cfg.get("version")
    if type(version) is not int or version < 1:
        raise RepoError("Config của kho hỏng: version")
    if version > FORMAT_VERSION and not allow_newer:
        raise RepoError(f"Kho phiên bản {version} mới hơn phần mềm này ({FORMAT_VERSION})")
    repo_id = cfg.get("repo_id")
    if not isinstance(repo_id, str) or not 8 <= len(repo_id) <= 128:
        raise RepoError("Config của kho hỏng: repo_id")
    if version > FORMAT_VERSION:
        return cfg
    try:
        if not isinstance(cfg.get("chunker"), dict):
            raise ValueError("thiếu chunker")
        params = ChunkerParams.from_dict(cfg["chunker"])
        if params.max_size > MAX_PACK_SIZE:
            raise ValueError("chunker.max_size quá lớn")
        target = cfg.get("pack_target_size", DEFAULT_TARGET)
        if type(target) is not int or not 1024 <= target <= MAX_PACK_SIZE:
            raise ValueError("pack_target_size")
        comp = cfg.get("compression", {})
        level = comp.get("level", 3) if isinstance(comp, dict) else None
        if type(level) is not int or not 0 <= level <= 22:
            raise ValueError("compression.level")
    except (TypeError, ValueError, KeyError, OverflowError) as e:  # OverflowError: so Infinity
        raise RepoError(f"Config của kho hỏng: {e}") from None
    return cfg
