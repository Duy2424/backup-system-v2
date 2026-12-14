// Trang MANG (gop y cua thay): nhieu profile mang (them / xoa / chup / ap) + router MikroTik (sao luu, so sanh, khoi phuc).
import {
  COMPONENTS, api, busy, compLabel, confirmDialog, dialog, emptyState, field, fmtBytes, fmtDate, fmtRelative, h, icon,
  skeletonRows, statusPill, toast,
} from "./lib.js";
import { agentOnline, pageHead } from "./views.js";

const PROFILE_COMPS = ["ipv4", "ipv6", "firewall", "hosts", "shares", "route", "portproxy", "defender", "router", "proxy"];
const SOURCE = { capture: "Chụp từ máy", manual: "Nhập tay", import: "Nhập file" };
const TERMINAL = new Set(["completed", "failed", "cancelled"]);

// ------------------------------------------------------------------ tien ich
async function waitJob(id, onTick, signal) {
  for (;;) {
    if (signal && signal.aborted) return null;
    const { job } = await api(`/api/ui/jobs/${id}`);
    onTick && onTick(job);
    if (TERMINAL.has(job.status)) return job;
    await new Promise((r) => setTimeout(r, 1000));
  }
}

function jobBox() {
  const box = h("div", { class: "job-box", hidden: true });
  return {
    el: box,
    show(job) {
      box.hidden = false;
      box.replaceChildren(h("div", { class: "job-box-head" }, statusPill(job.status),
        h("span", { text: job.status === "pending" ? "Đang chờ agent nhận việc…" : job.message || "" })),
      job.result ? h("pre", { class: "snippet result", text: job.result }) : null);
    },
  };
}

