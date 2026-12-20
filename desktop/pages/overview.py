"""Tong quan: trang thai truoc tien - RPO toan he thong, tung may, viec dang chay, su kien moi."""
from html import escape

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from desktop import fmt, theme
from desktop.pages.base import Page
from desktop.widgets import (Banner, Card, EmptyState, Pill, StatTile, Table, agent_pill_cell, button, label, pill_cell,
                             progress, rpo_pill_cell)


def job_card(j, on_cancel=None):
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 4, 0, 8)
    v.setSpacing(5)
    top = QHBoxLayout()
    t = label(fmt.job_title(j), "h3")
    top.addWidget(t, 1)
    st, kind = fmt.JOB_STATUS.get(j["status"], (j["status"], ""))
    top.addWidget(Pill(f"{st} {j.get('progress') or 0}%" if j["status"] == "running" else st, kind))
    v.addLayout(top)
    v.addWidget(label(f"{fmt.job_machine(j)}  ·  bắt đầu {fmt.fmt_relative(j.get('started_at') or j.get('created_at'))}",
                      "subtle"))
    v.addWidget(progress(j.get("progress") or 0))
    if j.get("message"):
        m = label(j["message"], "muted", wrap=True)
        m.setMaximumHeight(60)
        v.addWidget(m)
    return w


