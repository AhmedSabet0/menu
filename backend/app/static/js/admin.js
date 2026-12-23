// Owner / manager app: frame, reports, tables, stock, expenses, staff, settings, platform
const user = Auth.require(["superadmin", "owner", "manager"]);
const isSuper = user?.role === "superadmin", isOwner = user?.role === "owner";
const VIEWS = {};
const TABS = isSuper ? { platform: ["Restaurants", "shop"], inspectors: ["Tax inspectors", "tax"] } : {
  reports: ["Reports", "reports"], menu: ["Menu", "menu"], ai: ["Read a menu with AI", "ai"], design: ["Menu design", "design"],
  tables: ["Tables and QR", "tables"], staff: ["Staff", "staff"], stock: ["Stock", "stock"], expenses: ["Expenses", "expenses"],
  tax: ["Tax", "tax"], ...(isOwner ? { settings: ["Settings", "settings"] } : {}),
};
let tab = Object.keys(TABS)[0];
let drawing = 0;   // guards against a slow page drawing over a newer one
const view = () => document.getElementById("view");

function drawNav() {
  const btn = k => `<button class="nav ${k === tab ? "on" : ""}" data-go="${k}" ${k === tab ? `aria-current="page"` : ""}>${icon(TABS[k][1])}<span>${t(TABS[k][0])}</span></button>`;
  document.getElementById("side").innerHTML = `
    <div class="place">${esc(user.tenant_name || "QR Order")}<small>${esc(user.full_name)}</small></div>
    ${Object.keys(TABS).map(btn).join("")}
    ${isSuper ? "" : `<hr>${[["/cashier", "Cashier", "cashier"], ["/waiter", "Waiter", "waiter"], ["/kitchen", "Kitchen", "kitchen"]].map(([h, n, i]) => `<a href="${h}">${icon(i)}<span>${t(n)}</span></a>`).join("")}`}
    <div class="grow"></div><hr>${accountButtons()}`;
  const short = isSuper ? Object.keys(TABS) : ["reports", "menu", "tables", "staff"];
  const labels = { tables: "Tables", platform: "Restaurants", inspectors: "Inspectors" };
  document.getElementById("dock").innerHTML = short.map(k => `<button class="${k === tab ? "on" : ""}" data-go="${k}">${icon(TABS[k][1])}<span>${t(labels[k] || TABS[k][0])}</span></button>`).join("") +
    `<button id="more" class="${short.includes(tab) ? "" : "on"}">${icon("more")}<span>${t("More")}</span></button>`;
  document.querySelectorAll("[data-go]").forEach(b => b.onclick = () => go(b.dataset.go));
  document.getElementById("more").onclick = () => dialog(t("More"), `<div class="side in-dialog">
      ${Object.keys(TABS).filter(k => !short.includes(k)).map(btn).join("")}
      ${isSuper ? "" : `<hr><a href="/cashier">${icon("cashier")}${t("Cashier")}</a><a href="/waiter">${icon("waiter")}${t("Waiter")}</a><a href="/kitchen">${icon("kitchen")}${t("Kitchen")}</a>`}
      <hr>${accountButtons()}</div>`, (m, close) => { m.querySelectorAll("[data-go]").forEach(b => b.onclick = () => { close(); go(b.dataset.go); }); wireAccount(m); });
  wireAccount(document.getElementById("side"));
}
const accountButtons = () => `<button class="nav" data-a="lang">${icon("lang")}<span>${LANG === "ar" ? "English" : t("_arabic")}</span></button>
  <button class="nav" data-a="pw">${icon("key")}<span>${t("Change my password")}</span></button><button class="nav" data-a="out">${icon("logout")}<span>${t("Log out")}</span></button>`;