function downloadText(name, text) {
  const a = h("a", { href: URL.createObjectURL(new Blob([text], { type: "application/json" })), download: name });
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

function compChecks(selected) {
  return h("div", { class: "check-grid" }, PROFILE_COMPS.map((c) => {
    const cb = h("input", { type: "checkbox", value: c, checked: selected.has(c),
      onchange: () => (cb.checked ? selected.add(c) : selected.delete(c)) });
    return h("label", { class: "check-row" }, cb, h("span", {}, h("span", { class: "t", text: compLabel(c) }),
      h("span", { class: "d", style: { display: "block" }, text: COMPONENTS[c] ? COMPONENTS[c].desc : "" })));
  }));
}

function adapterText(a) {
  if (a.dhcp) return `${a.name}: DHCP`;
  return `${a.name}: ${a.ip || "–"}${a.prefix != null ? `/${a.prefix}` : ""}${a.gateway ? ` → ${a.gateway}` : ""}`;
}

// ======================================================================== trang
export function networkView(ctx, param) {
  let tab = param === "router" ? "router" : "profile";
  const tabs = h("div", { class: "segmented", role: "tablist", "aria-label": "Mục" },
    [["profile", "Profile mạng"], ["router", "Router MikroTik"]].map(([v, l]) => h("label", {},
      h("input", { type: "radio", name: "net-tab", value: v, checked: v === tab,
        onchange: () => { tab = v; history.replaceState(null, "", v === "router" ? "#/mang/router" : "#/mang"); show(); } }),
      h("span", { text: l }))));
  const host = h("div");
  const el = h("div", { class: "view" },
    pageHead("Mạng", "Lưu nhiều bộ cấu hình mạng để áp lại khi cần, và sao lưu cấu hình router MikroTik qua SSH.", tabs), host);
  let current = null;
  function show() {
    if (current && current.destroy) current.destroy();
    current = tab === "router" ? routerPane(ctx) : profilePane(ctx);
    host.replaceChildren(current.el);
  }
  show();
  return { el, destroy() { if (current && current.destroy) current.destroy(); } };
}

// ======================================================================== PROFILE
function profilePane(ctx) {
  const body = h("div", {}, skeletonRows(3));
  const capBtn = h("button", { class: "btn btn-primary", type: "button" }, icon("network"), "Chụp cấu hình hiện tại");
  const manBtn = h("button", { class: "btn", type: "button" }, icon("plus"), "Nhập tay");
  const fileIn = h("input", { type: "file", accept: ".json,application/json", hidden: true });
  const impBtn = h("button", { class: "btn", type: "button" }, icon("upload"), "Nhập file JSON");
  const el = h("section", { class: "panel" },
    h("div", { class: "panel-head" }, h("h2", { text: "Profile mạng" }), h("div", { class: "btn-row", style: { marginTop: 0 } }, capBtn, manBtn, impBtn, fileIn)),
    h("div", { class: "panel-body" }, h("p", { class: "subtle", text:
      "Mỗi profile là một bộ cấu hình đặt tên (vd “Văn phòng”, “Phòng lab”): IP, gateway, DNS, route, tường lửa, NAT… " +
      "Áp một profile chỉ chạy những bước khác với máy hiện tại – nên chạy thử trước. Wi-Fi (có mật khẩu) không lưu trong profile, chỉ có trong bản sao lưu mã hoá." })),
    body);
  let list = [];

  capBtn.addEventListener("click", () => captureDialog(ctx, list, load));
  manBtn.addEventListener("click", () => manualDialog(null, load));
  impBtn.addEventListener("click", () => fileIn.click());
  fileIn.addEventListener("change", async () => {
    const f = fileIn.files[0];
    fileIn.value = "";
    if (!f) return;
    try {
      const data = JSON.parse(await f.text());
      const st = data.profile ? data.profile.state : data.state || data;
      const name = (data.profile && data.profile.name) || data.name || f.name.replace(/\.json$/i, "");
      await api("/api/ui/net/profiles", { method: "POST", body: { mode: "import", name, state: st,
        description: (data.profile && data.profile.description) || `Nhập từ ${f.name}` } });
      toast(`Đã nhập profile “${name}”`);
      load();
    } catch (e) { toast(e instanceof SyntaxError ? "File không phải JSON hợp lệ" : e.message, "err"); }
  });

  function render() {
    if (!list.length) {
      body.replaceChildren(emptyState("network", "Chưa có profile nào",
        "Bấm “Chụp cấu hình hiện tại” để agent lưu cấu hình mạng của máy thành profile đầu tiên, hoặc nhập tay."));
      return;
    }
    body.replaceChildren(h("div", { class: "table-wrap" }, h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Tên"), h("th", {}, "Card mạng"), h("th", {}, "Thành phần"), h("th", {}, "Nguồn"),
        h("th", {}, "Cập nhật"), h("th", { class: "actions" }, h("span", { class: "sr-only" }, "Thao tác")))),
      h("tbody", {}, list.map((p) => {
        const ads = p.summary.adapters || [];
        const applyBtn = h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: () => applyDialog(ctx, p) }, icon("play", "ico-sm"), "Áp…");
        const viewBtn = h("button", { class: "btn btn-sm btn-ghost btn-icon", type: "button", title: "Xem nội dung", "aria-label": `Xem ${p.name}`,
          onclick: () => viewDialog(p) }, icon("eye", "ico-sm"));
        const editBtn = p.source === "manual" ? h("button", { class: "btn btn-sm btn-ghost btn-icon", type: "button", title: "Sửa", "aria-label": `Sửa ${p.name}`,
          onclick: async () => manualDialog(await api(`/api/ui/net/profiles/${p.id}`).then((r) => r.profile), load) }, icon("sliders", "ico-sm")) : null;
        const reBtn = p.source === "capture" ? h("button", { class: "btn btn-sm btn-ghost btn-icon", type: "button", title: "Chụp lại từ máy hiện tại", "aria-label": `Chụp lại ${p.name}`,
          onclick: async () => {
            if (!(await confirmDialog({ title: `Chụp lại profile “${p.name}”?`, message: "Nội dung cũ của profile sẽ được thay bằng cấu hình hiện tại của máy agent.", confirmLabel: "Chụp lại" }))) return;
            try { await api(`/api/ui/net/profiles/${p.id}/recapture`, { method: "POST" }); toast("Đã gửi việc chụp lại cho agent"); ctx.refresh(); }
            catch (e) { toast(e.message, "err"); }
          } }, icon("refresh", "ico-sm")) : null;
        const expBtn = h("button", { class: "btn btn-sm btn-ghost btn-icon", type: "button", title: "Xuất file JSON", "aria-label": `Xuất ${p.name}`,
          onclick: async () => {
            const { profile } = await api(`/api/ui/net/profiles/${p.id}`);
            downloadText(`profile_${p.name.replace(/[\\/:*?"<>|\s]+/g, "_")}.json`, JSON.stringify({ profile }, null, 1));
          } }, icon("download", "ico-sm"));
        const delBtn = h("button", { class: "btn btn-sm btn-ghost btn-icon danger", type: "button", title: "Xoá", "aria-label": `Xoá ${p.name}`,
          onclick: async () => {
            if (!(await confirmDialog({ title: `Xoá profile “${p.name}”?`, message: "Chỉ xoá profile đã lưu, không thay đổi gì trên máy.", confirmLabel: "Xoá", danger: true }))) return;
            try { await api(`/api/ui/net/profiles/${p.id}`, { method: "DELETE" }); toast("Đã xoá profile"); load(); }
            catch (e) { toast(e.message, "err"); }
          } }, icon("trash", "ico-sm"));
        return h("tr", {},
          h("td", {}, h("strong", { text: p.name }), p.description ? h("div", { class: "subtle", text: p.description }) : null),
          h("td", {}, ads.length ? ads.slice(0, 3).map((a) => h("div", { class: "mono", text: adapterText(a) })) : h("span", { class: "subtle", text: "–" }),
            ads.length > 3 ? h("div", { class: "subtle", text: `+${ads.length - 3} card` }) : null),
          h("td", {}, h("span", { class: "chips" }, p.components.slice(0, 4).map((c) => h("span", { class: "chip", text: compLabel(c) })),
            p.components.length > 4 ? h("span", { class: "chip", text: `+${p.components.length - 4}` }) : null)),
          h("td", {}, SOURCE[p.source] || p.source, p.host ? h("div", { class: "subtle", text: p.host }) : null),
          h("td", { class: "nowrap", title: fmtDate(p.updated_at) }, fmtRelative(p.updated_at)),
          h("td", { class: "actions nowrap" }, applyBtn, viewBtn, editBtn, reBtn, expBtn, delBtn));
      })))));
  }

  async function load() {
    try { list = (await api("/api/ui/net/profiles")).profiles; render(); }
    catch (e) { body.replaceChildren(emptyState("alert", "Không tải được profile", e.message)); }
  }
  const off = ctx.on("job-done", (e) => { if (e.detail.type === "net_capture") load(); });
  load();
  return { el, destroy: off };
}

