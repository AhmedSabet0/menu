// Shared helpers for all screens
// Staff screens replace this with a real translation (see staff.js)
let tr = s => s;
const Auth = {
  get token() { return localStorage.getItem("qr_token"); },
  get user() { try { return JSON.parse(localStorage.getItem("qr_user")); } catch { return null; } },
  save(token, user) { localStorage.setItem("qr_token", token); localStorage.setItem("qr_user", JSON.stringify(user)); },
  logout() { localStorage.removeItem("qr_token"); localStorage.removeItem("qr_user"); location.href = "/login"; },
  require(roles) {
    const u = this.user;
    if (!this.token || !u) { location.href = "/login"; return null; }
    if (roles && !roles.includes(u.role)) { location.href = homeFor(u.role); return null; }
    return u;
  },
};

function homeFor(role) {
  return { kitchen: "/kitchen", bar: "/kitchen", cashier: "/cashier", waiter: "/waiter", tax_inspector: "/tax" }[role] || "/admin";
}

async function api(path, { method = "GET", body, auth = true } = {}) {
  const isForm = body instanceof FormData;
  const headers = isForm ? {} : { "Content-Type": "application/json" };
  if (auth && Auth.token) headers.Authorization = `Bearer ${Auth.token}`;
  let res;
  try { res = await fetch(path, { method, headers, body: body === undefined ? undefined : isForm ? body : JSON.stringify(body) }); }
  catch { throw new Error(tr("No connection. Check the internet and try again.")); }
  if (res.status === 401 && auth) { Auth.logout(); throw new Error("Session expired"); }
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) {
    let msg = data?.detail ?? res.statusText;
    if (Array.isArray(msg)) msg = msg.map(e => `${tr(e.loc?.slice(-1)[0] ?? "")}: ${tr(e.msg.replace(/^Value error, /, ""))}`).join(", ");
    throw new Error(tr(String(msg)));
  }
  return data;
}

// Server sends UTC; treat timestamps without an offset as UTC
function toDate(v) { return new Date(typeof v === "string" && !/([zZ]|[+-]\d\d:?\d\d)$/.test(v) ? v + "Z" : v); }

const fmt = {
  money(v, cur = "") { const n = Number(v || 0); return `${n.toLocaleString("en-EG", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${cur ? " " + cur : ""}`; },
  time(v) { return toDate(v).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); },
  datetime(v) { return toDate(v).toLocaleString([], { dateStyle: "short", timeStyle: "short" }); },
  ago(v) { const m = Math.floor((Date.now() - toDate(v)) / 60000); return m < 1 ? "now" : `${m} min`; },
  qty(v) { return Number(v).toLocaleString("en", { maximumFractionDigits: 3 }); },
};

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function toast(msg, kind = "") {
  let wrap = document.querySelector(".toast-wrap");
  if (!wrap) { wrap = document.createElement("div"); wrap.className = "toast-wrap"; document.body.appendChild(wrap); }
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), kind === "warn" ? 8000 : 3500);
}

function modal(html, onMount) {
  const bg = document.createElement("div");
  bg.className = "modal-bg";
  bg.innerHTML = `<div class="modal">${html}</div>`;
  bg.addEventListener("click", e => { if (e.target === bg) bg.remove(); });
  document.body.appendChild(bg);
  const close = () => bg.remove();
  bg.querySelectorAll("[data-close]").forEach(b => b.addEventListener("click", close));
  onMount?.(bg.querySelector(".modal"), close);
  return close;
}

function beep() {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    [0, 0.25].forEach(t => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = 880; o.connect(g); g.connect(ctx.destination);
      g.gain.setValueAtTime(0.25, ctx.currentTime + t);
      g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + t + 0.2);
      o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + 0.2);
    });
  } catch {}
}

// Live staff feed with auto-reconnect
function liveFeed(onEvent, onStatus) {
  let ws, timer, ping;
  const connect = () => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws?token=${encodeURIComponent(Auth.token)}`);
    ws.onopen = () => { onStatus?.(true); ping = setInterval(() => ws.readyState === 1 && ws.send("ping"), 25000); };
    ws.onmessage = e => { try { const m = JSON.parse(e.data); onEvent(m.event, m.data); } catch {} };
    ws.onclose = ev => {
      onStatus?.(false); clearInterval(ping);
      if (ev.code === 4401) return Auth.logout();
      timer = setTimeout(connect, 3000);
    };
  };
  connect();
  return () => { clearTimeout(timer); ws?.close(); };
}
