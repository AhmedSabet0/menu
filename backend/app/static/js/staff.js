// Staff screens: language, icons, app frame, forms, charts.
// UI text is written in English in the code; the Arabic lives in /static/i18n/staff.ar.json.
let DICT = null, PATTERNS = [];
const savedLang = localStorage.getItem("staff_lang");
const LANG = savedLang || ((navigator.languages || [navigator.language]).some(l => l?.startsWith("ar")) ? "ar" : "en");
document.documentElement.lang = LANG;
document.documentElement.dir = LANG === "ar" ? "rtl" : "ltr";

function t(s, vars) {
  let out = DICT?.[s];
  if (out === undefined && DICT) {
    for (const [re, to] of PATTERNS) { const m = re.exec(s); if (m) { out = to.replace(/\$(\d)/g, (_, n) => t(m[n])); break; } }
  }
  out ??= s;
  for (const [k, v] of Object.entries(vars || {})) out = out.replaceAll(`{${k}}`, v);
  return out;
}
tr = t;

async function startStaff(boot) {
  if (LANG === "ar") {
    try {
      const d = await fetch("/static/i18n/staff.ar.json").then(r => r.json());
      PATTERNS = Object.entries(d._patterns || {}).map(([k, v]) => [new RegExp(k, "s"), v]);
      delete d._patterns; DICT = d;
    } catch {}
  }
  document.querySelectorAll("[data-t]").forEach(el => el.textContent = t(el.dataset.t));
  document.querySelectorAll("[data-tp]").forEach(el => el.placeholder = t(el.dataset.tp));
  if (document.body.dataset.title) document.title = t(document.body.dataset.title);
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  await boot?.();
}
function switchLang() { localStorage.setItem("staff_lang", LANG === "ar" ? "en" : "ar"); location.reload(); }