function captureDialog(ctx, list, reload) {
  const name = h("input", { class: "input", maxlength: "60", required: true, placeholder: "vd Văn phòng" });
  const desc = h("input", { class: "input", maxlength: "300", placeholder: "Ghi chú (không bắt buộc)" });
  const selected = new Set(["ipv4", "ipv6", "route", "firewall", "router", "proxy", "hosts"]);
  const err = h("div", { class: "form-error", hidden: true });
  const ok = h("button", { class: "btn btn-primary", type: "button" }, icon("network"), "Chụp");
  const cancel = h("button", { class: "btn", type: "button" }, "Huỷ");
  const jb = jobBox();
  const dlg = dialog({ title: "Chụp cấu hình mạng hiện tại", wide: true, actions: [cancel, ok],
    body: h("div", { class: "dlg-body" }, field("Tên profile", name), field("Mô tả", desc),
      h("div", { class: "label", style: { margin: "16px 0 8px" } }, "Thành phần"), compChecks(selected),
      !agentOnline(ctx.state.overview) ? h("div", { class: "info-note", style: { marginTop: "12px" } }, icon("info"),
        h("div", { text: "Agent chưa kết nối – việc chụp sẽ chờ tới khi agent online." })) : null, err, jb.el) });
  const ctrl = new AbortController();
  dlg.addEventListener("close", () => ctrl.abort());
  cancel.addEventListener("click", () => dlg.close());
  ok.addEventListener("click", async () => {
    err.hidden = true;
    busy(ok, true, "Đang gửi…");
    try {
      const r = await api("/api/ui/net/profiles", { method: "POST", body: { mode: "capture", name: name.value.trim(),
        description: desc.value.trim(), components: PROFILE_COMPS.filter((c) => selected.has(c)) } });
      ctx.refresh();
      busy(ok, true, "Agent đang chụp…");
      const job = await waitJob(r.job.id, jb.show, ctrl.signal);
      if (job && job.status === "completed") { toast(job.message); reload(); dlg.close(); }
    } catch (e) { err.replaceChildren(icon("alert", "ico-sm"), e.message); err.hidden = false; }
    finally { busy(ok, false); }
  });
  name.focus();
}

