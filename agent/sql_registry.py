"""SQL Server (.bak) va Windows Registry (.reg) cho ban sao luu toan bo.

Moi SQL Server duoc goi bang ten instance, "" la instance mac dinh. Trong ban sao luu, .bak cua instance mac dinh nam ngay
trong _sql/, cua instance co ten thi nam trong _sql/<ten>/."""
import logging
import os
import platform
import re

from shared import config
from agent.winexec import IS_WINDOWS, USER_HIVE, bare_arg, run_cmd, run_ps, safe_arg

log = logging.getLogger("agent.sql")
_DB_NAME = re.compile(r'[^\\/:*?"<>|\x00-\x1f]{1,128}\Z')  # cung la ten file .bak
# Lay ten duoi dang hex vi sqlcmd in chu co dau theo bang ma cua may, doc lai de sai
_LIST_DATABASES = ("SET NOCOUNT ON; SELECT CONVERT(varchar(512), CONVERT(varbinary(256), name), 2) + ' ' + state_desc "
                   "FROM sys.databases WHERE database_id > 4 AND source_database_id IS NULL")


def _reason(out):
    out = re.sub(r"(Msg \d+), Level \d+, State \d+, .*?Line \d+", r"\1:", " ".join(out.split()))  # chi giu so loi de tra cuu
    return out[-300:] or "Windows không cho biết lý do"


def _address(instance):
    return config.SQL_SERVER_INSTANCE or (f"localhost\\{instance}" if instance else "localhost")


def _sqlcmd(instance, query, timeout=60):
    """-C vi sqlcmd 18 khong nhan chung thu tu ky cua SQL Server, o day chi ket noi trong cung mot may. -x vi "$(" trong
    ten CSDL khong phai bien cua sqlcmd."""
    return run_cmd(f'sqlcmd -S {bare_arg(_address(instance))} -E -C -b -x -h -1 -W -w 65535 -Q "{query}"', timeout=timeout)


def _transfer(instance, verb, database, bak, options):
    """BACKUP hoac RESTORE mot CSDL. Tra ve ly do loi, None neu xong.

    SQL Server tu ghi va doc .bak bang tai khoan dich vu cua no, ma ban cai chi mo thu muc work cho SYSTEM va
    Administrators nen phai cap quyen truoc. Khong cap duoc thi chinh lenh BACKUP, RESTORE se noi ly do."""
    service = f"MSSQL${instance}" if instance else "MSSQLSERVER"
    run_cmd(f'icacls "{safe_arg(os.path.dirname(bak))}" /grant "NT SERVICE\\{safe_arg(service)}:(OI)(CI)M" /Q')
    name, path = database.replace("]", "]]"), safe_arg(bak).replace("'", "''")
    out, rc = _sqlcmd(instance, f"{verb} DATABASE [{name}] {'TO' if verb == 'BACKUP' else 'FROM'} DISK=N'{path}' "
                                f"WITH {options}, CHECKSUM, STATS=10", timeout=1800)
    log.log(logging.INFO if rc == 0 else logging.WARNING, "%s %s: %s", verb, database, "OK" if rc == 0 else _reason(out))
    return None if rc == 0 else _reason(out)


def sql_instances():
    """Tra ve ([ten instance dang chay], [{path, error}] cua instance dang dung)."""
    if config.SQL_SERVER_INSTANCE:
        return [config.SQL_SERVER_INSTANCE.partition("\\")[2]], []
    if not IS_WINDOWS:
        return [], []
    out, _ = run_ps("Get-Service -Name 'MSSQLSERVER','MSSQL$*' -ErrorAction SilentlyContinue | "
                    "ForEach-Object { \"$($_.Name) $($_.Status) $($_.StartType)\" }")
    running, stopped = [], []
    for service, status, start in re.findall(r"^(MSSQL\S+) (\w+) (\w*)", out, re.M):
        instance = service.partition("$")[2]
        if start == "Disabled" or instance.endswith("##WID"):  # da bo khong dung, hoac CSDL noi bo cua Windows
            continue
        if status == "Running":
            running.append(instance)
        else:
            stopped.append({"path": f"SQL Server {instance or 'localhost'}", "error": "dịch vụ đang dừng"})
    return running, stopped


