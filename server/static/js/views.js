// Cac man hinh. Moi view tra ve { el, destroy }.
import {
  ALL_COMPONENTS, COMPONENTS, JOB_TYPE, api, busy, compLabel, confirmDialog, copyText, dialog, emptyState,
  field, fmtBytes, fmtDate, fmtDuration, fmtInt, fmtRelative, h, icon, jobTitle, secondsBetween, skeletonRows,
  statusPill, store, toast,
} from "./lib.js";
import { browseBackup } from "./browse.js";
import { pickFile, pickFolder } from "./picker.js";
import { renderSettingsExtras } from "./views_v2.js";

const PRESET_KEY = "bks-last-backup";
const NET = ALL_COMPONENTS.filter((c) => COMPONENTS[c].group !== "data");

export function pageHead(title, lead, ...actions) {
  return h("header", { class: "page-head" },
    h("div", {}, h("h1", { text: title }), lead ? h("p", { class: "lead", text: lead }) : null),
    actions.length ? h("div", { class: "page-actions" }, actions) : null);
}

export function compSummary(comps) {
  if (!comps || !comps.length) return h("span", { class: "subtle" }, "–");
  if (ALL_COMPONENTS.every((c) => comps.includes(c))) return h("span", { class: "chip" }, "Toàn bộ");
  const shown = comps.slice(0, 3).map((c) => h("span", { class: "chip", text: compLabel(c) }));
  if (comps.length > 3) shown.push(h("span", { class: "chip", text: `+${comps.length - 3}` }));
  return h("span", { class: "chips" }, shown);
}

export function agentOnline(ov) {
  const a = (ov && ov.agents) || [];
  return a.find((x) => x.online) || null;
}

export async function startBackup(ctx, preset, btn) {
  if (btn && btn.disabled) return null;     // dang gui -> bo qua lan bam them
  if (btn) busy(btn, true, "Đang gửi…");
  try {
    const r = await api("/api/ui/backups", { method: "POST", body: preset });
    store.set(PRESET_KEY, preset);
    toast(`Đã tạo tác vụ sao lưu #${r.job.id}`);
    ctx.refresh();
    return r.job;
  } catch (e) {
    toast(e.message, "err");
    return null;
  } finally {
    if (btn) busy(btn, false);
  }
}

// Sao luu file = CHEP nguyen file/thu muc ra noi chi dinh; da co ban cu thi thay the hoac luu ban moi.
const looksFile = (p) => /\.[A-Za-z0-9]{1,8}$/.test(p.replace(/[\\/]+$/, ""));
const baseName = (p) => p.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || p;

export function copyEditor(opts, onChange) {
  // opts = { paths: [], dest: "", copy_mode: "replace" | "new" } - sua truc tiep
  opts.paths = opts.paths || [];
  opts.copy_mode = opts.copy_mode === "new" ? "new" : "replace";
  const wrap = h("div", { class: "copy-editor" });
  const destInput = h("input", { class: "input", value: opts.dest || "", placeholder: "vd E:\\Backup  (hoặc E:\\Backup\\baocao.docx khi chỉ chép 1 file)",
    "aria-label": "Nơi lưu", oninput: () => { opts.dest = destInput.value.trim(); preview(); onChange(); } });
  const destPick = h("button", { class: "btn", type: "button", onclick: async () => {
    const p = await pickFolder({ title: "Chọn thư mục để lưu bản sao lưu", initial: opts.dest || "" });
    if (p) { destInput.value = p; opts.dest = p; preview(); onChange(); }
  } }, icon("folder", "ico-sm"), "Chọn…");
  const modeSeg = h("div", { class: "segmented", role: "radiogroup", "aria-label": "Khi đã có bản cũ" },
    [["replace", "Thay thế bản cũ"], ["new", "Lưu thành bản mới"]].map(([v, l]) => h("label", {},
      h("input", { type: "radio", name: `cmode-${Math.random().toString(36).slice(2)}`, value: v, checked: opts.copy_mode === v,
        onchange: () => { opts.copy_mode = v; preview(); onChange(); } }), h("span", { text: l }))));
  const srcBox = h("div");
  const prev = h("ul", { class: "path-list copy-preview" });

  function preview() {
    const d = (opts.dest || "").replace(/[\\/]+$/, "");
    if (!d || !opts.paths.length) { prev.replaceChildren(); prev.hidden = true; return; }
    prev.hidden = false;
    const exact = opts.paths.length === 1 && looksFile(opts.paths[0]) && looksFile(d);
    const stamp = "_<ngày giờ>";
    prev.replaceChildren(...opts.paths.map((p) => {
      const name = baseName(p);
      const isF = looksFile(p);
      let target = exact ? d : `${d}\\${name}`;
      if (opts.copy_mode === "new" && !exact) {
        target = isF ? `${d}\\${name.replace(/(\.[^.]+)$/, `${stamp}$1`)}` : `${d}\\${name}${stamp}`;
      }
      return h("li", {}, icon(isF ? "file" : "folder", "ico-sm"), h("code", { text: `${name}  →  ${target}${isF ? "" : "\\"}`, title: target }));
    }));
  }

  function renderSources() {
    const items = opts.paths.map((p, i) => h("li", {},
      icon(looksFile(p) ? "file" : "folder", "ico-sm"), h("code", { text: p, title: p }),
      h("button", { class: "btn btn-ghost btn-sm btn-icon", type: "button", "aria-label": `Bỏ ${p}`,
        onclick: () => { opts.paths.splice(i, 1); renderSources(); onChange(); } }, icon("x", "ico-sm"))));
    const addDir = h("button", { class: "btn btn-sm", type: "button", onclick: async () => {
      const p = await pickFolder({ initial: opts.paths[opts.paths.length - 1] || "" });
      if (p && !opts.paths.includes(p)) { opts.paths.push(p); renderSources(); onChange(); }
    } }, icon("folder", "ico-sm"), "Thêm thư mục…");
    const addFile = h("button", { class: "btn btn-sm", type: "button", onclick: async () => {
      const last = opts.paths[opts.paths.length - 1] || "";
      const p = await pickFile({ initial: looksFile(last) ? last.replace(/[\\/][^\\/]*$/, "") : last });
      if (p && !opts.paths.includes(p)) { opts.paths.push(p); renderSources(); onChange(); }
    } }, icon("file", "ico-sm"), "Thêm file…");
    srcBox.replaceChildren(
      opts.paths.length ? h("ul", { class: "path-list" }, items)
        : h("div", { class: "info-note", style: { marginTop: "12px" } }, icon("info"), h("div", { text: "Chưa chọn file hoặc thư mục nào để sao lưu." })),
      h("div", { class: "btn-row", style: { marginTop: "12px" } }, addDir, addFile));
    preview();
  }
  renderSources();
  wrap.append(
    h("div", { class: "label", style: { marginTop: "12px" } }, "Nguồn"), srcBox,
    h("div", { class: "field", style: { marginTop: "16px" } }, h("label", { text: "Nơi lưu (trên máy agent)" }),
      h("div", { class: "input-row" }, destInput, destPick),
      h("span", { class: "hint", text: "Thư mục vẫn lưu thành thư mục, file vẫn giữ nguyên đuôi (.docx, .xlsx…) - không đóng gói." })),
    h("div", { class: "field", style: { marginTop: "12px" } }, h("span", { class: "label" }, "Nếu nơi lưu đã có bản cũ"), modeSeg,
      h("span", { class: "hint", text: "Thay thế: chép xong bản mới mới xoá bản cũ (lỗi giữa chừng vẫn còn bản cũ). Bản mới: thêm ngày giờ vào tên, giữ bản cũ." })),
    prev);
  return wrap;
}