function wireAccount(root) {
  root.querySelector("[data-a=lang]").onclick = switchLang;
  root.querySelector("[data-a=pw]").onclick = passwordDialog;
  root.querySelector("[data-a=out]").onclick = () => Auth.logout();
}
function go(k) { tab = k; history.replaceState(null, "", `#${k}`); drawNav(); view().innerHTML = ""; scrollTo(0, 0); render(); }
async function render() {
  const mine = ++drawing;
  try {
    const node = await VIEWS[tab]();
    if (mine === drawing && node) view().replaceChildren(node);
  } catch (e) {
    if (mine !== drawing) return;
    view().innerHTML = `<div class="paper empty"><p>${esc(e.message)}</p><button class="btn plain">${t("Try again")}</button></div>`;
    view().querySelector("button").onclick = render;
  }
}
// Page builder: title + actions + content, returned as one element
function pageEl(title, html, actions = "") {
  const el = document.createElement("div");
  el.innerHTML = `<div class="head" style="margin-bottom:20px"><h1>${esc(title)}</h1><div class="row wrap" data-actions>${actions}</div></div><div class="stack">${html}</div>`;
  el.$ = s => el.querySelector(s); el.$$ = s => [...el.querySelectorAll(s)];
  return el;
}
const state = { reports: { key: "today", from: PERIOD.today()[0], to: PERIOD.today()[1] }, expenses: { key: "month", from: PERIOD.month()[0], to: PERIOD.month()[1] },
                tax: { key: "month", from: PERIOD.month()[0], to: PERIOD.month()[1] } };

async function bootAdmin() {
  if (!user) return;
  const wanted = location.hash.slice(1);
  if (wanted in TABS) tab = wanted;
  else if (!isSuper) {
    try { if (!(await api("/api/items")).length) tab = "ai"; } catch {}  // new restaurant: start with the menu
  }
  drawNav(); await render();
  if (!isSuper) liveFeed(() => {});
}

// ================================================================= reports
const PAY = { cash: "Cash", card: "Card" };
VIEWS.reports = async () => {
  const s = state.reports;
  const [r, low] = await Promise.all([api(`/api/reports/summary?${query(s)}`), api("/api/ingredients?low_only=true")]);
  const el = pageEl(t("Reports"), `
    ${low.length ? `<div class="note pink"><b>${t("Running low")}:</b> ${low.map(i => `${esc(i.name)} (${fmt.qty(i.stock_qty)} ${esc(i.unit)})`).join(SEP)}</div>` : ""}
    <div class="figures"><div class="stack">${profitBill(r)}${reliability(r)}</div>
      <div class="stack">
        <div class="counts"><div><b>${whole(r.guests)}</b><span>${t("Guests")}</span></div><div><b>${whole(r.invoices)}</b><span>${t("Receipts")}</span></div>
          <div><b>${whole(r.avg_ticket)}</b><span>${t("Average receipt")}</span></div><div><b>${r.avg_per_guest === null ? "–" : whole(r.avg_per_guest)}</b><span>${t("Average per guest")}</span></div></div>
        <div class="paper"><h2>${s.from === s.to ? t("Sales by hour") : t("Sales by day")}</h2><div id="chart"></div></div>
      </div></div>
    <div class="halves">
      <div class="paper"><h2>${t("Best sellers")}</h2>${r.top_items.length ? `<div class="tablewrap"><table><tr><th>${t("Item")}</th><th class="n">${t("Sold")}</th><th class="n">${t("Sales")}</th><th class="n">${t("Margin")}</th></tr>
        ${r.top_items.slice(0, 10).map(i => `<tr><td>${esc(i.name)}</td><td class="n">${i.qty}</td><td class="n">${fmt.money(i.revenue)}</td><td class="n">${Number(i.cost) ? Math.round((1 - i.cost / i.revenue) * 100) + "%" : "–"}</td></tr>`).join("")}</table></div>` : `<p class="muted">${t("Nothing sold in this period.")}</p>`}</div>
      <div class="stack">
        <div class="paper"><h2>${t("How guests paid")}</h2><table>${Object.entries(r.by_payment).map(([k, v]) => `<tr><td>${t(PAY[k] || k)}</td><td class="n">${v.count}</td><td class="n">${fmt.money(v.total)}</td></tr>`).join("") || `<tr><td class="muted">${t("No receipts yet.")}</td></tr>`}</table></div>
        <div class="paper"><h2>${t("By cashier")}</h2><table>${r.by_cashier.map(v => `<tr><td>${esc(v.cashier)}</td><td class="n">${v.count}</td><td class="n">${fmt.money(v.total)}</td></tr>`).join("") || `<tr><td class="muted">${t("No receipts yet.")}</td></tr>`}</table></div>
        <div class="paper"><h2>${t("Taken off bills")}</h2><table><tr><td>${t("Discounts")}</td><td class="n">${fmt.money(r.discount)}</td></tr><tr><td>${t("Cancelled items ({n})", { n: r.voided_items })}</td><td class="n">${fmt.money(r.voided_value)}</td></tr></table></div>
      </div>
    </div>`);
  el.$("[data-actions]").append(periodPicker(s, render));
  el.$("#chart").append(salesChart(r, s));
  return el;
};
function salesChart(r, s, cur) {
  const oneDay = s.from === s.to;
  let rows;
  if (oneDay) {
    const hours = Object.keys(r.by_hour).map(Number);
    if (hours.length) rows = Array.from({ length: Math.max(...hours) - Math.min(...hours) + 1 }, (_, i) => { const h = Math.min(...hours) + i; return { h, ...(r.by_hour[h] || { total: 0, count: 0, guests: 0 }) }; });
  } else if (Object.keys(r.by_day).length) {
    rows = [];
    for (let d = new Date(s.from + "T12:00"); isoDay(d) <= s.to && rows.length < 400; d.setDate(d.getDate() + 1)) rows.push({ d: isoDay(d), ...(r.by_day[isoDay(d)] || { total: 0, count: 0, guests: 0 }) });
  }
  if (!rows) { const p = document.createElement("p"); p.className = "muted"; p.textContent = t("Sales will show here after the first bill is closed."); return p; }
  const name = x => oneDay ? fmt.time(`2000-01-01T${String(x.h).padStart(2, "0")}:00:00`.replace(/$/, offset())) : fmt.day(x.d);
  return barChart(rows, { label: name, value: x => Number(x.total), tip: x => `${name(x)}<br><b>${cash(x.total, cur)}</b><br>${t("{n} receipts", { n: x.count })}, ${t("{n} guests", { n: x.guests })}` });
}
const offset = () => { const m = -new Date(2000, 0, 1).getTimezoneOffset(), a = Math.abs(m); return `${m < 0 ? "-" : "+"}${String(Math.floor(a / 60)).padStart(2, "0")}:${String(a % 60).padStart(2, "0")}`; };
function reliability(r) {
  const out = [];
  if (r.invoices && r.cost_coverage !== null && r.cost_coverage < 95) out.push(t("Only {n}% of sales have a recipe with costs, so the real profit is lower than this. Add recipes from the Menu page.", { n: r.cost_coverage }));
  if (r.invoices && !Number(r.expenses)) out.push(t("No expenses are recorded for this period. Add rent, salaries and bills to get the real profit."));
  if (r.visits_without_guest_count) out.push(t("{n} receipts have no guest count.", { n: r.visits_without_guest_count }));
  return out.length ? `<div class="note yellow small">${out.map(x => `<p>${x}</p>`).join("")}</div>` : "";
}

