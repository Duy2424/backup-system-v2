"""
Do ban .bkup (agent.backup_logic) tren bo du lieu mau, ghi ket qua vao bench/results/v1.csv.

Tu bat server rieng (bench/v1_server.py) tren 127.0.0.1. Chay 3 lan: full, roi 2 lan sau khi sua --mutate% file.
Mac dinh bo qua chup cau hinh he thong; them --with-system-state neu muon do ca phan do.

  python bench/bench_v1.py
  python bench/bench_v1.py --size 50MB --runs 2
  python bench/bench_v1.py --server-url http://100.x.y.z:5000 --enroll-code <dk_... tao o app: May tram > Them may>
"""
import argparse
import base64
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(REPO))

from bench import make_dataset  # noqa: E402
from bench.common import (RESULTS_DIR, append_rows, dir_size, fmt_bytes, hostname,  # noqa: E402
                          now_iso, print_table, process_read_bytes, setup_console)


def _git():
    return shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"


def _source_dir(ref):
    """Thu muc ma nguon can do: repo hien tai, hoac git worktree cua `ref` (vd tag v1-goc)."""
    if not ref:
        return REPO
    dest = REPO / "bench" / "work" / f"ref-{re.sub(r'[^A-Za-z0-9_.-]', '_', ref)}"
    if not (dest / "agent").exists():
        subprocess.run([_git(), "worktree", "add", "--detach", str(dest), ref], cwd=str(REPO), check=True)
    return dest


def _import_v1(work, src):
    """Nap module backup cua `src` va chuyen thu muc tam vao `work`. Ho tro ca cau truc cu lan moi."""
    if (src / "shared" / "__init__.py").exists():  # ban toi uu (package)
        if str(src) not in sys.path:
            sys.path.insert(0, str(src))
        from shared import config
        from agent import backup_logic
        config.BACKUP_TEMP_DIR = str(work / "v1_tmp")
        config.RESTORE_TEMP_DIR = str(work / "v1_restore")
    else:  # ban goc (sys.path tung thu muc)
        for sub in ("shared", "agent"):
            sys.path.insert(0, str(src / sub))
        import config
        import backup_logic
        config.BACKUP_TEMP_DIR = str(work / "v1_tmp")
        config.SNAPSHOTS_DIR = str(work / "v1_snap")
        os.makedirs(config.SNAPSHOTS_DIR, exist_ok=True)
    os.makedirs(config.BACKUP_TEMP_DIR, exist_ok=True)
    return config, backup_logic


def _start_local_server(work, src):
    log = open(work / "v1_server.log", "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(REPO / "bench" / "v1_server.py"), "--workdir", str(work),
                             "--src", str(src)],
                            stdout=subprocess.PIPE, stderr=log, text=True, cwd=str(REPO))
    line = proc.stdout.readline()
    if not line:
        proc.wait(5)
        log.close()
        raise RuntimeError("Khong bat duoc server v1:\n" + (work / "v1_server.log").read_text(encoding="utf-8"))
    return proc, json.loads(line)


def _enroll_bench(url, code):
    """Dang ky 1 may 'bench' bang ma dang ky -> header khoa rieng cua may (server khong nhan token tai khoan nua)."""
    import uuid

    import requests
    uid = str(uuid.uuid4())
    r = requests.post(url + "/api/agents/enroll", headers={"X-Enroll-Token": code}, timeout=30,
                      json={"agent_uid": uid, "hostname": f"BENCH-{hostname()}", "version": "bench"})
    if r.status_code != 201:
        raise SystemExit(f"Dang ky may bench that bai ({r.status_code}): {r.text[:300]}")
    return {"X-Agent-Id": uid, "X-Agent-Key": r.json()["agent_key"]}


def _sum_request_bytes(log_path, offset):
    total = 0
    if not log_path.exists():
        return 0, offset
    with open(log_path, "rb") as f:
        f.seek(offset)
        for line in f:
            total += json.loads(line).get("content_length", 0)
        offset = f.tell()
    return total, offset