export function copyReady(opts) {
  return !!(opts.paths && opts.paths.length && opts.dest);
}

function componentChecks(selected, onChange, { compact = false } = {}) {
  const make = (c) => {
    const cb = h("input", { type: "checkbox", value: c, checked: selected.has(c) });
    cb.addEventListener("change", () => { cb.checked ? selected.add(c) : selected.delete(c); onChange(); });
    return h("label", { class: "check-row" }, cb,
      h("span", {}, h("span", { class: "t", text: COMPONENTS[c].label }),
        compact ? null : h("span", { class: "d", style: { display: "block" }, text: COMPONENTS[c].desc })));
  };
  return { make, sync: (root) => root.querySelectorAll("input[type=checkbox][value]").forEach((cb) => { cb.checked = selected.has(cb.value); }) };
}

// --- SAO LUU (tao moi)
export function backupView(ctx) {
  const saved = store.get(PRESET_KEY, null);
  const selected = new Set(saved ? saved.components : ALL_COMPONENTS);
  const copy = { paths: saved && saved.paths ? [...saved.paths] : [], dest: (saved && saved.dest) || "",
    copy_mode: (saved && saved.copy_mode) || "replace" };
  const checks = componentChecks(selected, () => update());

  const presets = [["all", "Toàn bộ"], ["data", "Chỉ dữ liệu"], ["net", "Chỉ cấu hình hệ thống"], ["custom", "Tuỳ chọn"]];
  const seg = h("div", { class: "segmented", role: "radiogroup", "aria-label": "Mẫu chọn nhanh" },
    presets.map(([v, label]) => h("label", {}, h("input", { type: "radio", name: "preset", value: v,
      onchange: () => applyPreset(v) }), h("span", { text: label }))));

  const filesBox = h("div");
  const filesCheck = checks.make("files");
  const netGrid = h("div", { class: "check-grid" }, NET.map((c) => checks.make(c)));
  const fullNote = h("div", { class: "info-note", style: { marginTop: "16px" } }, icon("info"),
    h("div", { text: "Khi chọn toàn bộ, agent sao lưu thêm CSDL SQL Server (nếu có) và các khoá Windows Registry quan trọng." }));
  const summary = h("div", { class: "muted" });
  const submit = h("button", { class: "btn btn-primary", type: "submit" }, icon("upload"), "Bắt đầu sao lưu");

  const form = h("form", { class: "view", onsubmit: async (e) => {
    e.preventDefault();
    const comps = ALL_COMPONENTS.filter((c) => selected.has(c));
    const body = { components: comps };
    if (selected.has("files")) Object.assign(body, { paths: [...copy.paths], dest: copy.dest, copy_mode: copy.copy_mode });
    const job = await startBackup(ctx, body, submit);
    if (job) location.hash = "#/";
  } },
    pageHead("Sao lưu", "File và thư mục được chép nguyên dạng ra nơi bạn chọn. Cấu hình mạng, router và hệ thống được nén, mã hoá rồi gửi về kho."),
    h("section", { class: "panel" },
      h("div", { class: "panel-head" }, h("h2", { text: "Thành phần" }), seg),
      h("div", { class: "panel-body" },
        h("fieldset", {}, h("legend", {}, icon("folder", "ico-sm"), "File và thư mục"), filesCheck, filesBox),
        h("fieldset", {}, h("legend", {}, icon("network", "ico-sm"), "Cấu hình mạng và hệ thống"), netGrid),
        fullNote)),
    h("div", { class: "sticky-foot" }, summary, submit));

  function applyPreset(v) {
    if (v === "custom") return;
    selected.clear();
    (v === "all" ? ALL_COMPONENTS : v === "data" ? ["files"] : NET).forEach((c) => selected.add(c));
    checks.sync(form);
    update();
  }

  function update() {
    const n = selected.size;
    const full = n === ALL_COMPONENTS.length;
    const which = full ? "all" : n === 1 && selected.has("files") ? "data"
      : !selected.has("files") && NET.every((c) => selected.has(c)) ? "net" : "custom";
    form.querySelectorAll("input[name=preset]").forEach((r) => { r.checked = r.value === which; });
    if (selected.has("files") && !filesBox.firstChild) filesBox.replaceChildren(copyEditor(copy, () => update()));
    if (!selected.has("files")) filesBox.replaceChildren();
    fullNote.hidden = !full;
    const needCopy = selected.has("files") && !copyReady(copy);
    submit.disabled = n === 0 || needCopy;
    const parts = [`${n}/${ALL_COMPONENTS.length} thành phần`];
    if (selected.has("files")) parts.push(needCopy ? "chọn nguồn và nơi lưu" : `${copy.paths.length} mục → ${copy.dest}`);
    if (!agentOnline(ctx.state.overview)) parts.push("agent chưa kết nối (tác vụ sẽ chờ)");
    summary.textContent = n ? parts.join(" · ") : "Chọn ít nhất một thành phần";
  }
  update();
  return { el: form, destroy() {} };
}

