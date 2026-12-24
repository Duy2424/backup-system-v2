"""SQLite: users, backups, jobs, schedules, agents, events. Bat WAL de app doc duoc trong luc agent ghi. Mat khau bam
bang scrypt."""
import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta

from shared import config

SCHEMA_VERSION = 10
DEFAULT_MAX_JOBS = 3  # so viec mot may chay cung luc, 1 la don luong
MAX_JOBS_LIMIT = 8
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}


def load_json(v):
    """Doc mot cot hoac cai dat JSON. Trong hoac hong (ban ghi cu) thi tra None."""
    try:
        return json.loads(v) if v else None
    except (TypeError, ValueError):
        return None


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


# --- mat khau / token

def hash_password(password):
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${dk.hex()}"


def verify_password(password, stored):
    """Tra ve (dung mat khau, can bam lai)."""
    try:
        if stored.startswith("scrypt$"):
            _, n, r, p, salt, dk = stored.split("$")
            calc = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt),
                                  n=int(n), r=int(r), p=int(p), dklen=len(dk) // 2)
            ok = hmac.compare_digest(calc.hex(), dk)
            return ok, ok and (int(n), int(r), int(p)) != (_SCRYPT["n"], _SCRYPT["r"], _SCRYPT["p"])
        salt, digest = stored.split("$")  # dinh dang v1: salt$sha256(salt+pw)
        calc = hashlib.sha256((salt + password).encode()).hexdigest()
        ok = hmac.compare_digest(calc, digest)
        return ok, ok
    except (ValueError, TypeError):
        return False, False


def generate_token():
    return secrets.token_urlsafe(32)


