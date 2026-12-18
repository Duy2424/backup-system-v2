// Hop thoai chon thu muc / file TREN MAY TRAM (khong phai may dang mo trinh duyet), kieu cua so Open cua Windows:
// nut lui / tien / len, thanh dia chi bam tung cap (bam vao cho trong de go duong dan), o tim trong thu muc, khung
// trai loi tat, luoi bieu tuong lon hoac danh sach chi tiet, o duong dan va nut Chon / Huy o duoi.
// Danh sach lay qua kenh dieu khien nguoc cua agent (server -> agent): may tram khong mo cong nao.
import { api, dialog, fmtBytes, fmtDate, fmtInt, h, icon, store } from "./lib.js";

const VIEW_KEY = "bks-picker-view"; // "icons" | "details" - nho cach xem lan truoc
const SVGNS = "http://www.w3.org/2000/svg";

// --- bieu tuong kieu Explorer: hinh ve co dinh trong file nay (khong chen du lieu tu may tram vao markup)
const PAGE = '<path class="p-page" d="M12 5h17l10 10v27a2 2 0 0 1-2 2H12a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z"/>' +
  '<path class="p-fold" d="M29 5v8a2 2 0 0 0 2 2h8"/>';
const SHAPES = {
  folder: '<path class="f-back" d="M5 11.5A2.5 2.5 0 0 1 7.5 9h9.3a2.5 2.5 0 0 1 1.8.7l2.9 2.8h19A2.5 2.5 0 0 1 43 15v4H5z"/>' +
    '<path class="f-front" d="M5 18.5A2.5 2.5 0 0 1 7.5 16h33a2.5 2.5 0 0 1 2.5 2.5v18a2.5 2.5 0 0 1-2.5 2.5h-33A2.5 2.5 0 0 1 5 36.5z"/>',
  drive: '<path class="d-top" d="M9.5 21 13 12.2a2.5 2.5 0 0 1 2.3-1.6h17.4a2.5 2.5 0 0 1 2.3 1.6L38.5 21z"/>' +
    '<rect class="d-body" x="6" y="20.5" width="36" height="15" rx="3"/><path class="d-slot" d="M11 28h15"/>' +
    '<circle class="d-led" cx="36" cy="28" r="2"/>',
  pc: '<rect class="m-body" x="5" y="8" width="38" height="26" rx="3"/>' +
    '<rect class="m-screen" x="8" y="11" width="32" height="20" rx="1.5"/><path class="m-stand" d="M24 34v5M17 40h14"/>',
  desktop: '<rect class="m-body" x="5" y="8" width="38" height="26" rx="3"/>' +
    '<rect class="m-desk" x="8" y="11" width="32" height="20" rx="1.5"/><path class="m-stand" d="M24 34v5M17 40h14"/>',
  doc: PAGE + '<path class="p-doc" d="M16 23h16M16 28h16M16 33h11"/>',
  file: PAGE + '<path class="p-lines" d="M16 23h16M16 28h16M16 33h11"/>',
  download: '<circle class="i-dl" cx="24" cy="24" r="18"/><path class="i-arrow" d="M24 14v18M16.5 25l7.5 7.5 7.5-7.5"/>',
  image: '<rect class="i-img" x="5" y="9" width="38" height="30" rx="3"/><circle class="i-sun" cx="16" cy="19" r="4"/>' +
    '<path class="i-hill" d="M5 34 16 23l8 8 6-6 13 13v.2a2.8 2.8 0 0 1-2.8 2.8H7.8A2.8 2.8 0 0 1 5 36.2z"/>',
  user: '<circle class="i-user" cx="24" cy="16" r="8"/><path class="i-user" d="M8 42a16 16 0 0 1 32 0z"/>',
  users: '<circle class="i-user2" cx="31" cy="15" r="6.5"/><path class="i-user2" d="M22 39a13 13 0 0 1 22-9.4V39z"/>' +
    '<circle class="i-user" cx="18" cy="17" r="7.5"/><path class="i-user" d="M3 42a15 15 0 0 1 30 0z"/>',
};
// mau nhan duoi file (giong icon Office / PDF tren Windows)
const EXT_COLORS = [
  [/^(xlsx?|xlsm|xlsb|csv|ods)$/, "#1d6f42"], [/^(docx?|rtf|odt)$/, "#2b579a"], [/^(pptx?|odp)$/, "#c43e1c"],
  [/^pdf$/, "#d93025"], [/^(zip|rar|7z|tar|gz|bkup|iso)$/, "#a16207"], [/^(jpe?g|png|gif|bmp|webp|svg|heic|tiff?)$/, "#7c3aed"],
  [/^(mp4|mkv|avi|mov|wmv)$/, "#be185d"], [/^(mp3|wav|flac|m4a)$/, "#db2777"], [/^(exe|msi|bat|cmd|ps1|dll)$/, "#334155"],
  [/^(sql|bak|mdf|ldf|db|sqlite|accdb)$/, "#0f766e"], [/^(txt|log|md|ini|cfg|conf|json|xml|ya?ml|csv)$/, "#64748b"],
];
const QUICK_KIND = { desktop: "desktop", doc: "doc", download: "download", image: "image", user: "user", users: "users",
  drive: "drive" };