// --- ban sao luu + khoi phuc
export function backupsView(ctx, param) {
  const search = h("input", { class: "input", type: "search", placeholder: "Tìm theo ngày, tên file, thành phần", "aria-label": "Tìm" });
  const count = h("span", { class: "subtle" });
  const body = h("div", {}, skeletonRows(4));
  const el = h("div", { class: "view" },
    pageHead("Bản sao lưu", "Chọn một bản để xem chi tiết và khôi phục. Nên chạy thử trước để xem những gì sẽ thay đổi.",
      count, h("div", { class: "search" }, icon("search", "ico-sm"), search)),
    h("section", { class: "panel" }, body));
  let all = [];
  let openId = param ? Number(param) : null;

  function restoreBox(b) {
    const hasFiles = b.components.includes("files");
    const hasSys = b.components.some((c) => c !== "files");
    let target = "";
    const targetLabel = h("code", { class: "truncate" });
    const pickBtn = h("button", { class: "btn btn-sm", type: "button" }, icon("folder", "ico-sm"), "Chọn…");
    const otherRow = h("div", { class: "input-row", style: { alignItems: "center", marginTop: "8px" } }, targetLabel, pickBtn);
    const where = h("div", { class: "segmented", role: "radiogroup", "aria-label": "Khôi phục về" },
      [["orig", "Vị trí ban đầu"], ["other", "Thư mục khác"]].map(([v, l]) => h("label", {},
        h("input", { type: "radio", name: `where-${b.id}`, value: v, checked: v === "orig", onchange: () => sync() }),
        h("span", { text: l }))));
    const sysCb = h("input", { type: "checkbox", checked: hasSys });
    const delCb = h("input", { type: "checkbox" });
    const sysOpt = h("label", { class: "check-row option" }, sysCb, h("span", {},
      h("span", { class: "t", text: "Áp dụng lại cấu hình mạng và hệ thống" }),
      h("span", { class: "d", style: { display: "block" }, text: "IP, tường lửa, route… đặt lại như lúc sao lưu. Kết nối có thể bị gián đoạn vài giây." })));
    const delOpt = h("label", { class: "check-row option" }, delCb, h("span", {},
      h("span", { class: "t", text: "Xoá file không có trong bản sao lưu" }),
      h("span", { class: "d", style: { display: "block" }, text: "File tạo sau thời điểm sao lưu trong các thư mục này sẽ bị xoá. Mặc định tắt." })));
    const dryBtn = h("button", { class: "btn", type: "button" }, icon("eye"), "Chạy thử");
    const goBtn = h("button", { class: "btn btn-primary", type: "button" }, icon("restore"), "Khôi phục…");

    pickBtn.addEventListener("click", async () => {
      const p = await pickFolder({ title: "Khôi phục vào thư mục" });
      if (p) { target = p; sync(); }
    });

    function mode() { return where.querySelector("input:checked").value; }
    function sync() {
      const other = mode() === "other";
      otherRow.hidden = !other;
      targetLabel.textContent = target || "(chưa chọn thư mục)";
      sysOpt.hidden = !hasSys || other;
      delOpt.hidden = !hasFiles || other;
      goBtn.disabled = other && !target;
      dryBtn.disabled = other;
    }

    let inFlight = false;
    async function run(dry) {
      if (inFlight) return;             // chong bam 2 lan / bam lien tiep
      inFlight = true;
      try { await runOnce(dry); } finally { inFlight = false; }
    }

    async function runOnce(dry) {
      const other = mode() === "other";
      const payload = { dry_run: dry, target_dir: other ? target : null,
        restore_system: !other && hasSys && sysCb.checked, delete_extra: !other && hasFiles && delCb.checked };
      if (!dry) {
        const items = [];
        if (hasFiles) items.push(other ? `Chép toàn bộ ${fmtInt(b.files)} file vào ${target}` :
          b.kind === "copy" ? `Chép lại từ ${(b.copy || {}).dest} các file bị thiếu hoặc khác về vị trí gốc` :
            "Ghi lại các file bị thiếu hoặc khác so với bản sao lưu");
        if (payload.delete_extra) items.push("XOÁ các file không có trong bản sao lưu");
        if (payload.restore_system) items.push("Đặt lại cấu hình mạng/hệ thống như lúc sao lưu");
        const ok = await confirmDialog({ title: "Khôi phục từ bản sao lưu?",
          message: `Bản ngày ${fmtDate(b.created_at)}. Những việc sẽ làm:`, items,
          confirmLabel: "Khôi phục", danger: payload.delete_extra || payload.restore_system });
        if (!ok) return;
      }
      const btn = dry ? dryBtn : goBtn;
      busy(btn, true, "Đang gửi…");
      try {
        const r = await api(`/api/ui/backups/${b.id}/restore`, { method: "POST", body: payload });
        toast(dry ? `Đã tạo tác vụ chạy thử #${r.job.id} - kết quả hiện ở Tổng quan` : `Đã tạo tác vụ khôi phục #${r.job.id}`);
        ctx.refresh();
        location.hash = "#/";
      } catch (e) { toast(e.message, "err"); } finally { busy(btn, false); }
    }
    dryBtn.addEventListener("click", () => run(true));
    goBtn.addEventListener("click", () => run(false));

    const box = h("div", { class: "restore-box" }, h("h3", { text: "Khôi phục từ bản này" }),
      h("div", { class: "label", style: { marginBottom: "8px" } }, "Khôi phục về"), where, otherRow,
      h("div", { style: { marginTop: "16px" } }, sysOpt, delOpt),
      h("div", { class: "btn-row" }, dryBtn, goBtn));
    queueMicrotask(sync);
    return box;
  }

  function copyDetail(b) {
    const c = b.copy || {};
    const st = b.stats || {};
    const facts = [
      ["Kiểu", "Sao chép ra nơi chỉ định"],
      ["Nơi lưu", h("code", { text: c.dest || "–" })],
      ["Chế độ", c.mode === "new" ? "Lưu thành bản mới" : "Thay thế bản cũ"],
      ["Số file", fmtInt(b.files)],
      ["Dung lượng", fmtBytes(b.source_bytes)],
      ["Thời gian chạy", st.seconds != null ? fmtDuration(st.seconds) : "–"],
    ];
    if (c.skipped) facts.push(["File bỏ qua", `${fmtInt(c.skipped)} (không đọc được)`]);
    return h("tr", { class: "detail" }, h("td", { colspan: "6" }, h("div", { class: "detail-grid" },
      h("div", {},
        h("dl", { class: "facts" }, facts.map(([k, v]) => h("div", {}, h("dt", { text: k }), h("dd", {}, v)))),
        h("div", { style: { marginTop: "16px" } }, h("div", { class: "label", style: { marginBottom: "6px" } }, "Đã chép"),
          h("ul", { class: "path-list" }, (c.items || []).map((it) => h("li", {}, icon(it.kind === "file" ? "file" : "folder", "ico-sm"),
            h("code", { text: `${it.source}  →  ${it.target}`, title: it.target }),
            it.replaced ? h("span", { class: "chip", text: "thay bản cũ" }) : null))))),
      restoreBox(b))));
  }

  function detailRow(b) {
    if (b.kind === "copy") return copyDetail(b);
    const st = b.stats || {};
    const facts = [
      ["Tên file", h("code", { text: b.filename })],
      ["Kiểu", b.backup_type === "full" ? "Toàn bộ" : "Chọn lọc"],
      ["Số file", fmtInt(b.files)],
      ["Dữ liệu gốc", fmtBytes(b.source_bytes)],
      ["Sau nén + mã hoá", fmtBytes(b.size)],
      ["Thời gian chạy", st.seconds != null ? fmtDuration(st.seconds) : "–"],
    ];
    if (st.skipped) facts.push(["File bỏ qua", `${fmtInt(st.skipped)} (không đọc được)`]);
    if (st.engine === "v2") {
      facts[4] = ["Dữ liệu mới gửi lên kho", fmtBytes(b.size)];
      facts.push(["Động cơ", "v2 (khử trùng lặp, AES-GCM)"], ["Mẩu mới / tổng", `${fmtInt(st.chunks_new)} / ${fmtInt(st.chunks)}`]);
    }
    return h("tr", { class: "detail" }, h("td", { colspan: "6" }, h("div", { class: "detail-grid" },
      h("div", {},
        h("dl", { class: "facts" }, facts.map(([k, v]) => h("div", {}, h("dt", { text: k }), h("dd", {}, v)))),
        h("div", { style: { marginTop: "20px" } }, h("div", { class: "label", style: { marginBottom: "6px" } }, "Thành phần"),
          h("div", { class: "chips" }, b.components.map((c) => h("span", { class: "chip", text: compLabel(c) })))),
        b.paths && b.paths.length ? h("div", { style: { marginTop: "16px" } },
          h("div", { class: "label", style: { marginBottom: "6px" } }, "Thư mục nguồn"),
          h("ul", { class: "path-list" }, b.paths.map((p) => h("li", {}, icon("folder", "ico-sm"), h("code", { text: p, title: p }))))) : null,
        b.kind === "v2" ? h("div", { style: { marginTop: "16px" } },
          h("button", { class: "btn", type: "button", onclick: () => browseBackup(ctx, b) }, icon("search", "ico-sm"),
            "Xem file và tải từng file…"),
          h("p", { class: "subtle", style: { marginTop: "6px" },
            text: "Xem tên file trong bản này; nội dung chỉ được giải mã khi tải về máy nhận." })) : null),
      restoreBox(b))));
  }

  function render() {
    const q = search.value.trim().toLowerCase();
    const rows = all.filter((b) => !q || [fmtDate(b.created_at), b.filename, ...b.components.map(compLabel)]
      .join(" ").toLowerCase().includes(q));
    count.textContent = all.length ? `${rows.length}/${all.length} bản` : "";
    if (!all.length) {
      body.replaceChildren(emptyState("archive", "Chưa có bản sao lưu nào",
        "Sau lần sao lưu đầu tiên, các bản sẽ hiện ở đây để khôi phục khi cần.",
        h("a", { class: "btn btn-primary", href: "#/sao-luu" }, icon("upload"), "Tạo bản sao lưu")));
      return;
    }
    if (!rows.length) {
      body.replaceChildren(emptyState("search", "Không có bản nào khớp", "Thử từ khoá khác, vd một ngày (14/10) hoặc “Tường lửa”."));
      return;
    }
    const tbody = h("tbody");
    for (const b of rows) {
      const open = b.id === openId;
      const tr = h("tr", { class: `row-click${open ? " open" : ""}`, tabindex: "0", "aria-expanded": String(open) },
        h("td", { class: "tnum nowrap" }, fmtDate(b.created_at)),
        h("td", {}, b.kind === "copy" ? h("span", { class: "chips" }, h("span", { class: "chip", text: "Sao chép file" }),
          h("code", { class: "truncate subtle", style: { maxWidth: "220px" }, text: `→ ${(b.copy || {}).dest || ""}` })) : compSummary(b.components)),
        h("td", { class: "num" }, fmtInt(b.files)),
        h("td", { class: "num" }, fmtBytes(b.size)),
        h("td", {}, statusPill(b.status)),
        h("td", { class: "actions" }, h("span", { class: "btn btn-ghost btn-sm" }, open ? "Thu gọn" : "Chi tiết",
          icon(open ? "up" : "chev", "ico-sm"))));
      const toggle = () => { openId = open ? null : b.id; history.replaceState(null, "", openId ? `#/ban-sao-luu/${openId}` : "#/ban-sao-luu"); render(); };
      tr.addEventListener("click", toggle);
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
      tbody.append(tr);
      if (open && b.status === "completed") tbody.append(detailRow(b));
    }
    body.replaceChildren(h("div", { class: "table-wrap" }, h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Thời gian"), h("th", {}, "Thành phần"), h("th", { class: "num" }, "Số file"),
        h("th", { class: "num" }, "Dung lượng"), h("th", {}, "Trạng thái"), h("th", { class: "actions" }, h("span", { class: "sr-only" }, "Mở")))),
      tbody)));
    if (openId) {
      const r = body.querySelector("tr.open");
      if (r && param) { r.scrollIntoView({ block: "center" }); param = null; }
    }
  }

  async function load() {
    try {
      all = (await api("/api/ui/backups")).backups;
      render();
    } catch (e) {
      body.replaceChildren(emptyState("alert", "Không tải được danh sách", e.message));
    }
  }
  search.addEventListener("input", render);
  load();
  const off = ctx.on("job-done", (e) => { if (e.detail.type === "backup") load(); });
  return { el, destroy: off };
}