def generate_encryption_key():
    """Khoa Fernet (32 byte ngau nhien, base64 urlsafe)."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


# --- ket noi

_tls = threading.local()
# Moi luc chi mot luong ghi, cac luong khac xep hang tren khoa Python nay va chay ngay khi nguoi truoc commit.
# Neu de SQLite tu cho (busy_timeout) thi luong bi chan ngu 1, 2, 5, 10 ... 100 ms du khoa da nha tu lau. Do voi 200
# may: ghi cham 3-9 lan, p99 tang 10 lan. Khoa co han WRITE_WAIT, qua han thi cu ghi va de SQLite tu cho, khong treo
# mai.
_WRITE = threading.RLock()
WRITE_WAIT = 30.0
_WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER", "BEGIN")


class _Conn(sqlite3.Connection):
    """Lenh ghi dau tien cua giao dich lay khoa ghi cua tien trinh, get_db nha khoa sau commit / rollback."""
    _writing = False
    _gave_up = False  # het WRITE_WAIT: phan con lai de SQLite tu cho, khoi mat 30 giay moi lenh

    def _want_write(self, sql):
        if not self._writing and not self._gave_up and sql.lstrip()[:7].upper().startswith(_WRITES):
            self._writing = _WRITE.acquire(timeout=WRITE_WAIT)
            self._gave_up = not self._writing

    def execute(self, sql, *args):
        self._want_write(sql)
        return super().execute(sql, *args)

    def executemany(self, sql, *args):
        self._want_write(sql)
        return super().executemany(sql, *args)

    def executescript(self, sql):
        self._want_write("CREATE")
        return super().executescript(sql)

    def done_writing(self):
        self._gave_up = False
        if self._writing:
            self._writing = False
            _WRITE.release()


def _open():
    conn = sqlite3.connect(config.DB_PATH, timeout=15, factory=_Conn)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    # WAL + NORMAL chi fsync luc checkpoint nen nhanh gap nhieu lan khi tram may cung bao cao. Tien trinh chet thi CSDL
    # van nguyen ven, mat dien thi co the mat vai giao dich cuoi. Can chac hon thi dat BACKUP_DB_SYNC=FULL.
    conn.execute(f"PRAGMA synchronous = {config.DB_SYNC}")
    return conn


@contextmanager
def get_db():
    """Moi luong giu mot ket noi de dung lai: tren Windows mo moi mat ~2 ms, dung lai ~10 us, ma moi yeu cau goi get_db
    nhieu lan.

    Moi khoi `with` la mot giao dich, thoat binh thuong thi commit, loi thi rollback. `with` long trong `with` dung ket
    noi rieng de khong tron giao dich."""
    depth = getattr(_tls, "depth", 0)
    path = str(config.DB_PATH)
    own = depth > 0
    if own:
        conn = _open()
    else:
        conn = getattr(_tls, "conn", None)
        if conn is None or _tls.path != path:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            conn = _tls.conn = _open()
            _tls.path = path
    _tls.depth = depth + 1
    try:
        yield conn
        conn.commit()
    except BaseException:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        if not own:  # ket noi co the hong (vd file CSDL bi doi), lan sau mo lai
            _drop_cached(conn)
        raise
    finally:
        conn.done_writing()  # nguoi ghi ke tiep chay ngay
        _tls.depth = depth
        if own:
            conn.close()


def _drop_cached(conn):
    if getattr(_tls, "conn", None) is conn:
        _tls.conn = None
        try:
            conn.close()
        except sqlite3.Error:
            pass


def _columns(conn, table):
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


def init_db(admin_password=None):
    """
    Tao hoac nang cap bang.

    Chua co user nao thi tao 'admin' voi mat khau `admin_password`, khong truyen thi lay config.ADMIN_PASSWORD hoac sinh
    ngau nhien. Tra ve mat khau vua tao, None neu khong tao.
    """
    with get_db() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            token TEXT UNIQUE NOT NULL,
            encryption_key TEXT NOT NULL,
            created_at TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS backups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            filename TEXT NOT NULL,
            drive_file_id TEXT,
            size INTEGER DEFAULT 0,
            backup_type TEXT DEFAULT 'full',
            paths TEXT,
            snapshot_summary TEXT,
            status TEXT DEFAULT 'pending',
            created_at TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            job_type TEXT NOT NULL,
            params TEXT,
            backup_id INTEGER,
            status TEXT DEFAULT 'pending',
            progress INTEGER DEFAULT 0,
            message TEXT,
            created_at TIMESTAMP,
            started_at TIMESTAMP,
            completed_at TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (backup_id) REFERENCES backups(id) ON DELETE SET NULL
        );
        CREATE TABLE IF NOT EXISTS schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            schedule_type TEXT NOT NULL,
            interval_hours INTEGER DEFAULT 24,
            time_of_day TEXT DEFAULT '02:00',
            day_of_week INTEGER DEFAULT 0,
            backup_paths TEXT,
            enabled INTEGER DEFAULT 1,
            last_run TIMESTAMP,
            next_run TIMESTAMP,
            created_at TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS agents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            agent_uid TEXT UNIQUE,
            hostname TEXT NOT NULL,
            display_name TEXT,
            ip TEXT,
            version TEXT,
            platform TEXT,
            browser_port INTEGER,
            current_job INTEGER,
            last_seen TIMESTAMP,
            key_hash TEXT,
            disabled INTEGER DEFAULT 0,
            enrolled_at TIMESTAMP,
            info TEXT,
            max_jobs INTEGER,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_user_status ON jobs(user_id, status);
        CREATE INDEX IF NOT EXISTS idx_backups_user ON backups(user_id, created_at);
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            level TEXT NOT NULL DEFAULT 'info',
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT,
            data TEXT,
            created_at TIMESTAMP,
            ack TEXT,
            ack_by TEXT,
            ack_at TIMESTAMP,
            telegram_msg_id INTEGER,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at);
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        -- nhieu profile mang (them / xoa / ap), thiet bi router MikroTik + ban sao luu cua no
        CREATE TABLE IF NOT EXISTS network_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            description TEXT,
            source TEXT NOT NULL DEFAULT 'manual',
            host TEXT,
            components TEXT,
            state TEXT NOT NULL,
            created_at TIMESTAMP,
            updated_at TIMESTAMP,
            UNIQUE (user_id, name),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS routers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            vendor TEXT NOT NULL DEFAULT 'mikrotik',
            host TEXT NOT NULL,
            port INTEGER NOT NULL DEFAULT 22,
            username TEXT NOT NULL,
            password_sealed TEXT,
            host_key TEXT,
            info TEXT,
            created_at TIMESTAMP,
            UNIQUE (user_id, name),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS router_backups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            router_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            identity TEXT,
            version TEXT,
            rsc_file TEXT,
            rsc_size INTEGER DEFAULT 0,
            rsc_sha256 TEXT,
            bin_file TEXT,
            bin_size INTEGER DEFAULT 0,
            bin_sha256 TEXT,
            created_at TIMESTAMP,
            FOREIGN KEY (router_id) REFERENCES routers(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_router_backups ON router_backups(router_id, id);
        -- ma dang ky may tram: dung 1 lan (hoac N lan), co han; CSDL chi giu SHA-256 cua ma
        CREATE TABLE IF NOT EXISTS enroll_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            token_hash TEXT UNIQUE NOT NULL,
            note TEXT,
            max_uses INTEGER NOT NULL DEFAULT 1,
            uses INTEGER NOT NULL DEFAULT 0,
            created_by TEXT,
            created_at TIMESTAMP,
            expires_at TIMESTAMP NOT NULL,
            revoked_at TIMESTAMP,
            last_used_at TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_enroll_tokens_user ON enroll_tokens(user_id, id);
        """)
        # --- nang cap tu CSDL v1
        if "cancel_requested" not in _columns(conn, "jobs"):
            conn.execute("ALTER TABLE jobs ADD COLUMN cancel_requested INTEGER DEFAULT 0")
        if "updated_at" not in _columns(conn, "jobs"):
            conn.execute("ALTER TABLE jobs ADD COLUMN updated_at TIMESTAMP")
        if "stats" not in _columns(conn, "backups"):
            conn.execute("ALTER TABLE backups ADD COLUMN stats TEXT")
        if "components" not in _columns(conn, "schedules"):
            conn.execute("ALTER TABLE schedules ADD COLUMN components TEXT")
        # --- v3: may tao ban sao luu; lich co them loai 'verify' (khoi phuc thu)
        if "host" not in _columns(conn, "backups"):
            conn.execute("ALTER TABLE backups ADD COLUMN host TEXT")
        if "job_type" not in _columns(conn, "schedules"):
            conn.execute("ALTER TABLE schedules ADD COLUMN job_type TEXT DEFAULT 'backup'")
        # --- v4: ket qua chi tiet cua job (ke hoach ap profile mang, dau ra router); tuy chon cua lich (noi luu file)
        if "result" not in _columns(conn, "jobs"):
            conn.execute("ALTER TABLE jobs ADD COLUMN result TEXT")
        if "options" not in _columns(conn, "schedules"):
            conn.execute("ALTER TABLE schedules ADD COLUMN options TEXT")
        # --- v5: nhieu may, moi agent co agent_uid va khoa rieng, job giao cho dung may
        if "agent_uid" not in _columns(conn, "agents"):
            # Bang cu co UNIQUE(user_id, hostname) nen hai may trung ten (may nhan ban) khong cung ton tai duoc, phai
            # dung lai bang.
            conn.execute("ALTER TABLE agents RENAME TO agents_v4")
            conn.execute("""
                CREATE TABLE agents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, agent_uid TEXT UNIQUE,
                    hostname TEXT NOT NULL, display_name TEXT, ip TEXT, version TEXT, platform TEXT,
                    browser_port INTEGER, current_job INTEGER, last_seen TIMESTAMP, key_hash TEXT,
                    disabled INTEGER DEFAULT 0, enrolled_at TIMESTAMP, info TEXT,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)""")
            conn.execute("INSERT INTO agents (id, user_id, hostname, ip, version, platform, browser_port, current_job, "
                         "last_seen) SELECT id, user_id, hostname, ip, version, platform, browser_port, current_job, "
                         "last_seen FROM agents_v4")
            conn.execute("DROP TABLE agents_v4")
        # Ban ghi may cua ban cu chua co agent_uid. May dang ky cung ten se nhan lai ban ghi do.
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_agents_legacy ON agents(user_id, hostname) "
                     "WHERE agent_uid IS NULL")
        for table, col in (("jobs", "agent_id"), ("jobs", "claimed_by"), ("schedules", "agent_id"),
                           ("backups", "agent_id")):
            if col not in _columns(conn, table):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} INTEGER")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_pending ON jobs(user_id, status, agent_id)")
        # --- v6: chi muc cho nhieu may: danh sach moi nhat, lan sao luu gan nhat tung may, canh bao dang mo
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_user_type ON jobs(user_id, job_type, id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_user_id ON jobs(user_id, id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_backups_user_id ON backups(user_id, id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_events_open ON events(user_id) "
                     "WHERE level IN ('warn','err') AND ack IS NULL")
        # --- v7: ban sao luu thanh cong moi nhat cua tung may (RPO), khong le thuoc may khac sao luu day hay thua
        conn.execute("CREATE INDEX IF NOT EXISTS idx_backups_done_agent ON backups(user_id, agent_id, id) "
                     "WHERE status='completed'")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_backups_done_host ON backups(user_id, host, id) "
                     "WHERE status='completed' AND agent_id IS NULL")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_backups_user_file ON backups(user_id, filename)")
        # --- v8: ghi lai may dang ky bang ma nao
        if "enroll_token_id" not in _columns(conn, "agents"):
            conn.execute("ALTER TABLE agents ADD COLUMN enroll_token_id INTEGER")
        # --- v9: dem ban sao luu chi can doc chi muc. Vai chuc nghin ban ma mo tung dong thi mat gan nua giay
        conn.execute("CREATE INDEX IF NOT EXISTS idx_backups_totals ON backups(user_id, status, size)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_backups_machine ON backups(user_id, agent_id, host)")
        # --- v10: so viec mot may chay cung luc, 1 la don luong. De trong thi theo DEFAULT_MAX_JOBS
        if "max_jobs" not in _columns(conn, "agents"):
            conn.execute("ALTER TABLE agents ADD COLUMN max_jobs INTEGER")
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

        created_pw = None
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            created_pw = admin_password or config.ADMIN_PASSWORD or secrets.token_urlsafe(9)
            conn.execute(
                "INSERT INTO users (username, password, role, token, encryption_key, created_at) "
                "VALUES (?, ?, 'admin', ?, ?, ?)",
                ("admin", hash_password(created_pw), generate_token(), generate_encryption_key(), now_iso()))
        return created_pw


# --- users

_USER_PUBLIC = "id, username, role, token, created_at"


def _one(conn, sql, args=()):
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None


def get_user_by_username(username):
    with get_db() as conn:
        return _one(conn, "SELECT * FROM users WHERE username=?", (username,))


def get_user_by_id(user_id):
    with get_db() as conn:
        return _one(conn, "SELECT * FROM users WHERE id=?", (user_id,))


def get_user_by_token(token):
    if not token:
        return None
    with get_db() as conn:
        return _one(conn, "SELECT * FROM users WHERE token=?", (token,))


def authenticate(username, password):
    """Tra ve user neu dung mat khau, tien the nang cap hash cu."""
    user = get_user_by_username(username)
    if not user:
        hash_password(password)  # de thoi gian tra loi nhu nhau
        return None
    ok, rehash = verify_password(password, user["password"])
    if not ok:
        return None
    if rehash:
        with get_db() as conn:
            conn.execute("UPDATE users SET password=? WHERE id=?", (hash_password(password), user["id"]))
    return user


def list_users():
    with get_db() as conn:
        return [dict(r) for r in conn.execute(f"SELECT {_USER_PUBLIC} FROM users ORDER BY id")]


def create_user(username, password, role="user"):
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO users (username, password, role, token, encryption_key, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (username, hash_password(password), role, generate_token(), generate_encryption_key(), now_iso()))
        return cur.lastrowid


class LastAdmin(Exception):
    """Lam xong thi he thong khong con quan tri vien nao."""


def _keep_an_admin(conn, user_id):
    """Goi trong giao dich BEGIN IMMEDIATE: neu user_id dang la quan tri vien thi phai con mot quan tri vien khac.

    Dem va ghi phai nam trong cung giao dich. Tach ra hai buoc thi hai admin ha quyen hoac xoa nhau cung luc deu qua
    buoc dem, he thong mat het quan tri vien."""
    r = conn.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
    if r and r["role"] == "admin" and not conn.execute(
            "SELECT 1 FROM users WHERE role='admin' AND id<>? LIMIT 1", (user_id,)).fetchone():
        raise LastAdmin()


def update_user(user_id, username=None, password=None, role=None):
    sets, args = [], []
    if username:
        sets.append("username=?")
        args.append(username)
    if password:
        sets.append("password=?")
        args.append(hash_password(password))
    if role:
        sets.append("role=?")
        args.append(role)
    if sets:
        with get_db() as conn:
            if role and role != "admin":
                conn.execute("BEGIN IMMEDIATE")
                _keep_an_admin(conn, user_id)
            conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id=?", (*args, user_id))


def rotate_token(user_id):
    token = generate_token()
    with get_db() as conn:
        conn.execute("UPDATE users SET token=? WHERE id=?", (token, user_id))
    return token


def delete_user(user_id):
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _keep_an_admin(conn, user_id)
        conn.execute("DELETE FROM users WHERE id=?", (user_id,))


def count_admins():
    with get_db() as conn:
        return conn.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0]