class OverviewPage(Page):
    key = "overview"
    title = "Tổng quan"
    subtitle = "Tình trạng sao lưu của toàn hệ thống - cập nhật tự động"
    icon = "home"
    scrollable = True

    def header_actions(self):
        return (button("Làm mới", "refresh", on_click=lambda: self.ctx.poll()),
                button("Sao lưu ngay", "upload", "primary", on_click=lambda: self.ctx.navigate("backup")))

    def build(self):
        self.banner = Banner()
        self.alert_btn = button("", "bell", on_click=lambda: self.ctx.navigate("events"))
        self.alert_btn.hide()
        self.banner.right.addWidget(self.alert_btn)
        self.banner.set("info", "Đang tải tình trạng hệ thống…")
        self.lay.addWidget(self.banner)

        tiles = QGridLayout()
        tiles.setContentsMargins(0, 0, 0, 0)  # thang le voi banner va the Su kien (truoc day lech ~10 px)
        tiles.setSpacing(14)
        self.t_agents = StatTile("Máy trạm", "computer")
        self.t_backups = StatTile("Bản sao lưu", "archive")
        self.t_kho = StatTile("Kho dữ liệu", "database")
        self.t_cloud = StatTile("Cloud bất biến" if self.api.is_admin else "Lịch kế tiếp",
                                "cloud" if self.api.is_admin else "calendar")
        for i, t in enumerate((self.t_agents, self.t_backups, self.t_kho, self.t_cloud)):
            tiles.addWidget(t, 0, i)
        tw = QWidget()
        tw.setLayout(tiles)
        self.lay.addWidget(tw)

        mid = QHBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(14)
        self.machines = Table(["Máy", "Trạng thái", "RPO", "Sao lưu thành công gần nhất", "Đang làm"], stretch=3,
                              optional=(4,), min_stretch=130)
        self.machines.setMinimumHeight(220)
        self.machines.activated_id.connect(lambda _id: self.ctx.navigate("agents", select=_id))
        mc = Card("Máy trạm", (button("Quản lý máy", "chev", "ghost", on_click=lambda: self.ctx.navigate("agents")),))
        mc.set_flush().add(self.machines, 1)
        self.machines_empty = EmptyState("computer", "Chưa có máy trạm nào",
                                         "Cài agent lên máy cần sao lưu rồi đăng ký với server.",
                                         button("Thêm máy", "plus", "primary",
                                                on_click=lambda: self.ctx.navigate("agents", add=True)))
        mc.add(self.machines_empty)
        mid.addWidget(mc, 3)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)  # the ben phai thang hang tren voi the May tram
        right.setSpacing(14)
        self.active_card = Card("Đang chạy", (button("Tất cả tác vụ", "chev", "ghost",
                                                     on_click=lambda: self.ctx.navigate("jobs")),))
        self.active_box = QVBoxLayout()
        self.active_box.setSpacing(0)
        holder = QWidget()
        holder.setLayout(self.active_box)
        self.active_card.add(holder)
        right.addWidget(self.active_card)
        self.next_card = Card("Lịch kế tiếp")
        self.next_text = label("–", wrap=True, rich=True)
        self.next_card.add(self.next_text)
        right.addWidget(self.next_card)
        right.addStretch(1)
        rw = QWidget()
        rw.setLayout(right)
        mid.addWidget(rw, 2)
        mw = QWidget()
        mw.setLayout(mid)
        self.lay.addWidget(mw)

        self.events = Table(["Thời gian", "Mức", "Loại", "Nội dung"], stretch=3, optional=(2,), min_stretch=200)
        self.events.setMinimumHeight(260)
        self.events.activated_id.connect(lambda _id: self.ctx.navigate("events", select=_id))
        ec = Card("Sự kiện gần đây", (button("Xem tất cả", "chev", "ghost", on_click=lambda: self.ctx.navigate("events")),))
        ec.set_flush().add(self.events, 1)
        # chua co su kien: truoc day chi con dong tieu de bang trong tron
        self.events_empty = EmptyState("bell", "Chưa có sự kiện nào",
                                       "Sao lưu xong / lỗi, máy đăng ký, cảnh báo RPO… sẽ hiện ở đây.")
        self.events_empty.hide()
        ec.add(self.events_empty)
        self.lay.addWidget(ec)
        self.lay.addStretch(1)

    def refresh(self):
        self.ctx.poll()

    def on_overview(self, d):
        v2 = d.get("v2") or {}
        rpo = v2.get("rpo") or {}
        st = rpo.get("status")
        kind = {"xanh": "ok", "vang": "warn", "do": "err"}.get(st, "info")
        title = {"xanh": "Hệ thống an toàn - bản sao lưu đạt mục tiêu RPO",
                 "vang": "Cần chú ý - bản sao lưu sắp quá hạn",
                 "do": "Chưa an toàn - bản sao lưu đã quá hạn"}.get(st, "Chưa có dữ liệu RPO")
        target = rpo.get("target_hours")
        msg = rpo.get("message") or ""
        if target and "mục tiêu" not in msg:  # thong diep da noi muc tieu thi khong lap lai "(muc tieu 24,0 gio)"
            msg += f"  (mục tiêu {fmt.fmt_hours(target)})"
        if not (d.get("agents") or []):  # moi cai: chua co may nao - khong bao dong do "qua han"
            kind, title = "info", "Chưa có máy nào được bảo vệ"
            msg = "Thêm máy trạm (cài agent rồi đăng ký bằng mã) để bắt đầu sao lưu - RPO được tính từ bản đầu tiên."
        self.banner.set(kind, title, msg)
        n_alert = d.get("alerts_open") or 0
        self.alert_btn.setText(f"{n_alert} cảnh báo chưa xác nhận")
        self.alert_btn.setVisible(bool(n_alert))

        agents = d.get("agents") or []
        online = sum(1 for a in agents if a.get("online") and not a.get("disabled"))
        locked = sum(1 for a in agents if a.get("disabled"))
        self.t_agents.set(f"{online}/{len(agents)}", "đang trực tuyến" + (f" · {locked} máy bị khoá" if locked else ""),
                          *(("Có máy ngoại tuyến", "warn") if agents and online < len(agents) - locked else (None, "")))
        s = d.get("stats") or {}
        last = s.get("last_backup")
        self.t_backups.set(fmt.fmt_int(s.get("total_backups")),
                           f"{fmt.fmt_bytes(s.get('total_size'))} · gần nhất {fmt.fmt_relative(last['created_at']) if last else '–'}")
        dd, kho = v2.get("dedup") or {}, v2.get("kho") or {}
        if kho.get("checking"):  # server vua bat / vua doi kho, dang doc o nen: lan hoi sau (4 giay) co ket qua
            self.t_kho.set("–", "Đang kiểm tra kho…")
        elif kho and kho.get("reachable", True):
            self.t_kho.set(fmt.fmt_ratio(dd.get("ratio")) if dd.get("ratio") else fmt.fmt_int(kho.get("snapshots")),
                           ("tỉ lệ khử trùng lặp · " if dd.get("ratio") else "snapshot · ") +
                           f"{fmt.fmt_int(kho.get('snapshots'))} snapshot, {fmt.fmt_bytes(kho.get('bytes_on_disk'))} trên đĩa")
        else:
            self.t_kho.set("–", "Server chưa cấu hình kho v2" if not kho else "Không truy cập được kho",
                           *(("Lỗi", "err") if kho else (None, "")))
        if self.api.is_admin:
            c = d.get("cloud") or {}
            if not c.get("configured"):
                self.t_cloud.set("Chưa bật", "Cấu hình S3 / MinIO ở trang Cloud", "Nên bật", "warn")
            else:
                lst = c.get("last") or {}
                okc = lst.get("status") == "ok"
                self.t_cloud.set("Đang đẩy…" if c.get("running") else (fmt.fmt_relative(lst.get("finished_at")) if lst else "Chưa đẩy"),
                                 f"{c.get('bucket')} · khoá {c.get('lock_mode')} {c.get('retention_days')} ngày",
                                 ("OK" if okc else "Lỗi") if lst else None, "ok" if okc else "err")
        else:
            ns = d.get("next_schedule")
            self.t_cloud.set(fmt.fmt_relative(ns["next_run"]) if ns else "–", ns["name"] if ns else "Chưa có lịch bật")

        machines = v2.get("machines") or []
        by_id = {a["id"]: a for a in agents}
        rows = []
        for m in machines:
            a = by_id.get(m.get("agent_id")) or {"online": m.get("online"), "disabled": m.get("disabled")}
            cur = a.get("current_job")
            rows.append((m.get("agent_id"), [
                (m.get("name"), f"{m.get('hostname')} · {m.get('ip') or ''}"), agent_pill_cell(a),
                rpo_pill_cell((m.get("rpo") or {}).get("status")),
                (fmt.fmt_relative(m.get("last_backup")), (m.get("rpo") or {}).get("message")),
                f"Tác vụ #{cur}" if cur else "–"]))
        self.machines.fill(rows)
        self.machines.setVisible(bool(rows))
        self.machines_empty.setVisible(not rows)

        while self.active_box.count():
            it = self.active_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        active = d.get("active_jobs") or []
        if active:
            for j in active[:5]:
                self.active_box.addWidget(job_card(j))
        else:
            e = label("Không có tác vụ nào đang chạy.", "muted")
            self.active_box.addWidget(e)
        ns = d.get("next_schedule")
        self.next_text.setText(
            f"<b>{escape(ns['name'])}</b><br>{escape(fmt.schedule_text(ns))} · "
            f"{escape(ns.get('agent_name') or 'máy bất kỳ')}<br>"
            f"<span style='color:{theme.color('ink-2')}'>Lần tới: {fmt.fmt_date(ns['next_run'])} "
            f"({fmt.fmt_relative(ns['next_run'])})</span>" if ns else "Chưa có lịch tự động nào đang bật.")

        ev_rows = []
        for e in d.get("events") or []:
            lvl, lk = fmt.EVENT_LEVEL.get(e.get("level"), (e.get("level"), ""))
            ev_rows.append((e["id"], [fmt.fmt_relative(e.get("created_at")), pill_cell(lvl, lk),
                                      fmt.EVENT_KIND.get(e.get("kind"), e.get("kind")),
                                      (e.get("title"), e.get("message"))]))
        self.events.fill(ev_rows)
        self.events.setVisible(bool(ev_rows))
        self.events_empty.setVisible(not ev_rows)
