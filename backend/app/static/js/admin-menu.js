// Menu page: categories, dishes, options, photos, recipes; plus the menu design page
VIEWS.menu = async () => {
  const [cats, items, ings] = await Promise.all([api("/api/categories"), api("/api/items"), api("/api/ingredients")]);
  const el = pageEl(t("Menu"), cats.length ? cats.map((c, n) => {
    const list = items.filter(i => i.category_id === c.id);
    return `<section class="cat"><header><h2>${esc(nameOf(c))}<small>${c.station === "bar" ? t("Bar") : t("Kitchen")}</small> ${c.is_active ? "" : `<span class="chip">${t("Hidden")}</span>`}</h2>
        <button class="btn icon plain sm" data-up="${n}" ${n ? "" : "disabled"} aria-label="${esc(t("Move up"))}">↑</button><button class="btn icon plain sm" data-down="${n}" ${n < cats.length - 1 ? "" : "disabled"} aria-label="${esc(t("Move down"))}">↓</button>
        <button class="btn sm plain" data-cat="${c.id}">${t("Edit")}</button><button class="btn sm plain" data-new="${c.id}">${t("Add an item")}</button></header>
      ${list.map(i => `<div class="dish ${i.is_available ? "" : "off"}">${i.image_url ? `<img class="pic" src="${esc(i.image_url)}" alt="" loading="lazy">` : ""}
        <button class="name" data-item="${i.id}"><b>${esc(nameOf(i))}</b><span>${esc([LANG === "ar" ? i.name : i.name_ar, ...i.options.map(nameOf)].filter(Boolean).join(SEP))}</span></button>
        ${i.in_stock ? "" : `<span class="chip pink">${t("No stock")}</span>`}<span class="price">${fmt.money(i.price).replace(/\.00$/, "")}</span>
        <label class="switch" title="${esc(t("Available"))}"><input type="checkbox" data-av="${i.id}" ${i.is_available ? "checked" : ""} aria-label="${esc(t("Available"))}: ${esc(nameOf(i))}"><i></i></label></div>`).join("") || `<div class="empty small">${t("No items in this category yet.")}</div>`}</section>`;
  }).join("") : `<div class="paper empty"><h2>${t("The menu is empty")}</h2><p style="margin-inline:auto">${t("Upload photos of your paper menu and the AI fills everything in, or add categories by hand.")}</p><button class="btn" id="to-ai">${t("Read a menu with AI")}</button></div>`,
    `<button class="btn plain" id="add-cat">${t("Add a category")}</button>`);
  if (el.$("#to-ai")) el.$("#to-ai").onclick = () => go("ai");
  el.$("#add-cat").onclick = () => catDialog(null, cats);
  el.$$("[data-cat]").forEach(b => b.onclick = () => catDialog(cats.find(c => c.id === +b.dataset.cat), cats));
  el.$$("[data-new]").forEach(b => b.onclick = () => itemDialog({ category_id: +b.dataset.new, is_available: true, options: [], recipe: [], sort_order: items.length }, cats, ings));
  el.$$("[data-item]").forEach(b => b.onclick = () => itemDialog(items.find(i => i.id === +b.dataset.item), cats, ings));
  const move = (n, d) => { const ids = cats.map(c => c.id); [ids[n], ids[n + d]] = [ids[n + d], ids[n]]; api("/api/categories-order", { method: "PUT", body: { ids } }).then(render).catch(e => toast(e.message, "bad")); };
  el.$$("[data-up]").forEach(b => b.onclick = () => move(+b.dataset.up, -1)); el.$$("[data-down]").forEach(b => b.onclick = () => move(+b.dataset.down, 1));
  el.$$("[data-av]").forEach(c => c.onchange = async () => {
    try { await api(`/api/items/${c.dataset.av}/availability`, { method: "PATCH", body: { is_available: c.checked } }); c.closest(".dish").classList.toggle("off", !c.checked); }
    catch (e) { toast(e.message, "bad"); c.checked = !c.checked; }
  });
  return el;
};

