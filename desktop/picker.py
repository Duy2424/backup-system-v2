"""
Duyet thu muc TREN MAY TRAM (khong phai may dang chay app) qua kenh dieu khien nguoc:
app -> server -> agent (long-poll) -> tra danh sach. Khong can mo cong nao tren may tram, chay qua NAT / Tailscale.
"""
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QSplitter,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from desktop import fmt, icons, tasks, theme
from desktop.widgets import button, label, tool_button


class RemoteFolderDialog(QDialog):
    def __init__(self, parent, api, agent_id, agent_name, title="Chọn thư mục", initial="", allow_files=False):
        super().__init__(parent)
        self.api, self.agent_id, self.allow_files = api, agent_id, allow_files
        self.result_path = None
        self.current = None
        self.parent_path = None
        self._choice = None
        self.setWindowTitle(f"{title} - trên máy {agent_name}")
        self.resize(880, 560)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.addWidget(label(f"Đang xem ổ đĩa của máy <b>{agent_name}</b> (qua kênh điều khiển của agent).", "muted"))

        bar = QHBoxLayout()
        self.up_btn = tool_button("up", "Lên thư mục cha", self._up)
        bar.addWidget(self.up_btn)
        self.path = QLineEdit(initial)
        self.path.setPlaceholderText("Nhập đường dẫn, vd D:\\KeToan rồi nhấn Enter")
        self.path.returnPressed.connect(lambda: self.open(self.path.text().strip()))
        bar.addWidget(self.path, 1)
        bar.addWidget(tool_button("refresh", "Tải lại", lambda: self.open(self.current or "")))
        v.addLayout(bar)

        split = QSplitter()
        self.quick = QListWidget()
        self.quick.setObjectName("plainList")
        self.quick.setIconSize(QSize(18, 18))
        self.quick.itemClicked.connect(lambda it: self.open(it.data(Qt.UserRole)))
        split.addWidget(self.quick)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Tên", "Kích thước"])
        self.tree.setRootIsDecorated(False)
        self.tree.setIconSize(QSize(18, 18))
        self.tree.setAlternatingRowColors(True)
        self.tree.setColumnWidth(0, 440)
        self.tree.itemDoubleClicked.connect(self._enter)
        self.tree.currentItemChanged.connect(self._sel)
        split.addWidget(self.tree)
        split.setSizes([200, 660])
        v.addWidget(split, 1)

        self.status = label("Đang hỏi máy trạm…", "subtle")
        v.addWidget(self.status)
        foot = QHBoxLayout()
        self.chosen = label("", "muted")
        foot.addWidget(self.chosen, 1)
        foot.addWidget(button("Huỷ", on_click=self.reject))
        self.ok = button("Chọn thư mục này", "check", "primary", on_click=self._accept)
        self.ok.setEnabled(False)
        foot.addWidget(self.ok)
        v.addLayout(foot)

        tasks.run(lambda: self.api.get(f"/api/ui/agents/{agent_id}/fs/quick", timeout=20), self._quick_ok,
                  self._fail, owner=self)
        self.open(initial or "")

    def _quick_ok(self, d):
        self.quick.clear()
        for p in d.get("quick_picks") or []:
            it = QListWidgetItem(icons.icon("drive" if p.get("icon") == "drive" else "folder", theme.color("ink-2")),
                                 p.get("name"))
            it.setData(Qt.UserRole, p.get("path"))
            it.setToolTip(p.get("path"))
            self.quick.addItem(it)

    def _fail(self, e):
        self.status.setText(f"✗ {e}")
        self.status.setObjectName("errorText")
        theme.repolish(self.status)

    def open(self, path):
        self.status.setText("Đang hỏi máy trạm…")
        self.tree.setEnabled(False)
        tasks.run(lambda: self.api.get(f"/api/ui/agents/{self.agent_id}/fs/list", {"path": path}, timeout=25),
                  self._list_ok, self._list_fail, owner=self)

    def _list_fail(self, e):
        self.tree.setEnabled(True)
        self._fail(e)

    def _list_ok(self, d):
        self.tree.setEnabled(True)
        if d.get("error"):
            return self._fail(d["error"])
        self.status.setObjectName("subtle")
        theme.repolish(self.status)
        self.current = d.get("current") or ""
        self.parent_path = d.get("parent")
        self.path.setText(self.current)
        self.up_btn.setEnabled(self.parent_path is not None)
        self.tree.clear()
        folders, files = d.get("folders") or [], d.get("files") or []
        for f in folders:
            it = QTreeWidgetItem([f["name"], ""])
            it.setIcon(0, icons.icon("drive" if f.get("is_drive") else "folder", theme.color("primary")))
            it.setData(0, Qt.UserRole, (f["path"], True))
            self.tree.addTopLevelItem(it)
        for f in files:
            it = QTreeWidgetItem([f["name"], fmt.fmt_bytes(f.get("size"))])
            it.setIcon(0, icons.icon("file", theme.color("ink-3")))
            it.setData(0, Qt.UserRole, (f.get("path"), False))
            if not self.allow_files:
                it.setFlags(it.flags() & ~Qt.ItemIsSelectable & ~Qt.ItemIsEnabled)
            self.tree.addTopLevelItem(it)
        self.status.setText(f"{len(folders)} thư mục, {len(files)} file" + ("" if self.current else " - chọn ổ đĩa"))
        self._update_choice(self.current)

    def _enter(self, it, _col=0):
        path, is_dir = it.data(0, Qt.UserRole)
        if is_dir:
            self.open(path)
        elif self.allow_files:
            self.result_path = path
            self.accept()

    def _sel(self, it, _prev=None):
        if it is None:
            return self._update_choice(self.current)
        path, is_dir = it.data(0, Qt.UserRole)
        self._update_choice(path if (is_dir or self.allow_files) else self.current)

    def _update_choice(self, p):
        self._choice = p
        self.chosen.setText(f"Sẽ chọn: {p}" if p else "Chọn một thư mục")
        self.ok.setEnabled(bool(p))

    def _up(self):
        if self.parent_path is not None:
            self.open(self.parent_path)

    def _accept(self):
        if self._choice:
            self.result_path = self._choice
            self.accept()


def pick_remote(parent, api, agent_id, agent_name, title="Chọn thư mục", initial="", allow_files=False):
    dlg = RemoteFolderDialog(parent, api, agent_id, agent_name, title, initial, allow_files)
    return dlg.result_path if dlg.exec() else None
