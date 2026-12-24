"""
Su kien (trang Canh bao & su kien tren app) va tin Telegram kem nut Binh thuong / Su co.

TelegramPoller nhan nut bam de xac nhan su kien, /start hoac /id thi tra ve chat id.
"""
import html
import logging
import queue
import re
import threading
import time
from datetime import datetime

import requests

from shared import config, database
from shared.text import vn_bytes, vn_int, vn_secs

log = logging.getLogger("notify")
API = "https://api.telegram.org/bot{token}/{method}"
ICON = {"ok": "✅", "info": "ℹ️", "warn": "⚠️", "err": "❌"}
ACK_TEXT = {"binh_thuong": "Bình thường", "su_co": "Sự cố"}
SYNC = False  # True thi gui ngay trong luong goi, khong qua hang doi
LAST_ERROR = ""  # loi gui gan nhat, hien o nut "Gui tin thu"


def settings():
    """Cau hinh Telegram. Gia tri nhap trong app (bang settings) duoc uu tien hon bien moi truong."""
    s = database.all_settings("telegram_")
    return {"token": s.get("telegram_token") or config.TELEGRAM_TOKEN or "",
            "chat_id": s.get("telegram_chat_id") or config.TELEGRAM_CHAT_ID or "",
            "enabled": s.get("telegram_enabled", "1") == "1",
            "notify_ok": s.get("telegram_notify_ok", "1") == "1"}


def telegram(method, token, http_timeout=15, **params):
    for attempt in (0, 1):
        try:
            r = requests.post(API.format(token=token, method=method), json=params, timeout=http_timeout)
        except requests.RequestException as e:  # loi goc kem ca URL co token, khong duoc de lot ra log hay len app
            raise RuntimeError("Telegram không trả lời kịp" if isinstance(e, requests.Timeout) else
                               "Không kết nối được api.telegram.org, hãy kiểm tra mạng và tường lửa của server") from None
        try:
            d = r.json()
        except ValueError:
            raise RuntimeError(f"Telegram trả về HTTP {r.status_code}") from None
        if r.status_code == 429 and attempt == 0:  # gui qua nhanh: cho so giay Telegram yeu cau roi gui lai mot lan
            wait = (d.get("parameters") or {}).get("retry_after") or 3
            if wait <= 60:
                time.sleep(wait)
                continue
        if not d.get("ok"):
            raise RuntimeError(d.get("description") or f"HTTP {r.status_code}")
        return d["result"]


def _time(iso):
    try:
        return datetime.fromisoformat(iso).strftime("%H:%M %d/%m/%Y")
    except (TypeError, ValueError):
        return str(iso or "")


def format_event(ev):
    """Noi dung tin Telegram, dang HTML."""
    text = f"{ICON.get(ev['level'], '')} <b>{html.escape(ev['title'])}</b>"
    if ev.get("message"):
        text += f"\n{html.escape(ev['message'])}"
    text += f"\n<i>{_time(ev.get('created_at'))} · Backup System</i>"
    if ev.get("ack"):
        text += f"\n✔ Đã xác nhận: <b>{ACK_TEXT.get(ev['ack'], ev['ack'])}</b>"
        if ev.get("ack_by"):
            text += f" ({html.escape(str(ev['ack_by']))}, {_time(ev.get('ack_at'))})"
    return text


def _buttons(event_id):
    return {"inline_keyboard": [[{"text": "✅ Bình thường", "callback_data": f"ack:{event_id}:binh_thuong"},
                                 {"text": "⚠️ Sự cố", "callback_data": f"ack:{event_id}:su_co"}]]}


def send_event(ev, buttons=True, force=False):
    """Gui mot su kien len Telegram neu da cau hinh. Tra ve message_id hoac None. force: gui ca khi dang tat thong bao
    hay tat tin thanh cong."""
    global LAST_ERROR
    s = settings()
    if not (s["token"] and s["chat_id"]) or (not s["enabled"] and not force):
        LAST_ERROR = "Chưa cấu hình token / chat ID hoặc đang tắt thông báo"
        return None
    if ev["level"] in ("ok", "info") and not s["notify_ok"] and not force:
        return None
    try:
        m = telegram("sendMessage", s["token"], chat_id=s["chat_id"], text=format_event(ev), parse_mode="HTML",
                     reply_markup=_buttons(ev["id"]) if buttons else None)
        database.set_event_telegram(ev["id"], m["message_id"])
        LAST_ERROR = ""
        return m["message_id"]
    except RuntimeError as e:
        LAST_ERROR = str(e)
        log.warning("Không gửi được Telegram cho sự kiện #%s: %s", ev["id"], e)
        return None


def last_error():
    return LAST_ERROR


IMPORTANT = ("warn", "err")


