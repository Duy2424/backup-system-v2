"""
Xem file trong ban sao luu kho v2 va tai ve tung muc. App thay ten / kich thuoc / ngay sua (agent co mat khau kho chi
giai ma danh sach, khong doc mau du lieu nao); noi dung chi giai ma khi tai ve, tren may nhan file. Kho va cloud giu
nguyen: van ma hoa ca ten lan noi dung.
"""
import os
import time

import pytest
import requests

from core.errors import NotFound
from core.repository import common_parent
from shared import config, database
from tests.core_helpers import PASSWORD, file_hashes, new_repo, write


def _data(root):
    write(root / "KeToan" / "bao_cao.xlsx", b"x" * 1000)
    write(root / "KeToan" / "HopDong" / "hd1.pdf", os.urandom(3000))
    write(root / "KeToan" / "HopDong" / "Hợp đồng 2.PDF", os.urandom(2000))
    write(root / "NhanSu" / "luong.xlsx", b"y" * 500)
    (root / "Trong").mkdir()
    return root


# --- loi kho
def test_snapshot_listing_per_folder_and_name_search(tmp_path):
    src = _data(tmp_path / "DuLieu")
    repo = new_repo(tmp_path / "kho")
    sid = repo.backup([str(src)])["snapshot_id"]
    idx = repo.index(sid)
    assert idx.sid == sid and idx.host and idx.roots == [{"name": "DuLieu", "source": str(src)}]

    goc = idx.children("")
    assert [(e["name"], e["type"], e["files"], e["size"]) for e in goc["entries"]] == [("DuLieu", "dir", 4, 6500)]
    assert (goc["files"], goc["size"], goc["total"]) == (4, 6500, 1)

    kt = idx.children("DuLieu/KeToan")  # thu muc truoc file, moi thu muc kem so file + tong dung luong
    assert [(e["name"], e["type"], e["size"], e.get("files")) for e in kt["entries"]] == [
        ("HopDong", "dir", 5000, 2), ("bao_cao.xlsx", "file", 1000, None)]
    assert kt["entries"][1]["mtime"] and "chunks" not in kt["entries"][1] and "sha256" not in kt["entries"][1]
    assert idx.children("\\DuLieu\\KeToan\\")["total"] == 2  # chap nhan '\' va '/' thua
    assert idx.children("DuLieu/Trong")["entries"] == []

    page = idx.children("DuLieu", offset=1, limit=1)
    assert page["total"] == 3 and [e["name"] for e in page["entries"]] == ["NhanSu"]

    hits = idx.search("pdf")  # khong phan biet hoa thuong, ca ten tieng Viet
    assert sorted(e["path"] for e in hits["entries"]) == ["DuLieu/KeToan/HopDong/Hợp đồng 2.PDF",
                                                          "DuLieu/KeToan/HopDong/hd1.pdf"]
    assert idx.search("hợp đồng")["total"] == 1
    assert idx.search("xlsx", "DuLieu/NhanSu")["total"] == 1  # chi trong cay con
    with pytest.raises(NotFound):
        idx.children("DuLieu/KhongCo")
    with pytest.raises(NotFound):
        idx.search("x", "DuLieu/KeToan/bao_cao.xlsx")  # file khong phai thu muc


def test_snapshot_listing_orders_and_finds_vietnamese_names_like_the_folder_picker(tmp_path):
    """Hop duyet ban sao luu tung xep "Ảnh", "Đối chiếu" xuong sau "Zalo" va go khong dau thi khong tim thay gi, trong
    khi hop chon thu muc lam dung ca hai."""
    src = tmp_path / "DuLieu"
    for name in ("Zalo.txt", "Ảnh.txt", "Đối chiếu.txt", "Tầng 10.txt", "Tầng 2.txt", "Thư mục/x.txt"):
        write(src / name, b"1")
    repo = new_repo(tmp_path / "kho")
    idx = repo.index(repo.backup([str(src)])["snapshot_id"])
    want = ["Thư mục", "Ảnh.txt", "Đối chiếu.txt", "Tầng 2.txt", "Tầng 10.txt", "Zalo.txt"]
    assert [e["name"] for e in idx.children("DuLieu")["entries"]] == want
    assert [e["name"] for e in idx.children("DuLieu", offset=2, limit=2)["entries"]] == want[2:4]
    for text in ("doi chieu", "ĐỐI", "đối chiếu"):
        assert [e["name"] for e in idx.search(text)["entries"]] == ["Đối chiếu.txt"], text


