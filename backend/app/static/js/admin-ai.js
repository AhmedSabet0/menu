// AI menu import: choose files -> reading -> review -> publish
let picked = [];
VIEWS.ai = async () => {
  const info = await api("/api/menu-imports"), last = info.imports[0];
  if (last?.status === "processing") return readingPage(last);
  if (last?.status === "ready" && !VIEWS.ai.fresh) return reviewPage(await api(`/api/menu-imports/${last.id}`));
  return uploadPage(info, last);
};

function uploadPage(info, last) {
  const waiting = last?.status === "ready";
  const el = pageEl(t("Read a menu with AI"), `
    ${info.enabled ? "" : `<div class="note yellow">${t("AI menu reading is not switched on yet. The platform admin has to add an OpenRouter API key.")}</div>`}
    ${last?.status === "failed" ? `<div class="note pink"><p><b>${t("The last reading did not work.")}</b> ${esc(t(last.error || ""))}</p><button class="btn sm" id="retry">${t("Try the same files again")}</button></div>` : ""}
    ${waiting ? `<div class="note yellow row between wrap"><span>${t("You have a menu waiting for review.")}</span><button class="btn sm" id="resume">${t("Continue the review")}</button></div>` : ""}
    <div class="drop" id="drop">${icon("ai")}<h2>${t("Add photos or a PDF of the menu")}</h2><p class="muted">${t("Up to {n} pages. Take each page straight on, in good light, with all prices visible.", { n: info.max_pages })}</p>
      <div class="thumbs" id="thumbs"></div>
      <div class="row wrap" style="justify-content:center"><label class="btn plain" style="margin:0">${t("Choose files")}<input type="file" id="files" multiple accept="image/jpeg,image/png,image/webp,application/pdf" hidden></label>
      <button class="btn" id="start" hidden>${t("Read the menu")}</button></div></div>
    <p class="muted small">${t("The AI copies dishes, prices, sizes and extras in Arabic and English, crops dish photos, and matches the menu's colours. Nothing is published before you review it.")}</p>`);
  const input = el.$("#files"), thumbs = el.$("#thumbs"), start = el.$("#start"), drop = el.$("#drop");
  const paint = () => {
    thumbs.replaceChildren(...picked.map((f, n) => {
      const fig = document.createElement("figure");
      fig.innerHTML = (f.type === "application/pdf" ? `<div class="pdf">PDF</div>` : `<img alt="">`) + `<button aria-label="${esc(t("Remove"))}">✕</button>`;
      const img = fig.querySelector("img"); if (img) { img.src = URL.createObjectURL(f); img.onload = () => URL.revokeObjectURL(img.src); }
      fig.querySelector("button").onclick = () => { picked.splice(n, 1); paint(); };
      return fig; }));
    start.hidden = !picked.length || !info.enabled;
  };
  const add = files => { for (const f of files) if (/^(image\/(jpeg|png|webp)|application\/pdf)$/.test(f.type)) picked.push(f); else toast(t("{n} is not a photo or PDF", { n: f.name }), "bad"); paint(); };
  input.onchange = () => { add(input.files); input.value = ""; };
  drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); }; drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = e => { e.preventDefault(); drop.classList.remove("over"); add(e.dataTransfer.files); };
  start.onclick = () => busy(start, async () => {
    start.textContent = t("Uploading");
    try {
      const form = new FormData();
      for (const f of picked) form.append("files", await shrink(f));
      await api("/api/menu-imports", { method: "POST", body: form });
      picked = []; VIEWS.ai.fresh = false; render();
    } finally { start.textContent = t("Read the menu"); }
  });
  if (el.$("#retry")) el.$("#retry").onclick = e => busy(e.target, async () => { await api(`/api/menu-imports/${last.id}/retry`, { method: "POST" }); render(); });
  if (waiting) el.$("#resume").onclick = () => { VIEWS.ai.fresh = false; render(); };
  paint();
  return el;
}

