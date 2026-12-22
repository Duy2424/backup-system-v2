"""Ghi log ra console va file xoay vong trong work/logs/."""
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

_FMT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"


def setup_logging(name, logs_dir=None, level=logging.INFO):
    """Goi mot lan luc khoi dong server / agent. Tra ve logger goc cua ung dung."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    root = logging.getLogger()
    root.setLevel(level)
    if not any(getattr(h, "_backup_system", False) for h in root.handlers):
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(logging.Formatter(_FMT, "%H:%M:%S"))
        console._backup_system = True
        root.addHandler(console)
        if logs_dir:
            os.makedirs(logs_dir, exist_ok=True)
            fh = RotatingFileHandler(os.path.join(logs_dir, f"{name}.log"),
                                     maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8",
                                     errors="backslashreplace")  # gap ten file la van ghi duoc dong log
            fh.setFormatter(logging.Formatter(_FMT))
            fh._backup_system = True
            root.addHandler(fh)
    # App hoi lien tuc, bo log tung yeu cau cua werkzeug / waitress
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    return logging.getLogger(name)