function catDialog(c, cats) {
  const fields = [
    { name: "name", label: t("Name in English"), value: c?.name, required: true, max: 80 }, { name: "name_ar", label: t("Name in Arabic"), value: c?.name_ar, max: 80 },
    { name: "station", label: t("Who prepares it?"), type: "select", value: c?.station || "kitchen", options: [["kitchen", t("Kitchen")], ["bar", t("Bar")]] },
    { name: "note", label: t("Note under the title, in English"), value: c?.note, max: 255 }, { name: "note_ar", label: t("Note under the title, in Arabic"), value: c?.note_ar, max: 255 },
    { name: "is_active", label: t("Show on the menu"), type: "checkbox", value: c ? c.is_active : true }];
  dialog(c ? nameOf(c) : t("Add a category"), `<form>${fields.map(fieldHtml).join("")}<button class="btn block">${t("Save")}</button></form>${c ? `<p style="margin:16px 0 0"><button class="btn danger" id="del">${t("Delete the category and its items")}</button></p>` : ""}`, (m, close) => {
    m.querySelector("form").onsubmit = e => { e.preventDefault(); busy(m.querySelector(".block"), async () => {
      const b = { ...readForm(e.target, fields), image_url: c?.image_url ?? null, sort_order: c?.sort_order ?? cats.length };
      await api(c ? `/api/categories/${c.id}` : "/api/categories", { method: c ? "PUT" : "POST", body: b }); close(); toast(t("Saved"), "ok"); render(); }); };
    if (c) m.querySelector("#del").onclick = async () => {
      if (await ask(t("Delete {n}?", { n: nameOf(c) }), t("It disappears from the menu with all its items. Old receipts are not affected."), t("Delete"), { danger: true })) busy(m.querySelector("#del"), async () => { await api(`/api/categories/${c.id}`, { method: "DELETE" }); close(); render(); });
    };
  });
}

// Visual editor for option groups. read() returns the groups in the API's shape.
function optionsEditor(groups, addLabel = t("Add sizes, extras or choices")) {
  const el = document.createElement("div");
  const choice = (c = {}) => `<div class="ch"><input placeholder="${esc(t("English"))}" data-k="name" maxlength="60" value="${esc(c.name || "")}"><input placeholder="${esc(t("_arabic"))}" dir="rtl" data-k="name_ar" maxlength="60" value="${esc(c.name_ar || "")}"><input type="number" step="0.01" data-k="price" placeholder="+0" value="${Number(c.price || 0) || ""}" aria-label="${esc(t("Extra price"))}"><button type="button" data-rm aria-label="${esc(t("Remove"))}">✕</button></div>`;
  const group = (g = { choices: [{}, {}], multi: true }) => `<div class="grp" data-min="${g.min ?? ""}" data-max="${g.max ?? ""}"><div class="ch" style="grid-template-columns:1fr 1fr 34px"><input placeholder="${esc(t("Title, for example Extras"))}" data-g="name" maxlength="40" value="${esc(g.name || "")}"><input placeholder="${esc(t("Title in Arabic"))}" dir="rtl" data-g="name_ar" maxlength="40" value="${esc(g.name_ar || "")}"><button type="button" data-rmg aria-label="${esc(t("Remove"))}">✕</button></div>
    <label class="check"><input type="checkbox" data-g="required" ${g.required ? "checked" : ""}><span>${t("The guest must choose")}</span></label><label class="check"><input type="checkbox" data-g="multi" ${g.multi ? "checked" : ""}><span>${t("More than one can be chosen")}</span></label>
    <div data-list>${(g.choices || []).map(choice).join("")}</div><button type="button" class="link small" data-add>${t("Add a choice")}</button></div>`;
  el.innerHTML = `<div data-groups>${(groups || []).map(group).join("")}</div><button type="button" class="btn sm plain" data-addg>${addLabel}</button>`;
  el.onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    if ("rm" in b.dataset) b.closest(".ch").remove(); else if ("rmg" in b.dataset) b.closest(".grp").remove();
    else if ("add" in b.dataset) b.previousElementSibling.insertAdjacentHTML("beforeend", choice()); else if ("addg" in b.dataset) el.querySelector("[data-groups]").insertAdjacentHTML("beforeend", group());
  };
  el.read = () => [...el.querySelectorAll(".grp")].map(g => {
    const v = k => g.querySelector(`[data-g=${k}]`), choices = [...g.querySelectorAll("[data-list] .ch")].map(r => ({ name: r.querySelector("[data-k=name]").value.trim() || r.querySelector("[data-k=name_ar]").value.trim(), name_ar: r.querySelector("[data-k=name_ar]").value.trim() || null, price: Number(r.querySelector("[data-k=price]").value || 0) })).filter(c => c.name);
    if (!choices.length) return null;
    const multi = v("multi").checked, name = v("name").value.trim() || v("name_ar").value.trim();
    if (!name) throw new Error(t("Give every group of choices a title."));
    return { name, name_ar: v("name_ar").value.trim() || null, required: v("required").checked, multi, choices, min: multi && g.dataset.min ? +g.dataset.min : null, max: multi && g.dataset.max ? +g.dataset.max : null };
  }).filter(Boolean);
  return el;
}