# --- backups

_BACKUP_COLS = {"size", "snapshot_summary", "status", "stats", "filename", "paths", "backup_type", "host", "agent_id"}


def create_backup_record(user_id, filename, paths, backup_type="full"):
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO backups (user_id, filename, paths, backup_type, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, filename, json.dumps(paths, ensure_ascii=False), backup_type, now_iso()))
        return cur.lastrowid


def update_backup(backup_id, **kwargs):
    bad = set(kwargs) - _BACKUP_COLS
    if bad:
        raise ValueError(f"Cột không hợp lệ: {bad}")
    if kwargs:
        with get_db() as conn:
            conn.execute(f"UPDATE backups SET {', '.join(f'{k}=?' for k in kwargs)} WHERE id=?",
                         (*kwargs.values(), backup_id))


def _backup_filter(user_id, status=None, agent=None):
    """agent la (agent_id, hostname): lay ban cua may nay, ke ca ban cu chua gan agent_id (khop theo ten may)."""
    sql, args = " WHERE user_id=?", [user_id]
    if status:
        sql += " AND status=?"
        args.append(status)
    if agent:
        sql += " AND (agent_id=? OR (agent_id IS NULL AND host=?))"
        args += [agent[0], agent[1]]
    return sql, args


def list_backups(user_id, limit=None, offset=0, status=None, agent=None):
    """Moi nhat truoc. limit None la lay het, chi dung cho tac vu noi bo; API luon phan trang."""
    where, args = _backup_filter(user_id, status, agent)
    sql = "SELECT * FROM backups" + where
    sql += " ORDER BY id DESC"
    if limit:
        sql += " LIMIT ? OFFSET ?"
        args += [int(limit), int(offset or 0)]
    with get_db() as conn:
        return [dict(r) for r in conn.execute(sql, args)]