def send_digest(evs, title=None):
    """Nhieu su kien cung luc thi gop thanh mot tin tom tat, khong co nut, xac nhan trong app. Tra ve message_id hoac
    None."""
    global LAST_ERROR
    s = settings()
    if not (s["token"] and s["chat_id"]) or not s["enabled"]:
        return None
    evs = [e for e in evs if s["notify_ok"] or e["level"] in IMPORTANT]
    if not evs:
        return None
    bad = sum(1 for e in evs if e["level"] in IMPORTANT)
    head = title or (f"{len(evs)} sự kiện" + (f" ({bad} cảnh báo / lỗi)" if bad else ""))
    lines = [f"{ICON.get(e['level'], '')} {html.escape(e['title'])}" for e in evs[:15]]
    if len(evs) > 15:
        lines.append(f"… và {len(evs) - 15} sự kiện khác - xem trong app quản trị")
    text = f"{ICON['warn'] if bad else ICON['info']} <b>{html.escape(head)}</b>\n" + "\n".join(lines)
    try:
        m = telegram("sendMessage", s["token"], chat_id=s["chat_id"], text=text[:4000], parse_mode="HTML")
        LAST_ERROR = ""
        return m["message_id"]
    except RuntimeError as e:
        LAST_ERROR = str(e)
        log.warning("Không gửi được tin tóm tắt Telegram (%d sự kiện): %s", len(evs), e)
        return None


class Sender(threading.Thread):
    """Mot luong duy nhat gui Telegram lan luot, giu dung nhip Telegram cho phep (~1 tin/giay moi chat, ~20 tin/phut moi
    nhom).

    Tram may cung xong viec ma gui cung luc thi Telegram chan (429), canh bao loi bi chim. Vi vay it su kien thi gui
    tung tin co nut, nhieu qua thi chi canh bao va loi duoc gui rieng (toi da MAX_EACH tin), phan con lai gop thanh mot
    tin tom tat."""
    GAP = 1.1        # giay giua hai tin
    GATHER = 0.5     # giay gom cac su kien den sat nhau
    BURST = 5        # mot dot khong qua chung nay su kien thi gui tung tin
    MAX_EACH = 10    # qua BURST thi chi gui rieng toi da chung nay canh bao / loi

    def __init__(self, send=None, digest=None):
        super().__init__(name="telegram-send", daemon=True)
        self.q = queue.Queue(maxsize=5000)
        self._send, self._digest = send or send_event, digest or send_digest
        self._last = 0.0
        self.dropped = 0

    def put(self, ev, buttons=True):
        try:
            self.q.put_nowait((ev, buttons, str(config.DB_PATH)))
        except queue.Full:
            self.dropped += 1
            if self.dropped % 100 == 1:
                log.warning("Hàng đợi Telegram đầy - bỏ %d sự kiện (vẫn có trong app)", self.dropped)

    def _pace(self):
        wait = self._last + self.GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def drain(self):
        items = [self.q.get()]
        time.sleep(self.GATHER)
        while True:
            try:
                items.append(self.q.get_nowait())
            except queue.Empty:
                break
        db = str(config.DB_PATH)  # bo su kien cua CSDL khac
        return db, [(ev, buttons) for ev, buttons, path in items if path == db]

    @staticmethod
    def _db_moved(db):
        return db is not None and str(config.DB_PATH) != db

    def flush(self, items, db=None):
        """db la CSDL cua cac su kien. Gui cham (GAP giay moi tin) nen truoc moi lan gui deu xem lai: CSDL da doi thi bo
        phan con lai, khong doc cai dat Telegram tu CSDL khac."""
        if len(items) <= self.BURST:
            each, rest = items, []
        else:
            imp = [x for x in items if x[0]["level"] in IMPORTANT]
            each = imp[:self.MAX_EACH]
            rest = [x[0] for x in items if x not in each]
        for ev, buttons in each:
            self._pace()
            if self._db_moved(db):
                return
            try:
                self._send(ev, buttons)
            except Exception:  # noqa: BLE001 - luong gui khong duoc chet
                log.exception("Gửi Telegram lỗi")
        if rest:
            self._pace()
            if self._db_moved(db):
                return
            try:
                self._digest(rest)
            except Exception:  # noqa: BLE001
                log.exception("Gửi tin tóm tắt Telegram lỗi")

    def run(self):
        while True:
            db, items = self.drain()
            if items:
                self.flush(items, db)


_sender = None
_sender_lock = threading.Lock()


def sender():
    global _sender
    with _sender_lock:
        if _sender is None or not _sender.is_alive():
            _sender = Sender()
            _sender.start()
    return _sender