async function shrink(file, min = 1700) {
  // Phone photos are far larger than needed; a smaller copy uploads faster
  if (!file.type.startsWith("image/")) return file;
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: "from-image" }), k = Math.min(1, min / Math.min(bmp.width, bmp.height));
    if (k === 1 && file.size < 3e6) return file;
    const c = document.createElement("canvas"); c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    const blob = await new Promise(r => c.toBlob(r, file.type === "image/png" ? "image/png" : "image/jpeg", .9));
    return blob && blob.size < file.size ? new File([blob], file.name, { type: blob.type }) : file;
  } catch { return file; }
}
async function uploadPicture(kind, file) { const f = new FormData(); f.append("file", await shrink(file, kind === "cover" ? 1600 : 1000)); return (await api(`/api/uploads?kind=${kind}`, { method: "POST", body: f })).url; }
function photoField(url) {
  const el = document.createElement("div"); el.className = "photo"; el.url = url || null;
  const draw = () => {
    el.innerHTML = `${el.url ? `<img src="${esc(el.url)}" alt="">` : `<div class="none"></div>`}<div><label class="btn sm plain" style="margin:0 0 8px">${el.url ? t("Change the photo") : t("Add a photo")}<input type="file" accept="image/jpeg,image/png,image/webp" hidden></label>${el.url ? `<br><button type="button" class="link small">${t("Remove the photo")}</button>` : ""}</div>`;
    el.querySelector("input").onchange = async e => { const f = e.target.files[0]; if (!f) return; el.style.opacity = .5; try { el.url = await uploadPicture("item", f); draw(); } catch (x) { toast(x.message, "bad"); } el.style.opacity = 1; };
    const rm = el.querySelector("button"); if (rm) rm.onclick = () => { el.url = null; draw(); };
  };
  draw(); return el;
}

function itemDialog(i, cats, ings) {
  const fields = [
    { name: "name", label: t("Name in English"), value: i.name, required: true, max: 120 }, { name: "name_ar", label: t("Name in Arabic"), value: i.name_ar, max: 120 },
    { name: "price", label: t("Price ({c})", { c: CUR.code }), type: "number", step: "0.01", value: i.price, required: true },
    { name: "category_id", label: t("Category"), type: "select", value: i.category_id, options: cats.map(c => [c.id, nameOf(c)]) },
    { name: "description", label: t("Description in English"), type: "textarea", value: i.description, max: 600 }, { name: "description_ar", label: t("Description in Arabic"), type: "textarea", value: i.description_ar, max: 600 }];
  dialog(i.id ? nameOf(i) : t("Add an item"), `<form><div data-photo></div><div class="cols fold">${fields.slice(0, 4).map(fieldHtml).join("")}</div>${fields.slice(4).map(fieldHtml).join("")}
      <h3 style="margin:6px 0 4px">${t("Choices")}</h3><p class="small muted">${t("Prices here are added to the item's price.")}</p><div data-options></div><button class="btn block" style="margin-top:18px">${t("Save")}</button></form>
      ${i.id ? `<div class="row wrap" style="margin-top:16px"><button class="btn plain" id="recipe">${t("Recipe and cost")}</button><button class="btn danger" id="del">${t("Delete")}</button></div>` : ""}`, (m, close) => {
    const photo = photoField(i.image_url), options = optionsEditor(i.options);
    m.querySelector("[data-photo]").replaceWith(photo); m.querySelector("[data-options]").replaceWith(options);
    m.querySelector("form").onsubmit = e => { e.preventDefault(); busy(m.querySelector(".block"), async () => {
      const b = readForm(e.target, fields); b.category_id = +b.category_id;
      const groups = options.read();
      await api(i.id ? `/api/items/${i.id}` : "/api/items", { method: i.id ? "PUT" : "POST", body: { ...b, options: groups.length ? groups : null, image_url: photo.url, is_available: i.is_available, sort_order: i.sort_order || 0, tax_code: i.tax_code ?? null } });
      close(); toast(t("Saved"), "ok"); render(); }); };
    if (!i.id) return;
    m.querySelector("#recipe").onclick = () => { close(); recipeDialog(i, ings); };
    m.querySelector("#del").onclick = async () => { if (await ask(t("Delete {n}?", { n: nameOf(i) }), t("It disappears from the menu. Old receipts are not affected."), t("Delete"), { danger: true })) { try { await api(`/api/items/${i.id}`, { method: "DELETE" }); close(); render(); } catch (e) { toast(e.message, "bad"); } } };
  });
}