// ================================================================== tables
VIEWS.tables = async () => {
  const tables = await api("/api/tables");
  const el = pageEl(t("Tables and QR"), `<div class="qrs">${tables.map(x => `<div class="${x.is_active ? "" : "off"}"><b>${t("Table {n}", { n: esc(x.number) })}</b>
      <img src="${x.qr_url}" alt="QR" loading="lazy"><div class="small"><a href="/m/${x.token}" target="_blank" rel="noopener">${t("Open the menu")}</a></div>
      <button class="link small" data-edit="${x.id}">${x.is_active ? t("Edit") : t("Off, edit")}</button></div>`).join("")}</div>`,
    `<button class="btn plain" id="add">${t("Add tables")}</button><a class="btn" href="/qr-cards" target="_blank">${t("Print QR cards")}</a>`);
  el.$("#add").onclick = () => formDialog(t("Add tables"), [{ name: "count", label: t("How many tables?"), type: "number", value: 5, min: 1, step: 1, required: true }],
    async b => { await api("/api/tables/bulk", { method: "POST", body: b }); render(); }, { save: t("Add"), done: t("Tables added") });
  el.$$("[data-edit]").forEach(b => b.onclick = () => {
    const x = tables.find(i => i.id === +b.dataset.edit);
    dialog(t("Table {n}", { n: x.number }), `<form>${[{ name: "number", label: t("Number or name"), value: x.number, required: true, max: 20 }, { name: "seats", label: t("Seats"), type: "number", value: x.seats, min: 1, step: 1 },
      { name: "is_active", label: t("In use (its QR works)"), type: "checkbox", value: x.is_active }].map(fieldHtml).join("")}<button class="btn block">${t("Save")}</button></form>
      <hr style="border:0;border-top:1px solid var(--line);margin:20px 0"><p class="muted small">${t("If someone orders from outside with a photo of the QR, make a new one. The printed card stops working.")}</p><button class="btn danger" id="new">${t("Make a new QR")}</button>`, (m, close) => {
      m.querySelector("form").onsubmit = e => { e.preventDefault(); busy(m.querySelector(".block"), async () => {
        await api(`/api/tables/${x.id}`, { method: "PUT", body: { number: e.target.number.value.trim(), seats: +e.target.seats.value || 4, is_active: e.target.is_active.checked } }); close(); toast(t("Saved"), "ok"); render(); }); };
      m.querySelector("#new").onclick = ev => busy(ev.target, async () => { await api(`/api/tables/${x.id}/rotate-token`, { method: "POST" }); close(); toast(t("New QR ready. Print its card again."), "ok"); render(); });
    });
  });
  return el;
};