def main(argv=None):
    setup_console()
    ap = argparse.ArgumentParser(description="Do toc do backup v1 tren bo du lieu mau.")
    ap.add_argument("--size", default=make_dataset.SIZE_DEFAULT)
    ap.add_argument("--seed", type=int, default=make_dataset.SEED_DEFAULT)
    ap.add_argument("--mutate", type=float, default=5.0, help="%% thay doi giua cac lan (mac dinh 5)")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--workdir", default=str(REPO / "bench" / "work"))
    ap.add_argument("--csv", default=str(RESULTS_DIR / "v1.csv"))
    ap.add_argument("--server-url", help="dung server v1 co san thay vi tu bat (vd http://100.x.y.z:5000)")
    ap.add_argument("--enroll-code", help="ma dang ky may (dk_..., app quan tri: May tram > Them may) tren server do "
                                          "- bat buoc khi co --server-url")
    ap.add_argument("--token", help="chi khi do ma nguon cu (--ref) voi server ban cu: X-Auth-Token cua user")
    ap.add_argument("--with-system-state", action="store_true", help="do ca buoc chup system state cua v1")
    ap.add_argument("--ref", help="do ma nguon cua git ref khac (vd v1-goc = ban do an co so goc)")
    ap.add_argument("--label", help="ten phien ban ghi vao CSV (mac dinh v1-goc / v1-toiuu)")
    ap.add_argument("--keep", action="store_true", help="giu lai du lieu + kho sau khi do")
    args = ap.parse_args(argv)
    if args.server_url and not (args.enroll_code or args.token):
        ap.error("--server-url can --enroll-code (hoac --token khi do ma nguon cu bang --ref)")
    label = args.label or ("v1-goc" if args.ref == "v1-goc" else args.ref or "v1-toiuu")
    src = _source_dir(args.ref)

    work = Path(args.workdir).resolve() / f"{label}-{datetime.now():%Y%m%d-%H%M%S}"
    data = work / "du_lieu"
    work.mkdir(parents=True)
    print(f"[bench {label}] ma nguon: {src}")
    print(f"[bench {label}] thu muc lam viec: {work}")
    print(f"[bench {label}] sinh du lieu {args.size} seed={args.seed} ...", flush=True)
    ds = make_dataset.generate(data, args.size, args.seed)
    print(f"[bench {label}] {ds['so_file']} file, {fmt_bytes(ds['tong_byte'])}, digest {ds['digest'][:16]}")

    config, backup_logic = _import_v1(work, src)
    if not args.with_system_state:
        backup_logic.system_state.capture_system_state = lambda *a, **k: {
            "platform": platform.platform(), "hostname": hostname()}

    proc = None
    if args.server_url:
        config.SERVER_URL = args.server_url.rstrip("/")
        user = {"id": 0, "username": "bench", "token": args.token,
                "encryption_key": base64.urlsafe_b64encode(os.urandom(32)).decode()}
        if args.enroll_code:
            user["_auth_headers"] = _enroll_bench(config.SERVER_URL, args.enroll_code)
        req_log, kho_dir, che_do = None, None, f"server={config.SERVER_URL}"
    else:
        proc, user = _start_local_server(work, src)
        user["_auth_headers"] = user.get("agent_headers")  # ma nguon hien tai: gui .bkup bang khoa rieng cua may
        config.SERVER_URL = f"http://127.0.0.1:{user['port']}"
        req_log, kho_dir, che_do = work / "v1_requests.jsonl", work / "v1_kho", "server=local"
    print(f"[bench {label}] server v1: {config.SERVER_URL}")

    rows, log_off, kho_cong_don = [], 0, 0
    try:
        for i in range(1, args.runs + 1):
            if i == 1:
                mo_ta = "full"
            else:
                st = make_dataset.mutate(data, args.mutate, args.seed, round_no=i - 1)
                mo_ta = f"mutate {args.mutate:g}% vong {i - 1}"
                print(f"[bench {label}] {mo_ta}: {st}")
            files = make_dataset.iter_files(data)
            expected, data_bytes = len(files), sum(p.stat().st_size for _, p in files)

            if req_log is not None:
                _, log_off = _sum_request_bytes(req_log, log_off)
            start = now_iso()
            r0 = process_read_bytes()
            t0 = time.perf_counter()
            result = backup_logic.perform_backup(user, paths=[str(data)], components=["files"])
            secs = time.perf_counter() - t0
            r1 = process_read_bytes()

            so_file = result["snapshot_summary"]["total_files"]
            if so_file != expected:
                raise SystemExit(f"v1 chi backup {so_file}/{expected} file (bo loc exclude cua v1 "
                                 f"loai nham?) -> so do khong hop le, dung lai.")
            if req_log is not None:
                time.sleep(0.2)
                byte_gui, log_off = _sum_request_bytes(req_log, log_off)
                kho = dir_size(kho_dir)
            else:
                byte_gui = result["size"]
                kho_cong_don += result["size"]
                kho = kho_cong_don
            rows.append({
                "thoi_gian": start, "phien_ban": label, "lan_chay": i, "giay": f"{secs:.3f}",
                "byte_doc": "" if r0 is None else r1 - r0, "byte_gui": byte_gui,
                "dung_luong_kho": kho, "may": hostname(), "kich_thuoc_du_lieu": data_bytes,
                "so_file": so_file, "mo_ta": mo_ta,
                "ghi_chu": (f"seed={args.seed} size={args.size} digest0={ds['digest'][:12]} {che_do} "
                            f"system_state={'co' if args.with_system_state else 'bo_qua'} "
                            f"ref={args.ref or 'HEAD'} bkup={result['filename']}"),
            })
            print(f"[bench {label}] lan {i} xong: {secs:.2f}s, gui {fmt_bytes(byte_gui)}, kho {fmt_bytes(kho)}",
                  flush=True)
    finally:
        if proc is not None:
            proc.terminate()
            proc.wait(10)

    append_rows(args.csv, rows)
    print()
    print_table(rows)
    print(f"\n[bench {label}] da ghi {len(rows)} dong vao {args.csv}")
    if args.keep:
        print(f"[bench {label}] giu lai {work}")
    else:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
