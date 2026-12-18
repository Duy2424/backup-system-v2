"""
Bang cua app quan tri lam moi tung phan (chi ve lai dong doi, chen / xoa dong theo id): noi dung phai luon giong het
ve lai tu dau; o chon bo loc khong bi dung lai (mat lua chon) moi lan lam moi.
"""
import os
import random

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox  # noqa: E402

from desktop.widgets import CELL_ROLE, Table, bar_cell, fill_combo, pill_cell  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _row(i, v):
    return (i, [str(i), (f"máy {i} v{v}", f"tip {v}"), pill_cell("OK" if v % 2 else "Lỗi", "ok" if v % 2 else "err"),
                bar_cell(v * 7 % 100)])


def _dump(t):
    out = []
    for r in range(t.rowCount()):
        pill, bar = t.item(r, 2).data(CELL_ROLE), t.item(r, 3).data(CELL_ROLE)
        assert t.cellWidget(r, 2) is None and t.item(r, 2).text() == pill[1]  # ve bang delegate, khong tao widget
        out.append([t.item(r, 0).text(), t.item(r, 1).text(), t.item(r, 1).toolTip(), pill[1], pill[2], bar[1]])
    return out


def _want(rows):
    return [[str(i), c[1][0], c[1][1], c[2][1], c[2][2], c[3][1]] for i, c in rows]


def test_incremental_refresh_matches_full_redraw(qapp):
    t = Table(["#", "Tên", "Trạng thái", "Tiến độ"], stretch=1)
    rnd = random.Random(42)
    state = {i: 0 for i in range(1, 61)}
    nxt = 61
    redraw = 0
    for step in range(250):
        op = rnd.random()
        if op < 0.3:  # ban moi o dau bang
            for _ in range(rnd.randint(1, 3)):
                state[nxt] = 0
                nxt += 1
        elif op < 0.5:  # ban cu bi xoa / roi khoi trang
            for k in rnd.sample(list(state), min(len(state) - 1, rnd.randint(1, 3))):
                del state[k]
        elif op < 0.9:  # tien do / trang thai doi
            for k in rnd.sample(list(state), rnd.randint(1, 4)):
                state[k] += 1
        rows = [_row(i, state[i]) for i in sorted(state, reverse=True)]
        if rnd.random() < 0.05:
            rnd.shuffle(rows)  # sap xep lai: ve lai ca bang
        n = t.fill(rows)
        redraw += n
        assert t._ids == [r[0] for r in rows]
        assert _dump(t) == _want(rows), step
    assert redraw < 250 * 60 / 3  # phan lon lan lam moi chi ve vai dong
    assert t.fill(rows) == 0  # khong doi -> khong ve dong nao


def test_delegate_cells_and_legacy_widget_cells_work(qapp):
    from PySide6.QtWidgets import QLabel, QStyleOptionViewItem
    t = Table(["#", "Trạng thái", "Tiến độ", "Khác"])
    t.resize(600, 300)
    t.show()
    t.fill([(1, ["1", pill_cell("Hoàn tất", "ok", "tip"), bar_cell(40, "err"), QLabel("widget")])])
    qapp.processEvents()
    assert t.item(0, 1).toolTip() == "tip" and t.cellWidget(0, 3) is not None
    opt = QStyleOptionViewItem()
    opt.font = t.font()
    need = t.itemDelegate().sizeHint(opt, t.model().index(0, 1)).width()
    assert need > 40 and t.columnWidth(1) >= need  # cot rong du cho nhan (khong bi cat chu)
    assert t.columnWidth(2) >= 110  # thanh tien do 110 px
    img = t.grab()  # ve that (khong loi trong paint)
    assert not img.isNull()
    t.fill([(1, ["1", "chu", "chu", "chu"])])  # o widget -> o chu: widget cu bi go
    assert t.cellWidget(0, 3) is None and t.item(0, 1).data(CELL_ROLE) is None