function manualDialog(profile, reload) {
  const st = (profile && profile.state) || {};
  const ads = (st.adapters || []).map((a) => { const v = a.ipv4 || a; return { name: a.name, dhcp: !!v.dhcp, ip: v.ip || "",
    mask: v.subnet_mask || "", gateway: v.gateway || "", dns: (v.dns || []).join(", ") }; });
  if (!ads.length) ads.push({ name: "Ethernet0", dhcp: false, ip: "", mask: "255.255.255.0", gateway: "", dns: "" });
  const routes = ((st.network_advanced || {}).routing_table || []).map((r) => ({ ...r }));
  const name = h("input", { class: "input", maxlength: "60", value: profile ? profile.name : "", placeholder: "vd Phòng lab" });
  const desc = h("input", { class: "input", maxlength: "300", value: profile ? profile.description : "" });
  const adBox = h("div");
  const rtBox = h("div");
  const err = h("div", { class: "form-error", hidden: true });

  const inp = (obj, key, ph, extra = {}) => h("input", { class: "input", value: obj[key] || "", placeholder: ph, "aria-label": ph,
    oninput: (e) => { obj[key] = e.target.value; }, ...extra });
  function renderAds() {
    adBox.replaceChildren(...ads.map((a, i) => {
      const dh = h("input", { type: "checkbox", checked: a.dhcp, onchange: (e) => { a.dhcp = e.target.checked; renderAds(); } });
      return h("div", { class: "row-editor" },
        inp(a, "name", "Tên card (vd Ethernet0)"),
        h("label", { class: "check-row inline" }, dh, h("span", { text: "DHCP" })),
        a.dhcp ? null : [inp(a, "ip", "IP"), inp(a, "mask", "Subnet mask / prefix"), inp(a, "gateway", "Gateway"), inp(a, "dns", "DNS (cách nhau dấu phẩy)")],
        h("button", { class: "btn btn-ghost btn-sm btn-icon", type: "button", "aria-label": "Bỏ card", onclick: () => { ads.splice(i, 1); renderAds(); } }, icon("x", "ico-sm")));
    }), h("button", { class: "btn btn-sm", type: "button", onclick: () => { ads.push({ name: "", dhcp: false, mask: "255.255.255.0" }); renderAds(); } },
      icon("plus", "ico-sm"), "Thêm card"));
  }
  function renderRts() {
    rtBox.replaceChildren(...routes.map((r, i) => h("div", { class: "row-editor" },
      inp(r, "destination", "Đích (vd 10.10.0.0)"), inp(r, "mask", "Mask (vd 255.255.0.0)"), inp(r, "gateway", "Gateway"),
      inp(r, "metric", "Metric", { type: "number", min: "1", style: { maxWidth: "90px" } }),
      h("button", { class: "btn btn-ghost btn-sm btn-icon", type: "button", "aria-label": "Bỏ route", onclick: () => { routes.splice(i, 1); renderRts(); } }, icon("x", "ico-sm")))),
    h("button", { class: "btn btn-sm", type: "button", onclick: () => { routes.push({ mask: "255.255.255.0", metric: 1 }); renderRts(); } },
      icon("plus", "ico-sm"), "Thêm route"));
  }
  renderAds();
  renderRts();
  const ok = h("button", { class: "btn btn-primary", type: "button" }, icon("check"), profile ? "Lưu thay đổi" : "Tạo profile");
  const cancel = h("button", { class: "btn", type: "button" }, "Huỷ");
  const dlg = dialog({ title: profile ? `Sửa profile “${profile.name}”` : "Profile mạng mới (nhập tay)", wide: true, actions: [cancel, ok],
    body: h("div", { class: "dlg-body" }, h("div", { class: "form-grid" }, field("Tên profile", name), field("Mô tả", desc)),
      h("div", { class: "label", style: { margin: "16px 0 8px" } }, "Card mạng (IPv4)"), adBox,
      h("div", { class: "label", style: { margin: "16px 0 8px" } }, "Route tĩnh (persistent)"), rtBox, err) });
  cancel.addEventListener("click", () => dlg.close());
  ok.addEventListener("click", async () => {
    err.hidden = true;
    const payload = { name: name.value.trim(), description: desc.value.trim(),
      adapters: ads.filter((a) => (a.name || "").trim()).map((a) => ({ name: a.name.trim(), dhcp: a.dhcp, ip: a.ip, mask: a.mask, gateway: a.gateway,
        dns: String(a.dns || "").split(/[,\s]+/).filter(Boolean) })),
      routes: routes.filter((r) => r.destination).map((r) => ({ destination: r.destination, mask: r.mask, gateway: r.gateway, metric: Number(r.metric) || 1 })) };
    busy(ok, true, "Đang lưu…");
    try {
      if (profile) await api(`/api/ui/net/profiles/${profile.id}`, { method: "PATCH", body: payload });
      else await api("/api/ui/net/profiles", { method: "POST", body: { mode: "manual", ...payload } });
      toast(profile ? "Đã lưu profile" : "Đã tạo profile");
      reload();
      dlg.close();
    } catch (e) { err.replaceChildren(icon("alert", "ico-sm"), e.message); err.hidden = false; }
    finally { busy(ok, false); }
  });
}

async function viewDialog(p) {
  let full;
  try { full = (await api(`/api/ui/net/profiles/${p.id}`)).profile; } catch (e) { toast(e.message, "err"); return; }
  const close = h("button", { class: "btn", type: "button" }, "Đóng");
  const dlg = dialog({ title: `Profile “${p.name}”`, wide: true, actions: [close],
    body: h("div", { class: "dlg-body" },
      h("dl", { class: "kv" }, h("dt", { text: "Nguồn" }), h("dd", { text: `${SOURCE[full.source] || full.source}${full.host ? ` · ${full.host}` : ""}` }),
        h("dt", { text: "Thành phần" }), h("dd", { text: full.components.map(compLabel).join(", ") }),
        h("dt", { text: "Route" }), h("dd", { text: String(full.summary.routes) }),
        h("dt", { text: "Rule tường lửa" }), h("dd", { text: String(full.summary.firewall_rules) }),
        h("dt", { text: "NAT / forwarding bật" }), h("dd", { text: `${full.summary.nat} / ${full.summary.forwarding_on} card` })),
      h("pre", { class: "snippet result", text: JSON.stringify(full.state, null, 1) })) });
  close.addEventListener("click", () => dlg.close());
}