def test_download_many_items_keeps_structure_from_common_folder(tmp_path):
    src = _data(tmp_path / "DuLieu")
    repo = new_repo(tmp_path / "kho")
    sid = repo.backup([str(src)])["snapshot_id"]
    assert common_parent(["DuLieu/KeToan/bao_cao.xlsx", "DuLieu/KeToan/HopDong"]) == "DuLieu/KeToan"
    assert common_parent(["A/B/c", "A/D/e"]) == "A" and common_parent(["DuLieu"]) == "" and common_parent([]) == ""

    inc = ["DuLieu/KeToan/bao_cao.xlsx", "DuLieu/KeToan/HopDong"]
    out = tmp_path / "TaiVe"
    st = repo.restore(sid, str(out), include=inc, base=common_parent(inc))
    assert st["files"] == 3 and st["bytes"] == 6000 and st["verified"] == 3
    want = file_hashes(src / "KeToan")
    assert file_hashes(out) == {k: want[k] for k in ("bao_cao.xlsx", "HopDong/hd1.pdf", "HopDong/Hợp đồng 2.PDF")}

    # mot chuoi nhu truoc: ghi kem duong dan day du
    repo.restore(sid, str(tmp_path / "Cu"), include="DuLieu/NhanSu")
    assert file_hashes(tmp_path / "Cu") == {"DuLieu/NhanSu/luong.xlsx": file_hashes(src)["NhanSu/luong.xlsx"]}

    # muc khong co -> bao loi, khong ghi gi
    with pytest.raises(NotFound, match="khong_co.txt"):
        repo.restore(sid, str(tmp_path / "Loi"), include=["DuLieu/NhanSu", "DuLieu/khong_co.txt"])
    with pytest.raises(ValueError, match="không nằm trong"):
        repo.restore(sid, str(tmp_path / "Loi"), include=["DuLieu/NhanSu"], base="DuLieu/KeToan")
    with pytest.raises(ValueError):
        repo.restore(sid, in_place=True, include=["DuLieu/NhanSu"], base="DuLieu")
    with pytest.raises(ValueError):
        repo.restore(sid, str(tmp_path / "Loi"), include=["DuLieu/NhanSu", "/"])
    assert not (tmp_path / "Loi").exists()


def test_delete_extra_only_within_selection_even_same_named_roots(tmp_path):
    a, b = tmp_path / "A" / "Data", tmp_path / "B" / "Data"  # 2 goc cung ten -> "Data" va "Data~2"
    write(a / "x.txt", b"a")
    write(b / "con" / "y.txt", b"b")
    write(b / "khac" / "z.txt", b"c")
    repo = new_repo(tmp_path / "kho")
    sid = repo.backup([str(a), str(b)])["snapshot_id"]
    assert [r["name"] for r in repo.index(sid).roots] == ["Data", "Data~2"]
    write(a / "thua.txt", b"1")
    write(b / "con" / "thua.txt", b"2")
    write(b / "khac" / "thua.txt", b"3")
    st = repo.restore(sid, in_place=True, include=["Data~2/con"], delete_extra=True)
    assert st["deleted"] == 1 and not (b / "con" / "thua.txt").exists()
    assert (a / "thua.txt").exists() and (b / "khac" / "thua.txt").exists()  # ngoai muc chon: khong dung toi


# --- agent + server
def _login(env):
    s = requests.Session()
    r = s.post(f"{env.url}/api/ui/login", json={"username": "admin", "password": "admin-pass-123"})
    assert r.status_code == 200, r.text
    s.headers["X-CSRF-Token"] = r.json()["csrf"]
    return s


@pytest.fixture()
def v2_agent(env, tmp_path, monkeypatch):
    """Agent dung kho v2 cuc bo + kenh dieu khien dang mo; da co 1 ban sao luu v2 cua thu muc DuLieu."""
    import agent.agent as A
    from agent.control import ControlChannel
    from tests.agent_helpers import agent_api
    new_repo(tmp_path / "kho_v2")
    (tmp_path / "pw.txt").write_text(PASSWORD, encoding="utf-8")
    monkeypatch.setattr(config, "ENGINE", "v2")
    monkeypatch.setattr(config, "V2_REPO", str(tmp_path / "kho_v2"))
    monkeypatch.setattr(config, "V2_PASSWORD_FILE", str(tmp_path / "pw.txt"))
    monkeypatch.setattr(A, "_v2", None)
    api = agent_api(env, host="PC-KETOAN")
    monkeypatch.setattr(A, "_api", api)
    src = _data(tmp_path / "DuLieu")
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"], "paths": [str(src)]},
                              agent_id=api.identity.agent_id)
    A.run_job(api, api.poll())
    job = database.get_job(jid)
    assert job["status"] == "completed", job["message"]
    ch = ControlChannel(api, wait=2)
    ch.start()
    s = _login(env)
    deadline = time.time() + 10
    while time.time() < deadline and not any(a["connected"] for a in s.get(f"{env.url}/api/ui/agents").json()["agents"]):
        time.sleep(0.2)

    class V:
        pass
    v = V()
    v.api, v.s, v.src, v.backup = api, s, src, database.get_backup(job["backup_id"])
    v.run = lambda: A.run_job(api, api.poll())
    yield v
    ch.stop()