function readingPage(m) {
  const el = pageEl(t("Reading your menu"), `<div class="paper reading" role="status"><p id="msg"></p><div class="meter"><i></i></div><div class="pages">${m.pages.map(u => `<img src="${esc(u)}" alt="">`).join("")}</div><p class="muted small">${t("A page usually takes under a minute. You can leave this page and come back.")}</p></div>`);
  const paint = x => {
    el.$("#msg").textContent = t("{a} of {b} pages read", { a: x.pages_done, b: x.pages.length });
    el.$(".meter i").style.width = `${Math.max(4, x.pages_done / x.pages.length * 100)}%`;
    el.$$(".pages img").forEach((img, n) => img.classList.toggle("done", n < x.pages_done));
  };
  paint(m);
  const timer = setInterval(async () => {
    if (!el.isConnected) return clearInterval(timer);
    try { const x = await api(`/api/menu-imports/${m.id}`); if (x.status !== "processing") { clearInterval(timer); render(); } else paint(x); } catch {}
  }, 2500);
  return el;
}

function reviewPage(m) {
  const importId = m.id, d = m.draft, r = d.restaurant || {};
  const count = () => d.categories.reduce((s, c) => s + c.items.length, 0), flagged = () => d.categories.reduce((s, c) => s + c.items.filter(i => i.needs_review).length, 0);
  const vatKnown = isOwner && (r.prices_include_vat !== null || r.vat_rate !== null);
  const vatText = r.prices_include_vat ? t("The menu says prices include VAT. Set VAT to {n}%, included.", { n: Number(r.vat_rate ?? 14) }) : t("The menu says VAT is added. Set VAT to {n}%, on top.", { n: Number(r.vat_rate ?? 14) });
  const el = pageEl(t("Review the menu"), `
    ${m.warnings.length ? `<div class="note pink">${m.warnings.map(w => `<p>${esc(t(w))}</p>`).join("")}</div>` : ""}
    <div class="review"><div class="stack"><div class="note yellow row between wrap" id="flags"></div><div class="stack" id="cats"></div></div>
      <aside class="orig"><h3>${t("Your original")}</h3><p class="muted small">${t("Press a page to enlarge it.")}</p>${m.pages.map(u => `<img src="${esc(u)}" alt="">`).join("")}</aside></div>
    <div class="publish"><b id="count" class="grow"></b><button class="btn" id="go">${t("Publish the menu")}</button></div>`,
    `<button class="btn plain" id="again">${t("Read another menu")}</button>`);
  let onlyFlagged = false, saveTimer;
  const touch = () => { clearTimeout(saveTimer); saveTimer = setTimeout(() => api(`/api/menu-imports/${m.id}/draft`, { method: "PUT", body: clean() }).catch(() => {}), 1200); head(); };
  // Empty names can't be saved; keep them on screen but leave them out
  const clean = () => ({ ...d, categories: d.categories.filter(c => c.name?.trim()).map(c => ({ ...c, items: c.items.filter(i => i.name?.trim()) })) });
  const head = () => {
    const n = flagged(), f = el.$("#flags");
    el.$("#count").textContent = t("{a} items in {b} categories", { a: count(), b: d.categories.filter(c => c.items.length).length });
    f.className = `note row between wrap ${n ? "yellow" : "green"}`;
    f.innerHTML = n ? `<span>${t("{n} items need a look: a price or name was not clear.", { n })}</span><button class="btn sm plain" style="background:#fff">${onlyFlagged ? t("Show everything") : t("Show only these")}</button>` : `<span>${t("Everything was read clearly. Compare the prices with your original before publishing.")}</span>`;
    const b = f.querySelector("button"); if (b) b.onclick = () => { onlyFlagged = !onlyFlagged; draw(); };
    if (!n && onlyFlagged) { onlyFlagged = false; draw(); }
  };
  const extra = i => [i.sizes.length ? t("{n} sizes", { n: i.sizes.length }) : "", i.options.length ? t("{n} choices", { n: i.options.length }) : ""].filter(Boolean).join(SEP) || t("Details");
  const draw = () => {
    el.$("#cats").classList.toggle("nopics", !d.categories.some(c => c.items.some(i => i.image_url)));
    el.$("#cats").innerHTML = d.categories.map((c, ci) => {
      const rows = c.items.map((i, ii) => [i, ii]).filter(([i]) => !onlyFlagged || i.needs_review);
      if (onlyFlagged && !rows.length) return "";
      return `<section class="cat"><div class="edit-cat"><input data-c="${ci}" data-k="name" value="${esc(c.name)}" aria-label="${esc(t("Name in English"))}" dir="ltr" maxlength="80"><input data-c="${ci}" data-k="name_ar" value="${esc(c.name_ar || "")}" placeholder="${esc(t("Name in Arabic"))}" dir="rtl" maxlength="80">
          <select data-c="${ci}" data-k="station" aria-label="${esc(t("Who prepares it?"))}"><option value="kitchen">${t("Kitchen")}</option><option value="bar" ${c.station === "bar" ? "selected" : ""}>${t("Bar")}</option></select><button class="rm" data-rmc="${ci}" aria-label="${esc(t("Remove"))}">✕</button></div>
        ${rows.map(([i, ii]) => `<div class="edit-item ${i.needs_review ? "flag" : ""}">${i.image_url ? `<img class="pic" src="${esc(i.image_url)}" alt="">` : `<span class="pic"></span>`}
          <input data-c="${ci}" data-i="${ii}" data-k="name" value="${esc(i.name)}" dir="ltr" maxlength="120" aria-label="${esc(t("Name in English"))}"><input class="ar" data-c="${ci}" data-i="${ii}" data-k="name_ar" value="${esc(i.name_ar || "")}" dir="rtl" maxlength="120" aria-label="${esc(t("Name in Arabic"))}" placeholder="${esc(t("Name in Arabic"))}">
          ${i.sizes.length ? `<span class="n num small center">${i.sizes.map(s => Number(s.price)).join(" / ")}</span>` : `<input type="number" step="0.01" min="0" inputmode="decimal" data-c="${ci}" data-i="${ii}" data-k="price" value="${i.price === null ? "" : Number(i.price)}" placeholder="${esc(t("Price"))}" aria-label="${esc(t("Price"))}">`}
          <button class="btn sm plain" data-more="${ci},${ii}">${esc(extra(i))}</button><button class="rm" data-rmi="${ci},${ii}" aria-label="${esc(t("Remove"))}">✕</button>
          ${i.needs_review && i.review_note ? `<div class="why">${esc((LANG === "ar" && i.review_note_ar) || t(i.review_note))} <button class="link small" data-ok="${ci},${ii}">${t("It is correct")}</button></div>` : i.needs_review ? `<div class="why"><button class="link small" data-ok="${ci},${ii}">${t("It is correct")}</button></div>` : ""}</div>`).join("")}</section>`;
    }).join("");
    head();
  };
  const at = s => { const [c, i] = s.split(",").map(Number); return [d.categories[c], i]; };
  el.$("#cats").addEventListener("input", e => {
    const x = e.target.dataset; if (!x.k) return;
    const target = x.i === undefined ? d.categories[x.c] : d.categories[x.c].items[x.i];
    target[x.k] = x.k === "price" ? (e.target.value === "" ? null : Number(e.target.value)) : e.target.value || (x.k === "name" ? "" : null);
    touch();
  });
  el.$("#cats").addEventListener("change", e => { // a corrected price clears the flag
    const x = e.target.dataset; if (x.k !== "price" || e.target.value === "") return;
    const i = d.categories[x.c].items[x.i]; if (i.needs_review) { i.needs_review = false; i.review_note = null; e.target.closest(".edit-item").classList.remove("flag"); e.target.closest(".edit-item").querySelector(".why")?.remove(); touch(); }
  });
  el.$("#cats").addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.rmc !== undefined) { const c = d.categories[b.dataset.rmc]; ask(t("Remove {n}?", { n: c.name }), t("Its {n} items will not be published.", { n: c.items.length }), t("Remove"), { danger: true }).then(yes => { if (yes) { d.categories.splice(+b.dataset.rmc, 1); draw(); touch(); } }); }
    else if (b.dataset.rmi) { const [c, i] = at(b.dataset.rmi); c.items.splice(i, 1); draw(); touch(); }
    else if (b.dataset.ok) { const [c, i] = at(b.dataset.ok); c.items[i].needs_review = false; c.items[i].review_note = null; draw(); touch(); }
    else if (b.dataset.more) { const [c, i] = at(b.dataset.more); draftItemDialog(c.items[i], () => { draw(); touch(); }); }
  });
  el.$$(".orig img").forEach(img => img.onclick = () => dialog(t("Your original"), `<img src="${esc(img.getAttribute("src"))}" alt="" style="width:100%">`, null, { wide: true }));
  el.$("#again").onclick = () => { VIEWS.ai.fresh = true; render(); };
  el.$("#go").onclick = e => busy(e.target, async () => {
    const live = (await api("/api/items")).length;
    const swatches = d.theme ? ["bg", "primary", "accent"].map(k => `<i style="display:inline-block;width:17px;height:17px;border-radius:3px;border:1px solid var(--line);vertical-align:-3px;background:${esc(d.theme[k])}"></i>`).join(" ") : "";
    dialog(t("Publish the menu"), `${flagged() ? `<div class="note yellow" style="margin-bottom:14px">${t("{n} items need a look: a price or name was not clear.", { n: flagged() })}</div>` : ""}
      ${live ? `<div class="roles"><label><input type="radio" name="mode" value="replace" checked><span><b>${t("Replace the current menu")}</b><small>${t("The {n} items on the menu now will be removed from it. Old receipts are not affected.", { n: live })}</small></span></label>
        <label><input type="radio" name="mode" value="append"><span><b>${t("Add to the current menu")}</b><small>${t("Everything on the menu now stays.")}</small></span></label></div>` : ""}
      ${d.theme ? `<label class="check"><input type="checkbox" id="theme" checked><span>${t("Use the menu's colours")} ${swatches}</span></label>` : ""}
      ${vatKnown ? `<label class="check"><input type="checkbox" id="vat" checked><span>${vatText}</span></label>` : ""}
      <button class="btn block" id="yes">${t("Publish {n} items", { n: count() })}</button>`, (m, close) => {
      m.querySelector("#yes").onclick = ev => busy(ev.target, async () => {
        clearTimeout(saveTimer);
        const mode = m.querySelector("[name=mode]:checked")?.value || "replace", theme = !!m.querySelector("#theme")?.checked, vat = !!m.querySelector("#vat")?.checked;
        await api(`/api/menu-imports/${importId}/publish`, { method: "POST", body: { draft: clean(), mode, apply_theme: theme } });
        if (vat) await api("/api/settings", { method: "PATCH", body: { prices_include_vat: !!r.prices_include_vat, vat_rate: Number(r.vat_rate ?? 14) } });
        close(); published();
      });
    });
  });
  draw();
  return el;
}