function applyDialog(ctx, p) {
  const ads = p.summary.adapters || [];
  const map = {};
  const mapRows = ads.map((a) => {
    const i = h("input", { class: "input", value: a.name, "aria-label": `Card trên máy này cho ${a.name}`,
      oninput: () => { map[a.name] = i.value.trim(); } });
    return h("div", { class: "row-editor" }, h("code", { class: "truncate", text: adapterText(a) }), h("span", { class: "subtle", text: "→ card trên máy này" }), i);
  });
  const selected = new Set(p.components);
  const jb = jobBox();
  const err = h("div", { class: "form-error", hidden: true });
  const dry = h("button", { class: "btn", type: "button" }, icon("eye"), "Chạy thử");
  const go = h("button", { class: "btn btn-primary", type: "button" }, icon("play"), "Áp lên máy…");
  const cancel = h("button", { class: "btn", type: "button" }, "Đóng");
  const dlg = dialog({ title: `Áp profile “${p.name}”`, wide: true, actions: [cancel, dry, go],
    body: h("div", { class: "dlg-body" },
      h("p", { text: "Agent so sánh profile với cấu hình hiện tại của máy và chỉ chạy những lệnh khác biệt. Chạy thử để xem kế hoạch (không thay đổi gì)." }),
      ads.length ? [h("div", { class: "label", style: { margin: "12px 0 8px" } }, "Ghép card mạng (máy khác tên card thì sửa ở đây; để trống = ghép theo MAC/tên)"), ...mapRows] : null,
      h("div", { class: "label", style: { margin: "16px 0 8px" } }, "Thành phần sẽ áp"),
      h("div", { class: "check-grid" }, p.components.map((c) => {
        const cb = h("input", { type: "checkbox", checked: true, onchange: () => (cb.checked ? selected.add(c) : selected.delete(c)) });
        return h("label", { class: "check-row" }, cb, h("span", { class: "t", text: compLabel(c) }));
      })), err, jb.el) });
  const ctrl = new AbortController();
  dlg.addEventListener("close", () => ctrl.abort());
  cancel.addEventListener("click", () => dlg.close());
  async function run(isDry) {
    err.hidden = true;
    if (!selected.size) { err.replaceChildren(icon("alert", "ico-sm"), "Chọn ít nhất một thành phần"); err.hidden = false; return; }
    if (!isDry && !(await confirmDialog({ title: `Áp profile “${p.name}” lên máy agent?`, danger: true, confirmLabel: "Áp",
      message: "Cấu hình mạng của máy sẽ đổi theo profile. Nếu đổi IP, kết nối tới máy có thể gián đoạn vài giây." }))) return;
    const btn = isDry ? dry : go;
    busy(btn, true, isDry ? "Đang chạy thử…" : "Đang áp…");
    try {
      const r = await api(`/api/ui/net/profiles/${p.id}/apply`, { method: "POST", body: { dry_run: isDry, map,
        components: p.components.filter((c) => selected.has(c)) } });
      ctx.refresh();
      const job = await waitJob(r.job.id, jb.show, ctrl.signal);
      if (job) toast(job.message, job.status === "completed" ? "ok" : "err");
    } catch (e) { err.replaceChildren(icon("alert", "ico-sm"), e.message); err.hidden = false; }
    finally { busy(btn, false); }
  }
  dry.addEventListener("click", () => run(true));
  go.addEventListener("click", () => run(false));
}

