"""
So lieu trang Tong quan (RPO, khu trung lap, kho, may) va luong nen bao khi RPO doi mau.

RPO = tuoi cua ban sao luu thanh cong gan nhat. xanh: <= muc tieu; vang: qua muc tieu (toi 2 lan)
hoac lan gan nhat that bai; do: qua 2 lan muc tieu hoac chua co ban nao.
"""
import itertools
import json
import logging
import math
import os
import shutil
import threading
import time
from datetime import datetime

import requests

from shared import config, database
from shared.text import vn_num

log = logging.getLogger("monitor")
KHO_TTL = 20
KHO_FIRST_WAIT = 0.4  # chua co so lieu kho: cho lan doc o nen toi da chung nay roi tra "dang kiem tra"
_kho_cache = {"at": 0.0, "value": None, "key": None}
_kho_lock = threading.Lock()
_kho_busy = {}  # (KHO_DIR, KHO_URL) -> Event cua lan doc dang chay o nen: moi cau hinh kho chi 1 luong doc


def invalidate_kho():
    """Goi sau khi agent bao sao luu xong: lan doc ke tiep se lam moi so lieu kho (o nen, khong bat app cho)."""
    _kho_cache["at"] = 0.0


def _parse(iso):
    try:
        d = datetime.fromisoformat(str(iso))
        return d if d.tzinfo else d.astimezone()
    except (TypeError, ValueError):
        return None


def _hours_text(h):
    if h < 1:
        return f"{int(round(h * 60))} phút"
    if h < 48:
        return f"{vn_num(h, 0 if h >= 10 else 1)} giờ"
    return f"{vn_num(h / 24, 1)} ngày"


def rpo_status(last_ok, now=None, target_hours=None, last_failed=False):
    """Tra ve {"status": "xanh"|"vang"|"do", "age_hours", "target_hours", "last_ok", "message"}."""
    target = float(config.RPO_HOURS if target_hours is None else target_hours)
    now = now or datetime.now().astimezone()
    t = _parse(last_ok)
    if t is None:
        return {"status": "do", "age_hours": None, "target_hours": target, "last_ok": None,
                "message": "Chưa có bản sao lưu thành công nào"}
    age = max(0.0, (now - t).total_seconds() / 3600)
    if age > 2 * target:
        st, msg = "do", f"Bản gần nhất cách đây {_hours_text(age)}, quá hạn mục tiêu {_hours_text(target)}"
    elif age > target:
        st, msg = "vang", f"Bản gần nhất cách đây {_hours_text(age)}, đã trễ mục tiêu {_hours_text(target)}"
    elif last_failed:
        st, msg = "vang", f"Lần sao lưu gần nhất thất bại; bản thành công cuối cách đây {_hours_text(age)}"
    else:
        st, msg = "xanh", f"Bản gần nhất cách đây {_hours_text(age)}, trong mục tiêu {_hours_text(target)}"
    return {"status": st, "age_hours": round(age, 2), "target_hours": target,
            "last_ok": t.isoformat(timespec="seconds"), "message": msg}


# --- khu trung lap
def _json(v, default=None):
    try:
        return json.loads(v) if v else (default if default is not None else {})
    except (TypeError, ValueError):
        return default if default is not None else {}


def _stats(b):
    v = _json(b.get("stats"))
    return v if isinstance(v, dict) else {}