def test_redraw_of_visible_table_measures_columns_once(qapp, monkeypatch):
    """Cot ResizeToContents do lai sau MOI o -> bang 500 dong dang hien ve lai mat ~25 giay (loi tim ra khi do app
    voi 300 may / 5000 ban). Gio: tam khoa do rong cot khi cap nhat hang loat."""
    from desktop.widgets import CellDelegate
    t = Table(["#", "Tên", "Trạng thái", "Tiến độ"], stretch=1)
    t.resize(900, 600)
    t.show()
    t.fill([_row(i, 0) for i in range(300, 0, -1)])
    qapp.processEvents()
    calls = []
    real = CellDelegate.sizeHint
    monkeypatch.setattr(CellDelegate, "sizeHint", lambda self, o, i: (calls.append(1), real(self, o, i))[1])
    assert t.fill([_row(i, 1) for i in range(300, 0, -1)]) == 300  # moi dong doi -> ve lai toan bo
    qapp.processEvents()
    assert len(calls) < 3000, len(calls)  # truoc khi sua: ~250 000 lan


def test_table_keeps_selected_row(qapp):
    t = Table(["#", "Tên", "Trạng thái", "Tiến độ"])
    rows = [_row(i, 0) for i in range(10, 0, -1)]
    t.fill(rows)
    t.selectRow(3)
    sel = t.selected_id()
    t.fill([_row(11, 0)] + rows)  # ban moi o dau bang
    assert t.selected_id() == sel


def test_table_signals_selection_change_once(qapp):
    """Loi tim ra khi do app (300 may / 5000 ban): chen dong phia tren dong dang chon -> itemSelectionChanged moi
    lan chen, trang dung lai khung chi tiet 33 lan trong 1 lan lam moi (~200 ms dung hinh)."""
    t = Table(["#", "Tên", "Trạng thái", "Tiến độ"])
    rows = [_row(i, 0) for i in range(100, 0, -1)]
    t.fill(rows)
    t.selectRow(10)
    sel = t.selected_id()
    seen = []
    t.itemSelectionChanged.connect(lambda: seen.append(t.selected_id()))
    rows = [_row(i, 0) for i in range(110, 100, -1)] + rows[:-10]  # 10 ban moi o dau, 10 ban cu roi khoi trang
    assert t.fill(rows) == 20 and t.selected_id() == sel  # lam moi tung phan (chen + xoa), khong ve lai ca bang
    assert seen == []  # dong dang chon khong doi -> khong bao (khung chi tiet khong dung lai)
    rows = [_row(i, 1) if i == sel else _row(i, 0) for i, _c in rows]
    t.fill(rows)
    assert seen == [sel]  # noi dung dong dang chon doi -> bao dung 1 lan
    t.fill([r for r in rows if r[0] != sel])
    assert len(seen) == 2 and seen[1] != sel  # dong dang chon bien mat -> bao 1 lan
    t.fill([_row(i, 0) for i in range(5, 0, -1)] * 1 + [_row(99, 0)])  # ve lai toan bo
    assert len(seen) <= 3


def test_filter_box_not_rebuilt_when_data_unchanged(qapp):
    cb = QComboBox()
    items = [("Tất cả máy", None), ("MÁY-A", 1), ("MÁY-B", 2)]
    assert fill_combo(cb, items) is True
    cb.setCurrentIndex(2)
    fired = []
    cb.currentIndexChanged.connect(fired.append)
    assert fill_combo(cb, items) is False and cb.currentData() == 2  # lam moi dinh ky: khong dung lai, giu lua chon
    assert fill_combo(cb, items[:2] + [("MÁY-C", 3)] + items[2:]) is True and cb.currentData() == 2
    assert fill_combo(cb, items[:2]) is True and cb.currentData() is None  # may da go -> ve "Tat ca"
    assert fill_combo(cb, items, select=1) is True and cb.currentData() == 1  # mo trang kem may chon san
    assert fired == []  # khong ban tin hieu doi bo loc (khong tai lai thua)