function draftItemDialog(i, done) {
  // Sizes keep their full price here; other choices are added to the price
  const fields = [{ name: "description", label: t("Description in English"), type: "textarea", value: i.description, max: 600 }, { name: "description_ar", label: t("Description in Arabic"), type: "textarea", value: i.description_ar, max: 600 }];
  const size = (s = {}) => `<div class="ch"><input data-k="name" maxlength="60" value="${esc(s.name || "")}" placeholder="${esc(t("English"))}"><input data-k="name_ar" dir="rtl" maxlength="60" value="${esc(s.name_ar || "")}" placeholder="${esc(t("_arabic"))}"><input type="number" step="0.01" min="0" data-k="price" value="${s.price === undefined ? "" : Number(s.price)}" placeholder="${esc(t("Price"))}"><button type="button" aria-label="${esc(t("Remove"))}">✕</button></div>`;
  dialog(nameOf(i), `<form><div data-photo></div>${fields.map(fieldHtml).join("")}<h3>${t("Sizes")}</h3><p class="small muted">${t("Write the full price of each size.")}</p><div id="sizes">${i.sizes.map(size).join("")}</div><button type="button" class="link small" id="add">${t("Add a size")}</button>
    <h3 style="margin-top:18px">${t("Extras and choices")}</h3><p class="small muted">${t("Prices here are added to the item's price.")}</p><div data-options></div><button class="btn block" style="margin-top:18px">${t("Done")}</button></form>`, (m, close) => {
    const photo = photoField(i.image_url), options = optionsEditor(i.options, t("Add extras or choices"));
    m.querySelector("[data-photo]").replaceWith(photo); m.querySelector("[data-options]").replaceWith(options);
    m.querySelector("#add").onclick = () => m.querySelector("#sizes").insertAdjacentHTML("beforeend", size());
    m.querySelector("#sizes").onclick = e => { if (e.target.closest("button")) e.target.closest(".ch").remove(); };
    m.querySelector("form").onsubmit = e => {
      e.preventDefault();
      try {
        const sizes = [...m.querySelectorAll("#sizes .ch")].map(r => Object.fromEntries([...r.querySelectorAll("input")].map(x => [x.dataset.k, x.value.trim()]))).filter(s => s.name && s.price !== "").map(s => ({ name: s.name, name_ar: s.name_ar || null, price: +s.price }));
        const opts = options.read().map(({ min, max, ...o }) => o);
        if (sizes.length) i.price = null; else if (i.sizes.length && i.price === null) i.price = i.sizes[0].price;
        Object.assign(i, readForm(e.target, fields), { sizes, options: opts, image_url: photo.url });
        if (sizes.length || i.price !== null) { i.needs_review = false; i.review_note = null; }
        close(); done();
      } catch (x) { toast(x.message, "bad"); }
    };
  });
}