def _n(v):
    """So lieu da luu (ban ghi cu / agent loi co the la chuoi, am, vo cuc): so huu han >= 0 -> int, sai -> 0."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (isinstance(v, float) and not math.isfinite(v)):
        return 0
    return max(0, int(v))


def dedup(backups):
    """Tong du lieu logic cua moi snapshot v2 / tong byte da gui len kho. Vd 3 ban cua 500 MB chi gui 580 MB -> 2,6x."""
    v2 = [b for b in backups if b.get("status") == "completed" and _stats(b).get("engine") == "v2"]
    logical = sum(_n(_stats(b).get("bytes")) for b in v2)
    uploaded = sum(_n(_stats(b).get("bytes_uploaded") or b.get("size")) for b in v2)
    return {"snapshots": len(v2), "logical": logical, "uploaded": uploaded, "saved": max(0, logical - uploaded),
            "ratio": round(logical / uploaded, 2) if uploaded else None}


# --- kho
def _dir_stats(root):
    from core.repo_local import LocalRepo
    repo = LocalRepo(root)
    total = {"packs": 0, "snapshots": 0}
    for name in total:
        for dp, _, files in os.walk(os.path.join(root, name)):
            for f in files:
                try:
                    total[name] += os.path.getsize(os.path.join(dp, f))
                except OSError:
                    pass
    try:
        du = shutil.disk_usage(root)
        disk = {"total": du.total, "free": du.free}
    except OSError:
        disk = None
    return {"packs": len(repo.list_packs()), "snapshots": len(repo.list_snapshots()), "keys": len(repo.list_keys()),
            "bytes_on_disk": total["packs"] + total["snapshots"], "disk": disk, "initialized": repo.exists(),
            "reachable": True}


def kho_stats(force=False):
    """Tinh trang kho v2: doc thu muc (KHO_DIR) hoac goi GET /stats (KHO_URL). None = khong cau hinh.
    force (nut Lam moi o trang Kho): doc ngay. Con lai khong bat yeu cau cho kho: cache KHO_TTL giay, het han -> tra
    so lieu cu va lam moi o nen. Chua co so lieu (vua bat server / vua doi kho) -> doc o nen, cho toi da
    KHO_FIRST_WAIT giay (thu muc, kho trong LAN kip tra loi); khong kip -> {"checking": True}, app hoi lai sau.
    Truoc day lan doc dau nam ngay trong yeu cau: kho tat -> Tong quan (ca trang thai ket noi, so tac vu cua app
    quan tri) cho het 2 giay, thu muc tren NAS da tat con lau hon; nhieu app cung hoi thi moi yeu cau tu doi."""
    key = (config.KHO_DIR, config.KHO_URL)
    if not any(key):
        return None
    if force:
        return _kho_fetch(key)
    with _kho_lock:
        have = _kho_cache["key"] == key
        if not have or time.monotonic() - _kho_cache["at"] >= KHO_TTL:
            done = _kho_busy.get(key) or _kho_start(key)
        if have:
            return _kho_cache["value"]
    if done.wait(KHO_FIRST_WAIT):
        with _kho_lock:
            if _kho_cache["key"] == key:
                return _kho_cache["value"]
    return {**_kho_where(key), "checking": True}


def prefetch_kho():
    """Luc bat server: doc kho san o nen de trang Tong quan dau tien da co so lieu kho."""
    key = (config.KHO_DIR, config.KHO_URL)
    if any(key):
        with _kho_lock:
            if key not in _kho_busy:
                _kho_start(key)


def _kho_where(key):
    return {"source": "dir", "where": key[0]} if key[0] else {"source": "url", "where": key[1].rstrip("/")}


def _kho_start(key):
    """Goi khi dang giu _kho_lock (luong nen chi xoa muc cua minh sau khi lay duoc khoa). Ghi sau khi luong chay that:
    khong tao duoc luong thi khong de lai muc "dang doc" khien kho ket o "dang kiem tra" mai."""
    done = threading.Event()
    threading.Thread(target=_kho_refresh, args=(key, done), daemon=True, name="kho-stats").start()
    _kho_busy[key] = done
    return done


def _kho_refresh(key, done):
    try:
        _kho_fetch(key)
    finally:
        with _kho_lock:
            _kho_busy.pop(key, None)
        done.set()


def _kho_error(e):
    """Loi doc /stats cua kho -> cau de hieu cho quan tri (chi tiet ky thuat nam o truong detail)."""
    ex = requests.exceptions
    if isinstance(e, ex.SSLError):
        return "Lỗi chứng chỉ HTTPS khi kết nối tới kho"
    if isinstance(e, ex.Timeout):
        return "Kho không trả lời kịp (quá 2 giây)"
    if isinstance(e, ex.ConnectionError):
        return "Không kết nối được tới kho: máy kho tắt, sai địa chỉ / cổng hoặc tường lửa chặn"
    if isinstance(e, ex.HTTPError):
        code = e.response.status_code if e.response is not None else "?"
        return f"Kho trả lỗi HTTP {code}" + (" - kho từ chối chứng chỉ của server" if code in (401, 403) else "")
    if isinstance(e, ValueError):
        return "Địa chỉ này trả lời không đúng định dạng của dịch vụ kho"
    return "Không đọc được trạng thái kho"


def _kho_read(kdir, kurl):
    v = None
    if kdir:
        if os.path.isdir(kdir):
            v = {**_dir_stats(kdir), "source": "dir", "where": kdir}
        else:
            v = {"source": "dir", "where": kdir, "reachable": False, "error": "Thư mục không tồn tại"}
    elif kurl:
        url = kurl.rstrip("/")
        try:
            r = requests.get(url + "/stats", timeout=2,
                             cert=(config.KHO_CERT, config.KHO_KEY) if config.KHO_CERT else None,
                             verify=config.KHO_CA or True)
            r.raise_for_status()
            d = r.json()
            if not isinstance(d, dict):
                raise ValueError("stats không phải JSON object")
            v = {"packs": d.get("packs"), "snapshots": d.get("snapshots"), "keys": d.get("keys"),
                 "bytes_on_disk": d.get("bytes_on_disk"), "disk": d.get("disk"), "initialized": d.get("has_config"),
                 "rejected": d.get("rejected"), "requests": d.get("requests"), "version": d.get("version"),
                 "started": d.get("started"), "last_write": d.get("last_write"), "source": "url", "where": url,
                 "reachable": True}
        except (requests.RequestException, ValueError) as e:  # truoc day hien nguyen van "HTTPConnectionPool(...)"
            v = {"source": "url", "where": url, "reachable": False, "error": _kho_error(e), "detail": str(e)[:300]}
    return v


def _kho_fetch(key):
    """Doc kho ngay (khong qua cache) roi luu cache neu cau hinh kho khong doi trong luc doc."""
    try:
        v = _kho_read(*key)
    except Exception as e:  # noqa: BLE001 - loi la (vd khong co quyen doc thu muc kho): bao loi, khong 500 /
        log.exception("Đọc số liệu kho lỗi")  # khong "dang kiem tra" mai
        v = {**_kho_where(key), "reachable": False, "error": "Không đọc được trạng thái kho", "detail": str(e)[:300]}
    with _kho_lock:
        if (config.KHO_DIR, config.KHO_URL) == key:  # cau hinh doi trong luc doc -> bo ket qua cu
            _kho_cache.update(at=time.monotonic(), value=v, key=key)
    return v


# --- tong quan v2
def _online(agent):
    t = _parse(agent.get("last_seen"))
    return bool(t) and (datetime.now(t.tzinfo) - t).total_seconds() < config.AGENT_ONLINE_SECONDS


def snapshot_out(b):
    st, ss = _stats(b), _json(b.get("snapshot_summary"))
    ss = ss if isinstance(ss, dict) else {}
    copy = st.get("engine") == "copy"  # chep nguyen file ra noi luu: khong gui gi len kho
    return {"backup_id": b["id"], "snapshot": b["filename"][3:] if b["filename"].startswith("v2-") else None,
            "kind": "copy" if copy else "v2",
            "created_at": b.get("created_at"), "host": b.get("host"), "files": st.get("files", ss.get("total_files")),
            "bytes": st.get("bytes", ss.get("total_size")),
            "uploaded": None if copy else st.get("bytes_uploaded", b.get("size")),
            "chunks": st.get("chunks"), "chunks_new": st.get("chunks_new"), "seconds": st.get("seconds"),
            "components": ss.get("components") or [], "anomaly": bool(st.get("anomaly_alarm")), "status": b.get("status")}


def _completed(backups):
    return sorted((b for b in backups if b.get("status") == "completed"),
                  key=lambda b: str(b.get("created_at") or ""), reverse=True)  # moi nhat truoc


# so ban sao luu gan nhat dung de tinh RPO tung may: du de moi may (ke ca hang tram may) deu co ban moi nhat
def _recent_window(n_agents):
    return max(300, 3 * n_agents)


def machines(user_id, hub=None, backups=None, outcomes=None, agents=None):
    """Moi may: online, lan sao luu thanh cong gan nhat, RPO rieng. Ban sao luu cu (truoc khi co agent_id)
    khop theo ten may. Ban moi nhat cua TUNG may lay bang 1 truy van gop (khong truy van theo tung may, khong phu
    thuoc may khac sao luu nhieu hay it). `backups` (ban gan day) chi dung de liet ke may da go con ban sao luu."""
    agents = agents if agents is not None else database.list_agents(user_id)
    if backups is None:
        backups = database.list_backups(user_id, _recent_window(len(agents)))
    _overall, failed = outcomes if outcomes is not None else database.last_backup_outcomes(user_id)
    by_agent, legacy_host = database.latest_backups(user_id)
    by_host = {}
    for b in _completed(backups):
        by_host.setdefault(b.get("host") or "?", b)
    out, seen_hosts = [], set()
    for a in agents:
        b = by_agent.get(a["id"])
        if b is None:  # ban sao luu cu chua gan agent_id: khop theo ten may
            b = legacy_host.get(a["hostname"])
        online = _online(a) or bool(hub and hub.is_connected(a["id"]))
        out.append({"agent_id": a["id"], "hostname": a["hostname"], "name": database.agent_label(a), "online": online,
                    "last_seen": a.get("last_seen"), "ip": a.get("ip"), "disabled": bool(a.get("disabled")),
                    "last_backup": b["created_at"] if b else None,
                    "rpo": rpo_status(b["created_at"] if b else None, last_failed=failed.get(a["id"], False))})
        seen_hosts.add(a["hostname"])
    for host, b in by_host.items():  # may da gui ban sao luu nhung khong con trong danh sach agent
        if host not in seen_hosts and host != "?":
            out.append({"agent_id": None, "hostname": host, "name": host, "online": False, "last_seen": None, "ip": None,
                        "disabled": False, "last_backup": b["created_at"], "rpo": rpo_status(b["created_at"])})
    return out


def overview_v2(user_id, hub=None, agents=None):
    agents = agents if agents is not None else database.list_agents(user_id)
    backups = database.list_backups(user_id, _recent_window(len(agents)))
    completed = _completed(backups)
    outcomes = database.last_backup_outcomes(user_id)
    rpo = rpo_status(completed[0]["created_at"] if completed else None, last_failed=outcomes[0])
    ms = machines(user_id, hub, backups, outcomes, agents)
    # RPO tong = may te nhat trong cac may DA tung duoc sao luu (1 may qua han la he thong chua an toan).
    # May moi chua sao luu lan nao hien do o danh sach may, khong keo ca he thong.
    order = {"xanh": 0, "vang": 1, "do": 2}
    active = [m for m in ms if not m.get("disabled") and m.get("agent_id") is not None and m.get("last_backup")]
    if active:
        worst = max(active, key=lambda m: order.get(m["rpo"]["status"], 2))
        if order.get(worst["rpo"]["status"], 2) > order.get(rpo["status"], 2):
            rpo = dict(worst["rpo"], message=f"{worst['name']}: {worst['rpo']['message']}")
    snapshots = list(itertools.islice((snapshot_out(b) for b in completed if _stats(b).get("engine") in ("v2", "copy")), 8))
    return {"rpo": rpo, "machines": ms, "snapshots": snapshots, "dedup": dedup(backups), "kho": kho_stats()}


# --- theo doi RPO
class RpoMonitor(threading.Thread):
    """Moi `interval` giay: RPO cua tung user doi mau -> ghi su kien (+ Telegram qua `notifier`)."""

    def __init__(self, notifier, interval=300):
        super().__init__(name="rpo-monitor", daemon=True)
        self.notifier, self.interval = notifier, interval
        self._halt = threading.Event()

    def stop(self):
        self._halt.set()

    def run(self):
        while not self._halt.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - thread nen khong duoc chet
                log.exception("RpoMonitor lỗi")
            self._halt.wait(self.interval)

    def tick(self):
        for u in database.list_users():
            check_user(u, self.notifier)


_check_user_lock = threading.Lock()  # chu ky 5 phut va lan tinh ngay sau khi sao luu xong co the trung nhau


def check_user(u, notifier):
    """RPO cua mot user doi mau so voi lan truoc -> su kien (+ Telegram). Tro lai xanh: tu dong dong canh bao RPO cu.
    Doc - so - ghi trang thai trong 1 khoa: 2 luong cung thay doi mau thi chi 1 luong bao (khong gui trung)."""
    with _check_user_lock:
        rpo = overview_v2(u["id"])["rpo"]
        key = f"rpo_state_{u['id']}"
        prev = database.get_setting(key)
        if prev == rpo["status"]:
            return rpo["status"]
        database.set_setting(key, rpo["status"])
    if rpo["status"] == "do":
        notifier("rpo", f"RPO ĐỎ: {u['username']} quá hạn sao lưu", rpo["message"], "err", u["id"], data=rpo)
    elif rpo["status"] == "vang":
        notifier("rpo", f"RPO VÀNG: {u['username']} sắp quá hạn sao lưu", rpo["message"], "warn", u["id"], data=rpo)
    elif prev in ("vang", "do"):
        database.auto_ack_rpo(u["id"])
        notifier("rpo", f"RPO trở lại xanh: {u['username']}", rpo["message"], "ok", u["id"], data=rpo, buttons=False)
    return rpo["status"]


class _CheckQueue(threading.Thread):
    """Gop yeu cau tinh lai RPO: tram may cung bao sao luu xong -> moi tai khoan chi tinh 1 lan / `gap` giay,
    1 luong nen duy nhat (truoc day: moi lan bao xong 1 luong tinh lai toan bo)."""

    def __init__(self, gap=2.0):
        super().__init__(name="rpo-now", daemon=True)
        self.gap = gap
        self._cv = threading.Condition()
        self._dirty = {}  # (CSDL, user_id) -> notifier

    def add(self, user_id, notifier):
        with self._cv:
            self._dirty[(str(config.DB_PATH), user_id)] = notifier
            self._cv.notify()

    def run(self):
        while True:
            with self._cv:
                while not self._dirty:
                    self._cv.wait()
            time.sleep(self.gap)  # gom cac bao cao den sat nhau
            with self._cv:
                batch, self._dirty = self._dirty, {}
            for (db, uid), notifier in batch.items():
                if db == str(config.DB_PATH):  # CSDL da doi (chi xay ra trong test) -> bo
                    check_user_id(uid, notifier)


_check_queue = None
_check_lock = threading.Lock()


def request_check(user_id, notifier):
    """Xin tinh lai RPO cua tai khoan som (khong cho chu ky 5 phut); nhieu lan xin lien tiep duoc gop lai."""
    global _check_queue
    with _check_lock:
        if _check_queue is None or not _check_queue.is_alive():
            _check_queue = _CheckQueue()
            _check_queue.start()
    _check_queue.add(user_id, notifier)


def check_user_id(user_id, notifier):
    """Dung sau khi agent bao sao luu xong (thread nen) de RPO doi mau ngay, khong cho chu ky 5 phut."""
    try:
        u = database.get_user_by_id(user_id)
        if u:
            check_user(u, notifier)
    except Exception:  # noqa: BLE001
        log.exception("check_user_id lỗi")


_monitor = None


def start_rpo_monitor(notifier, interval=300):
    global _monitor
    if _monitor is None or not _monitor.is_alive():
        _monitor = RpoMonitor(notifier, interval)
        _monitor.start()
    return _monitor