def test_app_browses_via_agent_then_downloads_to_chosen_machine(env, tmp_path, v2_agent):
    s, b, url = v2_agent.s, v2_agent.backup, f"{env.url}/api/ui/backups/{v2_agent.backup['id']}"
    r = s.get(f"{url}/files")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["agent_name"] == "PC-KETOAN" and d["snapshot"] == b["filename"][3:] and d["path"] == ""
    root = d["entries"][0]
    assert (root["name"], root["files"], root["source"]) == ("DuLieu", 4, str(v2_agent.src))

    kt = s.get(f"{url}/files", params={"path": "DuLieu/KeToan"}).json()
    assert [e["name"] for e in kt["entries"]] == ["HopDong", "bao_cao.xlsx"]
    hits = s.get(f"{url}/files", params={"q": "PDF"}).json()
    assert hits["total"] == 2 and all(e["path"].startswith("DuLieu/KeToan/HopDong/") for e in hits["entries"])
    page = s.get(f"{url}/files", params={"path": "DuLieu", "limit": 1, "offset": 2}).json()
    assert page["total"] == 3 and [e["name"] for e in page["entries"]] == ["Trong"]
    r = s.get(f"{url}/files", params={"path": "DuLieu/KhongCo"})
    assert r.status_code == 404 and "KhongCo" in r.json()["message"]

    # tai ve: chon 1 file + 1 thu muc trong KeToan, ve thu muc khac tren may PC-KETOAN
    dest = tmp_path / "TaiVe"
    r = s.post(f"{url}/restore", json={"include": ["DuLieu/KeToan/bao_cao.xlsx", "DuLieu\\KeToan\\HopDong\\"],
                                       "target_dir": str(dest), "agent_id": v2_agent.api.identity.agent_id})
    assert r.status_code == 201, r.text
    job = r.json()["job"]
    assert job["params"]["include"] == ["DuLieu/KeToan/bao_cao.xlsx", "DuLieu/KeToan/HopDong"]
    assert job["params"]["include_count"] == 2 and job["params"]["restore_system"] is False
    ev = next(e for e in database.list_events(env.admin["id"], 20) if e["title"].startswith("Yêu cầu tải"))
    assert ev["title"] == f"Yêu cầu tải 2 mục từ bản #{b['id']}"
    assert "Bởi admin" in ev["message"] and str(dest) in ev["message"] and "PC-KETOAN" in ev["message"]
    assert s.post(f"{url}/restore", json={"include": ["DuLieu/KeToan/bao_cao.xlsx", "DuLieu/KeToan/HopDong"],
                                          "target_dir": str(dest)}).status_code == 409  # bam 2 lan

    v2_agent.run()
    j = database.get_job(job["id"])
    assert j["status"] == "completed" and j["message"].startswith("Tải về xong: 3 file"), j["message"]
    want = file_hashes(v2_agent.src / "KeToan")
    assert file_hashes(dest) == {k: want[k] for k in ("bao_cao.xlsx", "HopDong/hd1.pdf", "HopDong/Hợp đồng 2.PDF")}
    done = s.get(f"{env.url}/api/ui/events").json()
    titles = [e["title"] for e in (done.get("events") or [])]
    assert any(t.startswith("Tải file về xong") for t in titles), titles