// --- tac vu
export function jobsView(ctx) {
  const body = h("div", {}, skeletonRows(5));
  const el = h("div", { class: "view" }, pageHead("Tác vụ", "Lịch sử sao lưu, khôi phục và kết quả của từng lần chạy."),
    h("section", { class: "panel" }, body));
  let timer = null;

  function render(jobs) {
    if (!jobs.length) {
      body.replaceChildren(emptyState("list", "Chưa có tác vụ nào", "Tác vụ được tạo khi bạn bấm sao lưu/khôi phục hoặc khi đến giờ của lịch."));
      return;
    }
    body.replaceChildren(h("div", { class: "table-wrap" }, h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, "#"), h("th", {}, "Tác vụ"), h("th", {}, "Trạng thái"), h("th", {}, "Bắt đầu"),
        h("th", {}, "Thời lượng"), h("th", {}, "Kết quả"), h("th", { class: "actions" }, h("span", { class: "sr-only" }, "Thao tác")))),
      h("tbody", {}, jobs.map((j) => {
        const activeJob = j.status === "pending" || j.status === "running";
        let action = null;
        if (activeJob) {
          action = h("button", { class: "btn btn-sm btn-danger", type: "button", disabled: j.cancel_requested,
            onclick: async (e) => {
              busy(e.currentTarget, true, "Đang dừng…");
              try { await api(`/api/ui/jobs/${j.id}/cancel`, { method: "POST" }); load(); ctx.refresh(); }
              catch (err) { toast(err.message, "err"); }
            } }, icon("stop", "ico-sm"), j.status === "pending" ? "Huỷ" : "Dừng");
        } else if (j.type === "backup" && (j.status === "failed" || j.status === "cancelled")) {
          const gate = (j.message || "").includes("BẤT THƯỜNG");
          action = h("button", { class: `btn btn-sm${gate ? " btn-danger" : ""}`, type: "button",
            onclick: async (e) => {
              if (gate && !(await confirmDialog({ title: "Bỏ qua cổng chặn bất thường", danger: true,
                message: `Chạy lại #${j.id} và KHÔNG chặn lần này?`, confirmLabel: "Bỏ qua và sao lưu",
                items: ["Chỉ làm khi đã kiểm tra: thay đổi hàng loạt là có chủ đích, không phải mã độc tống tiền",
                  "Các bản sao lưu cũ vẫn còn nguyên", "Việc bỏ qua được ghi vào Cảnh báo & sự kiện"] }))) return;
              busy(e.currentTarget, true, "Đang tạo…");
              try { await api(`/api/ui/jobs/${j.id}/retry`, { method: "POST", body: { force: gate } }); load(); ctx.refresh(); }
              catch (err) { toast(err.message, "err"); busy(e.currentTarget, false); }
            } }, icon(gate ? "alert" : "refresh", "ico-sm"), gate ? "Bỏ qua cổng chặn" : "Chạy lại");
        }
        return h("tr", {},
          h("td", { class: "num subtle" }, String(j.id)),
          h("td", { class: "nowrap" }, jobTitle(j)),
          h("td", {}, statusPill(j.status)),
          h("td", { class: "tnum nowrap" }, fmtDate(j.started_at || j.created_at)),
          h("td", { class: "tnum nowrap" }, j.started_at ? fmtDuration(secondsBetween(j.started_at, j.completed_at)) : "–"),
          h("td", {}, activeJob && j.status === "running"
            ? h("div", {}, h("div", { class: "bar" }, h("i", { style: { transform: `scaleX(${j.progress / 100})` } })),
              h("div", { class: "subtle truncate", style: { marginTop: "4px", maxWidth: "48ch" }, text: j.message }))
            : h("span", { class: "muted", text: j.message || "—" })),
          h("td", { class: "actions" }, action));
      })))));
  }

  async function load() {
    clearTimeout(timer);
    try {
      const jobs = (await api("/api/ui/jobs?limit=100")).jobs;
      render(jobs);
      if (jobs.some((j) => j.status === "pending" || j.status === "running")) timer = setTimeout(load, 2000);
    } catch (e) {
      body.replaceChildren(emptyState("alert", "Không tải được danh sách", e.message));
    }
  }
  load();
  const off = ctx.on("job-done", load);
  const off2 = ctx.on("job-started", load);
  return { el, destroy() { clearTimeout(timer); off(); off2(); } };
}