async function published() {
  const [tables, me] = await Promise.all([api("/api/tables"), api("/api/my-tax").catch(() => null)]);
  const token = tables.find(x => x.is_active)?.token;
  const el = pageEl(t("The menu is live"), `<div class="design"><div class="paper"><h2>${t("What's next")}</h2><ul class="todo">
      <li><div><b>${t("Try an order from your phone")}</b><br><span class="muted small">${t("Open a table's menu, order something, and watch it reach the kitchen screen.")}</span><br>${token ? `<a href="/m/${token}" target="_blank" rel="noopener">${t("Open the menu")}</a>` : ""}</div></li>
      <li><div><b>${t("Create accounts for your staff")}</b><br><button class="link" data-to="staff">${t("Staff")}</button></div></li>
      <li><div><b>${t("Print the QR cards")}</b><br><a href="/qr-cards" target="_blank">${t("Print QR cards")}</a></div></li>
      <li><div><b>${t("Add your logo and adjust the colours")}</b><br><button class="link" data-to="design">${t("Menu design")}</button></div></li>
      ${isOwner ? `<li><div><b>${t("Check VAT and service")}</b><br><button class="link" data-to="settings">${t("Settings")}</button></div></li>` : ""}
      ${me?.eta_missing.length ? `<li><div><b>${t("Complete the tax details")}</b><br><button class="link" data-to="tax">${t("Tax")}</button></div></li>` : ""}</ul></div>
    ${token ? `<div class="device"><iframe src="/m/${token}" title="${esc(t("Preview"))}"></iframe></div>` : ""}</div>`);
  el.$$("[data-to]").forEach(b => b.onclick = () => go(b.dataset.to));
  drawing++; view().replaceChildren(el); scrollTo(0, 0);
}