// =================================================================== stock
VIEWS.stock = async () => {
  const [ings, moves] = await Promise.all([api("/api/ingredients"), api("/api/stock-movements?limit=60")]);
  const value = ings.reduce((s, i) => s + Number(i.stock_value), 0);
  const WHY = { order: "Used in an order", cancel: "Returned, order cancelled", restock: "Purchase", adjust: "Count correction" };
  const el = pageEl(t("Stock"), ings.length ? `<div class="paper"><div class="head"><h2>${t("Ingredients")}</h2><span>${t("Stock value")}: <b>${cash(value)}</b></span></div>
      <div class="tablewrap"><table><tr><th>${t("Ingredient")}</th><th class="n">${t("In stock")}</th><th class="n">${t("Cost per unit")}</th><th class="n">${t("Value")}</th><th></th></tr>
      ${ings.map(i => `<tr><td><button class="link" data-act="edit" data-id="${i.id}">${esc(i.name)}</button></td><td class="n">${fmt.qty(i.stock_qty)} ${esc(i.unit)} ${i.is_low ? `<span class="chip pink">${t("Low")}</span>` : ""}</td>
        <td class="n">${fmt.qty(i.cost_per_unit)}</td><td class="n">${fmt.money(i.stock_value)}</td><td class="n"><button class="btn sm plain" data-act="buy" data-id="${i.id}">${t("Purchase")}</button> <button class="btn sm plain" data-act="count" data-id="${i.id}">${t("Count")}</button></td></tr>`).join("")}</table></div></div>
      <div class="paper"><h2>${t("Latest movements")}</h2><div class="tablewrap"><table><tr><th>${t("Time")}</th><th>${t("Ingredient")}</th><th class="n">${t("Change")}</th><th>${t("Reason")}</th></tr>
      ${moves.map(m => `<tr><td class="small">${fmt.datetime(m.created_at)}</td><td>${esc(m.ingredient)}</td><td class="n"><span class="num" dir="ltr">${Number(m.change) > 0 ? "+" : "−"}${fmt.qty(Math.abs(m.change))}</span> ${esc(m.unit)}</td><td class="small">${t(WHY[m.reason] || m.reason)}</td></tr>`).join("")}</table></div></div>`
    : `<div class="paper empty"><h2>${t("No ingredients yet")}</h2><p style="margin-inline:auto">${t("Add the ingredients you buy, then give each dish a recipe from the Menu page. Stock goes down with every order and the profit becomes accurate.")}</p></div>`,
    `<button class="btn" id="add">${t("Add an ingredient")}</button>`);
  const editor = i => formDialog(i ? i.name : t("Add an ingredient"), [
    { name: "name", label: t("Name"), value: i?.name, required: true, max: 120 },
    { name: "unit", label: t("Unit"), value: i?.unit || "g", required: true, max: 20, hint: t("For example g, ml or piece") },
    { name: "cost_per_unit", label: t("Cost per unit ({c})", { c: CUR.code }), type: "number", value: i?.cost_per_unit ?? 0 },
    { name: "low_stock_threshold", label: t("Warn me when stock falls below"), type: "number", value: i?.low_stock_threshold ?? 0 },
  ], async b => { await api(i ? `/api/ingredients/${i.id}` : "/api/ingredients", { method: i ? "PUT" : "POST", body: b }); render(); });
  el.$("#add").onclick = () => editor();
  el.$$("[data-act]").forEach(b => b.onclick = () => {
    const i = ings.find(x => x.id === +b.dataset.id);
    if (b.dataset.act === "edit") return editor(i);
    if (b.dataset.act === "buy") return formDialog(t("Purchase: {n}", { n: i.name }), [
      { name: "qty", label: t("Quantity received ({u})", { u: i.unit }), type: "number", required: true },
      { name: "total", label: t("Total paid ({c})", { c: CUR.code }), type: "number", hint: t("Used to work out the average cost") },
      { name: "note", label: t("Supplier or invoice number"), max: 60 },
    ], async v => { await api(`/api/ingredients/${i.id}/restock`, { method: "POST", body: { qty: v.qty, unit_cost: v.total === null ? null : Number((v.total / v.qty).toFixed(4)), note: v.note } }); render(); });
    formDialog(t("Count: {n}", { n: i.name }), [
      { name: "counted_qty", label: t("Quantity on the shelf now ({u})", { u: i.unit }), type: "number", value: Number(i.stock_qty), required: true },
      { name: "note", label: t("Reason, for example waste"), max: 60 },
    ], async v => { await api(`/api/ingredients/${i.id}/adjust`, { method: "POST", body: v }); render(); });
  });
  return el;
};