def backup_instance(instance, out_dir):
    """Tra ve ([file .bak], [{path, error}] cua cac CSDL khong sao luu duoc)."""
    out, rc = _sqlcmd(instance, _LIST_DATABASES)
    if rc != 0:
        return [], [{"path": f"SQL Server {instance or _address(instance)}", "error": _reason(out)}]
    folder = os.path.join(out_dir, instance) if instance else out_dir
    os.makedirs(folder, exist_ok=True)
    files, failed = [], []
    for name, state in re.findall(r"^((?:[0-9A-F]{4})+) (\w+)", out, re.M):
        database = bytes.fromhex(name).decode("utf-16-le", "replace")
        bak = os.path.join(folder, database + ".bak")
        if not _DB_NAME.match(database):
            why = "tên có ký tự không đặt được cho file"
        elif state != "ONLINE":
            why = f"đang {state}"
        else:
            # COPY_ONLY: khong thi ban Diff ke tiep cua cong ty phai dua vao file nay moi khoi phuc duoc
            why = _transfer(instance, "BACKUP", database, bak, "INIT, COPY_ONLY")
        if why:
            failed.append({"path": f"CSDL {database_label(instance, database)}", "error": why})
        else:
            files.append(bak)
    return files, failed


def saved_databases(sql_dir):
    """[(instance, CSDL, file .bak)] trong thu muc _sql cua mot ban sao luu."""
    return [("" if folder == sql_dir else os.path.basename(folder), name[:-4], os.path.join(folder, name))
            for folder, _, names in os.walk(sql_dir) for name in sorted(names) if name.endswith(".bak")]


def restore_sql_database(instance, database, bak):
    """Tra ve ly do loi, None neu xong."""
    return _transfer(instance, "RESTORE", database, bak, "REPLACE")


def database_label(instance, database):
    return f"{instance}\\{database}" if instance else database


def windows_id():
    """Ma cua Windows dang chay (doi khi cai lai) kem so ban dung (doi khi len phien ban moi)."""
    if not IS_WINDOWS:
        return None
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                        winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        return f"{winreg.QueryValueEx(key, 'MachineGuid')[0]} {platform.version()}"


def same_windows(metadata, state):
    """Ban sao luu co phai cua chinh Windows dang chay khong. Khoa Services giu cau hinh driver: nhap cua may khac vao thi
    Windows co the khong khoi dong duoc nua. Ban sao luu cu khong ghi ma Windows nen so ten may va phien ban."""
    if metadata.get("windows"):
        return metadata["windows"] == windows_id()
    return (state.get("hostname"), state.get("platform")) == (platform.node(), platform.platform())


MACHINE_KEYS = (r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\Run",
                r"HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services",
                r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion")
USER_KEYS = ("SOFTWARE", "Control Panel")


def backup_registry(out_dir):
    """Tra ve ([file .reg], [{path, error}] cua cac khoa khong xuat duoc)."""
    if not IS_WINDOWS:
        return [], []
    os.makedirs(out_dir, exist_ok=True)
    files, failed = [], []
    hive = run_ps(USER_HIVE + "$hive")[0].strip()
    if not hive:
        failed.append({"path": "Registry của người dùng", "error": "không có ai đang đăng nhập"})
    keys = [*MACHINE_KEYS, *(f"{hive}\\{k}" for k in USER_KEYS if hive)]
    for i, key in enumerate(keys):
        path = os.path.join(out_dir, f"reg_{i:02d}_{re.sub(r'[^A-Za-z0-9]+', '_', key)[:50]}.reg")
        out, rc = run_cmd(f'reg export "{key}" "{path}" /y', timeout=120)
        if rc == 0 and os.path.exists(path):
            files.append(path)
        else:
            log.warning("Xuất %s thất bại: %s", key, _reason(out))
            failed.append({"path": f"Registry {key}", "error": _reason(out)})
    log.info("Registry: %d/%d khoá", len(files), len(keys))
    return files, failed


def restore_registry(reg_dir):
    """Tra ve danh sach loi. Khoa Services co muc Windows dang giu nen thuong khong nhap duoc het."""
    failed = []
    for name in sorted(f for f in os.listdir(reg_dir) if f.endswith(".reg")):
        out, rc = run_cmd(f'reg import "{safe_arg(os.path.join(reg_dir, name))}"', timeout=120)
        log.log(logging.INFO if rc == 0 else logging.WARNING, "Import %s: %s", name, "OK" if rc == 0 else _reason(out))
        if rc != 0:
            failed.append(f"Registry {name} chưa nhập hết ({_reason(out)})")
    return failed