function recipeDialog(i, ings) {
  if (!ings.length) return dialog(t("Recipe: {n}", { n: nameOf(i) }), `<p>${t("Add your ingredients first, then come back to build recipes.")}</p><button class="btn" id="s">${t("Go to stock")}</button>`, (m, close) => m.querySelector("#s").onclick = () => { close(); go("stock"); });
  const row = (l = {}) => `<div class="rl"><select>${ings.map(g => `<option value="${g.id}" ${g.id === l.ingredient_id ? "selected" : ""}>${esc(g.name)} (${esc(g.unit)})</option>`).join("")}</select><input type="number" step="any" min="0" inputmode="decimal" value="${l.qty ? Number(l.qty) : ""}" placeholder="${esc(t("Quantity"))}"><button type="button" aria-label="${esc(t("Remove"))}">✕</button></div>`;
  dialog(t("Recipe: {n}", { n: nameOf(i) }), `<p class="muted small">${t("What goes into one portion. It is taken from stock with every order.")}</p><div id="lines">${(i.recipe.length ? i.recipe : [{}]).map(row).join("")}</div><button class="link small" id="add">${t("Add an ingredient")}</button><p id="cost" style="margin:14px 0"></p><button class="btn block" id="save">${t("Save")}</button>`, (m, close) => {
    const lines = () => [...m.querySelectorAll(".rl")].map(r => ({ ingredient_id: +r.querySelector("select").value, qty: +r.querySelector("input").value })).filter(l => l.qty > 0);
    const cost = () => { const c = lines().reduce((s, l) => s + l.qty * ings.find(g => g.id === l.ingredient_id).cost_per_unit, 0); m.querySelector("#cost").textContent = t("One portion costs {a} and sells for {b}.", { a: cash(c), b: cash(i.price) }); };
    m.oninput = cost; cost();
    m.querySelector("#lines").onclick = e => { if (e.target.closest("button")) { e.target.closest(".rl").remove(); cost(); } };
    m.querySelector("#add").onclick = () => m.querySelector("#lines").insertAdjacentHTML("beforeend", row());
    m.querySelector("#save").onclick = e => busy(e.target, async () => { await api(`/api/items/${i.id}/recipe`, { method: "PUT", body: lines() }); close(); toast(t("Recipe saved"), "ok"); render(); });
  });
}