function extOf(name) {
  const m = /\.([0-9a-z]{1,6})$/i.exec(name || "");
  return m ? m[1].toLowerCase() : "";
}

function svgEl(tag, attrs) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

export function shellIcon(kind, name = "", cls = "") {
  const s = svgEl("svg", { viewBox: "0 0 48 48", class: `shell ${cls}`.trim(), "aria-hidden": "true" });
  s.innerHTML = SHAPES[kind] || SHAPES.file; // chi hinh co dinh o tren
  const ext = kind === "file" ? extOf(name) : "";
  const hit = ext && EXT_COLORS.find(([re]) => re.test(ext));
  if (hit) {
    const t = svgEl("text", { x: "19.5", y: "34.2", "text-anchor": "middle", class: "p-ext" });
    t.textContent = ext.toUpperCase().slice(0, 4); // ten file tu may tram: chi qua textContent
    s.append(svgEl("rect", { x: "6", y: "25.5", width: "27", height: "12", rx: "2", fill: hit[1] }), t);
  }
  return s;
}

function crumbsOf(path) {
  // "C:\Users\Duy" -> [["C:\", "C:\"], ["Users", "C:\Users"], ["Duy", "C:\Users\Duy"]]
  if (!path) return [];
  const isWin = /^[A-Za-z]:/.test(path);
  const sep = isWin ? "\\" : "/";
  const parts = path.split(/[\\/]+/).filter(Boolean);
  const out = [];
  let acc = isWin ? "" : "/";
  parts.forEach((p, i) => {
    if (isWin && i === 0) acc = `${p}\\`;
    else acc = acc.endsWith(sep) ? acc + p : acc + sep + p;
    out.push([isWin && i === 0 ? `${p}\\` : p, acc]);
  });
  return out;
}

function parentOf(p) {
  if (!p) return null;
  const t = p.replace(/[\\/]+$/, "");
  if (!t || /^[A-Za-z]:$/.test(t)) return ""; // o dia -> danh sach o
  const i = Math.max(t.lastIndexOf("\\"), t.lastIndexOf("/"));
  if (i < 0) return "";
  const up = t.slice(0, i);
  return /^[A-Za-z]:$/.test(up) ? `${up}\\` : (up || "/");
}

const norm = (p) => (p || "").replace(/[\\/]+$/, "").toLowerCase();
// tim khong dau: "hop dong" khop "Hợp đồng"
const fold = (s) => (s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[đĐ]/g, "d").toLowerCase();
const driveLabel = (name) => `Ổ đĩa (${name.replace(/[\\/]+$/, "")})`;
const labelOf = (e) => (e.is_drive ? driveLabel(e.name) : e.name);
const kindOf = (e) => (e.is_drive ? "drive" : e.dir ? "folder" : "file");