def test_download_refuses_bad_requests(env, tmp_path, v2_agent):
    s, url = v2_agent.s, f"{env.url}/api/ui/backups/{v2_agent.backup['id']}"
    for bad in ([], "DuLieu", [""], ["DuLieu/../.."], [123], ["x"] * 1001):
        r = s.post(f"{url}/restore", json={"include": bad, "target_dir": str(tmp_path / "x")})
        assert r.status_code == 400 and r.json()["error"] == "bad_include", (bad, r.text)
    r = s.post(f"{url}/restore", json={"include": ["DuLieu/NhanSu"]})
    assert r.status_code == 400 and r.json()["error"] == "need_target"

    # ban .bkup kieu cu: khong xem / tai tung file duoc
    bid = database.create_backup_record(env.admin["id"], "backup_cu.bkup", [])
    database.update_backup(bid, status="completed")
    old = f"{env.url}/api/ui/backups/{bid}"
    assert s.get(f"{old}/files").json()["error"] == "not_v2"
    r = s.post(f"{old}/restore", json={"include": ["a"], "target_dir": str(tmp_path / "x")})
    assert r.status_code == 400 and r.json()["error"] == "not_v2"

    # ban cua tai khoan khac: khong thay
    database.create_user("ketoan", "mat-khau-123", "user")
    other = requests.Session()
    r = other.post(f"{env.url}/api/ui/login", json={"username": "ketoan", "password": "mat-khau-123"})
    other.headers["X-CSRF-Token"] = r.json()["csrf"]
    assert other.get(f"{url}/files").status_code == 404
    assert other.post(f"{url}/restore", json={"include": ["DuLieu"], "target_dir": "C:\\x"}).status_code == 404

    # job tai ve gui toi ban .bkup (vd tao tay) -> agent tu choi
    import agent.agent as A
    jid = database.create_job(env.admin["id"], "restore", {"filename": "backup_cu.bkup", "include": ["a"],
                                                           "target_dir": str(tmp_path / "x")},
                              agent_id=v2_agent.api.identity.agent_id)
    A.run_job(v2_agent.api, v2_agent.api.poll())
    j = database.get_job(jid)
    assert j["status"] == "failed" and "kho v2" in j["message"]


def test_no_machine_online_reports_clearly(env, tmp_path, monkeypatch):
    import agent.agent as A
    from tests.agent_helpers import agent_api
    new_repo(tmp_path / "kho_v2")
    (tmp_path / "pw.txt").write_text(PASSWORD, encoding="utf-8")
    monkeypatch.setattr(config, "ENGINE", "v2")
    monkeypatch.setattr(config, "V2_REPO", str(tmp_path / "kho_v2"))
    monkeypatch.setattr(config, "V2_PASSWORD_FILE", str(tmp_path / "pw.txt"))
    monkeypatch.setattr(A, "_v2", None)
    api = agent_api(env)
    src = _data(tmp_path / "DuLieu")
    jid = database.create_job(env.admin["id"], "backup", {"components": ["files"], "paths": [str(src)]},
                              agent_id=api.identity.agent_id)
    A.run_job(api, api.poll())
    bid = database.get_job(jid)["backup_id"]
    s = _login(env)
    r = s.get(f"{env.url}/api/ui/backups/{bid}/files")  # khong mo kenh dieu khien
    assert r.status_code == 503 and r.json()["error"] == "agent_offline"
    assert "mật khẩu kho" in r.json()["message"]


def test_agent_browse_caches_listing_and_uses_own_repo(tmp_path, monkeypatch):
    """Duyet chay o luong kenh dieu khien: kho rieng (khong dung chung Repository voi job), danh muc giu lai."""
    from agent.v2_engine import V2Engine
    src = _data(tmp_path / "DuLieu")
    repo = new_repo(tmp_path / "kho")
    sid = repo.backup([str(src)])["snapshot_id"]
    (tmp_path / "pw.txt").write_text(PASSWORD, encoding="utf-8")

    class Cfg:
        V2_PASSWORD_FILE, V2_REPO, V2_LIMIT_SCHEDULE = str(tmp_path / "pw.txt"), str(tmp_path / "kho"), ""
    eng = V2Engine(Cfg)
    loads, opens = [], []
    real_open = eng._open
    monkeypatch.setattr(eng, "_open", lambda: (opens.append(1), real_open())[1])
    real = type(repo).index
    monkeypatch.setattr(type(repo), "index", lambda self, s: (loads.append(s), real(self, s))[1])
    r1 = eng.browse({"filename": "v2-" + sid, "path": "DuLieu"})
    r2 = eng.browse({"filename": "v2-" + sid, "path": "DuLieu/KeToan", "limit": 99999})
    assert loads == [sid] and r2["limit"] == 2000  # lan 2 khong giai ma lai snapshot
    assert [e["name"] for e in r1["entries"]] == ["KeToan", "NhanSu", "Trong"]
    assert len(opens) == 1 and eng.repo() is not eng._browse_repo  # job mo kho rieng: duyet khong dung chung
    assert eng.browse({"filename": "v2-" + sid, "path": "x"})["error"] == "not_found"
    with pytest.raises(ValueError):
        eng.browse({"filename": "backup_cu.bkup"})


