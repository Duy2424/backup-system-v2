"""Gop y cua thay: sao luu file kieu sao chep, profile mang (them/xoa/ap), router Windows, router MikroTik qua SSH."""
import base64
import os
import sys
import time

import pytest
import requests

from shared import config, database

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deploy", "demo"))


def write(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


def login(env, username="admin", password="admin-pass-123"):
    s = requests.Session()
    r = s.post(f"{env.url}/api/ui/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    s.headers["X-CSRF-Token"] = r.json()["csrf"]
    return s


# ===================================================================== file_copy

def test_sao_chep_folder_van_la_folder_file_van_la_file(tmp_path):
    from agent import file_copy
    src = tmp_path / "TaiLieu"
    write(src / "a.txt", "A")
    write(src / "con" / "b.docx", b"B" * 1000)
    one = tmp_path / "baocao.xlsx"
    write(one, "X")
    dest = tmp_path / "Backup"
    r = file_copy.copy_to_destination([str(src), str(one)], str(dest), "replace")
    assert (dest / "TaiLieu" / "con" / "b.docx").read_bytes() == b"B" * 1000
    assert (dest / "baocao.xlsx").read_text() == "X"
    assert r["files"] == 3 and not any(it["replaced"] for it in r["items"])

    # lan 2, che do thay the: ban cu bi thay, file thua trong ban cu cung mat (thay ca thu muc)
    write(dest / "TaiLieu" / "cu_thua.txt", "old")
    write(src / "a.txt", "A2")
    r = file_copy.copy_to_destination([str(src), str(one)], str(dest), "replace")
    assert (dest / "TaiLieu" / "a.txt").read_text() == "A2"
    assert not (dest / "TaiLieu" / "cu_thua.txt").exists()
    assert all(it["replaced"] for it in r["items"])
    assert not [n for n in os.listdir(dest) if ".bks-" in n]          # khong de lai file tam

    # che do ban moi: giu ban cu, them ngay gio vao ten, giu duoi file
    r = file_copy.copy_to_destination([str(src), str(one)], str(dest), "new")
    names = sorted(os.listdir(dest))
    assert "TaiLieu" in names and "baocao.xlsx" in names
    assert any(n.startswith("TaiLieu_") and os.path.isdir(dest / n) for n in names)
    assert any(n.startswith("baocao_") and n.endswith(".xlsx") for n in names)


def test_sao_chep_dung_ten_file_chi_dinh_va_chan_dich_trong_nguon(tmp_path):
    from agent import file_copy
    one = tmp_path / "baocao.docx"
    write(one, "noi dung")
    target = tmp_path / "bk" / "baocao_ban_sao.docx"
    file_copy.copy_to_destination([str(one)], str(target), "replace")
    assert target.read_text() == "noi dung"
    src = tmp_path / "Data"
    write(src / "x.txt", "x")
    with pytest.raises(file_copy.CopyError):
        file_copy.copy_to_destination([str(src)], str(src / "backup"), "replace")
    with pytest.raises(file_copy.CopyError):
        file_copy.copy_to_destination([str(src)], str(tmp_path), "replace")        # dich trung chinh nguon


def test_huy_giua_chung_ban_cu_con_nguyen(tmp_path):
    from agent import file_copy
    src = tmp_path / "Data"
    for i in range(5):
        write(src / f"f{i}.bin", os.urandom(2 * 1024 * 1024))
    dest = tmp_path / "Backup"
    write(dest / "Data" / "cu.txt", "ban cu")

    class Huy(Exception):
        pass

    def cb(pct, msg):
        if pct > 40:
            raise Huy()
    with pytest.raises(Huy):
        file_copy.copy_to_destination([str(src)], str(dest), "replace", progress_cb=cb)
    assert (dest / "Data" / "cu.txt").read_text() == "ban cu"
    assert os.listdir(dest) == ["Data"]


def test_khoi_phuc_tu_ban_sao(tmp_path):
    from agent import file_copy
    src = tmp_path / "Data"
    write(src / "a.txt", "A")
    write(src / "b.txt", "B")
    r = file_copy.copy_to_destination([str(src)], str(tmp_path / "Backup"), "replace")
    time.sleep(0.05)
    write(src / "a.txt", "bi sua nhieu hon")
    os.remove(src / "b.txt")
    write(src / "moi.txt", "tao sau")
    s = file_copy.restore_copies(r["items"], dry_run=True, delete_extra=True)
    assert (s["to_add"], s["to_overwrite"], s["to_delete"]) == (1, 1, 1)
    file_copy.restore_copies(r["items"], delete_extra=False)
    assert (src / "a.txt").read_text() == "A" and (src / "b.txt").read_text() == "B" and (src / "moi.txt").exists()
    other = tmp_path / "Khac"
    file_copy.restore_copies(r["items"], target_dir=str(other))
    assert (other / "Data" / "a.txt").read_text() == "A"


# ===================================================================== web + agent

def test_web_sao_luu_kieu_sao_chep_va_khoi_phuc(env, tmp_path):
    import agent.agent as A
    s = login(env)
    src = tmp_path / "Data"
    write(src / "hop dong.docx", b"D" * 5000)
    dest = tmp_path / "Backup"
    r = s.post(f"{env.url}/api/ui/backups", json={"components": ["files"], "paths": [str(src)]})
    assert r.status_code == 400 and r.json()["error"] == "no_dest"
    r = s.post(f"{env.url}/api/ui/backups", json={"components": ["files"], "paths": [str(src)], "dest": "Backup"})
    assert r.status_code == 400 and r.json()["error"] == "bad_dest"
    r = s.post(f"{env.url}/api/ui/backups", json={"components": ["files"], "paths": [str(src)], "dest": str(dest),
                                                    "copy_mode": "new"})
    assert r.status_code == 201, r.text
    api = A.ServerApi(config.SERVER_URL, env.admin["token"])
    A.run_job(api, api.poll())
    job = database.get_job(r.json()["job"]["id"])
    assert job["status"] == "completed", job["message"]
    assert (dest / "Data" / "hop dong.docx").exists()
    b = s.get(f"{env.url}/api/ui/backups").json()["backups"][0]
    assert b["kind"] == "copy" and b["copy"]["dest"] == str(dest) and b["files"] == 1

    os.remove(src / "hop dong.docx")
    r = s.post(f"{env.url}/api/ui/backups/{b['id']}/restore", json={"dry_run": False, "restore_system": False})
    assert r.status_code == 201, r.text
    A.run_job(api, api.poll())
    rj = database.get_job(r.json()["job"]["id"])
    assert rj["status"] == "completed", rj["message"]
    assert (src / "hop dong.docx").read_bytes() == b"D" * 5000


def test_profile_mang_them_xoa_chup_ap(env, monkeypatch):
    import agent.agent as A
    from agent import system_state, winexec
    s = login(env)
    api = A.ServerApi(config.SERVER_URL, env.admin["token"])

    # nhap tay: kiem tra du lieu
    bad = s.post(f"{env.url}/api/ui/net/profiles", json={"mode": "manual", "name": "Lab",
                                                          "adapters": [{"name": "Ethernet0", "ip": "999.1.1.1"}]})
    assert bad.status_code == 400 and "IP" in bad.json()["message"]
    r = s.post(f"{env.url}/api/ui/net/profiles", json={
        "mode": "manual", "name": "Lab", "description": "phòng lab",
        "adapters": [{"name": "Ethernet0", "ip": "192.168.10.20", "mask": "255.255.255.0", "gateway": "192.168.10.1",
                      "dns": ["8.8.8.8"]}],
        "routes": [{"destination": "10.10.0.0", "mask": "255.255.0.0", "gateway": "192.168.10.254"}]})
    assert r.status_code == 201, r.text
    lab = r.json()["profile"]
    assert lab["components"] == ["ipv4", "route"] and lab["summary"]["adapters"][0]["prefix"] == 24
    assert s.post(f"{env.url}/api/ui/net/profiles", json={"mode": "manual", "name": "lab",
                                                          "adapters": [{"name": "E", "dhcp": True}]}).status_code == 409

    # chup tu agent
    fake = {"platform": "t", "hostname": "may1", "components": ["ipv4", "router"],
            "adapters": [{"name": "Ethernet0", "mac": "00-11", "ipv4": {"ip": "10.0.0.5", "prefix": 24, "dhcp": False,
                                                                       "subnet_mask": "255.255.255.0", "gateway": "10.0.0.1", "dns": []}}],
            "router": {"forwarding": [{"alias": "Ethernet0", "family": "ipv4", "forwarding": "Enabled"}],
                       "ip_enable_router": 1, "nat": [], "nat_static": [], "arp_static": [], "routes": [],
                       "route_print": "x" * 10000},
            "wifi": [{"name": "nha", "xml": "<WLANProfile>secret</WLANProfile>"}]}
    monkeypatch.setattr(system_state, "capture_system_state", lambda comps=None: dict(fake))
    r = s.post(f"{env.url}/api/ui/net/profiles", json={"mode": "capture", "name": "Văn phòng",
                                                        "components": ["ipv4", "router"]})
    assert r.status_code == 201, r.text
    A.run_job(api, api.poll())
    j = database.get_job(r.json()["job"]["id"])
    assert j["status"] == "completed", j["message"]
    profs = s.get(f"{env.url}/api/ui/net/profiles").json()["profiles"]
    assert sorted(p["name"] for p in profs) == ["Lab", "Văn phòng"]
    vp = next(p for p in profs if p["name"] == "Văn phòng")
    full = s.get(f"{env.url}/api/ui/net/profiles/{vp['id']}").json()["profile"]
    assert "wifi" not in full["state"] and "route_print" not in full["state"]["router"]     # khong luu mat khau Wi-Fi
    assert full["host"] and vp["summary"]["forwarding_on"] == 1

    # ap (chay thu): may hien tai khac -> ke hoach co doi IP + bat forwarding, khong chay lenh nao
    current = {"components": [], "adapters": [{"name": "Ethernet 2", "mac": "00-11", "ipv4": {"ip": "10.0.0.9", "prefix": 24,
               "dhcp": False, "subnet_mask": "255.255.255.0", "gateway": "10.0.0.1", "dns": []}}],
               "router": {"forwarding": [{"alias": "Ethernet 2", "family": "ipv4", "forwarding": "Disabled"}],
                          "ip_enable_router": 0}}
    monkeypatch.setattr(system_state, "capture_system_state", lambda comps=None: current)
    ran = []
    monkeypatch.setattr(winexec, "IS_WINDOWS", False)
    r = s.post(f"{env.url}/api/ui/net/profiles/{vp['id']}/apply", json={"dry_run": True, "map": {"Ethernet0": "Ethernet 2"}})
    assert r.status_code == 201, r.text
    A.run_job(api, api.poll())
    j = s.get(f"{env.url}/api/ui/jobs/{r.json()['job']['id']}").json()["job"]
    assert j["status"] == "completed", j["message"]
    assert "10.0.0.9 -> 10.0.0.5" in j["result"]
    assert 'netsh interface ipv4 set interface "Ethernet 2" forwarding=enabled' in j["result"]
    assert "IPEnableRouter" in j["result"] and not ran

    # xoa profile du
    assert s.delete(f"{env.url}/api/ui/net/profiles/{lab['id']}").status_code == 200
    assert [p["name"] for p in s.get(f"{env.url}/api/ui/net/profiles").json()["profiles"]] == ["Văn phòng"]


def test_router_windows_ke_hoach_va_so_sanh():
    from agent import netplan, router_win
    b = {"components": ["router", "proxy"],
         "router": {"forwarding": [{"alias": "LAN", "family": "ipv4", "forwarding": "Enabled"}], "ip_enable_router": 1,
                    "nat": [{"name": "NATLab", "internal_prefix": "192.168.50.0/24"}],
                    "nat_static": [{"nat": "NATLab", "protocol": "TCP", "external_ip": "0.0.0.0", "external_port": 8080,
                                    "internal_ip": "192.168.50.10", "internal_port": 80}],
                    "arp_static": [{"alias": "LAN", "ip": "192.168.50.1", "mac": "AA-BB-CC-DD-EE-FF"}],
                    "routes": [{"family": "ipv6", "prefix": "fd00:1::/64", "next_hop": "fd00::1", "metric": 5, "alias": "LAN"}]},
         "proxy": {"winhttp": {"direct": False, "server": "proxy.lab:3128", "bypass": "<local>"},
                   "user": {"enable": 1, "server": "proxy.lab:3128", "override": "<local>", "autoconfig": ""}}}
    c = {"router": {"forwarding": [{"alias": "LAN", "family": "ipv4", "forwarding": "Disabled"}], "ip_enable_router": 0},
         "proxy": {"winhttp": {"direct": True, "server": "", "bypass": ""}, "user": {"enable": 0}}}
    steps, warnings = netplan.build_plan(b, c, only=["router", "proxy"])
    cmds = "\n".join(x for st in steps for x in st.commands)
    assert 'forwarding=enabled' in cmds and "IPEnableRouter /t REG_DWORD /d 1" in cmds
    assert "New-NetNat -Name 'NATLab' -InternalIPInterfaceAddressPrefix '192.168.50.0/24'" in cmds
    assert "Add-NetNatStaticMapping" in cmds and "-ExternalPort 8080" in cmds
    assert 'add neighbors "LAN" 192.168.50.1 AA-BB-CC-DD-EE-FF' in cmds
    assert 'netsh interface ipv6 add route fd00:1::/64 "LAN" fd00::1 metric=5 store=persistent' in cmds
    assert "ProxyOverride -Value '<local>'" in cmds              # ky tu < > di qua PowerShell, khong qua cmd
    diffs = router_win.compare(b, c)
    assert any("Forwarding" in d for d in diffs) and any("NAT" in d for d in diffs)
    assert router_win.parse_winhttp("Current WinHTTP proxy settings:\n\n    Proxy Server(s) :  p:8080\n    Bypass List     :  (none)\n") \
        == {"direct": False, "server": "p:8080", "bypass": ""}
    # gia tri doc hai trong ban sao luu bi chan
    bad = {"router": {"arp_static": [{"alias": 'LAN" & calc', "ip": "1.1.1.1", "mac": "AA-BB-CC-DD-EE-FF"}]}}
    steps, _ = netplan.build_plan(bad, {"router": {}}, only=["router"])
    assert not any("calc" in x for st in steps for x in st.commands)


def test_router_mikrotik_qua_web_va_agent(env, monkeypatch):
    import agent.agent as A
    from mikrotik_gia_lap import FakeMikroTikServer
    s = login(env)
    api = A.ServerApi(config.SERVER_URL, env.admin["token"])
    with FakeMikroTikServer() as fake:
        r = s.post(f"{env.url}/api/ui/net/routers", json={"name": "R1", "host": "127.0.0.1", "port": fake.port,
                                                           "username": "admin", "password": "admin123"})
        assert r.status_code == 201, r.text
        rid = r.json()["router"]["id"]
        with database.get_db() as conn:
            sealed = conn.execute("SELECT password_sealed FROM routers WHERE id=?", (rid,)).fetchone()["password_sealed"]
        assert sealed.startswith("v1:") and "admin123" not in sealed    # mat khau luu dang ma hoa
        listed = str(s.get(f"{env.url}/api/ui/net/routers").json())
        assert "admin123" not in listed and "v1:" not in listed         # khong bao gio tra mat khau ve web

        # kiem tra ket noi -> ghi nhan khoa SSH
        r = s.post(f"{env.url}/api/ui/net/routers/{rid}/test")
        A.run_job(api, api.poll())
        j = database.get_job(r.json()["job"]["id"])
        assert j["status"] == "completed" and "R1-HUTECH" in j["message"], j["message"]
        assert "admin123" not in (j["params"] or "")                     # mat khau khong nam trong bang jobs
        ro = s.get(f"{env.url}/api/ui/net/routers").json()["routers"][0]
        assert ro["host_key"].startswith("SHA256:") and ro["info"]["version"].startswith("7.")

        # sao luu 2 lan, lan 2 sau khi doi cau hinh -> so sanh thay dong khac
        for _ in range(2):
            r = s.post(f"{env.url}/api/ui/net/routers/{rid}/backup", json={"binary": True})
            A.run_job(api, api.poll())
            j = database.get_job(r.json()["job"]["id"])
            assert j["status"] == "completed", j["message"]
            fake.router.config += "\n/ip dns\nset servers=1.1.1.1"
        bks = s.get(f"{env.url}/api/ui/net/routers/{rid}/backups").json()["backups"]
        assert len(bks) == 2 and all(b["has_binary"] and b["rsc_size"] > 0 for b in bks)
        d = s.get(f"{env.url}/api/ui/net/router-backups/{bks[0]['id']}/diff").json()
        assert d["added"] == 2 and "+set servers=1.1.1.1" in d["diff"] and "by RouterOS" not in d["diff"]
        txt = s.get(f"{env.url}/api/ui/net/router-backups/{bks[1]['id']}/rsc").json()["text"]
        assert "add address=192.168.88.1/24" in txt and "password=Bk@2026" in txt
        dl = s.get(f"{env.url}/api/ui/net/router-backups/{bks[1]['id']}/download/backup")
        assert dl.status_code == 200 and dl.content.startswith(b"MTBKDEMO")

        # khoi phuc ban nhi phan cu (truoc khi them DNS)
        fake.router.config = "/system identity\nset name=BI-HONG"
        fake.router.identity = "BI-HONG"
        r = s.post(f"{env.url}/api/ui/net/router-backups/{bks[1]['id']}/restore", json={"mode": "binary"})
        assert r.status_code == 201, r.text
        A.run_job(api, api.poll())
        j = database.get_job(r.json()["job"]["id"])
        assert j["status"] == "completed", j["message"]
        assert fake.router.identity == "R1-HUTECH" and fake.router.reboots == 1 and "1.1.1.1" not in fake.router.config

        # nhap script .rsc
        r = s.post(f"{env.url}/api/ui/net/router-backups/{bks[0]['id']}/restore", json={"mode": "import"})
        A.run_job(api, api.poll())
        j = s.get(f"{env.url}/api/ui/jobs/{r.json()['job']['id']}").json()["job"]
        assert j["status"] == "completed" and "successfully" in j["result"], j
        assert "1.1.1.1" in fake.router.config

        # sai mat khau -> job that bai voi thong bao ro rang
        s.patch(f"{env.url}/api/ui/net/routers/{rid}", json={"name": "R1", "host": "127.0.0.1", "port": fake.port,
                                                            "username": "admin", "password": "sai"})
        r = s.post(f"{env.url}/api/ui/net/routers/{rid}/test")
        A.run_job(api, api.poll())
        j = database.get_job(r.json()["job"]["id"])
        assert j["status"] == "failed" and "mật khẩu" in j["message"]

    assert s.delete(f"{env.url}/api/ui/net/routers/{rid}").status_code == 200
    assert s.get(f"{env.url}/api/ui/net/routers").json()["routers"] == []


def test_lich_mang_theo_noi_luu(env, tmp_path):
    from server import scheduler
    s = login(env)
    r = s.post(f"{env.url}/api/ui/schedules", json={"name": "Đêm", "schedule_type": "daily", "time_of_day": "02:00",
                                                     "components": ["files", "ipv4"], "paths": [str(tmp_path)],
                                                     "dest": r"E:\Backup", "copy_mode": "replace"})
    assert r.status_code == 201, r.text
    sc = r.json()["schedule"]
    assert sc["dest"] == r"E:\Backup" and sc["copy_mode"] == "replace"
    p = scheduler.job_params(scheduler.get_schedule(sc["id"]))
    assert p["dest"] == r"E:\Backup" and p["paths"] == [str(tmp_path)]