// --- lich
const DOW = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"];

function freqText(s) {
  if (s.schedule_type === "hourly") return `Mỗi ${s.interval_hours} giờ`;
  if (s.schedule_type === "weekly") return `${DOW[s.day_of_week] || "?"} hằng tuần, ${s.time_of_day}`;
  return `Hằng ngày lúc ${s.time_of_day}`;
}

export function schedulesView(ctx) {
  const addBtn = h("button", { class: "btn btn-primary", type: "button" }, icon("plus"), "Thêm lịch");
  const formWrap = h("div");
  const body = h("div", {}, skeletonRows(3));
  const el = h("div", { class: "view" },
    pageHead("Lịch sao lưu", "Server tự tạo tác vụ khi đến giờ; agent thực hiện ngay nếu đang kết nối.", addBtn),
    formWrap, h("section", { class: "panel" }, body));

  addBtn.addEventListener("click", () => { formWrap.hidden = false; addBtn.hidden = true; formWrap.replaceChildren(scheduleForm()); formWrap.querySelector("input").focus(); });

  function scheduleForm() {
    const selected = new Set(ALL_COMPONENTS);
    const copy = { paths: [], dest: "", copy_mode: "replace" };
    const checks = componentChecks(selected, () => sync(), { compact: true });
    const name = h("input", { class: "input", required: true, maxlength: "80", placeholder: "vd Sao lưu hằng đêm" });
    // lich co the la "khoi phuc thu" (agent khoi phuc vai file ngau nhien, so SHA-256, bao ket qua)
    const jobKind = h("div", { class: "segmented", role: "radiogroup", "aria-label": "Việc" },
      [["backup", "Sao lưu"], ["verify", "Khôi phục thử"]].map(([v, l]) => h("label", {},
        h("input", { type: "radio", name: "jkind", value: v, checked: v === "backup", onchange: () => sync() }), h("span", { text: l }))));
    function jkind() { return jobKind.querySelector("input:checked").value; }
    const type = h("div", { class: "segmented", role: "radiogroup", "aria-label": "Tần suất" },
      [["daily", "Hằng ngày"], ["weekly", "Hằng tuần"], ["hourly", "Mỗi N giờ"]].map(([v, l]) => h("label", {},
        h("input", { type: "radio", name: "stype", value: v, checked: v === "daily", onchange: () => sync() }), h("span", { text: l }))));
    const time = h("input", { class: "input", type: "time", value: "02:00", required: true });
    const dow = h("select", { class: "input" }, DOW.map((d, i) => h("option", { value: String(i), text: d })));
    const hours = h("input", { class: "input", type: "number", min: "1", max: "720", value: "6" });
    const fTime = field("Giờ chạy", time);
    const fDow = field("Thứ", dow);
    const fHours = field("Cách nhau (giờ)", hours);
    const filesBox = h("div");
    const submit = h("button", { class: "btn btn-primary", type: "submit" }, icon("check"), "Lưu lịch");
    const cancel = h("button", { class: "btn", type: "button", onclick: () => { formWrap.hidden = true; addBtn.hidden = false; } }, "Huỷ");
    const err = h("div", { class: "form-error", hidden: true });

    function stype() { return type.querySelector("input:checked").value; }
    function sync() {
      fTime.hidden = stype() === "hourly";
      fDow.hidden = stype() !== "weekly";
      fHours.hidden = stype() !== "hourly";
      if (selected.has("files") && !filesBox.firstChild) filesBox.replaceChildren(copyEditor(copy, () => sync()));
      if (!selected.has("files")) filesBox.replaceChildren();
      compsField.hidden = jkind() === "verify";
      submit.disabled = jkind() === "backup" && (selected.size === 0 || (selected.has("files") && !copyReady(copy)));
    }

    const compsField = h("fieldset", { style: { marginTop: "20px" } }, h("legend", {}, "Thành phần"),
      h("div", { class: "check-grid" }, ALL_COMPONENTS.map((c) => checks.make(c))), filesBox);

    const form = h("form", { class: "panel", style: { marginBottom: "20px" }, onsubmit: async (e) => {
      e.preventDefault();
      err.hidden = true;
      busy(submit, true, "Đang lưu…");
      try {
        await api("/api/ui/schedules", { method: "POST", body: {
          name: name.value.trim(), job_type: jkind(), schedule_type: stype(), time_of_day: time.value, day_of_week: Number(dow.value),
          interval_hours: Number(hours.value), components: ALL_COMPONENTS.filter((c) => selected.has(c)),
          ...(selected.has("files") ? { paths: copy.paths, dest: copy.dest, copy_mode: copy.copy_mode } : {}) } });
        toast("Đã thêm lịch");
        formWrap.hidden = true; addBtn.hidden = false;
        load();
      } catch (ex) {
        err.replaceChildren(icon("alert", "ico-sm"), ex.message); err.hidden = false;
      } finally { busy(submit, false); }
    } },
      h("div", { class: "panel-head" }, h("h2", { text: "Lịch mới" })),
      h("div", { class: "panel-body" },
        h("div", { class: "form-grid" }, field("Tên lịch", name),
          h("div", { class: "field" }, h("span", { class: "label" }, "Việc"), jobKind),
          h("div", { class: "field" }, h("span", { class: "label" }, "Tần suất"), type)),
        h("div", { class: "form-grid", style: { marginTop: "16px" } }, fTime, fDow, fHours),
        compsField,
        err,
        h("div", { class: "btn-row" }, submit, cancel)));
    sync();
    return form;
  }

  function render(list) {
    if (!list.length) {
      body.replaceChildren(emptyState("clock", "Chưa có lịch nào",
        "Đặt lịch để sao lưu tự động, ví dụ toàn bộ dữ liệu lúc 02:00 mỗi đêm khi không ai dùng máy."));
      return;
    }
    body.replaceChildren(h("div", { class: "table-wrap" }, h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Bật"), h("th", {}, "Tên"), h("th", {}, "Tần suất"), h("th", {}, "Thành phần"),
        h("th", {}, "Lần tới"), h("th", {}, "Lần trước"), h("th", { class: "actions" }, h("span", { class: "sr-only" }, "Thao tác")))),
      h("tbody", {}, list.map((s) => {
        const sw = h("input", { type: "checkbox", class: "switch", role: "switch", checked: s.enabled, "aria-label": `Bật lịch ${s.name}` });
        sw.addEventListener("change", async () => {
          try { await api(`/api/ui/schedules/${s.id}/toggle`, { method: "POST" }); toast(sw.checked ? "Đã bật lịch" : "Đã tắt lịch"); load(); }
          catch (e) { sw.checked = !sw.checked; toast(e.message, "err"); }
        });
        const run = h("button", { class: "btn btn-sm", type: "button", title: "Chạy ngay một lần" }, icon("play", "ico-sm"), "Chạy ngay");
        run.addEventListener("click", async () => {
          busy(run, true, "Đang gửi…");
          try { const r = await api(`/api/ui/schedules/${s.id}/run`, { method: "POST" }); toast(`Đã tạo tác vụ #${r.job.id}`); ctx.refresh(); }
          catch (e) { toast(e.message, "err"); } finally { busy(run, false); }
        });
        const del = h("button", { class: "btn btn-sm btn-ghost btn-icon", type: "button", "aria-label": `Xoá lịch ${s.name}` }, icon("trash", "ico-sm"));
        del.addEventListener("click", async () => {
          if (!await confirmDialog({ title: "Xoá lịch?", message: `Lịch “${s.name}” sẽ không chạy nữa. Các bản sao lưu đã tạo vẫn giữ nguyên.`, confirmLabel: "Xoá lịch", danger: true })) return;
          try { await api(`/api/ui/schedules/${s.id}`, { method: "DELETE" }); toast("Đã xoá lịch"); load(); }
          catch (e) { toast(e.message, "err"); }
        });
        return h("tr", {},
          h("td", {}, sw), h("td", { class: "nowrap" }, h("strong", { text: s.name })), h("td", { class: "nowrap" }, freqText(s)),
          h("td", {}, s.job_type === "verify" ? h("span", { class: "chip", text: "Khôi phục thử · so SHA-256" }) : compSummary(s.components)),
          h("td", { class: "tnum nowrap" }, s.enabled ? fmtRelative(s.next_run) : h("span", { class: "subtle" }, "Đang tắt")),
          h("td", { class: "tnum nowrap subtle" }, s.last_run ? fmtRelative(s.last_run) : "Chưa chạy"),
          h("td", { class: "actions" }, run, " ", del));
      })))));
  }

  async function load() {
    try { render((await api("/api/ui/schedules")).schedules); }
    catch (e) { body.replaceChildren(emptyState("alert", "Không tải được lịch", e.message)); }
  }
  formWrap.hidden = true;
  load();
  return { el, destroy() {} };
}