// ======================================================================== ROUTER MIKROTIK
function routerPane(ctx) {
  const addBtn = h("button", { class: "btn btn-primary", type: "button" }, icon("plus"), "Thêm thiết bị");
  const body = h("div", {}, skeletonRows(3));
  const el = h("div", {},
    h("section", { class: "panel" },
      h("div", { class: "panel-head" }, h("h2", { text: "Router MikroTik" }), addBtn),
      h("div", { class: "panel-body" }, h("p", { class: "subtle", text:
        "Agent kết nối router qua SSH, lấy bản xuất cấu hình (.rsc – đọc được, so sánh được) và bản nhị phân (.backup – khôi phục y nguyên) rồi lưu vào kho. " +
        "Mật khẩu router được mã hoá trên server và không bao giờ hiện lại trên web. Lần đầu kết nối, hệ thống ghi nhớ khoá SSH của router để chống giả mạo." }))),
    body);
  const open = new Set();
  let routers = [];

  addBtn.addEventListener("click", () => routerDialog(null, load));

  async function act(btn, label, fn) {
    busy(btn, true, label);
    try { await fn(); } catch (e) { toast(e.message, "err"); } finally { busy(btn, false); }
  }

  function backupsTable(r, holder) {
    holder.replaceChildren(skeletonRows(2));
    api(`/api/ui/net/routers/${r.id}/backups`).then(({ backups }) => {
      if (!backups.length) { holder.replaceChildren(h("p", { class: "subtle", style: { padding: "0 20px 16px" }, text: "Chưa có bản sao lưu nào. Bấm “Sao lưu ngay”." })); return; }
      holder.replaceChildren(h("div", { class: "table-wrap" }, h("table", { class: "table" },
        h("thead", {}, h("tr", {}, h("th", {}, "Thời gian"), h("th", {}, "Router"), h("th", { class: "num" }, ".rsc"), h("th", { class: "num" }, ".backup"),
          h("th", { class: "actions" }, h("span", { class: "sr-only" }, "Thao tác")))),
        h("tbody", {}, backups.map((b, i) => h("tr", {},
          h("td", { class: "tnum nowrap" }, fmtDate(b.created_at)),
          h("td", {}, h("span", { text: b.identity || "–" }), h("div", { class: "subtle", text: b.version ? `RouterOS ${b.version}` : "" })),
          h("td", { class: "num" }, fmtBytes(b.rsc_size)),
          h("td", { class: "num" }, b.has_binary ? fmtBytes(b.bin_size) : "–"),
          h("td", { class: "actions nowrap" },
            h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => rscDialog(b) }, icon("eye", "ico-sm"), "Xem"),
            i < backups.length - 1 ? h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => diffDialog(b) }, icon("diff", "ico-sm"), "So với bản trước") : null,
            h("a", { class: "btn btn-sm btn-ghost btn-icon", href: `/api/ui/net/router-backups/${b.id}/download/rsc`, title: "Tải .rsc", "aria-label": "Tải .rsc" }, icon("download", "ico-sm")),
            b.has_binary ? h("a", { class: "btn btn-sm btn-ghost", href: `/api/ui/net/router-backups/${b.id}/download/backup`, title: "Tải .backup" }, icon("download", "ico-sm"), ".backup") : null,
            h("button", { class: "btn btn-sm", type: "button", onclick: () => restoreDialog(ctx, r, b) }, icon("restore", "ico-sm"), "Khôi phục…"))))))));
    }).catch((e) => holder.replaceChildren(emptyState("alert", "Không tải được", e.message)));
  }

  function card(r) {
    const info = r.info || {};
    const holder = h("div");
    const isOpen = open.has(r.id);
    const testBtn = h("button", { class: "btn btn-sm", type: "button" }, icon("refresh", "ico-sm"), "Kiểm tra kết nối");
    const bkBtn = h("button", { class: "btn btn-sm btn-primary", type: "button" }, icon("upload", "ico-sm"), "Sao lưu ngay");
    const runJob = (btn, path, label) => act(btn, label, async () => {
      const res = await api(`/api/ui/net/routers/${r.id}/${path}`, { method: "POST", body: {} });
      ctx.refresh();
      const job = await waitJob(res.job.id, (j) => { if (j.status !== "pending") busy(btn, true, `${j.progress}%`); });
      toast(job.message, job.status === "completed" ? "ok" : "err", 9000);
      load();
    });
    testBtn.addEventListener("click", () => runJob(testBtn, "test", "Đang kết nối…"));
    bkBtn.addEventListener("click", () => { open.add(r.id); runJob(bkBtn, "backup", "Đang sao lưu…"); });
    const toggle = h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => { isOpen ? open.delete(r.id) : open.add(r.id); render(); } },
      icon(isOpen ? "up" : "chev", "ico-sm"), isOpen ? "Ẩn bản sao lưu" : "Các bản sao lưu");
    const edit = h("button", { class: "btn btn-sm btn-ghost btn-icon", type: "button", title: "Sửa", "aria-label": `Sửa ${r.name}`, onclick: () => routerDialog(r, load) }, icon("sliders", "ico-sm"));
    const del = h("button", { class: "btn btn-sm btn-ghost btn-icon danger", type: "button", title: "Xoá", "aria-label": `Xoá ${r.name}`, onclick: async () => {
      if (!(await confirmDialog({ title: `Xoá thiết bị “${r.name}”?`, danger: true, confirmLabel: "Xoá",
        message: "Xoá thiết bị và danh sách bản sao lưu của nó khỏi web. File đã lưu trong kho vẫn giữ nguyên (kho chỉ thêm, không xoá). Router không bị thay đổi." }))) return;
      try { await api(`/api/ui/net/routers/${r.id}`, { method: "DELETE" }); toast("Đã xoá thiết bị"); load(); } catch (e) { toast(e.message, "err"); }
    } }, icon("trash", "ico-sm"));
    if (isOpen) backupsTable(r, holder);
    return h("section", { class: "panel router-card" },
      h("div", { class: "panel-head" },
        h("div", { class: "router-title" }, icon("router"), h("div", {}, h("h2", { text: r.name }),
          h("div", { class: "subtle mono", text: `${r.username}@${r.host}:${r.port}` }))),
        h("div", { class: "btn-row", style: { marginTop: 0 } }, testBtn, bkBtn, edit, del)),
      h("div", { class: "panel-body" },
        h("dl", { class: "facts" },
          h("div", {}, h("dt", { text: "Identity" }), h("dd", { text: info.identity || "chưa kết nối" })),
          h("div", {}, h("dt", { text: "RouterOS" }), h("dd", { text: info.version || "–" })),
          h("div", {}, h("dt", { text: "Board" }), h("dd", { text: info.board ? `${info.board} (${info.architecture || ""})` : "–" })),
          h("div", {}, h("dt", { text: "Sao lưu gần nhất" }), h("dd", { text: r.last_backup ? fmtRelative(r.last_backup.created_at) : "chưa có" })),
          h("div", {}, h("dt", { text: "Khoá SSH" }), h("dd", { class: "mono", text: r.host_key ? `${r.host_key.slice(0, 22)}…` : "ghi nhận ở lần kết nối đầu", title: r.host_key || "" }))),
        h("div", { style: { marginTop: "12px" } }, toggle)),
      holder);
  }

  function render() {
    if (!routers.length) {
      body.replaceChildren(h("section", { class: "panel" }, emptyState("router", "Chưa có thiết bị nào",
        "Thêm router MikroTik (IP, cổng SSH, tài khoản). Không có router thật? Chạy deploy\\demo\\mikrotik_gia_lap.py để có router giả lập ở 127.0.0.1:2222.")));
      return;
    }
    body.replaceChildren(...routers.map(card));
  }

  async function load() {
    try { routers = (await api("/api/ui/net/routers")).routers; render(); }
    catch (e) { body.replaceChildren(emptyState("alert", "Không tải được danh sách router", e.message)); }
  }
  load();
  return { el, destroy() {} };
}