// ================================================================ expenses
const EXPENSE = { rent: "Rent", salaries: "Salaries", utilities: "Electricity, water, gas, internet", supplies: "Supplies and packaging", marketing: "Marketing", maintenance: "Maintenance", taxes: "Fees and licences", other: "Other" };
VIEWS.expenses = async () => {
  const s = state.expenses, r = await api(`/api/expenses?${query(s)}`);
  const el = pageEl(t("Expenses"), `
    <div class="note small">${t("Record what you pay apart from ingredients. Ingredients are counted automatically from recipes, and VAT is already taken out.")}</div>
    <div class="halves"><div class="paper"><h2>${t("Add an expense")}</h2><form>${[
      { name: "category", label: t("Type"), type: "select", options: r.categories.map(c => [c, t(EXPENSE[c])]) },
      { name: "amount", label: t("Amount ({c})", { c: CUR.code }), type: "number", step: "0.01", required: true },
      { name: "spent_on", label: t("Date"), type: "date", value: PERIOD.today()[0], required: true },
      { name: "note", label: t("Note"), max: 255 }].map(fieldHtml).join("")}<button class="btn block">${t("Add")}</button></form></div>
      <div class="paper"><div class="head"><h2>${t("Total")}</h2><b style="font-size:20px">${cash(r.total)}</b></div>
        ${Object.entries(r.by_category).sort((a, b) => b[1] - a[1]).map(([c, v]) => `<div style="padding:8px 0"><div class="row between small"><span>${t(EXPENSE[c])}</span><span class="num">${fmt.money(v)}</span></div><div class="meter"><i style="width:${v / r.total * 100}%"></i></div></div>`).join("") || `<p class="muted">${t("No expenses in this period.")}</p>`}</div></div>
    ${r.items.length ? `<div class="paper"><div class="tablewrap"><table><tr><th>${t("Date")}</th><th>${t("Type")}</th><th>${t("Note")}</th><th class="n">${t("Amount")}</th><th></th></tr>
      ${r.items.map(e => `<tr><td>${fmt.date(e.spent_on)}</td><td>${t(EXPENSE[e.category])}</td><td>${esc(e.note || "")}</td><td class="n">${fmt.money(e.amount)}</td><td class="n"><button class="btn sm danger" data-del="${e.id}">${t("Delete")}</button></td></tr>`).join("")}</table></div></div>` : ""}`);
  el.$("[data-actions]").append(periodPicker(s, render));
  el.$("form").onsubmit = e => { e.preventDefault(); const f = e.target; busy(f.querySelector("button"), async () => {
    await api("/api/expenses", { method: "POST", body: { category: f.category.value, amount: +f.amount.value, spent_on: f.spent_on.value, note: f.note.value.trim() || null } }); toast(t("Expense added"), "ok"); render(); }); };
  el.$$("[data-del]").forEach(b => b.onclick = () => busy(b, async () => { await api(`/api/expenses/${b.dataset.del}`, { method: "DELETE" }); toast(t("Deleted"), "ok"); render(); }));
  return el;
};