// --- NGUOI DUNG (admin)
export function usersView(ctx) {
  const body = h("div", {}, skeletonRows(3));
  const uname = h("input", { class: "input", required: true, placeholder: "Tên đăng nhập", autocomplete: "off", "aria-label": "Tên đăng nhập" });
  const pw = h("input", { class: "input", type: "password", required: true, minlength: "8", placeholder: "Mật khẩu (≥ 8 ký tự)", autocomplete: "new-password", "aria-label": "Mật khẩu" });
  const role = h("select", { class: "input", "aria-label": "Vai trò" }, h("option", { value: "user", text: "Người dùng" }), h("option", { value: "admin", text: "Quản trị" }));
  const addBtn = h("button", { class: "btn btn-primary", type: "submit" }, icon("plus"), "Thêm");
  const err = h("div", { class: "form-error", hidden: true });
  const form = h("form", { class: "panel", onsubmit: async (e) => {
    e.preventDefault(); err.hidden = true; busy(addBtn, true, "Đang thêm…");
    try {
      await api("/api/ui/users", { method: "POST", body: { username: uname.value.trim(), password: pw.value, role: role.value } });
      toast(`Đã thêm ${uname.value.trim()}`); uname.value = ""; pw.value = ""; load();
    } catch (ex) { err.replaceChildren(icon("alert", "ico-sm"), ex.message); err.hidden = false; } finally { busy(addBtn, false); }
  } }, h("div", { class: "panel-head" }, h("h2", { text: "Thêm người dùng" })),
    h("div", { class: "panel-body" }, h("div", { class: "input-row" }, uname, pw, role, addBtn), err));
  const el = h("div", { class: "view" }, pageHead("Người dùng", "Mỗi người dùng chỉ thấy máy trạm và bản sao lưu của mình; token riêng chỉ dùng cho webhook /api/notify."),
    form, h("section", { class: "panel" }, body));

  function render(users) {
    const me = ctx.state.session.user.id;
    body.replaceChildren(h("div", { class: "table-wrap" }, h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Tên đăng nhập"), h("th", {}, "Vai trò"), h("th", {}, "Token webhook"), h("th", {}, "Ngày tạo"),
        h("th", { class: "actions" }, h("span", { class: "sr-only" }, "Thao tác")))),
      h("tbody", {}, users.map((u) => {
        const sel = h("select", { class: "input", style: { height: "32px", width: "auto" }, "aria-label": `Vai trò của ${u.username}` },
          h("option", { value: "user", text: "Người dùng", selected: u.role === "user" }),
          h("option", { value: "admin", text: "Quản trị", selected: u.role === "admin" }));
        sel.addEventListener("change", async () => {
          try { await api(`/api/ui/users/${u.id}`, { method: "PATCH", body: { role: sel.value } }); toast("Đã đổi vai trò"); }
          catch (e) { toast(e.message, "err"); sel.value = u.role; }
        });
        const copy = h("button", { class: "btn btn-sm btn-ghost", type: "button", title: "Chép token" }, icon("copy", "ico-sm"), `${u.token.slice(0, 6)}…`);
        copy.addEventListener("click", async () => toast(await copyText(u.token) ? "Đã chép token" : "Không chép được - hãy chép tay ở trang Cài đặt", "info"));
        const pwBtn = h("button", { class: "btn btn-sm", type: "button" }, icon("key", "ico-sm"), "Đặt mật khẩu");
        pwBtn.addEventListener("click", () => setPasswordDialog(u));
        const tokBtn = h("button", { class: "btn btn-sm", type: "button" }, icon("refresh", "ico-sm"), "Token mới");
        tokBtn.addEventListener("click", async () => {
          if (!await confirmDialog({ title: "Tạo token mới?", message: `Script / webhook dùng token cũ của ${u.username} phải cập nhật token mới. Máy trạm (khoá riêng) không bị ảnh hưởng.`, confirmLabel: "Tạo token mới", danger: true })) return;
          try { await api(`/api/ui/users/${u.id}/token`, { method: "POST" }); toast("Đã tạo token mới"); load(); } catch (e) { toast(e.message, "err"); }
        });
        const del = h("button", { class: "btn btn-sm btn-ghost btn-icon", type: "button", disabled: u.id === me, "aria-label": `Xoá ${u.username}` }, icon("trash", "ico-sm"));
        del.addEventListener("click", async () => {
          if (!await confirmDialog({ title: `Xoá ${u.username}?`, message: "Tài khoản, lịch và lịch sử tác vụ của người này bị xoá. File sao lưu trong kho vẫn được giữ.", confirmLabel: "Xoá người dùng", danger: true })) return;
          try { await api(`/api/ui/users/${u.id}`, { method: "DELETE" }); toast("Đã xoá"); load(); } catch (e) { toast(e.message, "err"); }
        });
        return h("tr", {}, h("td", {}, h("strong", { text: u.username }), u.id === me ? h("span", { class: "subtle" }, " (bạn)") : null),
          h("td", {}, sel), h("td", {}, copy), h("td", { class: "tnum nowrap" }, fmtDate(u.created_at)),
          h("td", { class: "actions" }, pwBtn, " ", tokBtn, " ", del));
      })))));
  }

  function setPasswordDialog(u) {
    const inp = h("input", { class: "input", type: "password", minlength: "8", autocomplete: "new-password", "aria-label": "Mật khẩu mới" });
    const err = h("div", { class: "form-error", hidden: true });
    const save = h("button", { class: "btn btn-primary", type: "button" }, "Lưu");
    const cancel = h("button", { class: "btn", type: "button" }, "Huỷ");
    const dlg = dialog({ title: `Đặt mật khẩu cho ${u.username}`,
      body: h("div", { class: "dlg-body" }, field("Mật khẩu mới (≥ 8 ký tự)", inp), err),
      actions: [cancel, save] });
    cancel.addEventListener("click", () => dlg.close());
    save.addEventListener("click", async () => {
      try { await api(`/api/ui/users/${u.id}`, { method: "PATCH", body: { password: inp.value } }); toast("Đã đặt mật khẩu"); dlg.close(); }
      catch (e) { err.replaceChildren(icon("alert", "ico-sm"), e.message); err.hidden = false; }
    });
    inp.focus();
  }

  async function load() {
    try { render((await api("/api/ui/users")).users); }
    catch (e) { body.replaceChildren(emptyState("alert", "Không tải được danh sách", e.message)); }
  }
  load();
  return { el, destroy() {} };
}