function routerDialog(r, reload) {
  const name = h("input", { class: "input", maxlength: "60", value: r ? r.name : "", placeholder: "vd R1 phòng lab" });
  const host = h("input", { class: "input", value: r ? r.host : "", placeholder: "vd 192.168.88.1" });
  const port = h("input", { class: "input", type: "number", min: "1", max: "65535", value: r ? String(r.port) : "22" });
  const user = h("input", { class: "input", value: r ? r.username : "admin", autocomplete: "off" });
  const pass = h("input", { class: "input", type: "password", autocomplete: "new-password", placeholder: r ? "Để trống = giữ mật khẩu cũ" : "" });
  const err = h("div", { class: "form-error", hidden: true });
  const ok = h("button", { class: "btn btn-primary", type: "button" }, icon("check"), r ? "Lưu" : "Thêm");
  const cancel = h("button", { class: "btn", type: "button" }, "Huỷ");
  const dlg = dialog({ title: r ? `Sửa thiết bị “${r.name}”` : "Thêm router MikroTik", actions: [cancel, ok],
    body: h("div", { class: "dlg-body" }, field("Tên thiết bị", name),
      h("div", { class: "form-grid" }, field("Địa chỉ (IP/tên máy)", host), field("Cổng SSH", port)),
      h("div", { class: "form-grid" }, field("Tài khoản", user), field("Mật khẩu", pass)),
      h("p", { class: "hint", text: "Nên tạo trên router một tài khoản riêng cho sao lưu (nhóm full để xuất được mật khẩu và nạp lại .backup). Bật dịch vụ SSH: /ip service enable ssh" }),
      err) });
  cancel.addEventListener("click", () => dlg.close());
  ok.addEventListener("click", async () => {
    err.hidden = true;
    busy(ok, true, "Đang lưu…");
    const body = { name: name.value.trim(), host: host.value.trim(), port: Number(port.value), username: user.value.trim() };
    if (pass.value) body.password = pass.value;
    try {
      await api(r ? `/api/ui/net/routers/${r.id}` : "/api/ui/net/routers", { method: r ? "PATCH" : "POST", body });
      toast(r ? "Đã lưu thiết bị" : "Đã thêm thiết bị – bấm “Kiểm tra kết nối” để thử");
      reload();
      dlg.close();
    } catch (e) { err.replaceChildren(icon("alert", "ico-sm"), e.message); err.hidden = false; }
    finally { busy(ok, false); }
  });
  name.focus();
}

