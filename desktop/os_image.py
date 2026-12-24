"""Hop thoai sao luu ca he dieu hanh cua mot may: chon noi luu, xem anh gan nhat va cach dung lai may tu anh do."""
from PySide6.QtWidgets import QComboBox, QVBoxLayout

from desktop import fmt, tasks
from desktop.pages.base import FormDialog
from desktop.widgets import Banner, button, fit_to_screen, hline, label

RECOVER = (
    "1. Cắm ổ chứa ảnh vào máy, hoặc nối mạng dây nếu ảnh nằm trên thư mục chia sẻ. Ổ bật BitLocker thì chuẩn bị sẵn "
    "khoá khôi phục.",
    "2. Vào Windows Recovery: giữ Shift rồi bấm Restart. Windows không lên được thì khởi động từ USB cài Windows và "
    "chọn Repair your computer.",
    "3. Chọn Troubleshoot, Advanced options, System Image Recovery rồi chọn ảnh. Có máy phải bấm See more recovery "
    "options mới thấy.",
    "4. Mọi thứ trên ổ hệ thống trở về lúc tạo ảnh. File mới hơn thì lấy lại ở trang Bản sao lưu.")


class OsImageDialog(FormDialog):
    def __init__(self, parent, api, a, old_agent=False):
        super().__init__(parent)
        self.api, self.a, self.job = api, a, None
        self.setWindowTitle(f"Sao lưu hệ điều hành - {a['name']}")
        fit_to_screen(self, 660, 640)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(8)
        v.addWidget(label("Sao lưu hệ điều hành", "h1"))
        v.addWidget(label(f"Windows trên máy {a['name']} tự tạo một ảnh hệ thống (system image), gồm cả Windows, chương "
                          "trình và cài đặt. Trong lúc đó máy vẫn dùng bình thường.", "muted", wrap=True))
        blocked = None
        if old_agent:
            blocked = "Agent trên máy này là bản cũ", "Cập nhật agent lên bản 1.7 trở lên rồi mở lại hộp này."
        elif a.get("elevated") is False:
            blocked = ("Agent không có quyền quản trị", "Windows chỉ cho tạo ảnh khi có quyền này. Cài lại agent bằng "
                       "deploy\\agent\\cai_dat_agent.ps1.")
        if blocked:
            b = Banner()
            b.set("err", *blocked)
            v.addWidget(b)
        v.addSpacing(4)
        v.addWidget(label("Nơi lưu ảnh", "h3"))
        self.where = QComboBox()
        self.where.setEditable(True)
        self.where.setInsertPolicy(QComboBox.NoInsert)
        self.where.lineEdit().setPlaceholderText("vd E: hoặc \\\\nas\\saoluu")
        v.addWidget(self.where)
        self.drives = label("Đang hỏi máy trạm có những ổ nào…", "muted", wrap=True)
        v.addWidget(self.drives)
        v.addWidget(label("Ảnh không được mã hoá, ai mở được nơi lưu là đọc được. Nên dùng ổ rời định dạng NTFS và cất "
                          "riêng.", "subtle", wrap=True))
        v.addWidget(hline())
        v.addWidget(label("Ảnh gần nhất", "h3"))
        self.last = label("Đang tải…", "muted", wrap=True, select=True)
        v.addWidget(self.last)
        v.addWidget(hline())
        v.addWidget(label("Khi cần dựng lại máy từ ảnh", "h3"))
        for step in RECOVER:
            v.addWidget(label(step, "muted", wrap=True))
        go = button("Bắt đầu sao lưu", "upload", "primary", on_click=lambda: self.submit(go, self._send, "job", "Đang gửi…"))
        go.setEnabled(not blocked)
        self.where.setEnabled(not blocked)
        self.add_foot(v, go)
        tasks.run(lambda: api.get(f"/api/ui/agents/{a['id']}/sysinfo", timeout=30), self._drives,
                  lambda e: self.drives.setText(f"{e}. Vẫn ghi nơi lưu được, máy bật lại thì sao lưu."), owner=self)
        tasks.run(lambda: api.get("/api/ui/jobs", {"agent_id": a["id"], "type": "os_image", "limit": 20}), self._last,
                  lambda e: self.last.setText(str(e)), owner=self)

    def _send(self):
        return self.api.post(f"/api/ui/agents/{self.a['id']}/os_image", {"target": self.where.currentText()})

    def _drives(self, d):
        disks = {x["drive"][:2]: (x["total"], x.get("free") or 0) for x in d.get("disks") or []
                 if x.get("drive") and x.get("total")}
        name = d.get("system_drive") or "C:"
        total, free = disks.pop(name, (0, 0))
        used = total - free
        text = f"Ổ {name} đang dùng {fmt.fmt_bytes(used)}, nơi lưu cần trống chừng đó."
        if disks:
            text += " " + ", ".join(f"{k} còn {fmt.fmt_bytes(left)}" + (" (có thể thiếu)" if left < used else "")
                                    for k, (_, left) in disks.items()) + "."
        else:
            text = f"Máy này chỉ có ổ {name}. Cắm thêm ổ rời, hoặc ghi một thư mục chia sẻ mà máy đó ghi được."
        self.drives.setText(text)
        typed = self.where.currentText()
        self.where.addItems(list(disks))
        self.where.setCurrentIndex(-1)  # Qt tu chon muc dau, ma o nao thi phai do nguoi dung chon
        self.where.setEditText(typed)

    def _last(self, d):
        done = next((j for j in d["jobs"] if j["type"] == "os_image" and j["status"] == "completed"), None)
        self.last.setText(f"{fmt.fmt_date(done['completed_at'])}: {done['message']}" if done else "Chưa có ảnh nào.")
