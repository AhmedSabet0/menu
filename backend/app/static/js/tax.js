// Read-only portal for tax inspectors
const user = Auth.require(["tax_inspector"]);
const s = { key: "month", from: PERIOD.month()[0], to: PERIOD.month()[1] };
let sort = "net_sales", search = "", chains = null, seq = 0;
const view = document.getElementById("view");
const FLAGS = { no_tax_id: "No tax number", zero_vat: "Sells with 0% VAT", many_voids: "Many cancelled items", high_discounts: "High discounts", cost_incomplete: "Ingredient costs incomplete", guests_incomplete: "Guest counts incomplete" };
const PROBLEM = { missing: "Receipt {n} is missing", chain_broken: "Receipt {n} does not follow the one before it", content_changed: "Receipt {n} was changed after it was issued", amount_changed: "The amount of receipt {n} was changed after it was issued", unreadable: "Receipt {n} can't be read", bill_without_receipt: "A closed bill has no receipt" };
const EXPENSE = { rent: "Rent", salaries: "Salaries", utilities: "Electricity, water, gas, internet", supplies: "Supplies and packaging", marketing: "Marketing", maintenance: "Maintenance", taxes: "Fees and licences", other: "Other" };
const flagChips = f => f.map(x => `<span class="chip yellow">${t(FLAGS[x])}</span>`).join("");
const COLS = [["guests", "Guests", whole], ["invoices", "Receipts", whole], ["net_sales", "Sales before VAT", fmt.money], ["vat", "VAT", fmt.money], ["consumption", "Ingredients used", fmt.money], ["expenses", "Expenses", fmt.money], ["net_profit", "Net profit", fmt.money]];

