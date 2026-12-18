"""
Hop chon thu muc / file TREN MAY TRAM kieu cua so Open cua Windows (app desktop; giao dien web dung cung API). Agent
liet ke thu muc qua kenh dieu khien nguoc: kem ngay sua, gioi han so file, an muc vua an vua he thong ($RECYCLE.BIN...).
App: thanh dia chi tung cap, lui / tien / len cha chon san thu muc vua roi, tim khong dau, thu muc luon dung truoc,
sap xep tu nhien, nho cach xem; duong dan ban dau la file / chua ton tai thi mo thu muc cha gan nhat va giu chu da go.
"""
import os
import sys
import time
from datetime import datetime

import pytest

from agent import folder_browser as fb


def _tree(root):
    (root / "KeToan" / "Hợp đồng").mkdir(parents=True)
    (root / "KeToan" / "Thang 10").mkdir()
    (root / "KeToan" / "Thang 2").mkdir()
    (root / "KeToan" / "bao_cao.xlsx").write_bytes(b"x" * 1500)
    (root / "KeToan" / "ghi chu.txt").write_text("a", encoding="utf-8")
    (root / "NhanSu").mkdir()
    return root


# --- agent: liet ke thu muc
def test_agent_lists_with_modified_time_and_file_limit(tmp_path, monkeypatch):
    kt = _tree(tmp_path / "DuLieu") / "KeToan"
    d = fb.list_directory(str(kt))
    assert d["current"] == os.path.normpath(str(kt)) and d["more_files"] == 0
    assert [f["name"] for f in d["folders"]] == ["Hợp đồng", "Thang 10", "Thang 2"]
    assert all(datetime.fromisoformat(f["mtime"]).tzinfo for f in d["folders"])  # gio dia phuong, co mui gio
    files = {f["name"]: f for f in d["files"]}
    assert files["bao_cao.xlsx"]["size"] == 1500 and datetime.fromisoformat(files["bao_cao.xlsx"]["mtime"]).tzinfo

    monkeypatch.setattr(fb, "MAX_FILES", 1)  # thu muc qua nhieu file: chi gui N file dau, bao so con lai
    d = fb.list_directory(str(kt))
    assert len(d["files"]) == 1 and d["more_files"] == 1 and len(d["folders"]) == 3
    assert "error" in fb.list_directory(str(kt / "khong_co"))
    assert "error" in fb.list_directory(str(kt / "bao_cao.xlsx"))


@pytest.mark.skipif(sys.platform != "win32", reason="thuoc tinh an / he thong cua Windows")
def test_agent_hides_hidden_system_items_and_uppercases_drives(tmp_path):
    import ctypes
    k32 = ctypes.windll.kernel32
    root = tmp_path / "O"
    for n in ("$RECYCLE.BIN", "AppData", "DuLieu"):
        (root / n).mkdir(parents=True)
    (root / "desktop.ini").write_text("x", encoding="utf-8")
    hidden_system = ("$RECYCLE.BIN", "desktop.ini")
    for n in hidden_system:
        assert k32.SetFileAttributesW(str(root / n), 0x2 | 0x4)  # HIDDEN | SYSTEM
    assert k32.SetFileAttributesW(str(root / "AppData"), 0x2)  # chi an
    try:
        d = fb.list_directory(str(root).lower())
        assert [f["name"] for f in d["folders"]] == ["AppData", "DuLieu"]  # Explorer cung an $RECYCLE.BIN, desktop.ini
        assert d["files"] == []
        assert d["current"] == os.path.normpath(str(root)).lower().capitalize()  # "c:\..." -> "C:\..." nhu Explorer
    finally:
        for n in (*hidden_system, "AppData"):
            k32.SetFileAttributesW(str(root / n), 0x80)


# --- app desktop: ham thuan
def test_app_paths_accentless_search_and_sorting():
    pytest.importorskip("PySide6")
    from desktop import picker as P
    assert P.crumbs_of("C:\\Users\\Duy") == [("C:\\", "C:\\"), ("Users", "C:\\Users"), ("Duy", "C:\\Users\\Duy")]
    assert P.crumbs_of("/home/duy") == [("home", "/home"), ("duy", "/home/duy")] and P.crumbs_of("") == []
    assert [P.parent_of(p) for p in ("D:\\KeToan\\2024", "D:\\KeToan", "D:\\", "", "/home/duy", "/home")] == [
        "D:\\KeToan", "D:\\", "", None, "/home", "/"]
    assert P.fold("Hợp Đồng Lao Động") == "hop dong lao dong" and P.drive_label("D:\\") == "Ổ đĩa (D:)"
    assert P.type_of({"name": "bao_cao.XLSX", "dir": False}) == "File XLSX"

    es = [{"name": n, "path": n, "dir": d, "size": s, "mtime": m} for n, d, s, m in (
        ("Thang 10", True, None, "2026-01-02"), ("thang 2", True, None, "2026-03-01"),
        ("a.txt", False, 5, "2026-02-01"), ("B.xlsx", False, 50, "2025-01-01"))]
    for e in es:
        e["_n"] = P.natural(e["name"])

    def names(xs):
        return [e["name"] for e in xs]
    assert names(P.sort_entries(es)) == ["thang 2", "Thang 10", "a.txt", "B.xlsx"]  # tu nhien: 2 truoc 10
    assert names(P.sort_entries(es, 0, True)) == ["Thang 10", "thang 2", "B.xlsx", "a.txt"]  # giam: thu muc van truoc
    assert names(P.sort_entries(es, 1)) == ["Thang 10", "thang 2", "B.xlsx", "a.txt"]  # ngay sua
    assert names(P.sort_entries(es, 3, True)) == ["Thang 10", "thang 2", "B.xlsx", "a.txt"]  # kich thuoc