def after_web_ack(ev):
    """Quan tri xac nhan tren app thi sua tin Telegram tuong ung: bo hai nut, ghi ket qua."""
    if not ev.get("telegram_msg_id"):
        return
    s = settings()
    if not (s["token"] and s["chat_id"]):
        return

    def _edit():
        try:
            telegram("editMessageText", s["token"], chat_id=s["chat_id"], message_id=ev["telegram_msg_id"],
                     text=format_event(ev), parse_mode="HTML")
        except RuntimeError as e:
            log.info("Không sửa được tin Telegram của sự kiện #%s: %s", ev["id"], e)
    if SYNC:
        _edit()
    else:
        threading.Thread(target=_edit, daemon=True, name="telegram-edit").start()


def notify(kind, title, message="", level="info", user_id=None, data=None, buttons=True):
    """Ghi su kien va gui Telegram o luong nen. Tra ve su kien vua ghi."""
    ev = database.add_event(kind, title, message, level, user_id, data)
    if SYNC:
        send_event(ev, buttons)
    else:
        sender().put(ev, buttons)
    return ev


# --- su kien tu job va webhook
def job_finished(job, host=None, user_id=None):
    """Ghi su kien cho job agent vua ket thuc. Tra ve su kien, None neu khong dang chu y."""
    jt, st, msg = job.get("job_type"), job.get("status"), job.get("message") or ""
    where = f" · {host}" if host else ""
    if st == "cancelled":
        return None
    params = job.get("params")
    if isinstance(params, str):
        params = database.load_json(params)
    params = params or {}
    if jt == "restore" and params.get("include"):  # tai ve tung file / thu muc chon trong app
        return notify("restore", ("Tải file về xong" if st == "completed" else "Tải file về THẤT BẠI") + where, msg,
                      "ok" if st == "completed" else "err", user_id, buttons=st != "completed")
    if jt == "backup":
        if st == "completed":
            return notify("backup", f"Sao lưu xong{where}", msg, "ok", user_id, buttons=False)
        if "BẤT THƯỜNG" in msg.upper() or "BAT THUONG" in msg.upper():
            return notify("anomaly", f"CỔNG CHẶN BẤT THƯỜNG: đã dừng sao lưu{where}", msg, "err", user_id)
        return notify("backup", f"Sao lưu THẤT BẠI{where}", msg, "err", user_id)
    if jt == "restore":
        return notify("restore", ("Khôi phục xong" if st == "completed" else "Khôi phục THẤT BẠI") + where, msg,
                      "ok" if st == "completed" else "err", user_id, buttons=st != "completed")
    if jt == "verify":
        return notify("verify", ("Khôi phục thử: OK" if st == "completed" else "Khôi phục thử: LỖI") + where, msg,
                      "ok" if st == "completed" else "err", user_id, buttons=st != "completed")
    if jt == "check":
        return notify("kho", ("Kiểm tra kho: toàn vẹn" if st == "completed" else "Kiểm tra kho: CÓ LỖI") + where, msg,
                      "ok" if st == "completed" else "err", user_id, buttons=st != "completed")
    ok = st == "completed"
    if jt == "os_image":
        return notify("backup", "Sao lưu hệ điều hành " + ("xong" if ok else "THẤT BẠI") + where, msg,
                      "ok" if ok else "err", user_id, buttons=not ok)
    if jt == "router_backup":
        return notify("router", f"Sao lưu router {params.get('router_name', '')}: " + ("xong" if ok else "THẤT BẠI"), msg,
                      "ok" if ok else "err", user_id, buttons=not ok)
    if jt == "router_restore":
        return notify("router", f"Khôi phục router {params.get('router_name', '')}: " + ("xong" if ok else "THẤT BẠI"), msg,
                      "ok" if ok else "err", user_id, buttons=not ok)
    if jt == "net_apply" and not params.get("dry_run"):
        return notify("network", f"Áp profile mạng '{params.get('profile_name', '')}': " + ("xong" if ok else "THẤT BẠI") + where,
                      msg, "ok" if ok else "err", user_id, buttons=not ok)
    return None