function typeOf(e) {
  if (e.is_drive) return "Ổ đĩa";
  if (e.dir) return "Thư mục";
  const x = extOf(e.name);
  return x ? `File ${x.toUpperCase()}` : "File";
}

const byName = (a, b) => a.name.localeCompare(b.name, "vi", { numeric: true, sensitivity: "base" });
const SORTS = {
  name: byName,
  mtime: (a, b) => (a.mtime || "").localeCompare(b.mtime || "") || byName(a, b),
  type: (a, b) => typeOf(a).localeCompare(typeOf(b), "vi") || byName(a, b),
  size: (a, b) => ((a.size || 0) - (b.size || 0)) || byName(a, b),
};

// mode "file": hien ca file, nhan dup vao file la chon file do (van chon duoc thu muc bang nut duoi).
export function pickFile(opts = {}) {
  return pickFolder({ title: "Chọn file hoặc thư mục trên máy agent", ...opts, mode: "file" });
}

// agentId: duyet o dia cua DUNG may do (mac dinh: may dau tien dang ket noi - giao dien cu); agentName: ten hien o
// dau thanh dia chi.
export function pickFolder({ title = "Chọn thư mục trên máy agent", initial = "", mode = "folder", agentId = null,
  agentName = "" } = {}) {
  const base = agentId ? `/api/ui/agents/${encodeURIComponent(agentId)}/fs` : "/api/ui/fs";
  const fileMode = mode === "file";
  const rootLabel = agentName || "Máy trạm";
  return new Promise((resolve) => {
    let current = "";        // thu muc dang xem ("" = cac o dia cua may)
    let parentPath = null;   // agent tra ve; chua co thi tinh tu duong dan
    let items = [];          // muc cua thu muc dang xem: { name, path, dir, is_drive, size, mtime }
    let shown = [];          // sau khi loc + sap xep
    let more = 0;            // so file agent khong gui (qua gioi han)
    let sel = -1;            // vi tri muc dang chon trong `shown`
    let filter = "";
    let sortKey = "name";
    let sortDir = 1;
    let view = store.get(VIEW_KEY, "icons") === "details" ? "details" : "icons";
    let quick = [];
    let ctrl = null;
    let chosen = null;
    const hist = [];
    let hi = -1;

    const tool = (name, label, cls = "") => h("button", { class: "xp-tool", type: "button", title: label,
      "aria-label": label }, icon(name, cls));
    const backBtn = tool("up", "Quay lại (Alt+←)", "rot-l");
    const fwdBtn = tool("up", "Tiến tới (Alt+→)", "rot-r");
    const upBtn = tool("up", "Lên thư mục cha (Alt+↑)");
    const crumbs = h("div", { class: "xp-crumbs" });
    const addrIn = h("input", { class: "xp-addr-in", hidden: true, spellcheck: "false", autocomplete: "off",
      "aria-label": "Đường dẫn" });
    const reloadBtn = tool("refresh", "Tải lại (F5)");
    const addr = h("div", { class: "xp-addr", title: "Bấm vào chỗ trống để gõ đường dẫn" },
      shellIcon("pc", "", "sm"), crumbs, addrIn, reloadBtn);
    const searchIn = h("input", { class: "xp-search-in", type: "search", spellcheck: "false", autocomplete: "off",
      "aria-label": "Tìm trong thư mục đang xem" });
    const viewIcons = h("button", { type: "button", class: "xp-seg", title: "Biểu tượng lớn" },
      icon("grid", "ico-sm"), "Biểu tượng");
    const viewDetails = h("button", { type: "button", class: "xp-seg", title: "Danh sách chi tiết" },
      icon("list", "ico-sm"), "Chi tiết");
    const nav = h("nav", { class: "xp-nav", "aria-label": "Lối tắt" });
    const pane = h("div", { class: "xp-pane" });
    const status = h("div", { class: "xp-status", "aria-live": "polite" });
    const nameIn = h("input", { class: "input xp-name-in", spellcheck: "false", autocomplete: "off", value: initial || "",
      placeholder: "Gõ đường dẫn, vd D:\\DuLieu", "aria-label": fileMode ? "Tên file hoặc thư mục" : "Thư mục" });
    const chooseBtn = h("button", { class: "btn btn-primary", type: "button" }, fileMode ? "Chọn" : "Chọn thư mục");
    const cancelBtn = h("button", { class: "btn", type: "button" }, "Huỷ");

    const body = h("div", { class: "xp" },
      h("div", { class: "xp-bar" }, backBtn, fwdBtn, upBtn, addr,
        h("label", { class: "xp-search" }, icon("search", "ico-sm"), searchIn)),
      h("div", { class: "xp-cmd" },
        h("span", { class: "xp-hint", text: fileMode ? "Nhấn đúp vào thư mục để mở, vào file để chọn"
          : "Nhấn đúp vào thư mục để mở" }),
        h("div", { class: "xp-segs", role: "group", "aria-label": "Cách xem" }, viewIcons, viewDetails)),
      h("div", { class: "xp-main" }, nav, pane),
      status);
    const foot = [h("label", { class: "xp-name" }, h("span", { text: fileMode ? "Tên file:" : "Thư mục:" }), nameIn),
      chooseBtn, cancelBtn];
    const dlg = dialog({ title, body, actions: foot, wide: true,
      onClose: () => { if (ctrl) ctrl.abort(); resolve(chosen); } });
    dlg.classList.add("xp-dlg");

    // --- thanh dia chi: bam tung cap; bam cho trong -> go duong dan
    function renderAddr() {
      const segs = [[rootLabel, ""], ...crumbsOf(current).map(([label, p], i) =>
        [i === 0 && /^[A-Za-z]:\\$/.test(label) ? driveLabel(label) : label, p])];
      crumbs.replaceChildren(...segs.flatMap(([label, p], i) => {
        const b = h("button", { type: "button", class: "xp-crumb", title: p || rootLabel }, label);
        b.addEventListener("click", (ev) => { ev.stopPropagation(); go(p); });
        return i ? [h("span", { class: "xp-sep", "aria-hidden": "true" }, "›"), b] : [b];
      }));
      searchIn.placeholder = `Tìm trong ${segs[segs.length - 1][0]}`;
      requestAnimationFrame(() => { // duong dan dai: an bot cap dau nhu Explorer, luon giu cap cuoi
        const kids = [...crumbs.children];
        let k = 0;
        while (crumbs.scrollWidth > crumbs.clientWidth && k < kids.length - 1) kids[k++].hidden = true;
        if (k && kids[k].classList.contains("xp-sep")) kids[k++].hidden = true; // khong de "« ›"
        if (k) crumbs.prepend(h("span", { class: "xp-sep", title: current, "aria-hidden": "true" }, "«"));
      });
    }

    function editAddr() {
      crumbs.hidden = true;
      addrIn.hidden = false;
      addr.classList.add("editing");
      addrIn.value = current;
      addrIn.focus();
      addrIn.select();
    }

    function endEdit() {
      addrIn.hidden = true;
      crumbs.hidden = false;
      addr.classList.remove("editing");
    }

    function renderNav() {
      const cur = norm(current);
      const item = (kind, label, p, sub = false) => h("button", { type: "button", class: `xp-nav-item${sub ? " sub" : ""}`,
        title: p || rootLabel, "aria-current": (p === "" ? current === "" : current !== "" && norm(p) === cur) ? "true" : null,
        onclick: () => go(p) }, shellIcon(kind, "", "sm"), h("span", { class: "truncate", text: label }));
      const places = quick.filter((q) => q.icon !== "drive");
      const drives = quick.filter((q) => q.icon === "drive");
      nav.replaceChildren(...places.map((q) => item(QUICK_KIND[q.icon] || "folder", q.name, q.path)),
        places.length ? h("div", { class: "xp-nav-sep" }) : null,
        item("pc", rootLabel, ""), ...drives.map((q) => item("drive",
          /^[A-Za-z]:[\\/]?$/.test(q.path || "") ? driveLabel(q.path) : q.name, q.path, true)));
    }

    function syncTools() {
      backBtn.disabled = hi <= 0;
      fwdBtn.disabled = hi >= hist.length - 1;
      upBtn.disabled = current === "";
      chooseBtn.disabled = !nameIn.value.trim();
    }

    // --- danh sach
    function msg(text, loading = false) {
      return h("div", { class: "xp-msg" }, loading ? icon("loader", "spin") : null, h("span", { text }));
    }

    function render() {
      const f = fold(filter);
      const sort = SORTS[sortKey];
      shown = (f ? items.filter((e) => fold(labelOf(e)).includes(f)) : items.slice())
        .sort((a, b) => (b.dir - a.dir) || sortDir * sort(a, b)); // thu muc truoc nhu Explorer
      if (sel >= shown.length) sel = -1;
      viewIcons.setAttribute("aria-pressed", String(view === "icons"));
      viewDetails.setAttribute("aria-pressed", String(view === "details"));
      if (!shown.length) {
        pane.replaceChildren(msg(filter ? `Không có mục nào khớp “${filter}”.` : fileMode ? "Thư mục trống."
          : "Không có thư mục con. Bấm “Chọn thư mục” để dùng thư mục đang mở."));
      } else if (view === "icons") {
        pane.replaceChildren(h("div", { class: "xp-grid", role: "listbox", "aria-label": "Nội dung thư mục" },
          shown.map((e, i) => h("button", { type: "button", class: "xp-tile", role: "option", title: e.path,
            "data-i": String(i), "aria-selected": String(i === sel), tabindex: i === Math.max(sel, 0) ? "0" : "-1" },
          shellIcon(kindOf(e), e.name, "lg"), h("span", { class: "xp-label", text: labelOf(e) })))));
      } else {
        pane.replaceChildren(table());
      }
      renderStatus();
    }

    function table() {
      const th = (key, label, cls = "") => h("th", { class: cls,
        "aria-sort": sortKey === key ? (sortDir > 0 ? "ascending" : "descending") : "none" },
      h("button", { type: "button", class: "xp-th", onclick: () => {
        if (sortKey === key) sortDir = -sortDir;
        else { sortKey = key; sortDir = 1; }
        render();
      } }, label, sortKey === key ? h("span", { class: "xp-arrow", "aria-hidden": "true" }, sortDir > 0 ? "▲" : "▼") : null));
      return h("table", { class: "xp-table", role: "grid", "aria-label": "Nội dung thư mục" },
        h("thead", {}, h("tr", {}, th("name", "Tên"), th("mtime", "Ngày sửa"), th("type", "Loại"), th("size", "Kích thước", "num"))),
        h("tbody", {}, shown.map((e, i) => h("tr", { class: "xp-row", title: e.path, "data-i": String(i),
          "aria-selected": String(i === sel), tabindex: i === Math.max(sel, 0) ? "0" : "-1" },
        h("td", {}, h("span", { class: "xp-cell" }, shellIcon(kindOf(e), e.name, "sm"),
          h("span", { class: "truncate", text: labelOf(e) }))),
        h("td", {}, e.mtime ? fmtDate(e.mtime) : ""),
        h("td", {}, typeOf(e)),
        h("td", { class: "num" }, e.dir ? "" : fmtBytes(e.size))))));
    }

    function renderStatus() {
      const parts = [`${fmtInt(shown.length)} mục`];
      if (filter) parts.push(`lọc “${filter}” trong ${fmtInt(items.length)} mục`);
      if (sel >= 0 && shown[sel]) parts.push(`đã chọn: ${labelOf(shown[sel])}`);
      if (more) parts.push(`chỉ hiện ${fmtInt(items.filter((e) => !e.dir).length)} file đầu, còn ${fmtInt(more)} file`);
      status.textContent = parts.join("   ·   ");
    }

    function select(i, focus = true) {
      sel = i;
      for (const el of pane.querySelectorAll("[data-i]")) {
        const k = Number(el.dataset.i);
        el.setAttribute("aria-selected", String(k === i));
        el.tabIndex = k === Math.max(i, 0) ? 0 : -1;
      }
      const e = shown[i];
      nameIn.value = e && (e.dir || fileMode) ? e.path : current;
      if (e && focus) {
        const el = pane.querySelector(`[data-i="${i}"]`);
        if (el) { el.focus(); el.scrollIntoView({ block: "nearest" }); }
      }
      renderStatus();
      syncTools();
    }

    function activate(i) {
      const e = shown[i];
      if (!e) return;
      if (e.dir) go(e.path);
      else if (fileMode) { chosen = e.path; dlg.close(); }
    }

    function columns() {
      const tiles = [...pane.querySelectorAll(".xp-tile")];
      if (tiles.length < 2) return 1;
      const k = tiles.findIndex((el) => el.offsetTop !== tiles[0].offsetTop);
      return k < 0 ? tiles.length : k;
    }

    // --- di chuyen
    // fallback: duong dan ban dau la file / chua ton tai -> mo thu muc cha va chon san no (nhu hop Open);
    // keepName: giu chu nguoi dung da go trong o duoi khi khong tim thay muc do.
    async function go(path, push = true, reselect = null, fallback = false, keepName = null) {
      path = path == null ? "" : String(path).trim();
      if (push && !(hi >= 0 && hist[hi] === path)) {
        hist.splice(hi + 1);
        hist.push(path);
        hi = hist.length - 1;
      }
      current = path;
      parentPath = null;
      items = [];
      more = 0;
      sel = -1;
      filter = "";
      searchIn.value = "";
      nameIn.value = keepName || current;
      endEdit();
      renderAddr();
      renderNav();
      syncTools();
      pane.replaceChildren(msg("Đang mở…", true));
      status.textContent = "";
      if (ctrl) ctrl.abort();
      const mine = new AbortController();
      ctrl = mine;
      try {
        const d = await api(`${base}/list?path=${encodeURIComponent(path)}`, { signal: mine.signal });
        if (mine !== ctrl) return;
        if (d.error) throw Object.assign(new Error(d.error), { fromAgent: true });
        current = d.current == null ? current : d.current; // agent chuan hoa duong dan (vd d:/ketoan -> d:\ketoan)
        hist[hi] = current;
        parentPath = d.parent == null ? null : d.parent;
        items = [...(d.folders || []).map((f) => ({ ...f, dir: true })),
          ...(fileMode ? d.files || [] : []).map((f) => ({ ...f, dir: false }))];
        more = fileMode ? d.more_files || 0 : 0;
        nameIn.value = keepName || current;
        renderAddr();
        renderNav();
        syncTools();
        render();
        const back = reselect ? shown.findIndex((e) => norm(e.path) === norm(reselect)) : -1;
        if (back >= 0) select(back);
      } catch (e) {
        if (e.name === "AbortError" || mine !== ctrl) return;
        const up = fallback && e.fromAgent ? parentOf(path) : null; // loi mang / API: bao luon, khong lui
        if (up != null && norm(up) !== norm(path)) { go(up, false, path, true, keepName || path); return; }
        pane.replaceChildren(msg(e.message),
          h("p", { class: "xp-msg subtle", text: `Vẫn có thể gõ đường dẫn ở ô dưới rồi bấm “${chooseBtn.textContent}”.` }));
      }
    }

    const goBack = () => { if (hi > 0) { const from = current; hi--; go(hist[hi], false, from); } };
    const goFwd = () => { if (hi < hist.length - 1) { hi++; go(hist[hi], false); } };
    const goUp = () => {
      if (current === "") return;
      const p = parentPath != null ? parentPath : parentOf(current);
      if (p != null) go(p, true, current); // len cha: chon san thu muc vua roi (nhu Explorer)
    };

    async function loadQuick() {
      try {
        quick = (await api(`${base}/quick`)).quick_picks || [];
      } catch {
        quick = []; // khong co loi tat van duyet duoc bang thanh dia chi
      }
      renderNav();
    }

    function choose() {
      const v = nameIn.value.trim();
      if (!v) return;
      chosen = v;
      dlg.close();
    }

    // --- su kien
    backBtn.addEventListener("click", goBack);
    fwdBtn.addEventListener("click", goFwd);
    upBtn.addEventListener("click", goUp);
    reloadBtn.addEventListener("click", (ev) => { ev.stopPropagation(); go(current, false); });
    addr.addEventListener("click", (ev) => {
      if (!ev.target.closest(".xp-crumb, .xp-tool, .xp-addr-in")) editAddr();
    });
    addrIn.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); go(addrIn.value); }
      else if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); endEdit(); }
    });
    addrIn.addEventListener("blur", endEdit);
    searchIn.addEventListener("input", () => { filter = searchIn.value.trim(); sel = -1; render(); });
    searchIn.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && searchIn.value) {
        ev.preventDefault();
        ev.stopPropagation();
        searchIn.value = "";
        filter = "";
        render();
      } else if (ev.key === "ArrowDown" && shown.length) {
        ev.preventDefault();
        select(0);
      }
    });
    viewIcons.addEventListener("click", () => { view = "icons"; store.set(VIEW_KEY, view); render(); });
    viewDetails.addEventListener("click", () => { view = "details"; store.set(VIEW_KEY, view); render(); });
    pane.addEventListener("click", (ev) => {
      const el = ev.target.closest("[data-i]");
      if (el) select(Number(el.dataset.i));
      else if (!ev.target.closest("thead")) select(-1, false); // bam cho trong: bo chon, dung thu muc dang mo
    });
    pane.addEventListener("dblclick", (ev) => {
      const el = ev.target.closest("[data-i]");
      if (el) activate(Number(el.dataset.i));
    });
    pane.addEventListener("keydown", (ev) => {
      if (ev.altKey || ev.ctrlKey || ev.metaKey || !shown.length) return;
      const n = shown.length;
      let i = sel;
      switch (ev.key) {
        case "ArrowRight": if (view !== "icons") return; i = Math.min(n - 1, i + 1); break;
        case "ArrowLeft": if (view !== "icons") return; i = Math.max(0, i - 1); break;
        case "ArrowDown": i = i < 0 ? 0 : Math.min(n - 1, i + (view === "icons" ? columns() : 1)); break;
        case "ArrowUp": i = i < 0 ? 0 : Math.max(0, i - (view === "icons" ? columns() : 1)); break;
        case "Home": i = 0; break;
        case "End": i = n - 1; break;
        case "Enter": if (sel >= 0) { ev.preventDefault(); activate(sel); } return;
        case "Backspace": ev.preventDefault(); goUp(); return;
        default: {
          if (ev.key.length !== 1 || ev.key === " ") return;
          const c = fold(ev.key); // go chu cai: nhay toi muc bat dau bang chu do
          const hit = [...shown.keys()].map((k) => (k + sel + 1) % n).find((k) => fold(labelOf(shown[k])).startsWith(c));
          if (hit == null) return;
          i = hit;
        }
      }
      ev.preventDefault();
      select(i);
    });
    dlg.addEventListener("keydown", (ev) => {
      const k = ev.key.toLowerCase();
      if (ev.altKey && ev.key === "ArrowLeft") { ev.preventDefault(); goBack(); }
      else if (ev.altKey && ev.key === "ArrowRight") { ev.preventDefault(); goFwd(); }
      else if (ev.altKey && ev.key === "ArrowUp") { ev.preventDefault(); goUp(); }
      else if (ev.key === "F5") { ev.preventDefault(); go(current, false); } // khong tai lai ca trang
      else if ((ev.ctrlKey && k === "l") || (ev.altKey && k === "d")) { ev.preventDefault(); editAddr(); }
      else if ((ev.ctrlKey && k === "e") || ev.key === "F3") { ev.preventDefault(); searchIn.focus(); }
    });
    nameIn.addEventListener("input", syncTools);
    nameIn.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); choose(); } });
    chooseBtn.addEventListener("click", choose);
    cancelBtn.addEventListener("click", () => dlg.close());

    loadQuick();
    go(initial || "", true, null, Boolean(initial));
    nameIn.value = initial || "";
    syncTools();
    nameIn.focus();
  });
}
