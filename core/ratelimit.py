"""
Gioi han toc do gui (token bucket) theo khung gio.

File cau hinh JSON, vd config\\gioi_han_toc_do.json:
  {
    "mac_dinh": null,
    "khung_gio": [
      {"thu": [2, 3, 4, 5, 6], "tu": "08:00", "den": "17:30", "toc_do": "2MB/s"}
    ]
  }
thu: 2 la Thu Hai, 8 la Chu Nhat. toc_do: "2MB/s", "512KB/s", so byte moi giay, hoac null la khong gioi han.
Khung qua nua dem thi thu tinh theo ngay bat dau: 22:00 Thu Hai den 06:00 Thu Ba ghi la thu 2.
"""
import json
import re
import threading
import time
from datetime import datetime

_UNITS = {"": 1, "B": 1, "KB": 1024, "KIB": 1024, "MB": 1024 ** 2, "MIB": 1024 ** 2, "GB": 1024 ** 3, "GIB": 1024 ** 3}


def parse_rate(v):
    """'2MB/s' thanh 2097152. None, 0 hoac '' thanh None, tuc khong gioi han."""
    if v in (None, "", 0, "0"):
        return None
    if isinstance(v, (int, float)):
        return float(v) if v > 0 else None
    m = re.fullmatch(r"\s*([0-9.]+)\s*([A-Za-z]*)\s*(/s)?\s*", str(v))
    if not m or m.group(2).upper() not in _UNITS:
        raise ValueError(f"Tốc độ không hợp lệ: {v!r} (vd 2MB/s)")
    r = float(m.group(1)) * _UNITS[m.group(2).upper()]
    return r if r > 0 else None


def _hm(s):
    h, m = str(s).split(":")
    h, m = int(h), int(m)
    if not (0 <= h <= 24 and 0 <= m < 60):
        raise ValueError(f"Giờ không hợp lệ: {s}")
    return h * 60 + m


class Schedule:
    def __init__(self, rules=(), default=None):
        self.default = parse_rate(default)
        self.rules = []
        for r in rules:
            days = {int(d) for d in r["thu"]}
            if not days <= set(range(2, 9)):
                raise ValueError("'thu' phải từ 2 đến 8 (8 là Chủ Nhật)")
            self.rules.append((days, _hm(r["tu"]), _hm(r["den"]), parse_rate(r.get("toc_do"))))

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8-sig") as f:
            d = json.load(f)
        return cls(d.get("khung_gio", []), d.get("mac_dinh"))

    def rate_at(self, when):
        """Toc do (byte/giay) luc `when`, None la khong gioi han."""
        thu = when.isoweekday() + 1  # isoweekday: Thu Hai la 1, Chu Nhat la 7
        minute = when.hour * 60 + when.minute
        yesterday = 8 if thu == 2 else thu - 1
        for days, start, end, rate in self.rules:
            if start < end:
                hit = thu in days and start <= minute < end
            else:  # khung qua nua dem
                hit = (thu in days and minute >= start) or (yesterday in days and minute < end)
            if hit:
                return rate
        return self.default


class RateLimiter:
    """Token bucket. Dung luong bang mot giay o toc do hien tai nen cho phep gui don trong choc lat.

    Nhieu luong dung chung mot cai thi tong toc do cua chung khong vuot muc."""

    def __init__(self, schedule=None, rate=None, now=datetime.now, monotonic=time.monotonic, sleep=time.sleep):
        self.schedule = schedule
        self.fixed = parse_rate(rate)
        self.now, self.monotonic, self.sleep = now, monotonic, sleep
        self.tokens = 0.0
        self.last = monotonic()
        self.rate = None
        self._lock = threading.Lock()

    def current_rate(self):
        return self.schedule.rate_at(self.now()) if self.schedule else self.fixed

    def consume(self, n):
        """Cho den khi duoc gui them n byte."""
        while n > 0:
            with self._lock:
                rate = self.current_rate()
                t = self.monotonic()
                if rate != self.rate:  # vua qua moc gio, doi sang muc moi ngay
                    self.rate, self.tokens = rate, 0.0
                    self.last = t
                if rate is None:
                    return
                self.tokens = min(max(1.0, rate), self.tokens + (t - self.last) * rate)  # toi thieu 1 de du mot phan
                self.last = t
                piece = min(n, max(1.0, rate / 4))  # phan nho de kip doi muc
                if self.tokens >= piece:
                    self.tokens -= piece
                    n -= piece
                    continue
                wait = (piece - self.tokens) / rate  # toi da 0,25 s nen qua moc gio la doi muc ngay
            self.sleep(wait)