const SEP = LANG === "ar" ? "\u060c " : ", ";
const nameOf = o => (LANG === "ar" && o.name_ar) || o.name;
const optsOf = i => ((LANG === "ar" && i.options_ar) || i.options || []).join(SEP);
const locale = LANG === "ar" ? "ar-EG-u-nu-latn" : "en-GB";
fmt.time = v => toDate(v).toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" });
fmt.datetime = v => toDate(v).toLocaleString(locale, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
fmt.date = v => new Date(v.length === 10 ? v + "T12:00" : v).toLocaleDateString(locale, { day: "numeric", month: "short", year: "numeric" });
fmt.day = v => new Date(v + "T12:00").toLocaleDateString(locale, { day: "numeric", month: "short" });
fmt.ago = v => { const m = Math.floor((Date.now() - toDate(v)) / 60000); return m < 1 ? t("now") : m < 60 ? t("{n} min", { n: m }) : t("{n} h", { n: Math.floor(m / 60) }); };
const CUR = { get code() { const c = Auth.user?.currency || "EGP"; return t(c); } };
const cash = (v, cur) => `${fmt.money(v)} ${cur ? t(cur) : CUR.code}`;
const whole = v => Number(v || 0).toLocaleString("en", { maximumFractionDigits: 0 });

const ICONS = {
  reports: "M4 20V10m6 10V4m6 16v-7m4 7H2", menu: "M5 3h14v18l-3-2-2 2-2-2-2 2-2-2-3 2zM9 8h6M9 12h6", ai: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z",
  tables: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h3v3h-3zM18 18h3v3h-3z", stock: "M3 8l9-5 9 5v8l-9 5-9-5zM3 8l9 5 9-5M12 13v8", expenses: "M3 6h18v12H3zM12 15a3 3 0 100-6 3 3 0 000 6zM6 9v.01M18 15v.01",
  staff: "M9 11a4 4 0 100-8 4 4 0 000 8zM2 21c0-4 3-7 7-7s7 3 7 7M16 3.5a4 4 0 010 7.5M18 14.5c2.4 1 4 3.4 4 6.5", tax: "M4 21h16M5 21V9m14 12V9M9 21V12m6 9V12M2 9l10-6 10 6z", design: "M12 3a9 9 0 100 18c1.5 0 2-1 2-2 0-1.5-1-1.5-1-3 0-1 1-2 2-2h3a3 3 0 003-3c0-4-4-8-9-8zM7.5 12v.01M9 7.5v.01M14 7v.01",
  settings: "M4 7h10M18 7h2M4 17h2M10 17h10M16 9a2 2 0 100-4 2 2 0 000 4zM8 19a2 2 0 100-4 2 2 0 000 4z", more: "M5 12v.01M12 12v.01M19 12v.01", logout: "M15 4h4v16h-4M10 8l-4 4 4 4M6 12h10", lang: "M3 5h10M8 3v2M11 5c-1 4-4 7-8 9M5 9c2 3 4 4 7 5M12 21l4-10 4 10M13.5 18h5",
  cashier: "M4 10h16v10H4zM7 10V4h10v6M8 14h.01M12 14h.01M16 14h.01M8 17h8", kitchen: "M6 13a4 4 0 010-8 6 6 0 0112 0 4 4 0 010 8v7H6zM6 17h12", waiter: "M12 5a8 8 0 018 8H4a8 8 0 018-8zM12 5V3M3 16h18M8 20h8", key: "M15.5 14a5.5 5.5 0 10-5.2-3.7L3 17.6V21h3.5v-2.5H9V16h2l1.7-2.3c.9.2 1.8.3 2.8.3zM16.5 7.5v.01", shop: "M4 9l1-5h14l1 5M4 9v11h16V9M4 9a3 3 0 006 0 3 3 0 004 0 3 3 0 006 0M9 20v-6h6v6",
};
const icon = k => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${ICONS[k] || ""}"/></svg>`;

// Top bar of the single-screen apps
function staffTopbar(title, links = []) {
  const u = Auth.user, bar = document.createElement("div");
  bar.className = "topbar";
  bar.innerHTML = `<b>${esc(u?.tenant_name || t("Platform"))}</b><span class="small">${esc(t(title))}</span>
    <span id="live-dot" class="live" role="status" title="${esc(t("Connecting"))}"></span><span class="grow"></span>
    ${links.map(([href, label]) => `<a href="${href}">${esc(t(label))}</a>`).join("")}
    <button class="link" id="lang-btn">${LANG === "ar" ? "English" : t("_arabic")}</button>
    <button class="link" id="logout-btn">${t("Log out")}</button>`;
  document.body.prepend(bar);
  bar.querySelector("#logout-btn").onclick = () => Auth.logout();
  bar.querySelector("#lang-btn").onclick = switchLang;
  return bar;
}
function setLive(on) {
  const d = document.getElementById("live-dot");
  if (d) { d.classList.toggle("on", on); d.title = on ? t("Connected") : t("Connection lost, trying again"); }
}

function dialog(title, html, onMount, { wide = false } = {}) {
  return modal(`<div class="head"><h2>${esc(title)}</h2><button class="x" data-close aria-label="${esc(t("Close"))}">✕</button></div>${html}`, (m, close) => {
    if (wide) m.classList.add("wide");
    m.setAttribute("role", "dialog"); m.setAttribute("aria-modal", "true"); m.setAttribute("aria-label", title);
    onMount?.(m, close);
  });
}
function ask(title, text, action, { danger = false } = {}) {
  return new Promise(done => {
    let answer = false;
    const close = dialog(title, `<p>${esc(text)}</p><div class="row"><button class="btn ${danger ? "danger" : ""}" id="yes">${esc(action)}</button><button class="btn plain" data-close>${t("Cancel")}</button></div>`,
      m => { m.querySelector("#yes").onclick = () => { answer = true; close(); done(true); }; });
    const bg = [...document.querySelectorAll(".modal-bg")].pop();
    new MutationObserver((_, o) => { if (!bg.isConnected) { o.disconnect(); if (!answer) done(false); } }).observe(document.body, { childList: true });
  });
}

function fieldHtml(f) {
  const v = f.value ?? "", id = `f-${f.name}`;
  if (f.type === "checkbox") return `<label class="check"><input type="checkbox" name="${f.name}" ${v ? "checked" : ""}><span>${esc(f.label)}</span></label>`;
  let input;
  if (f.type === "select") input = `<select id="${id}" name="${f.name}">${f.options.map(([val, lab]) => `<option value="${esc(val)}" ${String(val) === String(v) ? "selected" : ""}>${esc(lab)}</option>`).join("")}</select>`;
  else if (f.type === "textarea") input = `<textarea id="${id}" name="${f.name}" rows="${f.rows || 2}" ${f.max ? `maxlength="${f.max}"` : ""}>${esc(v)}</textarea>`;
  else input = `<input id="${id}" name="${f.name}" type="${f.type || "text"}" value="${esc(v)}" ${f.required ? "required" : ""} ${f.max ? `maxlength="${f.max}"` : ""} ${f.ltr ? `dir="ltr"` : ""} ${f.auto ? `autocomplete="${f.auto}"` : ""} ${f.type === "number" ? `step="${f.step || "any"}" min="${f.min ?? 0}" inputmode="decimal"` : ""}>`;
  return `<div class="field"><label for="${id}">${esc(f.label)}</label>${input}${f.hint ? `<div class="hint">${esc(f.hint)}</div>` : ""}</div>`;
}
function readForm(form, fields) {
  const out = {};
  for (const f of fields) {
    const el = form.elements[f.name];
    if (f.type === "checkbox") out[f.name] = el.checked;
    else if (f.type === "number") out[f.name] = el.value === "" ? null : Number(el.value);
    else out[f.name] = el.value.trim() === "" ? (f.blank ?? null) : el.value.trim();
  }
  return out;
}
// Runs an action from a button: disables it, shows errors, re-enables it
async function busy(btn, fn) {
  btn.disabled = true;
  try { return await fn(); } catch (e) { toast(e.message, "bad"); } finally { btn.disabled = false; }
}
function formDialog(title, fields, onSubmit, { intro = "", save = t("Save"), done = t("Saved") } = {}) {
  dialog(title, `${intro ? `<p class="muted">${esc(intro)}</p>` : ""}<form>${fields.map(fieldHtml).join("")}<button class="btn block">${esc(save)}</button></form>`, (m, close) => {
    m.querySelector("form").onsubmit = e => {
      e.preventDefault();
      busy(e.target.querySelector("button.block"), async () => { await onSubmit(readForm(e.target, fields)); close(); if (done) toast(done, "ok"); });
    };
    if (matchMedia("(min-width: 700px)").matches) m.querySelector("form input, form select, form textarea")?.focus();
  });
}
function passwordDialog() {
  formDialog(t("Change my password"), [
    { name: "current", label: t("Current password"), type: "password", required: true, auto: "current-password" },
    { name: "new", label: t("New password"), type: "password", required: true, auto: "new-password", hint: t("At least 8 characters") },
  ], body => api("/api/auth/password", { method: "POST", body }), { done: t("Password changed") });
}

// ---------- period picker: today / 7 days / month / custom
const isoDay = d => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
const PERIOD = (() => {
  const now = new Date(), back = n => { const d = new Date(now); d.setDate(d.getDate() - n); return isoDay(d); };
  return { today: () => [isoDay(now), isoDay(now)], yesterday: () => [back(1), back(1)], week: () => [back(6), isoDay(now)],
    month: () => [isoDay(new Date(now.getFullYear(), now.getMonth(), 1)), isoDay(now)],
    last_month: () => [isoDay(new Date(now.getFullYear(), now.getMonth() - 1, 1)), isoDay(new Date(now.getFullYear(), now.getMonth(), 0))] };
})();
function periodPicker(state, onChange) {
  const names = { today: "Today", yesterday: "Yesterday", week: "7 days", month: "This month", last_month: "Last month" };
  const el = document.createElement("div"); el.className = "period";
  el.innerHTML = `<div class="tabs">${Object.entries(names).map(([k, v]) => `<button class="tab ${state.key === k ? "on" : ""}" data-k="${k}">${t(v)}</button>`).join("")}</div>
    <input type="date" aria-label="${esc(t("From"))}" value="${state.from}"><input type="date" aria-label="${esc(t("To"))}" value="${state.to}">`;
  el.querySelectorAll(".tab").forEach(b => b.onclick = () => { [state.from, state.to] = PERIOD[b.dataset.k](); state.key = b.dataset.k; onChange(); });
  const [a, b] = el.querySelectorAll("input");
  a.onchange = b.onchange = () => { if (!a.value || !b.value) return; state.from = a.value; state.to = b.value < a.value ? a.value : b.value; state.key = null; onChange(); };
  return el;
}
const query = s => `from=${s.from}&to=${s.to}`;

// ---------- one-series bar chart with hover values
function barChart(rows, { label, value, tip, height = 200 }) {
  const el = document.createElement("div"); el.className = "chart";
  const vals = rows.map(value), max = Math.max(...vals, 1), step = 10 ** Math.floor(Math.log10(max));
  const nice = [1, 1.5, 2, 3, 4, 5, 6, 8, 10].map(k => k * step).find(k => k >= max);
  const draw = W => {
    const H = height, B = 24, top = 16, slot = W / rows.length, bw = Math.min(34, Math.max(2, slot - Math.max(2, slot * .28)));
    const y = v => top + (H - B - top) * (1 - v / nice), every = Math.ceil(rows.length / Math.max(2, Math.floor(W / 74)));
    const bars = rows.map((r, i) => {
      const x = slot * i + (slot - bw) / 2, h = Math.max(vals[i] > 0 ? 2 : 0, y(0) - y(vals[i])), rad = Math.min(4, bw / 2, h);
      return `<rect class="hit" x="${slot * i}" y="${top}" width="${slot}" height="${H - B - top}" data-i="${i}" tabindex="0"></rect>
        <path class="bar" pointer-events="none" d="M${x} ${y(0)}v${-(h - rad)}q0 ${-rad} ${rad} ${-rad}h${bw - 2 * rad}q${rad} 0 ${rad} ${rad}v${h - rad}z"/>
        ${i % every === 0 ? `<text x="${Math.min(W - 26, Math.max(26, x + bw / 2))}" y="${H - 6}" text-anchor="middle">${esc(label(r))}</text>` : ""}`;
    }).join("");
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img">
      ${[nice, nice / 2].map(v => `<line x1="0" x2="${W}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)" stroke-dasharray="2 4"/><text x="0" y="${y(v) - 4}">${whole(v)}</text>`).join("")}
      <line x1="0" x2="${W}" y1="${y(0)}" y2="${y(0)}" stroke="var(--ink)"/>${bars}</svg><div class="tip" hidden></div>`;
    const box = el.querySelector(".tip");
    const show = i => { box.innerHTML = tip(rows[i]); box.hidden = false; const half = box.offsetWidth / 2; box.style.left = `${Math.min(W - half, Math.max(half, slot * (i + .5)))}px`; box.style.top = `${Math.max(box.offsetHeight - 26, y(vals[i]) - 6)}px`; };
    el.querySelectorAll(".hit").forEach(h => { h.onpointerenter = h.onfocus = () => show(+h.dataset.i); h.onpointerleave = h.onblur = () => box.hidden = true; });
  };
  let last = 0;
  new ResizeObserver(([e]) => { const w = Math.round(e.contentRect.width); if (w > 0 && w !== last) { last = w; draw(w); } }).observe(el);
  return el;
}

// Download a file from an endpoint that needs the login token
async function download(path) {
  const res = await fetch(path, { headers: { Authorization: `Bearer ${Auth.token}` } });
  if (!res.ok) throw new Error(t("The file could not be downloaded"));
  const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") || "")?.[1] || "file";
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await res.blob()); a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

// The profit bill shown to owners and tax inspectors: same lines, same order
function profitBill(f, cur) {
  const m = v => cash(v, cur), l = (a, v, c = "") => `<div class="l ${c}"><span>${a}</span><span>${v}</span></div>`;
  return `<div class="bill">
    ${l(t("Collected from customers"), m(f.total))}
    ${l(t("VAT, owed to the state"), `− ${m(f.vat)}`)}
    ${l(t("Revenue"), m(f.revenue), "sum")}
    ${l(t("Food and drink {a}, service {b}", { a: fmt.money(f.net_sales), b: fmt.money(f.net_service) }), "", "sub")}
    ${l(t("Ingredients used"), `− ${m(f.cost)}`)}
    ${l(t("Expenses"), `− ${m(f.expenses)}`)}
    ${l(t("Net profit"), m(f.net_profit), `sum total ${Number(f.net_profit) < 0 ? "minus" : ""}`)}
  </div>`;
}