def test_desktop_browse_and_download(env, tmp_path, v2_agent, monkeypatch):
    """App desktop: nut chi co o ban kho v2; hop thoai duyet thu muc, tim theo ten, giu muc da chon khi doi thu muc
    / tim, bo ket qua cu khi nguoi dung da bam sang cho khac, roi tao tac vu tai ve dung cac muc do."""
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from types import SimpleNamespace

    from PySide6.QtCore import QEvent, Qt, QThreadPool
    from PySide6.QtWidgets import QApplication, QPushButton

    app = QApplication.instance() or QApplication([])
    app.setOrganizationName("BackupSystemTest")
    app.setApplicationName("Backup Console Test")
    from desktop import browse, fmt
    from desktop.api import Api
    from desktop.pages.backups import BackupsPage

    def until(cond, timeout=20.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    api = Api(env.url)
    api.login("admin", "admin-pass-123")
    agents = api.get("/api/ui/agents")["agents"]
    b = next(x for x in api.get("/api/ui/backups")["backups"] if x["id"] == v2_agent.backup["id"])
    assert b["kind"] == "v2"

    page = BackupsPage(SimpleNamespace(api=api, navigate=lambda *a, **k: None))
    page.items, page.agents = [b, dict(b, id=b["id"] + 1000, filename="backup_cu.bkup", kind="bkup")], agents
    page._render()
    label = "Xem file và tải từng file…"

    def buttons():
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        return [w.text() for w in page.detail.findChildren(QPushButton)]
    assert page._current()["id"] == b["id"] and label in buttons()
    page.table.selectRow(1)
    assert page._current()["kind"] == "bkup" and label not in buttons()  # .bkup: khong duyet duoc

    dlg = browse.BrowseDialog(None, api, b, agents)
    items = lambda: [dlg.tree.topLevelItem(i) for i in range(dlg.tree.topLevelItemCount())]  # noqa: E731
    item = lambda name: next(i for i in items() if i.text(0) == name)  # noqa: E731
    try:
        assert until(lambda: dlg.rows)
        assert [e["name"] for e in dlg.rows] == ["DuLieu"] and "PC-KETOAN" in dlg.status.text()
        dlg._enter(item("DuLieu"))
        assert until(lambda: dlg.path == "DuLieu" and [e["name"] for e in dlg.rows] == ["KeToan", "NhanSu", "Trong"])
        item("NhanSu").setCheckState(0, Qt.Checked)

        dlg._open("DuLieu/KeToan")  # bam lien 2 thu muc: ket qua cua lan dau (den sau) khong duoc de len
        dlg._open("DuLieu/NhanSu")
        assert until(lambda: [e["name"] for e in dlg.rows] == ["luong.xlsx"])
        assert QThreadPool.globalInstance().waitForDone(15000)
        app.processEvents()
        assert dlg.path == "DuLieu/NhanSu" and [e["name"] for e in dlg.rows] == ["luong.xlsx"]

        dlg._up()
        assert until(lambda: dlg.path == "DuLieu" and len(dlg.rows) == 3)
        assert item("NhanSu").checkState(0) == Qt.Checked  # muc da chon giu nguyen khi quay lai
        dlg.search.setText("PDF")  # tim trong thu muc dang xem
        assert until(lambda: dlg.query == "PDF" and len(dlg.rows) == 2)
        hd1 = item("KeToan/HopDong/hd1.pdf")  # ket qua tim: duong dan tinh tu thu muc dang xem
        hd1.setCheckState(0, Qt.Checked)
        assert set(dlg.picked) == {"DuLieu/NhanSu", "DuLieu/KeToan/HopDong/hd1.pdf"}
        assert dlg.sel.text().startswith("Đã chọn 2 mục") and dlg.ok.isEnabled()

        dest = tmp_path / "TaiVeApp"
        dlg.target.setText(str(dest))
        asked = []
        monkeypatch.setattr(browse, "confirm", lambda *a, **k: asked.append(a) or True)
        dlg._go()
        assert until(lambda: dlg.job is not None)
        job = dlg.job
        assert str(dest) in asked[0][2] and "PC-KETOAN" in asked[0][2] and sorted(asked[0][3]) == ["NhanSu", "hd1.pdf"]
        assert fmt.job_title(job) == "Tải về 2 mục"
    finally:
        dlg.close()
        QThreadPool.globalInstance().waitForDone(15000)

    v2_agent.run()
    j = database.get_job(job["id"])
    assert j["status"] == "completed", j["message"]
    want = file_hashes(v2_agent.src)
    assert file_hashes(dest) == {k: want[k] for k in ("NhanSu/luong.xlsx", "KeToan/HopDong/hd1.pdf")}