// =================================================================== staff
const ROLES = { waiter: ["Waiter", "Sees all tables, takes orders, serves, answers calls"], cashier: ["Cashier", "Closes bills, prints receipts, cancels items"],
  kitchen: ["Chef", "Sees food orders and marks them ready"], bar: ["Barista", "Sees drink orders and marks them ready"],
  manager: ["Manager", "Everything except restaurant settings"], owner: ["Owner", "Everything"] };
VIEWS.staff = async () => {
  const users = await api("/api/users");
  const el = pageEl(t("Staff"), `<div class="paper"><div class="tablewrap"><table><tr><th>${t("Name")}</th><th>${t("Job")}</th><th>${t("Email")}</th><th></th></tr>
    ${users.map(u => `<tr><td><b>${esc(u.full_name)}</b> ${u.is_active ? "" : `<span class="chip">${t("Stopped")}</span>`}</td><td>${t(ROLES[u.role]?.[0] || u.role)}</td><td class="small"><bdi>${esc(u.email)}</bdi></td>
      <td class="n">${u.id === user.id ? `<span class="muted small">${t("You")}</span>` : u.role === "owner" && !isOwner ? "" : `<button class="btn sm plain" data-id="${u.id}">${t("Edit")}</button>`}</td></tr>`).join("")}</table></div></div>`,
    `<button class="btn" id="add">${t("Add a staff account")}</button>`);
  const rolePicker = now => `<div class="field"><label>${t("Job")}</label><div class="roles">${Object.entries(ROLES).filter(([k]) => k !== "owner" || isOwner).map(([k, [n, d]]) => `<label><input type="radio" name="role" value="${k}" ${k === now ? "checked" : ""} required><span><b>${t(n)}</b><small>${t(d)}</small></span></label>`).join("")}</div></div>`;
  el.$("#add").onclick = () => dialog(t("Add a staff account"), `<form>${fieldHtml({ name: "full_name", label: t("Name"), required: true, max: 120 })}${rolePicker("waiter")}
      ${fieldHtml({ name: "email", label: t("Email"), type: "email", required: true, ltr: true, hint: t("Used only to log in. It does not have to be a real mailbox.") })}
      ${fieldHtml({ name: "password", label: t("Password"), required: true, ltr: true, auto: "off", hint: t("At least 6 characters") })}<button class="btn block">${t("Create the account")}</button></form>`, (m, close) => {
    m.querySelector("form").onsubmit = e => { e.preventDefault(); const f = e.target; busy(f.querySelector(".block"), async () => {
      const b = { full_name: f.full_name.value.trim(), email: f.email.value.trim(), password: f.password.value, role: f.role.value };
      await api("/api/users", { method: "POST", body: b }); close(); render(); shareLogin(b); }); };
  });
  el.$$("[data-id]").forEach(b => b.onclick = () => {
    const u = users.find(x => x.id === +b.dataset.id);
    dialog(u.full_name, `<form>${rolePicker(u.role)}${fieldHtml({ name: "password", label: t("New password"), ltr: true, auto: "off", hint: t("Leave empty to keep the current one") })}
      ${fieldHtml({ name: "is_active", label: t("Can log in"), type: "checkbox", value: u.is_active })}<button class="btn block">${t("Save")}</button></form>`, (m, close) => {
      m.querySelector("form").onsubmit = e => { e.preventDefault(); const f = e.target; busy(f.querySelector(".block"), async () => {
        await api(`/api/users/${u.id}`, { method: "PATCH", body: { role: f.role.value, is_active: f.is_active.checked, password: f.password.value || null } }); close(); toast(t("Saved"), "ok"); render(); }); };
    });
  });
  return el;
};
function shareLogin(b) {
  const text = `${t("Your account at {r}", { r: user.tenant_name || "QR Order" })}\n${location.origin}/login\n${t("Email")}: ${b.email}\n${t("Password")}: ${b.password}`;
  dialog(t("Account ready"), `<p>${t("Send these details to {n}. The password is not shown again.", { n: esc(b.full_name) })}</p><pre class="note" style="white-space:pre-wrap;font:inherit;margin:0 0 14px">${esc(text)}</pre>
    <div class="row wrap"><button class="btn" id="copy">${t("Copy")}</button><button class="btn plain" data-close>${t("Done")}</button></div>`, m =>
    m.querySelector("#copy").onclick = async () => { try { await navigator.clipboard.writeText(text); toast(t("Copied"), "ok"); } catch { toast(t("Select the text and copy it"), "warn"); } });
}