// ============================================================= menu design
VIEWS.design = async () => {
  const [s, tables] = await Promise.all([api("/api/settings"), api("/api/tables")]);
  const b = s.branding, hex = (v, d) => /^#[0-9a-f]{6}$/i.test(v || "") ? v : d;
  const colors = b.source_colors || { bg: hex(b.bg, "#f6f1e6"), primary: hex(b.primary, "#0d3b2e"), accent: hex(b.accent, "#b8935a") };
  const FONT = { modern: ["Inter", "Inter, Tajawal"], elegant: ["Playfair Display", "'Playfair Display', Tajawal"], script: ["Kaushan Script", "'Kaushan Script', Tajawal"] };
  const token = tables.find(x => x.is_active)?.token;
  const el = pageEl(t("Menu design"), `<div class="design"><div class="stack">
      <div class="paper"><h2>${t("Logo and cover photo")}</h2><div class="row wrap" id="pics"></div>
        ${b.logo_url ? `<label class="check" style="margin:14px 0 0"><input type="checkbox" id="hide" ${b.hide_name ? "checked" : ""}><span>${t("The logo already shows the name, so hide the written name")}</span></label>` : ""}</div>
      <div class="paper"><h2>${t("Colours")}</h2><div class="swatches">${[["bg", "Background"], ["primary", "Main colour"], ["accent", "Second colour"]].map(([k, l]) => `<label><input type="color" data-c="${k}" value="${colors[k]}">${t(l)}</label>`).join("")}</div>
        <p class="small muted">${t("Text colours adjust by themselves so everything stays readable.")}</p><button class="btn" id="save-colors" disabled>${t("Save the colours")}</button></div>
      <div class="paper"><h2>${t("Title font")}</h2><div class="fonts">${Object.entries(FONT).map(([k, [f, css]]) => `<label style="font-family:${css}"><input type="radio" name="font" value="${k}" ${b.heading_font === f || (!b.heading_font && k === "elegant") ? "checked" : ""}>${esc(/[a-z]{3}/i.test(s.name) ? s.name : "Menu 45")}</label>`).join("")}</div><p class="small muted" style="margin:10px 0 0">${t("For English titles. Arabic titles use one clear font.")}</p></div>
      <form class="paper"><h2>${t("Texts")}</h2>${[{ name: "tagline", label: t("Line under the name"), value: b.tagline, blank: "", max: 80 }, { name: "price_note_ar", label: t("Note about prices, in Arabic"), value: b.price_note_ar, blank: "", max: 160 },
        { name: "price_note", label: t("Note about prices, in English"), value: b.price_note, blank: "", max: 160 }, { name: "instagram", label: t("Instagram username"), value: b.instagram, blank: "", ltr: true, max: 40 }].map(fieldHtml).join("")}<button class="btn">${t("Save")}</button></form>
    </div>${token ? `<div class="device"><iframe src="/m/${token}?preview" title="${esc(t("Preview"))}"></iframe></div>` : ""}</div>`);
  const frame = el.$("iframe"), save = body => api("/api/design", { method: "PATCH", body }).then(() => { toast(t("Saved"), "ok"); render(); }).catch(e => toast(e.message, "bad"));
  const pic = (kind, url, label) => { const d = document.createElement("div"); d.className = "photo"; d.style.margin = 0;
    d.innerHTML = `${url ? `<img src="${esc(url)}" alt="" style="object-fit:contain">` : `<div class="none"></div>`}<div><label class="btn sm plain" style="margin:0 0 6px">${label}<input type="file" accept="image/jpeg,image/png,image/webp" hidden></label>${url ? `<br><button class="link small">${t("Remove")}</button>` : ""}</div>`;
    d.querySelector("input").onchange = async e => { if (!e.target.files[0]) return; d.style.opacity = .5; try { await uploadPicture(kind, e.target.files[0]); toast(t("Saved"), "ok"); render(); } catch (x) { toast(x.message, "bad"); d.style.opacity = 1; } };
    if (url) d.querySelector("button").onclick = () => save(kind === "logo" ? { remove_logo: true } : { remove_cover: true });
    return d; };
  el.$("#pics").append(pic("logo", b.logo_wide_url || b.logo_url, t("Choose a logo")), pic("cover", b.background_url, t("Choose a cover photo")));
  if (el.$("#hide")) el.$("#hide").onchange = e => save({ hide_name: e.target.checked });
  let timer;
  el.$$("[data-c]").forEach(c => c.oninput = () => { colors[c.dataset.c] = c.value; el.$("#save-colors").disabled = false; clearTimeout(timer);
    timer = setTimeout(async () => { try { const p = await api("/api/design/preview", { method: "POST", body: colors }); frame?.contentWindow.postMessage({ branding: p }, location.origin); } catch {} }, 120); });
  el.$("#save-colors").onclick = () => save({ colors });
  el.$$("[name=font]").forEach(r => r.onchange = () => save({ font: r.value }));
  el.$("form").onsubmit = e => { e.preventDefault(); save(Object.fromEntries(["tagline", "price_note", "price_note_ar", "instagram"].map(k => [k, e.target[k].value.trim().replace(k === "instagram" ? /^@/ : "", "")]))); };
  return el;
};