// --- cai dat
export function settingsView(ctx) {
  const el = h("div", { class: "view stack" }, pageHead("Cài đặt"));
  const agentBody = h("div", { class: "panel-body" }, h("span", { class: "skel" }));
  const sysBody = h("div", { class: "panel-body" }, h("span", { class: "skel" }));

  // --- giao dien
  const pref = store.get("bks-theme-pref", null) || (() => { try { return localStorage.getItem("bks-theme") || "light"; } catch { return "light"; } })();
  const theme = h("div", { class: "segmented", role: "radiogroup", "aria-label": "Giao diện" },
    [["light", "Sáng"], ["dark", "Tối"], ["system", "Theo hệ thống"]].map(([v, l]) => h("label", {},
      h("input", { type: "radio", name: "theme", value: v, checked: v === pref, onchange: () => ctx.setTheme(v) }), h("span", { text: l }))));

  // --- mat khau
  const cur = h("input", { class: "input", type: "password", autocomplete: "current-password", required: true });
  const nw = h("input", { class: "input", type: "password", autocomplete: "new-password", minlength: "8", required: true });
  const nw2 = h("input", { class: "input", type: "password", autocomplete: "new-password", required: true });
  const pwErr = h("div", { class: "form-error", hidden: true });
  const pwBtn = h("button", { class: "btn btn-primary", type: "submit" }, "Đổi mật khẩu");
  const pwForm = h("form", { class: "panel", onsubmit: async (e) => {
    e.preventDefault(); pwErr.hidden = true;
    if (nw.value !== nw2.value) { pwErr.replaceChildren(icon("alert", "ico-sm"), "Hai lần nhập mật khẩu mới không khớp"); pwErr.hidden = false; return; }
    busy(pwBtn, true, "Đang lưu…");
    try { await api("/api/ui/me/password", { method: "POST", body: { current: cur.value, new: nw.value } }); toast("Đã đổi mật khẩu"); pwForm.reset(); }
    catch (ex) { pwErr.replaceChildren(icon("alert", "ico-sm"), ex.message); pwErr.hidden = false; } finally { busy(pwBtn, false); }
  } }, h("div", { class: "panel-head" }, h("h2", { text: "Mật khẩu" })),
    h("div", { class: "panel-body" }, h("div", { class: "form-grid" },
      field("Mật khẩu hiện tại", cur),
      field("Mật khẩu mới (≥ 8 ký tự)", nw),
      field("Nhập lại mật khẩu mới", nw2)), pwErr,
      h("div", { class: "btn-row" }, pwBtn)));

  el.append(
    h("section", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", { text: "Kết nối agent" })), agentBody),
    pwForm,
    h("section", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", { text: "Giao diện" })),
      h("div", { class: "panel-body" }, theme, h("p", { class: "subtle", style: { marginTop: "8px" },
        text: "Nền sáng dễ đọc hơn khi chiếu lên máy chiếu." }))),
    h("section", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", { text: "Máy chủ" })), sysBody));
  renderSettingsExtras(ctx, el);            // Kho v2 + Telegram (views_v2.js)

  async function loadAgent() {
    try {
      const { user } = await api("/api/ui/me");
      let shown = false;
      // ma dang ky may: tao moi lan them may (dung 1 lan / N lan, co han); may tram khong bao gio nhan token tai khoan
      const hours = h("select", { class: "input", style: { width: "auto" }, "aria-label": "Hiệu lực của mã" },
        [["1", "1 giờ"], ["24", "24 giờ"], ["72", "3 ngày"], ["168", "7 ngày"]].map(([v, t]) =>
          h("option", { value: v, text: t, selected: v === "24" })));
      const uses = h("input", { class: "input", type: "number", min: "1", max: "500", value: "1", style: { width: "90px" },
        "aria-label": "Số máy dùng được mã" });
      const gen = h("button", { class: "btn btn-primary", type: "button" }, icon("key"), "Tạo mã đăng ký");
      const out = h("div", {});
      gen.addEventListener("click", async () => {
        busy(gen, true);
        try {
          const d = await api("/api/ui/enroll-tokens", { method: "POST", body: { hours: Number(hours.value), uses: Number(uses.value) || 1 } });
          const copyCfg = h("button", { class: "btn btn-sm", type: "button" }, icon("copy", "ico-sm"), "Chép cấu hình");
          copyCfg.addEventListener("click", async () => toast(await copyText(d.config_text) ? "Đã chép cấu hình" : "Không chép được - hãy chọn và chép tay", "info"));
          const copyCmd = h("button", { class: "btn btn-sm", type: "button" }, icon("copy", "ico-sm"), "Chép lệnh cài đặt");
          copyCmd.addEventListener("click", async () => toast(await copyText(d.install_cmd) ? "Đã chép lệnh cài đặt" : "Không chép được - hãy chọn và chép tay", "info"));
          out.replaceChildren(
            h("p", { class: "subtle", style: { marginTop: "12px" }, text: `Mã #${d.token.id} · dùng cho ${d.token.max_uses} máy · hết hạn ${fmtDate(d.token.expires_at)}. Mã chỉ hiện MỘT lần.` }),
            h("pre", { class: "snippet", text: d.config_text }),
            h("pre", { class: "snippet", text: d.install_cmd }),
            h("div", { class: "btn-row", style: { marginTop: "12px" } }, copyCfg, copyCmd));
        } catch (e) { toast(e.message, "err"); } finally { busy(gen, false); }
      });
      const tok = h("input", { class: "input", type: "password", readonly: true, value: user.token, "aria-label": "Token webhook" });
      const eye = h("button", { class: "btn btn-icon", type: "button", "aria-label": "Hiện token" }, icon("eye"));
      eye.addEventListener("click", () => { shown = !shown; tok.type = shown ? "text" : "password"; });
      const copyTok = h("button", { class: "btn", type: "button" }, icon("copy"), "Chép");
      copyTok.addEventListener("click", async () => toast(await copyText(user.token) ? "Đã chép token" : "Trình duyệt chặn chép tự động - bấm hiện rồi chép tay", "info"));
      const rotate = h("button", { class: "btn btn-danger", type: "button" }, icon("refresh"), "Tạo token mới");
      rotate.addEventListener("click", async () => {
        if (!await confirmDialog({ title: "Tạo token mới?", message: "Script / webhook gửi vào /api/notify phải cập nhật token mới. Máy trạm (khoá riêng của máy) không bị ảnh hưởng.", confirmLabel: "Tạo token mới", danger: true })) return;
        try { await api("/api/ui/me/token", { method: "POST" }); toast("Đã tạo token mới"); loadAgent(); } catch (e) { toast(e.message, "err"); }
      });
      const agents = (ctx.state.overview && ctx.state.overview.agents) || [];
      agentBody.replaceChildren(
        h("p", { class: "muted", text: "Thêm máy: tạo mã đăng ký (có hạn, dùng cho số máy định trước), dán cấu hình vào agent\\agent_config.txt trên máy trạm rồi chạy deploy\\agent\\cai_dat_agent.ps1 bằng PowerShell quyền Administrator. Agent đăng ký xong tự xoá mã và dùng khoá riêng của máy; gỡ máy là thu hồi khoá." }),
        h("div", { class: "input-row", style: { marginTop: "12px", alignItems: "center" } },
          h("span", { class: "subtle", text: "Hiệu lực" }), hours, h("span", { class: "subtle", text: "Số máy" }), uses, gen),
        out,
        h("div", { class: "field", style: { marginTop: "20px" } }, h("label", { text: "Token webhook (chỉ cho /api/notify - không dùng cho máy trạm)" }),
          h("div", { class: "token-box" }, tok, eye, copyTok, rotate)),
        h("div", { style: { marginTop: "20px" } }, h("div", { class: "label", style: { marginBottom: "6px" } }, "Agent đã từng kết nối"),
          agents.length ? h("ul", { class: "list panel" }, agents.map((a) => h("li", { class: "list-item" },
            h("span", { class: `dot ${a.online ? "ok" : "err"}` }),
            h("div", { class: "grow" }, h("div", { class: "t", text: a.hostname }),
              h("div", { class: "m", text: `${a.ip || "?"} · phiên bản ${a.version || "?"} · ${a.platform || ""}` })),
            h("span", { class: "subtle nowrap", text: a.online ? "Đang kết nối" : `Lần cuối ${fmtRelative(a.last_seen)}` }))))
            : h("p", { class: "subtle", text: "Chưa có agent nào kết nối." })));
    } catch (e) { agentBody.replaceChildren(h("p", { class: "form-error", text: e.message })); }
  }

  async function loadSys() {
    try {
      const s = await api("/api/ui/system");
      const rows = [["Phiên bản", s.version], ["Tên máy chủ", s.hostname], ["Hệ điều hành", s.platform],
        ["Giờ máy chủ", fmtDate(s.server_time)]];
      if (s.storage_dir) rows.push(["Thư mục kho", h("code", { text: s.storage_dir })]);
      const disk = s.disk ? h("div", { style: { marginTop: "20px" } },
        h("div", { class: "label", style: { marginBottom: "6px" } }, "Ổ đĩa chứa kho"),
        h("div", { class: `bar${s.disk.free / s.disk.total < 0.1 ? " err" : ""}` }, h("i", { style: { transform: `scaleX(${s.disk.used / s.disk.total})` } })),
        h("p", { class: "subtle num", style: { marginTop: "6px" }, text: `Đã dùng ${fmtBytes(s.disk.used)} / ${fmtBytes(s.disk.total)} · còn trống ${fmtBytes(s.disk.free)}` })) : null;
      sysBody.replaceChildren(h("dl", { class: "kv" }, rows.map(([k, v]) => [h("dt", { text: k }), h("dd", {}, v)])), disk);
    } catch (e) { sysBody.replaceChildren(h("p", { class: "form-error", text: e.message })); }
  }
  loadAgent();
  loadSys();
  return { el, destroy() {} };
}

export { JOB_TYPE };