// ================================================================ settings
VIEWS.settings = async () => {
  const s = await api("/api/settings");
  const fields = { shop: [
      { name: "name", label: t("Restaurant name"), value: s.name, required: true, max: 120 },
      { name: "address", label: t("Address on the receipt"), value: s.address, blank: "", max: 255 },
      { name: "phone", label: t("Phone"), value: s.phone, blank: "", ltr: true, max: 40 },
      { name: "currency", label: t("Currency"), value: s.currency, required: true, ltr: true, max: 8 },
      { name: "timezone", label: t("Time zone"), value: s.timezone, required: true, ltr: true } ],
    money: [
      { name: "vat_rate", label: t("VAT %"), type: "number", step: "0.01", value: Number(s.vat_rate) },
      { name: "prices_include_vat", label: t("Menu prices"), type: "select", value: s.prices_include_vat ? "1" : "", options: [["", t("VAT is added to the bill")], ["1", t("Prices already include VAT")]] },
      { name: "service_rate", label: t("Service charge %"), type: "number", step: "0.01", value: Number(s.service_rate) },
      { name: "vat_on_service", label: t("VAT applies to the service charge too"), type: "checkbox", value: s.vat_on_service } ] };
  const el = pageEl(t("Settings"), `<div class="halves"><form class="paper" data-f="shop"><h2>${t("Restaurant")}</h2>${fields.shop.map(fieldHtml).join("")}<button class="btn">${t("Save")}</button></form>
    <form class="paper" data-f="money"><h2>${t("VAT and service")}</h2>${fields.money.map(fieldHtml).join("")}<div class="note small" id="example" style="margin-bottom:14px"></div><button class="btn">${t("Save")}</button></form></div>`);
  const money = el.$("[data-f=money]");
  const example = () => {
    const v = +money.vat_rate.value || 0, sr = +money.service_rate.value || 0, inc = !!money.prices_include_vat.value, service = 100 * sr / 100, base = money.vat_on_service.checked ? 100 + service : 100;
    const vat = inc ? base * v / (100 + v) : base * v / 100;
    el.$("#example").textContent = t("A 100 {c} order: the guest pays {total}, of which {vat} is VAT and {service} is service.", { c: CUR.code, total: fmt.money(100 + service + (inc ? 0 : vat)), vat: fmt.money(vat), service: fmt.money(service) });
  };
  money.oninput = example; example();
  el.$$("form").forEach(f => f.onsubmit = e => { e.preventDefault(); busy(f.querySelector("button"), async () => {
    const b = readForm(f, fields[f.dataset.f]);
    if ("prices_include_vat" in b) b.prices_include_vat = !!b.prices_include_vat;
    const r = await api("/api/settings", { method: "PATCH", body: b });
    user.tenant_name = r.name; user.currency = r.currency; Auth.save(Auth.token, user); drawNav(); toast(t("Saved"), "ok"); }); });
  return el;
};