async function route() {
  const mine = ++seq, id = location.hash.match(/^#r(\d+)$/)?.[1];
  try { const el = id ? await restaurant(id) : await overview(); if (mine === seq) view.replaceChildren(el); }
  catch (e) { if (mine === seq) { view.innerHTML = `<div class="paper empty"><p>${esc(e.message)}</p><a href="#">${t("All restaurants")}</a></div>`; } }
}
function pageEl(html) { const el = document.createElement("div"); el.className = "stack"; el.innerHTML = html; el.$ = q => el.querySelector(q); el.$$ = q => [...el.querySelectorAll(q)]; return el; }

async function overview() {
  const r = await api(`/api/tax/overview?${query(s)}`);
  const el = pageEl(`<div class="head"><h1>${t("Restaurants and cafés")}</h1><div id="period"></div></div>
    ${r.totals.map(x => `<div class="big"><div><b>${whole(x.restaurants)}</b><span>${t("Restaurants")}</span></div><div><b>${whole(x.guests)}</b><span>${t("Guests")}</span></div><div><b>${whole(x.invoices)}</b><span>${t("Receipts")}</span></div>
      ${[["net_sales", "Sales before VAT"], ["vat", "VAT"], ["consumption", "Ingredients used"], ["net_profit", "Net profit"]].map(([k, l]) => `<div><b>${whole(x[k])}</b><span>${t(l)} (${t(x.currency)})</span></div>`).join("")}</div>`).join("")}
    <div class="paper"><div class="head"><input type="search" id="q" placeholder="${esc(t("Search by name or tax number"))}" value="${esc(search)}" style="max-width:320px"><button class="btn sm plain" id="csv">${t("Download as Excel (CSV)")}</button></div>
      <div class="tablewrap"><table><thead><tr><th>${t("Restaurant")}</th>${COLS.map(([k, l]) => `<th class="n" ${k === sort ? `aria-sort="descending"` : ""}><button data-s="${k}">${t(l)}</button></th>`).join("")}<th>${t("Receipt record")}</th></tr></thead><tbody></tbody></table></div></div>
    <p class="small muted">${t("Only restaurants whose owners agreed to share appear here. Profit is worked out from what each restaurant recorded: recipes, purchases and expenses.")}</p>`);
  const body = () => {
    const rows = r.restaurants.filter(x => `${x.name} ${x.tax_id || ""}`.toLowerCase().includes(search.toLowerCase())).sort((a, b) => b.figures[sort] - a.figures[sort]);
    el.$("tbody").innerHTML = rows.map(x => `<tr class="click" data-id="${x.id}"><td><a href="#r${x.id}"><b>${esc(x.name)}</b></a><div class="small muted">${[x.tax_id, x.governorate].filter(Boolean).map(esc).join(SEP)}</div><div class="chips">${flagChips(x.flags)}</div></td>
      ${COLS.map(([k, , f]) => `<td class="n">${f(x.figures[k])}</td>`).join("")}<td data-chain="${x.id}"></td></tr>`).join("") || `<tr><td colspan="9" class="empty">${r.restaurants.length ? t("No restaurant matches your search.") : t("No restaurant shares its figures yet.")}</td></tr>`;
    el.$$("tr.click").forEach(tr => tr.onclick = () => location.hash = `r${tr.dataset.id}`);
    paintChains();
  };
  const paintChains = () => { if (chains) el.$$("[data-chain]").forEach(td => { const c = chains[td.dataset.chain]; if (c) td.innerHTML = c.ok ? (c.receipts ? `<span class="chip green">${t("Complete")}</span>` : `<span class="chip">${t("None yet")}</span>`) : `<span class="chip pink">${t("Has problems")}</span>`; }); };
  body();
  api("/api/tax/integrity").then(c => { chains = c; paintChains(); }).catch(() => {});
  el.$("#period").append(periodPicker(s, route));
  el.$("#q").oninput = e => { search = e.target.value; body(); };
  el.$$("[data-s]").forEach(b => b.onclick = () => { sort = b.dataset.s; el.$$("th").forEach(th => th.removeAttribute("aria-sort")); b.parentElement.setAttribute("aria-sort", "descending"); body(); });
  el.$("#csv").onclick = e => busy(e.target, () => download(`/api/tax/overview.csv?${query(s)}`));
  return el;
}

async function restaurant(id) {
  const [d, rc] = await Promise.all([api(`/api/tax/restaurants/${id}?${query(s)}`), api(`/api/tax/restaurants/${id}/receipts?${query(s)}`)]);
  const r = d.restaurant, f = d.figures, cur = r.currency, money = v => fmt.money(v);
  const days = Object.entries(d.by_day).map(([k, v]) => ({ d: k, ...v }));
  const pct = (a, b) => Number(b) ? `${Math.round(a / b * 1000) / 10}%` : "–";
  const el = pageEl(`<div class="head"><div><a href="#">${t("All restaurants")}</a><h1>${esc(r.name)}</h1></div><div id="period"></div></div>
    <div class="paper row wrap" style="gap:8px 26px">${[["Tax registration number", r.tax_id], ["Activity code", r.activity_code], ["Address", [r.address, r.city, r.governorate].filter(Boolean).join(SEP)], ["Phone", r.phone], ["VAT", `${Number(r.vat_rate)}%, ${t(r.prices_include_vat ? "included in prices" : "added to the bill")}`], ["Service", `${Number(r.service_rate)}%`]].map(([l, v]) => `<div><div class="small muted">${t(l)}</div><b style="font-weight:600">${v ? esc(v) : t("Not entered")}</b></div>`).join("")}</div>
    ${d.integrity.ok ? (d.integrity.receipts ? `<div class="note green">${t("All {n} receipts are complete and unchanged.", { n: whole(d.integrity.receipts) })}</div>` : "") : `<div class="note pink"><b>${t("The receipt record has problems:")}</b>${d.integrity.problems.slice(0, 12).map(p => `<p style="margin:3px 0">${t(PROBLEM[p.problem], { n: p.serial })}</p>`).join("")}</div>`}
    ${d.flags.length ? `<div class="chips">${flagChips(d.flags)}</div>` : ""}
    <div class="figures"><div class="stack">${profitBill(f, cur)}${f.cost_coverage !== null && f.cost_coverage < 95 ? `<div class="note yellow small">${t("Only {n}% of sales have a recipe with costs, so ingredient use is under-counted and profit is over-stated.", { n: f.cost_coverage })}</div>` : ""}</div>
      <div class="stack"><div class="counts"><div><b>${whole(f.guests)}</b><span>${t("Guests")}</span></div><div><b>${whole(f.invoices)}</b><span>${t("Receipts")}</span></div><div><b>${whole(f.avg_ticket)}</b><span>${t("Average receipt")}</span></div><div><b>${f.avg_per_guest === null ? "–" : whole(f.avg_per_guest)}</b><span>${t("Average per guest")}</span></div></div>
        <div class="paper"><h2>${t("Collected by day")}</h2><div id="chart"></div></div></div></div>
    <div class="halves"><div class="paper"><h2>${t("Ingredients used")}</h2>${d.consumed.length ? `<div class="tablewrap"><table><tr><th>${t("Ingredient")}</th><th class="n">${t("Quantity")}</th><th class="n">${t("Value")}</th></tr>${d.consumed.map(c => `<tr><td>${esc(c.name)}</td><td class="n">${fmt.qty(c.qty)} ${esc(c.unit)}</td><td class="n">${money(c.value)}</td></tr>`).join("")}</table></div>` : `<p class="muted">${t("No ingredient use recorded in this period.")}</p>`}
          <table style="margin-top:10px;border-top:1px solid var(--ink)"><tr><td>${t("Bought in this period")}</td><td class="n">${money(f.purchases)}</td></tr><tr><td>${t("Used in orders")}</td><td class="n">${money(f.consumption)}</td></tr></table></div>
      <div class="paper"><h2>${t("Best sellers")}</h2>${d.top_items.length ? `<div class="tablewrap"><table><tr><th>${t("Item")}</th><th class="n">${t("Sold")}</th><th class="n">${t("Sales")}</th></tr>${d.top_items.slice(0, 12).map(i => `<tr><td>${esc(i.name)}</td><td class="n">${i.qty}</td><td class="n">${money(i.revenue)}</td></tr>`).join("")}</table></div>` : `<p class="muted">${t("Nothing sold in this period.")}</p>`}</div>
      <div class="paper"><h2>${t("How guests paid")}</h2><table>${Object.entries(d.by_payment).map(([k, v]) => `<tr><td>${t(k === "card" ? "Card" : "Cash")}</td><td class="n">${v.count}</td><td class="n">${money(v.total)}</td></tr>`).join("") || `<tr><td class="muted">${t("No receipts yet.")}</td></tr>`}</table>
        <h2 style="margin:18px 0 6px">${t("Taken off bills")}</h2><table><tr><td>${t("Discounts")}</td><td class="n">${money(f.discount)}</td><td class="n">${pct(f.discount, f.subtotal)}</td></tr><tr><td>${t("Cancelled items ({n})", { n: f.voided_items })}</td><td class="n">${money(f.voided_value)}</td><td class="n">${pct(f.voided_value, f.subtotal)}</td></tr></table></div>
      <div class="paper"><h2>${t("Expenses")}</h2><table>${Object.entries(d.expenses_by_category).map(([k, v]) => `<tr><td>${t(EXPENSE[k] || k)}</td><td class="n">${money(v)}</td></tr>`).join("") || `<tr><td class="muted">${t("No expenses in this period.")}</td></tr>`}</table>
        ${d.setting_changes.length ? `<h2 style="margin:18px 0 6px">${t("Changes to tax settings")}</h2><table>${d.setting_changes.map(c => `<tr><td class="small muted">${fmt.datetime(c.at)}</td><td class="small">${esc(Object.entries(c.details?.changes || {}).map(([k, v]) => `${t(k)}: ${t("from {a} to {b}", { a: t(v[0]), b: t(v[1]) })}`).join(SEP))}</td></tr>`).join("")}</table>` : ""}</div></div>
    <div class="paper"><div class="head"><h2>${t("{n} receipts", { n: whole(rc.total) })}</h2><button class="btn sm plain" id="csv">${t("Download as Excel (CSV)")}</button></div><div id="list"></div></div>`);
  el.$("#period").append(periodPicker(s, route));
  el.$("#chart").append(days.length ? barChart(days, { label: x => fmt.day(x.d), value: x => Number(x.total), tip: x => `${fmt.day(x.d)}<br><b>${cash(x.total, cur)}</b><br>${t("{n} receipts", { n: x.count })}${SEP}${t("{n} guests", { n: x.guests })}` }) : Object.assign(document.createElement("p"), { className: "muted", textContent: t("Nothing sold in this period.") }));
  el.$("#csv").onclick = e => busy(e.target, () => download(`/api/tax/restaurants/${id}/receipts.csv?${query(s)}`));
  const list = p => {
    el.$("#list").innerHTML = p.receipts.length ? `<div class="tablewrap"><table><tr><th class="n">${t("Number")}</th><th>${t("Time")}</th><th>${t("Table")}</th><th class="n">${t("Guests")}</th><th>${t("Payment")}</th><th class="n">${t("Sales before VAT")}</th><th class="n">${t("VAT")}</th><th class="n">${t("Total")}</th></tr>
      ${p.receipts.map(x => `<tr class="click" data-receipt="${x.id}" tabindex="0"><td class="n">${x.serial ?? "–"}</td><td>${fmt.datetime(x.created_at)}</td><td>${esc(x.table_number)}</td><td class="n">${x.guests ?? "–"}</td><td>${t(x.payment_method === "card" ? "Card" : "Cash")}</td><td class="n">${money(x.net_sales)}</td><td class="n">${money(x.vat)}</td><td class="n">${money(x.total)}</td></tr>`).join("")}</table></div>
      ${p.pages > 1 ? `<div class="row" style="justify-content:center;margin-top:12px"><button class="btn sm plain" data-p="${p.page - 1}" ${p.page > 1 ? "" : "disabled"}>${t("Newer")}</button><span class="small">${t("Page {a} of {b}", { a: p.page, b: p.pages })}</span><button class="btn sm plain" data-p="${p.page + 1}" ${p.page < p.pages ? "" : "disabled"}>${t("Older")}</button></div>` : ""}` : `<p class="muted">${t("No receipts yet.")}</p>`;
    el.$$("[data-p]").forEach(b => b.onclick = () => busy(b, async () => list(await api(`/api/tax/restaurants/${id}/receipts?${query(s)}&page=${b.dataset.p}`))));
    el.$$("[data-receipt]").forEach(tr => { tr.onclick = () => receipt(id, tr.dataset.receipt, cur); tr.onkeydown = e => { if (e.key === "Enter") tr.onclick(); }; });
  };
  list(rc);
  scrollTo(0, 0);
  return el;
}

async function receipt(id, inv, cur) {
  let x; try { x = await api(`/api/tax/restaurants/${id}/receipts/${inv}`); } catch (e) { return toast(e.message, "bad"); }
  const l = (a, v, c = "") => `<div class="l ${c}"><span>${a}</span><span>${v}</span></div>`;
  dialog(x.serial ? t("Receipt {n}", { n: x.serial }) : t("Receipt from before numbering started"), `<p class="muted">${fmt.datetime(x.created_at)}${SEP}${t("Table {n}", { n: esc(x.table_number) })}</p>
    ${x.problem ? `<div class="note pink">${t(PROBLEM[x.problem], { n: x.serial })}</div>` : x.serial ? `<div class="note green">${t("Unchanged since it was issued")}</div>` : ""}
    <div class="bill" style="padding-inline:0">${x.lines.map(i => l(`${i.qty} × ${esc(nameOf(i))}${i.options.length ? `<div class="small muted">${esc(optsOf(i))}</div>` : ""}`, fmt.money(i.line_total))).join("")}
      ${l(t("Subtotal"), fmt.money(x.subtotal), "sum")}${Number(x.discount) ? l(t("Discount"), `− ${fmt.money(x.discount)}`) : ""}${Number(x.service) ? l(t("Service"), fmt.money(x.service)) : ""}${x.prices_include_vat ? "" : l(t("VAT"), fmt.money(x.vat))}${l(t("Total"), cash(x.total, cur), "sum total")}${x.prices_include_vat ? l(t("Includes VAT of {n}", { n: fmt.money(x.vat) }), "", "sub") : ""}</div>
    ${x.uuid ? `<div class="small muted">${t("Receipt code")}</div><div dir="ltr" class="small" style="overflow-wrap:anywhere">${x.uuid}</div>` : ""}`);
}
if (user) startStaff(async () => { staffTopbar("Tax portal"); document.querySelector(".topbar b").textContent = t("Tax portal"); document.querySelector(".topbar .small").textContent = user.full_name; document.getElementById("live-dot").remove(); addEventListener("hashchange", route); await route(); });