async function rscDialog(b) {
  let text;
  try { text = (await api(`/api/ui/net/router-backups/${b.id}/rsc`)).text; } catch (e) { toast(e.message, "err"); return; }
  const close = h("button", { class: "btn", type: "button" }, "Đóng");
  const dl = h("a", { class: "btn", href: `/api/ui/net/router-backups/${b.id}/download/rsc` }, icon("download", "ico-sm"), "Tải .rsc");
  const dlg = dialog({ title: `Cấu hình ${b.identity || "router"} · ${fmtDate(b.created_at)}`, wide: true, actions: [dl, close],
    body: h("div", { class: "dlg-body" }, h("pre", { class: "snippet result", text })) });
  close.addEventListener("click", () => dlg.close());
}

async function diffDialog(b) {
  let d;
  try { d = await api(`/api/ui/net/router-backups/${b.id}/diff`); } catch (e) { toast(e.message, "err"); return; }
  const pre = h("pre", { class: "snippet result diff" });
  if (!d.diff) pre.textContent = "Hai bản giống hệt nhau (bỏ qua dòng ngày giờ ở đầu file).";
  else pre.append(...d.diff.split("\n").map((l) => h("span", { class: l.startsWith("+") && !l.startsWith("+++") ? "add"
    : l.startsWith("-") && !l.startsWith("---") ? "del" : l.startsWith("@@") ? "hunk" : "", text: `${l}\n` })));
  const close = h("button", { class: "btn", type: "button" }, "Đóng");
  const dlg = dialog({ title: `So sánh cấu hình: ${fmtDate(d.old.created_at)} → ${fmtDate(d.new.created_at)}`, wide: true, actions: [close],
    body: h("div", { class: "dlg-body" }, h("p", {}, h("strong", { class: "ok-text", text: `+${d.added} dòng thêm` }), " · ",
      h("strong", { class: "err-text", text: `−${d.removed} dòng bớt` })), pre) });
  close.addEventListener("click", () => dlg.close());
}

function restoreDialog(ctx, r, b) {
  const modes = [["binary", "Nạp bản .backup (y nguyên)", "Router nạp lại toàn bộ cấu hình, tài khoản, chứng chỉ như lúc sao lưu rồi khởi động lại (mất kết nối 1–2 phút). Dùng cho cùng router/cùng model."],
    ["import", "Nhập script .rsc (gộp)", "Chạy lại các lệnh trong bản xuất trên cấu hình hiện tại – không xoá cấu hình đang có, mục trùng có thể báo lỗi. Hợp để chuyển cấu hình sang router khác."]];
  let mode = b.has_binary ? "binary" : "import";
  const opts = h("div", {}, modes.map(([v, t, d]) => h("label", { class: "check-row option" },
    h("input", { type: "radio", name: "rmode", value: v, checked: v === mode, disabled: v === "binary" && !b.has_binary, onchange: () => { mode = v; } }),
    h("span", {}, h("span", { class: "t", text: t }), h("span", { class: "d", style: { display: "block" }, text: d })))));
  const jb = jobBox();
  const err = h("div", { class: "form-error", hidden: true });
  const go = h("button", { class: "btn btn-danger-solid", type: "button" }, icon("restore"), "Khôi phục");
  const cancel = h("button", { class: "btn", type: "button" }, "Đóng");
  const dlg = dialog({ title: `Khôi phục router “${r.name}”`, wide: true, actions: [cancel, go],
    body: h("div", { class: "dlg-body" }, h("p", { text: `Từ bản ${fmtDate(b.created_at)} (${b.identity || "?"}, RouterOS ${b.version || "?"}).` }), opts, err, jb.el) });
  const ctrl = new AbortController();
  dlg.addEventListener("close", () => ctrl.abort());
  cancel.addEventListener("click", () => dlg.close());
  go.addEventListener("click", async () => {
    if (!(await confirmDialog({ title: "Khôi phục cấu hình router?", danger: true, confirmLabel: "Khôi phục",
      message: mode === "binary" ? "Router sẽ nạp bản .backup và KHỞI ĐỘNG LẠI. Cấu hình hiện tại bị thay thế." : "Các lệnh trong bản .rsc sẽ chạy trên router đang hoạt động." }))) return;
    err.hidden = true;
    busy(go, true, "Đang khôi phục…");
    try {
      const res = await api(`/api/ui/net/router-backups/${b.id}/restore`, { method: "POST", body: { mode } });
      ctx.refresh();
      const job = await waitJob(res.job.id, jb.show, ctrl.signal);
      if (job) toast(job.message, job.status === "completed" ? "ok" : "err", 9000);
    } catch (e) { err.replaceChildren(icon("alert", "ico-sm"), e.message); err.hidden = false; }
    finally { busy(go, false); }
  });
}
