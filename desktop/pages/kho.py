"""
Kho du lieu (v2): dung luong, khu trung lap, snapshot gan day; kiem chung bang khoi phuc thu va kiem tra toan ven
(chay tren mot may tram co khoa kho).
"""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QSpinBox

from desktop import fmt
from desktop.pages.base import Page
from desktop.widgets import (Card, EmptyState, Pill, StatTile, Table, boxed, button, clear_layout, disk_kind, fill_combo,
                             kv_grid, label, plain_tip, progress, set_progress)


def ttl_note(seconds):
    """Truoc day ghi cung "30 giay" trong khi server luu dem 20 giay: lay con so tu server (server cu: 20)."""
    return f"Số liệu kho được server lưu đệm {fmt.fmt_int(seconds or 20)} giây, bấm Làm mới để đọc ngay."


class KhoPage(Page):
    key = "kho"
    title = "Kho dữ liệu"
    subtitle = "Kho tập trung: mã hoá AES-256-GCM, khử trùng lặp theo mẩu, chỉ thêm không xoá"
    icon = "database"
    refresh_ms = 30000
    scrollable = True

    def header_actions(self):
        return (button("Làm mới", "refresh", on_click=lambda: self.refresh(force=True)),)

    def build(self):
        g = QGridLayout()
        g.setSpacing(14)
        self._recheck = QTimer(self, singleShot=True, interval=1500, timeout=self._recheck_now)
        self.t_state = StatTile("Trạng thái", "database")
        self.t_size = StatTile("Trên đĩa", "drive")
        self.t_dedup = StatTile("Khử trùng lặp", "archive")
        self.t_snap = StatTile("Snapshot", "clock")
        for i, t in enumerate((self.t_state, self.t_size, self.t_dedup, self.t_snap)):
            g.addWidget(t, 0, i)
        self.lay.addWidget(boxed(g))

        self.info = Card("Chi tiết kho")
        self.info_body = QHBoxLayout()
        self.info.lay.addLayout(self.info_body)
        self.disk_bar = progress(0)
        self.info.add(self.disk_bar)
        self.disk_text = label("", "subtle")
        self.info.add(self.disk_text)
        self.lay.addWidget(self.info)

        ver = Card("Kiểm chứng kho", subtitle="Chạy trên một máy trạm có mật khẩu kho (ENGINE=v2). "
                                              "Kết quả xem ở trang Tác vụ và Cảnh báo.")
        row = QHBoxLayout()
        row.addWidget(label("Máy chạy", "muted"))
        self.agent = QComboBox()
        self.agent.setMinimumWidth(260)
        row.addWidget(self.agent)
        row.addStretch(1)
        ver.lay.addLayout(row)
        r1 = QHBoxLayout()
        self.sample = QSpinBox()
        self.sample.setRange(1, 500)
        self.sample.setValue(20)
        self.sample.setSuffix(" file")
        # theme dat min-width 56px cho moi spinbox (ghi de setMinimumWidth): noi rieng o nay de "500 file" hien du
        self.sample.setStyleSheet("QSpinBox { min-width: 84px; }")
        r1.addWidget(self.sample)
        self.b_verify = button("Khôi phục thử", "restore", "primary", on_click=self.verify)
        r1.addWidget(self.b_verify)
        r1.addSpacing(18)
        self.b_check = button("Kiểm tra nhanh", "shield", on_click=lambda: self.check(False))
        self.b_full = button("Kiểm tra đầy đủ", "shield", on_click=lambda: self.check(True))
        r1.addWidget(self.b_check)
        r1.addWidget(self.b_full)
        r1.addStretch(1)
        ver.lay.addLayout(r1)
        self.lay.addWidget(ver)

        snaps = Card("Snapshot gần đây").set_flush()
        self.snaps = Table(["Thời gian", "Máy", "Thành phần", "Số file", "Dữ liệu", "Đã gửi", "Mẩu mới", "Ghi chú"],
                           stretch=2, optional=(6, 3, 5), min_stretch=130)
        snaps.add(self.snaps, 1)
        self.snaps_empty = EmptyState("clock", "Chưa có snapshot nào", "Mỗi lần sao lưu vào kho v2 tạo một snapshot.")
        snaps.add(self.snaps_empty)
        self.lay.addWidget(snaps)
        self.lay.addStretch(1)

    def _recheck_now(self):
        if self.isVisible():
            self.refresh()

    def refresh(self, force=False):
        self.load("kho", lambda: (self.api.get("/api/ui/kho", {"refresh": "1"} if force else None),
                                  self.api.get("/api/ui/agents")), self._loaded)
        self.ctx.poll()

    def _loaded(self, res):
        d, ag = res
        k, dd = d.get("kho"), d.get("dedup") or {}
        agents = sorted((a for a in ag.get("agents") or [] if not a.get("disabled")),
                        key=lambda a: (a.get("engine") != "v2", not a.get("online")))
        fill_combo(self.agent, [("Máy bất kỳ" if agents else "Chưa có máy trạm nào", None)] * (len(agents) != 1)
                   + [(f"{a['name']} · {(a.get('engine') or '?').upper()} · "
                       f"{'trực tuyến' if a.get('online') else 'ngoại tuyến'}", a["id"]) for a in agents],
                   agents[0]["id"] if agents and not self.agent.count() else ...)
        for b in (self.b_verify, self.b_check, self.b_full):
            if b.property("_label") is None:  # nut dang gui thi set_busy giu
                b.setEnabled(bool(agents))
                b.setToolTip("" if agents else "Chưa có máy trạm nào để chạy")

        self.t_state.setToolTip("")  # truoc day kho tot lai ma re chuot van hien loi cu
        if not k:
            self.t_state.set("Chưa cấu hình", "Đặt BACKUP_KHO_DIR hoặc BACKUP_KHO_URL cho server", "Tắt", "")
        elif k.get("checking"):  # server dang doc kho o nen (vua bat / vua doi kho): hoi lai sau 1,5 giay, khong doi 30
            self.t_state.set("Đang kiểm tra", ("Thư mục " if k.get("source") == "dir" else "Dịch vụ ")
                             + (k.get("where") or ""))
            self._recheck.start()
        elif not k.get("reachable"):
            self.t_state.set("Lỗi", k.get("error") or "Không truy cập được kho", "Lỗi", "err")
            self.t_state.setToolTip(plain_tip(f"{k.get('where') or ''}\n{k.get('detail') or ''}".strip()))
        else:
            self.t_state.set("Hoạt động" if k.get("initialized") else "Chưa khởi tạo",
                             ("Thư mục " if k.get("source") == "dir" else "Dịch vụ ") + (k.get("where") or ""),
                             "OK" if k.get("initialized") else "Cần khởi tạo", "ok" if k.get("initialized") else "warn")
        k = k or {}
        self.t_size.set(fmt.fmt_bytes(k.get("bytes_on_disk")),
                        f"{fmt.fmt_int(k.get('packs'))} pack · {fmt.fmt_int(k.get('keys'))} khoá")
        self.t_dedup.set(fmt.fmt_ratio(dd.get("ratio")),
                         f"dữ liệu {fmt.fmt_bytes(dd.get('logical'))} → gửi {fmt.fmt_bytes(dd.get('uploaded'))}, "
                         f"tiết kiệm {fmt.fmt_bytes(dd.get('saved'))}")
        self.t_snap.set(fmt.fmt_int(k.get("snapshots")), f"{fmt.fmt_int(dd.get('snapshots'))} bản của tài khoản này")

        clear_layout(self.info_body)
        pairs = [("Vị trí", k.get("where")), ("Kiểu", "Thư mục trên server" if k.get("source") == "dir" else "Dịch vụ kho (HTTP)"),
                 ("Mục tiêu RPO", fmt.fmt_hours(d.get("rpo_hours")))]
        if k.get("source") == "url":
            pairs += [("Phiên bản kho", k.get("version")), ("Ghi gần nhất", fmt.fmt_relative(k.get("last_write"))),
                      ("Yêu cầu bị từ chối", fmt.fmt_int(k.get("rejected")))]
        self.info_body.addWidget(kv_grid(pairs, 130), 1)
        disk = k.get("disk") or {}
        if disk.get("total"):
            used = 100 * (disk["total"] - disk["free"]) / disk["total"]
            set_progress(self.disk_bar, used, disk_kind(used))
            self.disk_bar.show()
            self.disk_text.setText(f"Ổ chứa kho: còn trống {fmt.fmt_bytes(disk['free'])} / {fmt.fmt_bytes(disk['total'])} "
                                   f"({used:.0f}% đã dùng). {ttl_note(d.get('cache_seconds'))}")
        else:
            self.disk_bar.hide()
            self.disk_text.setText(ttl_note(d.get("cache_seconds")))
        snaps = ((self.ctx.overview or {}).get("v2") or {}).get("snapshots") or []
        rows = []
        for s in snaps:
            note = []
            if s.get("anomaly"):
                note.append("Bất thường")
            if s.get("kind") == "copy":
                note.append("Sao chép (không vào kho)")
            rows.append((s.get("backup_id"), [fmt.fmt_relative(s.get("created_at")), s.get("host") or "–",
                                               fmt.comp_summary(s.get("components")), fmt.fmt_int(s.get("files")),
                                               fmt.fmt_bytes(s.get("bytes")), fmt.fmt_bytes(s.get("uploaded")),
                                               f"{fmt.fmt_int(s.get('chunks_new'))}/{fmt.fmt_int(s['chunks'])}"
                                               if s.get("chunks") is not None else "–",
                                               Pill(", ".join(note), "warn") if note else "–"]))
        self.snaps.fill(rows)
        self.snaps.fit_rows(8)
        self.snaps.setVisible(bool(rows))
        self.snaps_empty.setVisible(not rows)

    def verify(self):
        self.act(lambda: self.api.post("/api/ui/kho/verify", {"sample": self.sample.value(), "agent_id": self.agent.currentData()}),
                 lambda d: self.ctx.navigate("jobs", select=d["job"]["id"]), button=self.b_verify,
                 ok_msg=lambda d: f"Đã giao khôi phục thử cho {fmt.job_machine(d['job'])}")

    def check(self, full):
        b = self.b_full if full else self.b_check
        self.act(lambda: self.api.post("/api/ui/kho/check", {"full": full, "agent_id": self.agent.currentData()}),
                 lambda d: self.ctx.navigate("jobs", select=d["job"]["id"]), button=b,
                 ok_msg=lambda d: f"Đã giao kiểm tra kho cho {fmt.job_machine(d['job'])}")
