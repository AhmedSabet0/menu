// The owner's tax page: figures, receipt chain, sharing, e-receipt readiness, item codes
const ETA_FIELDS = { tax_id: ["Tax registration number", "9 digits, from the tax card"], activity_code: ["Activity code", "From the tax card or the tax office"], governorate: ["Governorate"], city: ["City or district"], street: ["Street"], building_no: ["Building number"], branch_code: ["Branch code", "0 for the main branch"], pos_serial: ["Till serial number", "Given when the till is registered on the Tax Authority's POS portal"] };
const ACTIONS = { tax_sharing_on: "Turned on sharing with tax inspectors", tax_sharing_off: "Sharing with tax inspectors was turned off", inspector_viewed: "A tax inspector opened your figures", tax_settings_changed: "Changed tax settings", discount_given: "Gave a discount", item_voided: "Cancelled an item", price_changed: "Changed a price", menu_published: "Published a menu" };
const PROBLEM = { missing: "Receipt {n} is missing", chain_broken: "Receipt {n} does not follow the one before it", content_changed: "Receipt {n} was changed after it was issued", amount_changed: "The amount of receipt {n} was changed after it was issued", unreadable: "Receipt {n} can't be read", bill_without_receipt: "A closed bill has no receipt" };

function chainNote(c) {
  if (!c.receipts && c.ok) return `<div class="note">${t("No numbered receipts yet. Numbering starts with the next bill you close.")}</div>`;
  return c.ok ? `<div class="note green">${t("All {n} receipts are complete and unchanged.", { n: whole(c.receipts) })}</div>`
    : `<div class="note pink"><b>${t("The receipt record has problems:")}</b>${c.problems.slice(0, 8).map(p => `<p style="margin:4px 0">${t(PROBLEM[p.problem], { n: p.serial })}</p>`).join("")}</div>`;
}
function logLine(a) {
  const d = a.details || {};
  const more = { discount_given: () => `${fmt.money(d.discount)} / ${fmt.money(d.subtotal)}`, item_voided: () => `${esc(d.item)} × ${d.qty}`, price_changed: () => `${esc(d.item)}: ${t("from {a} to {b}", { a: fmt.money(d.old), b: fmt.money(d.new) })}`, menu_published: () => t("{n} items", { n: d.items }), tax_settings_changed: () => esc(Object.entries(d.changes || {}).map(([k, v]) => `${t(k)}: ${t("from {a} to {b}", { a: t(v[0]), b: t(v[1]) })}`).join(SEP)) }[a.action];
  return more ? more() : "";
}
VIEWS.tax = async () => {
  const s = state.tax, [r, codes] = await Promise.all([api(`/api/my-tax?${query(s)}`), api("/api/my-tax/item-codes")]);
  const f = r.figures, sel = r.seller, noCode = codes.filter(c => !c.tax_code).length;
  const el = pageEl(t("Tax"), `
    ${r.shared_since ? "" : `<div class="note yellow"><p><b>${t("Your figures are not visible to tax inspectors.")}</b> ${t("If you agree, inspectors on this platform can see receipts, VAT, guest numbers, consumption, expenses and profit. They can't change anything, and you see every visit below.")}</p>${isOwner ? `<button class="btn sm" id="share">${t("I agree, share my figures")}</button>` : ""}</div>`}
    ${Number(sel.vat_rate) ? "" : `<div class="note yellow">${t("VAT is set to 0%, so no VAT is charged. If the restaurant is registered for VAT, set the rate in Settings.")}</div>`}
    <div class="figures"><div class="stack"><div class="bill"><div class="l"><span>${t("Sales before VAT")}</span><span>${cash(f.net_sales)}</span></div><div class="l"><span>${t("Service")}</span><span>${cash(f.net_service)}</span></div>
        <div class="l"><span>${t("Receipts")}</span><span>${whole(f.invoices)}</span></div><div class="l"><span>${t("Guests")}</span><span>${whole(f.guests)}</span></div><div class="l sum total"><span>${t("VAT on sales")}</span><span>${cash(f.vat)}</span></div></div>
        <p class="small muted">${t("This is the VAT you charged on sales. Your accountant deducts the VAT you paid on purchases.")}</p></div>
      <div class="stack">${chainNote(r.integrity)}
        <div class="paper"><h2>${t("Files for your accountant")}</h2><div class="row wrap"><button class="btn plain" id="csv">${t("Receipts as Excel (CSV)")}</button><button class="btn plain" id="json">${t("Receipts in the Tax Authority's structure (JSON)")}</button></div></div></div></div>
    <div class="halves"><div class="paper"><h2>${t("Ready for the official e-receipt?")}</h2>
        <p class="small muted">${t("This system numbers and seals every receipt in the Tax Authority's structure, but it does not send receipts to the Authority. Sending starts after you register the till with the Authority and a developer adds your access keys.")}</p>
        <ul class="todo"><li class="${r.eta_missing.length ? "" : "done"}"><div>${r.eta_missing.length ? t("Missing details: {x}", { x: r.eta_missing.map(k => t(ETA_FIELDS[k][0])).join(SEP) }) : t("Restaurant details are complete")}</div></li>
          <li class="${noCode || !codes.length ? "" : "done"}"><div>${t("{a} of {b} items have a registered code (GS1 or EGS)", { a: codes.length - noCode, b: codes.length })}<br><button class="link small" id="codes">${t("Enter item codes")}</button></div></li>
          <li class="${r.integrity.receipts && r.integrity.ok ? "done" : ""}"><div>${t("Receipts are numbered with no gaps")}</div></li></ul></div>
      <form class="paper"><h2>${t("Details on the tax card")}</h2><div class="cols fold">${Object.entries(ETA_FIELDS).map(([k, [l, h]]) => fieldHtml({ name: k, label: t(l), hint: h && t(h), value: sel[k], blank: "", ltr: /_|id/.test(k) })).join("")}</div>${isOwner ? `<button class="btn">${t("Save")}</button>` : ""}</form></div>
    <div class="paper"><h2>${t("Activity record")}</h2><p class="small muted">${t("Discounts, cancelled items, price and tax changes, and every time an inspector opened your figures.")}</p><div class="tablewrap"><table>${r.log.map(a => `<tr><td class="small muted" style="white-space:nowrap">${fmt.datetime(a.at)}</td><td>${t(ACTIONS[a.action] || a.action)}</td><td class="small">${logLine(a)}</td><td class="small">${esc(a.who)}</td></tr>`).join("") || `<tr><td class="muted">${t("Nothing yet.")}</td></tr>`}</table></div></div>`);
  el.$("[data-actions]").append(periodPicker(s, render));
  if (el.$("#share")) el.$("#share").onclick = e => busy(e.target, async () => { await api("/api/my-tax/share", { method: "POST" }); render(); });
  el.$("#csv").onclick = e => busy(e.target, () => download(`/api/my-tax/receipts.csv?${query(s)}`));
  el.$("#json").onclick = e => busy(e.target, async () => { for (let p = 1; p <= Math.max(1, Math.ceil(f.invoices / 500)); p++) await download(`/api/my-tax/eta-receipts.json?${query(s)}&page=${p}`); });
  el.$("form").onsubmit = e => { e.preventDefault(); busy(e.target.querySelector("button"), async () => { await api("/api/settings", { method: "PATCH", body: Object.fromEntries(Object.keys(ETA_FIELDS).map(k => [k, e.target[k].value.trim()])) }); toast(t("Saved"), "ok"); render(); }); };
  el.$("#codes").onclick = () => dialog(t("Item codes"), `<p class="small muted">${t("Each item needs a GS1 or EGS code registered on the Tax Authority's portal. Paste the code next to the item.")}</p><div class="tablewrap"><table>${codes.map(c => `<tr><td>${esc(nameOf(c))}<div class="small muted">${esc(c.category)}</div></td><td style="width:50%"><input dir="ltr" data-id="${c.id}" value="${esc(c.tax_code)}" placeholder="EG-..." maxlength="100"></td></tr>`).join("")}</table></div><button class="btn block" style="margin-top:14px">${t("Save")}</button>`, (m, close) =>
    m.querySelector(".block").onclick = e => busy(e.target, async () => { await api("/api/my-tax/item-codes", { method: "PUT", body: [...m.querySelectorAll("[data-id]")].map(i => ({ item_id: +i.dataset.id, tax_code: i.value })) }); close(); toast(t("Saved"), "ok"); render(); }));
  return el;
};