def latest_backups(user_id):
    """Ban sao luu thanh cong moi nhat cua tung may: ({agent_id: ban}, {ten may: ban}), phan sau danh cho ban cu chua
    gan agent_id.

    Phai hoi rieng tung may. Neu lay tu N ban moi nhat cua ca tai khoan thi may sao luu hang tuan nam canh may sao luu
    hang gio se roi khoi N ban do va bi bao RPO do du vua sao luu."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM backups WHERE id IN ("
            " SELECT MAX(id) FROM backups WHERE user_id=? AND status='completed' AND agent_id IS NOT NULL"
            " GROUP BY agent_id"
            " UNION ALL"
            " SELECT MAX(id) FROM backups WHERE user_id=? AND status='completed' AND agent_id IS NULL GROUP BY host)",
            (user_id, user_id)).fetchall()
    by_agent, by_host = {}, {}
    for r in map(dict, rows):
        if r["agent_id"] is not None:
            by_agent[r["agent_id"]] = r
        else:
            by_host[r.get("host")] = r
    return by_agent, by_host


def v2_backups(sid="%"):
    """{ma snapshot: ban ghi} cua moi ban sao luu kho v2 da xong, ca moi tai khoan vi kho dung chung. sid: chi lay mot
    ban."""
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM backups WHERE status='completed' AND filename LIKE ? ORDER BY id DESC",
                            (f"v2-{sid}",))
        return {r["filename"][3:]: dict(r) for r in rows}


def count_backups(user_id, status=None, agent=None):
    where, args = _backup_filter(user_id, status, agent)
    with get_db() as conn:
        return conn.execute("SELECT COUNT(*) FROM backups" + where, args).fetchone()[0]


def find_backup(user_id, filename=None, copy_of_job=None):
    """Tim ban sao luu da ghi, de agent gui lai bao cao khong tao ra ban thu hai. Tim theo ten (snapshot v2, file .bkup)
    hoac theo job `copy_of_job` cua ban sao chep (ten copy_<thoi gian>_<job>)."""
    with get_db() as conn:
        if copy_of_job is not None:
            return _one(conn, "SELECT * FROM backups WHERE user_id=? AND filename LIKE ? ESCAPE '\\' "
                              "ORDER BY id LIMIT 1", (user_id, f"copy\\_%\\_{int(copy_of_job)}"))
        return _one(conn, "SELECT * FROM backups WHERE user_id=? AND filename=? ORDER BY id LIMIT 1",
                    (user_id, filename))


def get_backup(backup_id):
    with get_db() as conn:
        return _one(conn, "SELECT * FROM backups WHERE id=?", (backup_id,))


def backup_stats(user_id):
    with get_db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n, TOTAL(size) AS total FROM backups "  # TOTAL khong loi tran so nhu SUM
            "WHERE user_id=? AND status='completed'", (user_id,)).fetchone()
        last = _one(conn, "SELECT * FROM backups WHERE user_id=? AND status='completed' ORDER BY id DESC LIMIT 1", (user_id,))
    return {"total_backups": row["n"], "total_size": int(row["total"]), "last_backup": last}


# --- jobs

_JOB_COLS = {"status", "progress", "message", "completed_at", "backup_id", "started_at", "cancel_requested", "result",
             "agent_id", "claimed_by"}
ACTIVE = ("pending", "running")
FINISHED = ("completed", "failed", "cancelled")
LOST_CONTACT = "Mất liên lạc với máy đang chạy tác vụ"  # server tu danh dau (fail_stale_jobs), khong phai may bao
# Ham duoc goi khi co job moi. Server dung de danh thuc agent dang long-poll, nhan viec ngay.
job_listeners = []


def _same_active_job(conn, user_id, job_type, params, agent_id):
    """id cua job giong het (cung loai, may, tham so) dang cho hoac dang chay, khong co thi None.

    Loc theo may ngay trong SQL, de moi lan tao job khong phai doc va giai JSON hang nghin job dang cho cua may khac."""
    want = json.loads(json.dumps(params or {}, ensure_ascii=False))  # so o dang da luu (tuple thanh list...)
    for r in conn.execute("SELECT id, params FROM jobs WHERE user_id=? AND job_type=? AND agent_id IS ? "
                          "AND status IN ('pending','running')", (user_id, job_type, agent_id)):
        try:
            if (json.loads(r["params"] or "{}") or {}) == want:
                return r["id"]
        except ValueError:
            continue
    return None


def create_job(user_id, job_type, params=None, backup_id=None, agent_id=None, unique=False):
    """agent_id la may phai chay job nay, None thi may nao cua tai khoan nhan truoc cung duoc.

    unique=True: da co job giong het dang cho hoac dang chay thi khong tao, tra ve None. Kiem tra va tao nam trong cung
    mot giao dich ghi nen bam hai lan hay hai cua so cung gui cung chi ra mot job."""
    with get_db() as conn:
        if unique:
            conn.execute("BEGIN IMMEDIATE")
            if _same_active_job(conn, user_id, job_type, params, agent_id) is not None:
                return None
        cur = conn.execute(
            "INSERT INTO jobs (user_id, job_type, params, backup_id, created_at, updated_at, agent_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, job_type, json.dumps(params or {}, ensure_ascii=False), backup_id, now_iso(), now_iso(), agent_id))
        jid = cur.lastrowid
    for fn in list(job_listeners):
        try:
            fn(user_id, agent_id)
        except Exception:  # noqa: BLE001 - listener loi khong duoc chan viec tao job
            pass
    return jid


def claim_next_job(user_id, agent_id=None):
    """Lay job pending cu nhat cua user nay danh cho may `agent_id` (hoac khong chi dinh may), chuyen sang running va
    ghi lai may da nhan. Ca buoc nay la mot giao dich."""
    if agent_id is None:
        sql, args = ("SELECT * FROM jobs WHERE user_id=? AND status='pending' AND agent_id IS NULL "
                     "ORDER BY id LIMIT 1"), (user_id,)
    else:
        sql, args = ("SELECT * FROM jobs WHERE user_id=? AND status='pending' "
                     "AND (agent_id IS NULL OR agent_id=?) ORDER BY id LIMIT 1"), (user_id, agent_id)
    with get_db() as conn:
        # Doc truoc vi WAL doc khong khoa ai. Phan lon lan hoi la khong co viec, khoi phai gianh khoa ghi.
        if not conn.execute(sql, args).fetchone():
            return None
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(sql, args).fetchone()  # doc lai trong giao dich, may khac co the vua nhan mat
        if not row:
            return None
        t = now_iso()
        conn.execute("UPDATE jobs SET status='running', started_at=?, updated_at=?, claimed_by=? WHERE id=?",
                     (t, t, agent_id, row["id"]))
        job = dict(row)
        job.update(status="running", started_at=t, claimed_by=agent_id)
        return job


def requeue_lost_jobs(user_id, agent_id, held=()):
    """Job da giao cho may ma no chua tung bao gi (message con NULL, xem agent_api._agent_job) va cung khong nam trong
    `held`, danh sach viec may noi dang giu: cau tra loi da mat tren duong. Cho giao lai, rieng job da bi yeu cau huy
    thi huy luon. Tra ve id cac job do."""
    lost = "user_id=? AND status='running' AND claimed_by=? AND message IS NULL"
    if held:
        lost += f" AND id NOT IN ({','.join(str(int(i)) for i in held)})"
    with get_db() as conn:
        ids = [r["id"] for r in conn.execute(f"SELECT id FROM jobs WHERE {lost}", (user_id, agent_id))]
        if ids:
            t = now_iso()
            conn.execute(f"UPDATE jobs SET status='cancelled', message='Đã huỷ', completed_at=?, updated_at=? "
                         f"WHERE {lost} AND cancel_requested=1", (t, t, user_id, agent_id))
            conn.execute(f"UPDATE jobs SET status='pending', started_at=NULL, claimed_by=NULL, updated_at=? WHERE {lost}",
                         (t, user_id, agent_id))
        return ids


def report_job(job_id, status=None, completed=False, **fields):
    """May dang chay job bao tien do hoac ket qua. Doc va ghi trong cung mot giao dich, de tien do toi cham khi server
    ban khong ghi de len ket qua cuoi.

    Job da ket thuc chi con doi trang thai trong hai truong hop:
      - "xong" thanh "that bai": doi IP hay ap profile mang co the cat ket noi nen may bao xong truoc, sau do moi loi.
      - server tuong mat lien lac (LOST_CONTACT) nhung may van chay: tin may.
    Tra ve (job sau khi ghi, True neu job vua ket thuc o lan bao nay)."""
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        j = _one(conn, "SELECT * FROM jobs WHERE id=?", (job_id,))
        if not j:
            return None, False
        final, lost = status in FINISHED, j["status"] == "failed" and j["message"] == LOST_CONTACT
        if j["status"] in FINISHED and not (final or lost):
            return j, False
        upd = dict(fields, updated_at=now_iso())
        live = lost or j["status"] in ACTIVE
        if live:
            upd["status"] = status or "running"
            upd["completed_at"] = now_iso() if completed else None
        elif (j["status"], status) == ("completed", "failed"):
            upd["status"] = status
        conn.execute(f"UPDATE jobs SET {', '.join(f'{k}=?' for k in upd)} WHERE id=?", (*upd.values(), job_id))
        return dict(j, **upd), final and "status" in upd


def update_job(job_id, **kwargs):
    bad = set(kwargs) - _JOB_COLS
    if bad:
        raise ValueError(f"Cột không hợp lệ: {bad}")
    kwargs["updated_at"] = now_iso()
    with get_db() as conn:
        conn.execute(f"UPDATE jobs SET {', '.join(f'{k}=?' for k in kwargs)} WHERE id=?",
                     (*kwargs.values(), job_id))


def get_job(job_id):
    with get_db() as conn:
        return _one(conn, "SELECT * FROM jobs WHERE id=?", (job_id,))


def list_jobs(user_id, limit=20, agent_id=None, job_type=None):
    """agent_id: chi lay job giao cho hoac da chay tren may nay."""
    sql, args = "SELECT * FROM jobs WHERE user_id=?", [user_id]
    if agent_id is not None:
        sql += " AND (agent_id=? OR claimed_by=?)"
        args += [agent_id, agent_id]
    if job_type:
        sql += " AND job_type=?"
        args.append(job_type)
    with get_db() as conn:
        return [dict(r) for r in conn.execute(sql + " ORDER BY id DESC LIMIT ?", [*args, limit])]


def last_backup_outcomes(user_id, window=1000):
    """Lan sao luu gan nhat cua ca tai khoan va cua tung may co that bai khong, chi mot truy van cho moi may. Tra ve
    (that bai gan nhat cua tai khoan, {agent_id: that bai})."""
    with get_db() as conn:
        rows = conn.execute("SELECT status, agent_id, claimed_by FROM jobs WHERE user_id=? AND job_type='backup' "
                            "AND status IN ('completed','failed') ORDER BY id DESC LIMIT ?", (user_id, window)).fetchall()
    overall, per = None, {}
    for r in rows:
        failed = r["status"] == "failed"
        if overall is None:
            overall = failed
        for a in (r["claimed_by"], r["agent_id"]):
            if a is not None:
                per.setdefault(a, failed)
    return bool(overall), per


def active_job(user_id):
    with get_db() as conn:
        return _one(conn, "SELECT * FROM jobs WHERE user_id=? AND status IN ('pending','running') "
                          "ORDER BY status='running' DESC, id LIMIT 1", (user_id,))


def list_active_jobs(user_id):
    with get_db() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM jobs WHERE user_id=? AND status IN ('pending','running') ORDER BY id", (user_id,))]


def running_jobs(user_id):
    """{id may: cac job no dang chay, cu truoc}."""
    out = {}
    for j in list_active_jobs(user_id):
        if j["status"] == "running" and j.get("claimed_by"):
            out.setdefault(j["claimed_by"], []).append(j)
    return out


def fail_running_jobs(agent_id, message):
    """Agent khoi dong lai thi cac job 'running' cu cua chinh may do khong con ai xu ly, danh dau that bai; job nguoi
    dung da bam huy thi coi nhu huy xong. Khong dong toi job dang chay tren may khac cung tai khoan. Tra ve cac job vua
    dong."""
    out, t = [], now_iso()
    with get_db() as conn:
        for r in conn.execute("SELECT id, cancel_requested FROM jobs WHERE status='running' AND claimed_by=?",
                              (agent_id,)).fetchall():
            status, msg = ("cancelled", "Đã huỷ") if r["cancel_requested"] else ("failed", message)
            cur = conn.execute("UPDATE jobs SET status=?, message=?, completed_at=?, updated_at=? "
                               "WHERE id=? AND status='running'", (status, msg, t, t, r["id"]))
            if cur.rowcount:
                out.append(_one(conn, "SELECT * FROM jobs WHERE id=?", (r["id"],)))
    return out


def fail_stale_jobs(job_idle_seconds=900, agent_gone_seconds=120):
    """Job 'running' lau khong cap nhat va may chay no da mat lien lac thi danh dau that bai, khong de treo mai. Tra ve
    danh sach job vua doi."""
    now = datetime.now().astimezone()
    out = []
    with get_db() as conn:
        rows = conn.execute("SELECT j.*, a.last_seen AS agent_seen FROM jobs j LEFT JOIN agents a ON a.id = j.claimed_by "
                            "WHERE j.status='running'").fetchall()
        for r in rows:
            def age(v):
                try:
                    d = datetime.fromisoformat(str(v))
                    return (now - (d if d.tzinfo else d.astimezone())).total_seconds()
                except (TypeError, ValueError):
                    return float("inf")
            if age(r["updated_at"]) > job_idle_seconds and age(r["agent_seen"]) > agent_gone_seconds:
                cur = conn.execute("UPDATE jobs SET status='failed', message=?, completed_at=?, updated_at=? "
                                   "WHERE id=? AND status='running'", (LOST_CONTACT, now_iso(), now_iso(), r["id"]))
                if cur.rowcount:  # may co the vua kip bao xong sau lan doc o tren
                    out.append(r["id"])
    return out


def cancel_job(job_id):
    """Job dang cho thi huy ngay. Job dang chay thi danh dau de agent tu dung."""
    with get_db() as conn:
        job = _one(conn, "SELECT * FROM jobs WHERE id=?", (job_id,))
        if not job or job["status"] not in ACTIVE:
            return job
        # Chi huy han job con dang cho. May co the vua nhan no sau lan doc o tren, khi do danh dau de agent tu dung,
        # khong thi bao cao cua agent bi bo qua.
        cur = conn.execute("UPDATE jobs SET status='cancelled', message='Đã huỷ', completed_at=?, updated_at=? "
                           "WHERE id=? AND status='pending'", (now_iso(), now_iso(), job_id))
        if not cur.rowcount:
            conn.execute("UPDATE jobs SET cancel_requested=1, updated_at=? WHERE id=? AND status='running'",
                         (now_iso(), job_id))
        return _one(conn, "SELECT * FROM jobs WHERE id=?", (job_id,))


# --- agents

def hash_agent_key(key):
    return hashlib.sha256(str(key).encode("utf-8")).hexdigest()


class AgentConflict(ValueError):
    pass


def _enroll_in(conn, user_id, agent_uid, hostname, platform=None, version=None, ip=None, info=None, token_id=None):
    """Ghi ban ghi may khi dang ky, chay trong giao dich cua noi goi. Tra ve (agent_id, agent_key).

    Khoa chi tra ve mot lan, CSDL chi giu SHA-256. May dang bi khoa thi dang ky lai van bi khoa."""
    key = secrets.token_urlsafe(32)
    t = now_iso()
    info_s = json.dumps(info, ensure_ascii=False) if info is not None else None
    row = _one(conn, "SELECT * FROM agents WHERE agent_uid=?", (agent_uid,))
    if row and row["user_id"] != user_id:
        raise AgentConflict("Máy này đã đăng ký với tài khoản khác")
    if not row:
        # Ban ghi cua ban cu cung ten may, chua co agent_uid: nhan lai de giu lich su.
        row = _one(conn, "SELECT * FROM agents WHERE user_id=? AND hostname=? AND agent_uid IS NULL",
                   (user_id, hostname))
    if row:
        conn.execute("UPDATE agents SET agent_uid=?, key_hash=?, hostname=?, platform=COALESCE(?, platform), "
                     "version=COALESCE(?, version), ip=COALESCE(?, ip), enrolled_at=?, info=COALESCE(?, info), "
                     "last_seen=?, enroll_token_id=COALESCE(?, enroll_token_id) WHERE id=?",
                     (agent_uid, hash_agent_key(key), hostname, platform, version, ip, t, info_s, t, token_id,
                      row["id"]))
        return row["id"], key
    cur = conn.execute(
        "INSERT INTO agents (user_id, agent_uid, hostname, ip, version, platform, key_hash, enrolled_at, info, "
        "last_seen, enroll_token_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (user_id, agent_uid, hostname, ip, version, platform, hash_agent_key(key), t, info_s, t, token_id))
    return cur.lastrowid, key


# --- ma dang ky may tram
# May tram khong giu token tai khoan. Quan tri tao ma dang ky co han, dung mot hoac N lan; agent dang ky bang ma do,
# nhan khoa rieng cua may roi xoa ma khoi agent_config.txt. Go may la khoa het hieu luc va agent khong tu dang ky lai
# duoc, muon them lai phai co ma moi.

ENROLL_PREFIX = config.ENROLL_PREFIX
ENROLL_MAX_HOURS = 24 * 30
ENROLL_MAX_USES = 1000
ENROLL_KEEP = 200  # so ma gan nhat giu cho moi tai khoan, ke ca ma da dung hoac het han
ENROLL_MESSAGES = {
    "bad_code": "Mã đăng ký không đúng",
    "expired": "Mã đăng ký đã hết hạn - tạo mã mới ở app quản trị (Máy trạm > Thêm máy)",
    "used": "Mã đăng ký đã dùng hết lượt - tạo mã mới ở app quản trị (Máy trạm > Thêm máy)",
    "revoked": "Mã đăng ký đã bị thu hồi - tạo mã mới ở app quản trị (Máy trạm > Thêm máy)",
}


class EnrollRefused(ValueError):
    """Ma dang ky khong dung duoc. code la bad_code, expired, used hoac revoked."""

    def __init__(self, code):
        super().__init__(ENROLL_MESSAGES[code])
        self.code = code


def hash_enroll_code(code):
    return hashlib.sha256(str(code).encode("utf-8")).hexdigest()


def enroll_token_status(t, now=None):
    """Tra ve active, used, expired hoac revoked."""
    if t.get("revoked_at"):
        return "revoked"
    if t["uses"] >= t["max_uses"]:
        return "used"
    try:
        if datetime.fromisoformat(t["expires_at"]) <= (now or datetime.now().astimezone()):
            return "expired"
    except (TypeError, ValueError):
        return "expired"
    return "active"


def create_enroll_token(user_id, hours=24, max_uses=1, note=None, created_by=None):
    """Tao ma dang ky cho tai khoan `user_id`. Tra ve (ban ghi, ma). Ma chi tra ve mot lan, CSDL chi giu SHA-256."""
    hours = max(1, min(int(hours), ENROLL_MAX_HOURS))
    max_uses = max(1, min(int(max_uses), ENROLL_MAX_USES))
    code = ENROLL_PREFIX + secrets.token_urlsafe(24)
    now = datetime.now().astimezone()
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO enroll_tokens (user_id, token_hash, note, max_uses, created_by, created_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, hash_enroll_code(code), note, max_uses, created_by, now.isoformat(timespec="seconds"),
             (now + timedelta(hours=hours)).isoformat(timespec="seconds")))
        conn.execute("DELETE FROM enroll_tokens WHERE user_id=? AND id NOT IN "
                     "(SELECT id FROM enroll_tokens WHERE user_id=? ORDER BY id DESC LIMIT ?)",
                     (user_id, user_id, ENROLL_KEEP))
        return _one(conn, "SELECT * FROM enroll_tokens WHERE id=?", (cur.lastrowid,)), code


def get_enroll_token(token_id):
    with get_db() as conn:
        return _one(conn, "SELECT * FROM enroll_tokens WHERE id=?", (token_id,))


def list_enroll_tokens(user_id, limit=50):
    with get_db() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM enroll_tokens WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, limit))]


def revoke_enroll_token(token_id):
    with get_db() as conn:
        conn.execute("UPDATE enroll_tokens SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (now_iso(), token_id))


def enroll_with_code(code, agent_uid, hostname, platform=None, version=None, ip=None, info=None):
    """Dang ky may bang ma dang ky. Ma khong dung duoc thi nem EnrollRefused. Tra ve (agent_id, agent_key, ban ghi ma).

    Kiem tra ma, tru luot va ghi ban ghi may nam trong cung mot giao dich: nhieu may dung chung mot ma cung luc khong
    vuot so luot, dang ky loi (vd AgentConflict) thi khong mat luot."""
    code = str(code or "").strip()
    if not code.startswith(ENROLL_PREFIX):
        raise EnrollRefused("bad_code")
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        t = _one(conn, "SELECT * FROM enroll_tokens WHERE token_hash=?", (hash_enroll_code(code),))
        if not t:
            raise EnrollRefused("bad_code")
        status = enroll_token_status(t)
        if status != "active":
            raise EnrollRefused(status)
        aid, key = _enroll_in(conn, t["user_id"], agent_uid, hostname, platform, version, ip, info, token_id=t["id"])
        t["last_used_at"] = now_iso()
        conn.execute("UPDATE enroll_tokens SET uses=uses+1, last_used_at=? WHERE id=?", (t["last_used_at"], t["id"]))
        t["uses"] += 1
        return aid, key, t


def authenticate_agent(agent_uid, key):
    """Tra ve ban ghi agent neu dung khoa, sai thi None. So SHA-256 theo kieu thoi gian hang so."""
    if not agent_uid or not key:
        return None
    a = get_agent_by_uid(agent_uid)
    if not a or not a.get("key_hash"):
        hmac.compare_digest(hash_agent_key(key), "0" * 64)
        return None
    return a if hmac.compare_digest(a["key_hash"], hash_agent_key(key)) else None


def get_agent(agent_id):
    with get_db() as conn:
        return _with_slots(_one(conn, "SELECT * FROM agents WHERE id=?", (agent_id,)))


def get_agent_by_uid(agent_uid):
    with get_db() as conn:
        return _with_slots(_one(conn, "SELECT * FROM agents WHERE agent_uid=?", (agent_uid,)))


def _with_slots(a):
    """May chua chon thi chay theo so viec mac dinh."""
    return a and dict(a, max_jobs=a.get("max_jobs") or DEFAULT_MAX_JOBS)


def touch_agent_row(agent_id, ip=None, version=None, platform=None, info=None, current_job=..., seen_only=False):
    """Cap nhat lan cuoi thay may. seen_only: chi ghi last_seen va ip, de kenh dieu khien khong dong toi current_job."""
    with get_db() as conn:
        if seen_only:
            conn.execute("UPDATE agents SET last_seen=?, ip=COALESCE(?, ip) WHERE id=?", (now_iso(), ip, agent_id))
            return
        sets = ["last_seen=?", "ip=COALESCE(?, ip)", "version=COALESCE(?, version)", "platform=COALESCE(?, platform)",
                "info=COALESCE(?, info)"]
        args = [now_iso(), ip, version, platform, json.dumps(info, ensure_ascii=False) if info is not None else None]
        if current_job is not ...:
            sets.append("current_job=?")
            args.append(current_job)
        conn.execute(f"UPDATE agents SET {', '.join(sets)} WHERE id=?", (*args, agent_id))


def update_agent(agent_id, display_name=..., disabled=None, max_jobs=None):
    sets, args = [], []
    if display_name is not ...:
        sets.append("display_name=?")
        args.append((str(display_name).strip()[:80] or None) if display_name else None)
    if disabled is not None:
        sets.append("disabled=?")
        args.append(1 if disabled else 0)
    if max_jobs is not None:
        sets.append("max_jobs=?")
        args.append(max_jobs)
    if sets:
        with get_db() as conn:
            conn.execute(f"UPDATE agents SET {', '.join(sets)} WHERE id=?", (*args, agent_id))


def delete_agent(agent_id):
    """Go may khoi he thong: khoa cua may het hieu luc ngay, job dang cho bi huy, lich cua no bi tat. Agent muon dang ky
    lai phai co ma moi. Ban sao luu da co van giu, agent_id trong do chi con la so.

    Job may nay dang chay, ke ca job "may bat ky" no da nhan, cung ket thuc luon vi khoa da huy, may khong bao cao duoc
    nua. Neu khong, job nam "Dang chay" khoang 15 phut toi khi bi quet va chan lich."""
    with get_db() as conn:
        conn.execute("UPDATE jobs SET status='cancelled', message='Máy đã bị gỡ khỏi hệ thống', completed_at=?, "
                     "updated_at=? WHERE agent_id=? AND status='pending'", (now_iso(), now_iso(), agent_id))
        conn.execute("UPDATE jobs SET status='cancelled', message='Máy đã bị gỡ khỏi hệ thống khi đang chạy tác vụ', "
                     "completed_at=?, updated_at=? WHERE status='running' AND (claimed_by=? OR agent_id=?)",
                     (now_iso(), now_iso(), agent_id, agent_id))
        conn.execute("UPDATE schedules SET enabled=0 WHERE agent_id=?", (agent_id,))
        conn.execute("DELETE FROM agents WHERE id=?", (agent_id,))


def list_agents(user_id):
    with get_db() as conn:
        return [_with_slots(dict(r)) for r in conn.execute(
            "SELECT * FROM agents WHERE user_id=? ORDER BY last_seen DESC", (user_id,))]


def agent_label(a):
    return (a.get("display_name") or a.get("hostname") or "?") if a else None


# --- su kien / thong bao

EVENT_LEVELS = ("info", "ok", "warn", "err")
ACK_VALUES = ("binh_thuong", "su_co")


def add_event(kind, title, message="", level="info", user_id=None, data=None):
    """Ghi mot su kien (sao luu xong, that bai, bat thuong, RPO doi mau, khoi phuc thu...). user_id None la cua ca he
    thong."""
    if level not in EVENT_LEVELS:
        raise ValueError(f"level không hợp lệ: {level}")
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO events (user_id, level, kind, title, message, data, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, level, kind, str(title)[:200], str(message or "")[:2000],
             json.dumps(data, ensure_ascii=False) if data is not None else None, now_iso()))
        return _one(conn, "SELECT * FROM events WHERE id=?", (cur.lastrowid,))


def get_event(event_id):
    with get_db() as conn:
        return _one(conn, "SELECT * FROM events WHERE id=?", (event_id,))


def list_events(user_id=None, limit=50, only_open=False):
    """Su kien cua user va su kien toan he thong (user_id NULL). only_open: chi lay canh bao chua xac nhan."""
    sql = "SELECT * FROM events WHERE (user_id IS NULL OR user_id=?)"
    if only_open:
        sql += " AND level IN ('warn','err') AND ack IS NULL"
    sql += " ORDER BY id DESC LIMIT ?"
    with get_db() as conn:
        return [dict(r) for r in conn.execute(sql, (user_id, limit))]


def count_open_alerts(user_id=None):
    with get_db() as conn:
        return conn.execute("SELECT COUNT(*) FROM events WHERE (user_id IS NULL OR user_id=?) "
                            "AND level IN ('warn','err') AND ack IS NULL", (user_id,)).fetchone()[0]


def ack_event(event_id, verdict, by):
    """Quan tri bam 'Binh thuong' hoac 'Su co', trong app hay bang nut Telegram."""
    if verdict not in ACK_VALUES:
        raise ValueError(f"verdict không hợp lệ: {verdict}")
    with get_db() as conn:
        conn.execute("UPDATE events SET ack=?, ack_by=?, ack_at=? WHERE id=?", (verdict, str(by)[:80], now_iso(), event_id))
        return _one(conn, "SELECT * FROM events WHERE id=?", (event_id,))


def auto_ack_rpo(user_id):
    """RPO xanh tro lai thi tu dong dong cac canh bao RPO chua xac nhan cua user, ghi ro la do he thong dong."""
    with get_db() as conn:
        conn.execute("UPDATE events SET ack='binh_thuong', ack_by='tự hết (RPO xanh)', ack_at=? "
                     "WHERE kind='rpo' AND ack IS NULL AND level IN ('warn','err') AND (user_id=? OR user_id IS NULL)",
                     (now_iso(), user_id))


def set_event_telegram(event_id, message_id):
    with get_db() as conn:
        conn.execute("UPDATE events SET telegram_msg_id=? WHERE id=?", (message_id, event_id))


def get_setting(key, default=None):
    with get_db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key, value):
    with get_db() as conn:
        if value is None:
            conn.execute("DELETE FROM settings WHERE key=?", (key,))
        else:
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (key, str(value)))


def all_settings(prefix=""):
    with get_db() as conn:
        return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings WHERE key LIKE ?", (prefix + "%",))}