def from_webhook(payload, user_id=None):
    """Nhan JSON tu `python -m core verify/backup --notify-url` hoac verify_sql_restore.ps1 -NotifyUrl."""
    t = str(payload.get("type") or "")
    host = payload.get("host") or ""
    where = f" · {host}" if host else ""
    if t == "verify":
        ok = payload.get("result") == "OK"
        msg = (f"{vn_int(payload.get('ok', 0))}/{vn_int(payload.get('checked', 0))} file khớp SHA-256, "
               f"{vn_bytes(payload.get('bytes', 0))}, {vn_secs(payload.get('seconds', 0))}"
               f" (snapshot {str(payload.get('snapshot', ''))[:12]})")
        if not ok and payload.get("failed"):
            msg += "; lỗi: " + "; ".join(f"{f.get('path')}: {f.get('error')}" for f in payload["failed"][:3])
        return notify("verify", ("Khôi phục thử hằng tuần: OK" if ok else "Khôi phục thử hằng tuần: LỖI") + where, msg,
                      "ok" if ok else "err", user_id, data=payload, buttons=not ok)
    if t == "anomaly":
        reasons = "; ".join(payload.get("reasons") or [])
        msg = (f"{reasons}. {vn_int(payload.get('changed', 0))} file đổi, {vn_int(payload.get('added', 0))} thêm, "
               f"{vn_int(payload.get('removed', 0))} mất, {vn_int(payload.get('suspicious', 0))} nghi bị mã hoá.")
        return notify("anomaly", f"CỔNG CHẶN BẤT THƯỜNG: không gửi gì lên kho{where}", msg, "err", user_id, data=payload)
    if t == "verify_sql":
        ok = payload.get("result") == "OK"
        msg = f"CSDL {payload.get('database')} khôi phục ra {payload.get('restored_as')}, DBCC CHECKDB mã {payload.get('checkdb_exit')}, {vn_secs(payload.get('seconds') or 0)}"
        return notify("verify", ("Khôi phục thử CSDL: OK" if ok else "Khôi phục thử CSDL: LỖI") + where, msg,
                      "ok" if ok else "err", user_id, data=payload, buttons=not ok)
    title = str(payload.get("title") or payload.get("type") or "Thông báo")
    level = payload.get("level") if payload.get("level") in database.EVENT_LEVELS else "info"
    return notify(t or "khac", title + where, str(payload.get("message") or ""), level, user_id, data=payload)


# --- nhan nut bam tu Telegram
class TelegramPoller(threading.Thread):
    """Long-poll getUpdates. Bam nut thi xac nhan su kien va sua tin, /start va /id thi tra loi chat id."""

    def __init__(self, idle=10):
        super().__init__(name="telegram-poller", daemon=True)
        self.idle = idle
        self.offset = None
        self._halt = threading.Event()

    def stop(self):
        self._halt.set()

    def run(self):
        while not self._halt.is_set():
            s = settings()
            if not (s["enabled"] and s["token"]):
                self._halt.wait(self.idle)
                continue
            try:
                for u in telegram("getUpdates", s["token"], http_timeout=40, offset=self.offset, timeout=30,
                                  allowed_updates=["message", "callback_query"]):
                    self.offset = u["update_id"] + 1
                    self.handle(u, s["token"])
            except RuntimeError as e:
                log.warning("Telegram getUpdates lỗi: %s", e)
                self._halt.wait(self.idle)
            except Exception:  # noqa: BLE001
                log.exception("TelegramPoller lỗi")
                self._halt.wait(self.idle)

    def handle(self, update, token):
        cq = update.get("callback_query")
        if cq:
            chat = (cq.get("message") or {}).get("chat") or {}
            allowed = str(settings().get("chat_id") or "").strip()
            if not allowed or (str(chat.get("id")) != allowed
                               and f"@{chat.get('username') or ''}".lower() != allowed.lower()):
                # Nut bam tu chat khac (bot bi them vao nhom la) thi khong cho xac nhan su kien
                telegram("answerCallbackQuery", token, callback_query_id=cq["id"], text="Không có quyền")
                return
            m = re.fullmatch(r"ack:(\d+):(binh_thuong|su_co)", str(cq.get("data") or ""))
            who = (cq.get("from") or {}).get("first_name") or (cq.get("from") or {}).get("username") or "Telegram"
            if not m or not database.get_event(int(m.group(1))):
                telegram("answerCallbackQuery", token, callback_query_id=cq["id"], text="Sự kiện không còn")
                return
            ev = database.ack_event(int(m.group(1)), m.group(2), who)
            telegram("answerCallbackQuery", token, callback_query_id=cq["id"], text=f"Đã ghi nhận: {ACK_TEXT[m.group(2)]}")
            msg = cq.get("message") or {}
            if msg.get("message_id"):
                try:
                    telegram("editMessageText", token, chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                             text=format_event(ev), parse_mode="HTML")
                except RuntimeError as e:
                    log.info("Không sửa được tin Telegram: %s", e)
            log.info("Telegram: %s xác nhận sự kiện #%s = %s", who, ev["id"], ev["ack"])
            return
        msg = update.get("message") or {}
        text = str(msg.get("text") or "").strip().lower()
        if text.startswith(("/start", "/id")) and msg.get("chat"):
            cid = msg["chat"]["id"]
            telegram("sendMessage", token, chat_id=cid, parse_mode="HTML",
                     text=f"Chat ID của bạn: <code>{cid}</code>\nDán vào Backup System → Cài đặt → Telegram rồi bấm Gửi tin thử.")


_poller = None


def start_poller():
    global _poller
    if _poller is None or not _poller.is_alive():
        _poller = TelegramPoller()
        _poller.start()
    return _poller