// ================================================================ platform
VIEWS.platform = async () => {
  const list = await api("/api/platform/tenants");
  const el = pageEl(t("Restaurants"), `<div class="paper"><div class="tablewrap"><table><tr><th>${t("Name")}</th><th>${t("Joined")}</th><th>${t("Tax portal")}</th><th>${t("Status")}</th><th></th></tr>
    ${list.map(x => `<tr><td><b>${esc(x.name)}</b><div class="small muted"><bdi>${esc(x.slug)}</bdi></div></td><td class="small">${fmt.date(x.created_at)}</td>
      <td>${x.tax_consent_at ? `<span class="chip green">${t("Shared")}</span>` : `<span class="chip">${t("Not shared")}</span>`}</td><td>${x.is_active ? t("Working") : `<span class="chip pink">${t("Suspended")}</span>`}</td>
      <td class="n">${x.tax_consent_at ? `<button class="btn sm plain" data-stop="${x.id}">${t("Stop sharing")}</button> ` : ""}<button class="btn sm ${x.is_active ? "danger" : "plain"}" data-sus="${x.id}">${x.is_active ? t("Suspend") : t("Reactivate")}</button></td></tr>`).join("")}</table></div></div>`,
    `<button class="btn" id="add">${t("Add a restaurant")}</button>`);
  const patch = (id, body) => api(`/api/platform/tenants/${id}`, { method: "PATCH", body }).then(render).catch(e => toast(e.message, "bad"));
  el.$$("[data-sus]").forEach(b => b.onclick = async () => {
    const x = list.find(i => i.id === +b.dataset.sus);
    if (!x.is_active || await ask(t("Suspend {n}?", { n: x.name }), t("Its staff can't log in and its QR menus stop working until you reactivate it."), t("Suspend"), { danger: true })) patch(x.id, { is_active: !x.is_active });
  });
  el.$$("[data-stop]").forEach(b => b.onclick = async () => {
    const x = list.find(i => i.id === +b.dataset.stop);
    if (await ask(t("Stop sharing {n}?", { n: x.name }), t("Tax inspectors will no longer see this restaurant. Its owner can turn sharing on again."), t("Stop sharing"), { danger: true })) patch(x.id, { stop_tax_sharing: true });
  });
  el.$("#add").onclick = () => formDialog(t("Add a restaurant"), [
    { name: "name", label: t("Restaurant or café name"), required: true, max: 120 },
    { name: "slug", label: t("Short name in English letters"), required: true, ltr: true, hint: t("For example cafe-zamalek") },
    { name: "owner_name", label: t("Owner's name"), required: true }, { name: "owner_email", label: t("Owner's email"), type: "email", required: true, ltr: true },
    { name: "owner_password", label: t("Owner's password"), required: true, ltr: true, auto: "off", hint: t("At least 6 characters") },
  ], async b => { await api("/api/platform/tenants", { method: "POST", body: b }); render(); }, { save: t("Add") });
  return el;
};
VIEWS.inspectors = async () => {
  const list = await api("/api/platform/inspectors");
  const el = pageEl(t("Tax inspectors"), `<div class="note small">${t("Inspectors can only read. They see restaurants whose owners agreed to share, and each owner can see who opened their figures.")}</div>
    ${list.length ? `<div class="paper"><div class="tablewrap"><table><tr><th>${t("Name")}</th><th>${t("Email")}</th><th>${t("Status")}</th><th></th></tr>${list.map(u => `<tr><td><b>${esc(u.full_name)}</b></td><td class="small"><bdi>${esc(u.email)}</bdi></td><td>${u.is_active ? t("Working") : t("Stopped")}</td>
      <td class="n"><button class="btn sm plain" data-pw="${u.id}">${t("New password")}</button> <button class="btn sm ${u.is_active ? "danger" : "plain"}" data-on="${u.id}">${u.is_active ? t("Stop") : t("Reactivate")}</button></td></tr>`).join("")}</table></div></div>` : `<div class="paper empty">${t("No inspector accounts yet.")}</div>`}`,
    `<button class="btn" id="add">${t("Add an inspector")}</button>`);
  const patch = (id, body) => api(`/api/platform/inspectors/${id}`, { method: "PATCH", body });
  el.$("#add").onclick = () => formDialog(t("Add an inspector"), [{ name: "full_name", label: t("Name"), required: true }, { name: "email", label: t("Email"), type: "email", required: true, ltr: true },
    { name: "password", label: t("Password"), required: true, ltr: true, auto: "off", hint: t("At least 8 characters") }], async b => { await api("/api/platform/inspectors", { method: "POST", body: b }); render(); shareLogin(b); }, { done: "" });
  el.$$("[data-on]").forEach(b => b.onclick = () => busy(b, async () => { const u = list.find(x => x.id === +b.dataset.on); await patch(u.id, { is_active: !u.is_active }); render(); }));
  el.$$("[data-pw]").forEach(b => b.onclick = () => formDialog(t("New password"), [{ name: "password", label: t("New password"), required: true, ltr: true, auto: "off", hint: t("At least 8 characters") }], v => patch(b.dataset.pw, v)));
  return el;
};
