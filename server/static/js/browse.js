// Xem file trong mot ban sao luu kho v2 va tai ve tung file / thu muc.
// Server khong giu mat khau kho: mot agent dang truc tuyen mo snapshot va chi giai ma danh sach (ten, kich thuoc,
// ngay sua). Noi dung van ma hoa trong kho va cloud; chi giai ma khi tai ve, tren may nhan file.
import { api, busy, confirmDialog, dialog, fmtBytes, fmtDate, fmtInt, h, icon, store, toast } from "./lib.js";
import { pickFolder } from "./picker.js";

const PAGE = 300;
const LAST_TARGET = "bks-last-download-dir";

export function browseBackup(ctx, b) {
  let path = "";          // thu muc dang xem ("" = goc cua ban sao luu)
  let query = "";         // tu khoa tim theo ten (rong = xem thu muc)
  let rows = [];          // cac muc da tai cua thu muc / ket qua tim hien tai
  let total = 0;
  let reader = "";        // may da doc danh sach
  let ctrl = null;
  let timer = null;
  const picked = new Map(); // duong dan -> muc da chon (giu khi chuyen thu muc)

  const note = h("div", { class: "info-note" }, icon("lock"), h("span", {},
    "Danh sách tên file do máy trạm có mật khẩu kho đọc từ bản sao lưu. Nội dung file vẫn mã hoá trong kho và cloud, " +
    "chỉ được giải mã khi tải về - trên máy nhận file."));
  const crumbs = h("nav", { class: "crumbs", "aria-label": "Thư mục đang xem" });
  const search = h("input", { class: "input", type: "search", placeholder: "Tìm theo tên trong thư mục này",
    "aria-label": "Tìm theo tên" });
  const allCb = h("input", { type: "checkbox", "aria-label": "Chọn tất cả mục đang hiện" });
  const tbody = h("tbody");
  const table = h("table", { class: "table browse-table" },
    h("thead", {}, h("tr", {}, h("th", { class: "cb" }, allCb), h("th", {}, "Tên"),
      h("th", { class: "num" }, "Dung lượng"), h("th", {}, "Ngày sửa"))), tbody);
  const status = h("span", { class: "subtle" });
  const moreBtn = h("button", { class: "btn btn-sm", type: "button", hidden: true }, "Tải thêm");

  const agentSel = h("select", { class: "input", id: "dl-agent" });
  const agentNames = new Map(); // id -> ten may (hop xac nhan dung ten tran, khong kem ghi chu cua o chon)
  const targetIn = h("input", { class: "input", id: "dl-target", placeholder: "vd D:\\TaiVe", value: store.get(LAST_TARGET, "") });
  const pickBtn = h("button", { class: "btn", type: "button" }, icon("folder", "ico-sm"), "Chọn…");
  const selInfo = h("span", { class: "subtle browse-sel" });
  const clearBtn = h("button", { class: "btn btn-ghost btn-sm", type: "button", hidden: true }, "Bỏ chọn");
  const closeBtn = h("button", { class: "btn", type: "button" }, "Đóng");
  const goBtn = h("button", { class: "btn btn-primary", type: "button", disabled: true }, icon("download"), "Tải về");

  const body = h("div", { class: "dlg-body browse" }, note,
    h("div", { class: "browse-bar" }, crumbs, h("div", { class: "search" }, icon("search", "ico-sm"), search)),
    h("div", { class: "table-wrap browse-list" }, table),
    h("div", { class: "browse-more" }, status, moreBtn),
    h("div", { class: "browse-dest" },
      h("div", { class: "field" }, h("label", { for: "dl-agent", text: "Tải về máy" }), agentSel),
      h("div", { class: "field" }, h("label", { for: "dl-target", text: "Vào thư mục" }),
        h("div", { class: "input-row" }, targetIn, pickBtn))));
  const dlg = dialog({ title: `Xem file · bản #${b.id} (${fmtDate(b.created_at)})`, body, wide: true,
    actions: [selInfo, clearBtn, closeBtn, goBtn],
    onClose: () => { if (ctrl) ctrl.abort(); clearTimeout(timer); } });

  const msgRow = (text) => h("tr", {}, h("td", { colspan: "4", class: "subtle browse-msg", text }));

  function renderCrumbs() {
    const items = [h("button", { type: "button", onclick: () => open("") }, "Bản sao lưu")];
    let acc = "";
    for (const part of path ? path.split("/") : []) {
      acc = acc ? `${acc}/${part}` : part;
      const p = acc;
      items.push(h("span", { class: "sep", "aria-hidden": "true" }, "›"), h("button", { type: "button", onclick: () => open(p) }, part));
    }
    if (query) items.push(h("span", { class: "sep", "aria-hidden": "true" }, "›"), h("span", { class: "subtle", text: `tìm “${query}”` }));
    crumbs.replaceChildren(...items);
  }

  function rowOf(e) {
    const cb = h("input", { type: "checkbox", checked: picked.has(e.path), "aria-label": `Chọn ${e.name}` });
    cb.addEventListener("change", () => { if (cb.checked) picked.set(e.path, e); else picked.delete(e.path); syncSel(); });
    const isDir = e.type === "dir";
    const label = query ? e.path.slice(path ? path.length + 1 : 0) : e.name; // ket qua tim: duong dan tu thu muc dang xem
    const name = isDir
      ? h("button", { type: "button", class: "linkish", title: e.path, onclick: () => open(e.path) },
        icon("folder", "ico-sm"), h("span", { class: "truncate", text: label }))
      : h("span", { class: "file-name", title: e.path }, icon("file", "ico-sm"), h("span", { class: "truncate", text: label }));
    return h("tr", {}, h("td", { class: "cb" }, cb),
      h("td", {}, h("div", { class: "browse-name" }, name,
        e.source ? h("code", { class: "subtle truncate", title: "Thư mục gốc trên máy đã sao lưu", text: e.source }) : null,
        e.system ? h("span", { class: "chip", text: "cấu hình hệ thống" }) : null)),
      h("td", { class: "num nowrap" }, isDir ? `${fmtBytes(e.size)} · ${fmtInt(e.files)} file` : fmtBytes(e.size)),
      h("td", { class: "nowrap" }, e.mtime ? fmtDate(e.mtime) : "–"));
  }

  function render() {
    tbody.replaceChildren(...(rows.length ? rows.map(rowOf) : [msgRow(query ? "Không có mục nào khớp." : "Thư mục trống.")]));
    moreBtn.hidden = rows.length >= total;
    status.textContent = `${fmtInt(rows.length)} / ${fmtInt(total)} mục${reader ? ` · danh sách đọc qua máy ${reader}` : ""}`;
    syncSel();
  }

  async function load(append = false) {
    if (ctrl) ctrl.abort();
    ctrl = new AbortController();
    renderCrumbs();
    if (!append) {
      rows = [];
      tbody.replaceChildren(msgRow("Đang mở bản sao lưu trên máy trạm… (lần đầu với bản lớn có thể mất vài chục giây)"));
      status.textContent = "";
    }
    moreBtn.hidden = true;
    const qs = new URLSearchParams({ path, offset: String(append ? rows.length : 0), limit: String(PAGE) });
    if (query) qs.set("q", query);
    try {
      const d = await api(`/api/ui/backups/${b.id}/files?${qs}`, { signal: ctrl.signal });
      rows = append ? rows.concat(d.entries) : d.entries;
      total = d.total;
      reader = d.agent_name || "";
      render();
    } catch (e) {
      if (e.name === "AbortError") return;
      if (append) { moreBtn.hidden = false; toast(e.message, "err"); return; }
      tbody.replaceChildren(msgRow(e.message));
    }
  }

  function open(p) {
    path = p;
    query = "";
    search.value = "";
    load();
  }

  function syncSel() {
    const items = [...picked.values()];
    const bytes = items.reduce((s, e) => s + (e.size || 0), 0);
    selInfo.textContent = items.length ? `Đã chọn ${fmtInt(items.length)} mục · ${fmtBytes(bytes)}` : "Đánh dấu file hoặc thư mục cần tải";
    clearBtn.hidden = !items.length;
    goBtn.disabled = !items.length;
    const on = rows.filter((e) => picked.has(e.path)).length;
    allCb.checked = rows.length > 0 && on === rows.length;
    allCb.indeterminate = on > 0 && on < rows.length;
  }

  async function loadAgents() {
    try {
      const list = ((await api("/api/ui/agents")).agents || []).filter((a) => !a.disabled);
      if (!list.length) { agentSel.replaceChildren(h("option", { value: "" }, "Chưa có máy nào")); return; }
      for (const a of list) agentNames.set(String(a.id), a.name);
      agentSel.replaceChildren(...list.map((a) => h("option", { value: String(a.id), selected: a.id === b.agent_id },
        `${a.name}${a.id === b.agent_id ? " · máy đã sao lưu" : ""}${a.online ? "" : " (ngoại tuyến)"}`)));
    } catch (e) {
      agentSel.replaceChildren(h("option", { value: "" }, e.message));
    }
  }

  allCb.addEventListener("change", () => {
    for (const e of rows) { if (allCb.checked) picked.set(e.path, e); else picked.delete(e.path); }
    render();
  });
  clearBtn.addEventListener("click", () => { picked.clear(); render(); });
  moreBtn.addEventListener("click", () => load(true));
  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => { query = search.value.trim(); load(); }, 350);
  });
  pickBtn.addEventListener("click", async () => {
    if (!agentSel.value) { toast("Chọn máy nhận file trước", "err"); return; }
    const p = await pickFolder({ title: "Chọn thư mục lưu file tải về", initial: targetIn.value.trim(), agentId: agentSel.value,
      agentName: agentNames.get(agentSel.value) || "" });
    if (p) targetIn.value = p;
  });
  closeBtn.addEventListener("click", () => dlg.close());
  goBtn.addEventListener("click", async () => {
    const target = targetIn.value.trim();
    const aid = Number(agentSel.value);
    if (!aid) { toast("Chọn máy nhận file", "err"); return; }
    if (!target) { targetIn.focus(); toast("Chọn thư mục lưu file tải về", "err"); return; }
    const items = [...picked.keys()];
    const machine = agentNames.get(agentSel.value) || `#${aid}`;
    const shown = items.slice(0, 8).map((p) => p.split("/").pop());
    if (items.length > shown.length) shown.push(`… và ${fmtInt(items.length - shown.length)} mục khác`);
    const ok = await confirmDialog({ title: "Tải các mục đã chọn?",
      message: `Ghi vào ${target} trên máy ${machine}. File trùng tên trong thư mục đó sẽ bị ghi đè.`,
      items: shown, confirmLabel: "Tải về" });
    if (!ok) return;
    busy(goBtn, true, "Đang gửi…");
    try {
      const r = await api(`/api/ui/backups/${b.id}/restore`, { method: "POST",
        body: { include: items, target_dir: target, agent_id: aid } });
      store.set(LAST_TARGET, target);
      toast(`Đã tạo tác vụ tải về #${r.job.id} - xem tiến độ ở Tác vụ`);
      dlg.close();
      ctx.refresh();
    } catch (e) {
      toast(e.message, "err");
      busy(goBtn, false);
    }
  });

  loadAgents();
  load();
}