# --- app desktop: hop chon voi may tram that
@pytest.fixture()
def workstation(env):
    """May da dang ky, dang mo kenh dieu khien: app duyet o dia cua no qua server (khong mo cong nao tren may)."""
    from agent.control import ControlChannel
    from desktop.api import Api
    from tests.agent_helpers import agent_api
    api = agent_api(env, host="PC-KETOAN")
    ch = ControlChannel(api, wait=2)
    ch.start()
    ui = Api(env.url)
    ui.login("admin", "admin-pass-123")
    deadline = time.time() + 10
    while time.time() < deadline and not any(a["connected"] for a in ui.get("/api/ui/agents")["agents"]):
        time.sleep(0.2)
    yield ui, api.identity.agent_id
    ch.stop()


def test_desktop_explorer_style_picker(env, tmp_path, workstation):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings, Qt, QThreadPool
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog

    app = QApplication.instance() or QApplication([])
    app.setOrganizationName("BackupSystemTest")
    app.setApplicationName("Backup Console Test")
    from desktop import picker as P

    api, aid = workstation
    root = _tree(tmp_path / "DuLieu")
    p = lambda *parts: os.path.normpath(os.path.join(str(root), *parts))  # noqa: E731

    def until(cond, timeout=20.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def loaded(dlg, path):
        return (os.path.normcase(dlg.current) == os.path.normcase(path)
                and (dlg.stack.currentWidget() is not dlg.msg or dlg.msg.text() != "Đang mở…"))

    def names(dlg):
        return [e["name"] for e in dlg.shown]

    QSettings().setValue(P.VIEW_KEY, "icons")
    # 1) chon file, mo voi duong dan mot file: mo thu muc chua no va chon san file (nhu hop Open)
    dlg = P.RemoteFolderDialog(None, api, aid, "PC-KETOAN", "Chọn file", p("KeToan", "bao_cao.xlsx"), allow_files=True)
    dlg.show()
    try:
        assert until(lambda: loaded(dlg, p("KeToan")))
        assert names(dlg) == ["Hợp đồng", "Thang 2", "Thang 10", "bao_cao.xlsx", "ghi chu.txt"]
        assert dlg.shown[dlg.sel]["name"] == "bao_cao.xlsx" and dlg.name.text() == p("KeToan", "bao_cao.xlsx")
        assert not dlg.back_btn.isEnabled() and dlg.stack.currentWidget() is dlg.grid and dlg.grid.count() == 5
        crumbs = [t for _s, _b, t, _p in dlg.addr.parts]
        assert crumbs[0] == "PC-KETOAN" and crumbs[-1] == "KeToan"
        assert dlg.windowTitle() == "Chọn file - trên máy PC-KETOAN"

        dlg.search.setText("hop dong")  # tim khong dau trong thu muc dang xem
        assert until(lambda: dlg.filter == "hop dong") and names(dlg) == ["Hợp đồng"]
        assert "lọc “hop dong” trong 5 mục" in dlg.status.text()
        dlg.search.clear()
        assert until(lambda: dlg.filter == "") and len(dlg.shown) == 5

        dlg._activate(names(dlg).index("Thang 2"))  # nhan dup thu muc: mo
        assert until(lambda: loaded(dlg, p("KeToan", "Thang 2"))) and dlg.items == []
        assert dlg.msg.text() == "Thư mục trống." and dlg.name.text() == p("KeToan", "Thang 2")
        dlg._up()  # len cha: chon san thu muc vua roi
        assert until(lambda: loaded(dlg, p("KeToan")))
        assert dlg.shown[dlg.sel]["name"] == "Thang 2" and dlg.name.text() == p("KeToan", "Thang 2")
        dlg._back()
        assert until(lambda: loaded(dlg, p("KeToan", "Thang 2")))
        dlg._back()  # lui ve thu muc cha: cung chon san thu muc vua roi
        assert until(lambda: loaded(dlg, p("KeToan"))) and dlg.shown[dlg.sel]["name"] == "Thang 2"
        assert not dlg.back_btn.isEnabled() and dlg.fwd_btn.isEnabled()

        dlg.views.buttons()[1].click()  # danh sach chi tiet, nho cho lan sau
        assert dlg.stack.currentWidget() is dlg.table and QSettings().value(P.VIEW_KEY) == "details"
        row = {dlg.table.topLevelItem(i).text(0): dlg.table.topLevelItem(i) for i in range(5)}
        assert (row["bao_cao.xlsx"].text(2), row["bao_cao.xlsx"].text(3)) == ("File XLSX", "1,5 KB")
        assert (row["Thang 10"].text(2), row["Thang 10"].text(3)) == ("Thư mục", "")
        dlg.table.header().setSortIndicator(0, Qt.DescendingOrder)  # bam cot Ten lan nua: giam dan
        assert [dlg.table.topLevelItem(i).text(0) for i in range(5)] == [
            "Thang 10", "Thang 2", "Hợp đồng", "ghi chu.txt", "bao_cao.xlsx"]
        assert dlg.shown[dlg.sel]["name"] == "Thang 2"  # sap xep lai van giu muc dang chon

        dlg._activate(names(dlg).index("ghi chu.txt"))  # nhan dup file: chon file, dong hop
        assert dlg.result() == QDialog.Accepted and dlg.result_path == p("KeToan", "ghi chu.txt")
    finally:
        dlg.close()

    # 2) chon thu muc, duong dan chua ton tai: mo cap gan nhat co that, giu chu da go (thu muc se duoc tao sau)
    dlg = P.RemoteFolderDialog(None, api, aid, "PC-KETOAN", "Chọn thư mục", p("NhanSu", "Moi", "Con"))
    dlg.show()
    try:
        assert until(lambda: loaded(dlg, p("NhanSu")))
        assert dlg.name.text() == p("NhanSu", "Moi", "Con") and dlg.ok.isEnabled() and dlg.items == []
        assert dlg.msg.text().startswith("Không có thư mục con")

        dlg._go(p("KeToan"))  # che do thu muc: khong hien file
        assert until(lambda: loaded(dlg, p("KeToan"))) and names(dlg) == ["Hợp đồng", "Thang 2", "Thang 10"]
        dlg._go(p("NhanSu"))  # bam lien 2 noi: ket qua lan dau (den sau) khong duoc de len
        dlg._go(p("KeToan"))
        assert QThreadPool.globalInstance().waitForDone(15000)
        assert until(lambda: loaded(dlg, p("KeToan"))) and names(dlg) == ["Hợp đồng", "Thang 2", "Thang 10"]

        dlg.addr.start_edit()  # bam cho trong tren thanh dia chi: go duong dan, Enter de mo
        assert dlg.addr.edit.isVisible() and dlg.addr.edit.text() == dlg.current
        dlg.addr.edit.setText(str(root))
        QTest.keyClick(dlg.addr.edit, Qt.Key_Return)
        assert until(lambda: loaded(dlg, p())) and names(dlg) == ["KeToan", "NhanSu"]
        assert dlg.addr.edit.isHidden() and dlg.name.text() == p()
        dlg.addr.start_edit()
        QTest.keyClick(dlg.addr.edit, Qt.Key_Escape)  # Esc: chi thoi go, khong dong hop
        assert dlg.addr.edit.isHidden() and dlg.isVisible() and dlg.result_path is None

        dlg.name.setText(p("KeToan"))
        dlg._accept()
        assert dlg.result() == QDialog.Accepted and dlg.result_path == p("KeToan")
    finally:
        dlg.close()


def test_desktop_long_names_wrap_to_two_lines():
    """Luoi bieu tuong: ten dai khong dau cach van xuong dong (Qt mac dinh chi ngat o khoang trang -> cat con 1 dong)."""
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from desktop import icons, picker as P

    font = QFont()
    lines = P.wrap_lines("download_wheels_cho_may_khong_co_mang.bat", font, 100)
    assert len(lines) == 2 and lines[1].endswith("…") and lines[0] and "download"[:4] in lines[0]
    assert P.wrap_lines("App", font, 100) == ["App"]
    assert P.wrap_lines("😀" * 40, font, 100)[1].endswith("…")  # emoji (2 don vi UTF-16) khong lam lech cat chuoi
    assert icons.ext_color("xlsx") == "#1d6f42" and icons.ext_color("py") is None
    ic = icons.shell_icon("file", 48, "pdf")
    assert not ic.isNull() and icons.shell_icon("file", 48, "pdf") is ic  # dung lai, khong ve lai moi lan
