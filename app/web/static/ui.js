// Shared helpers: API calls, escaping, small UI pieces, and SVG charts.

// The sign-in lives in an HttpOnly cookie set by the server: page scripts never see the login token
// (docs/security_audit.md M-3). Every request carries the X-Requested-With header the server requires (CSRF).
export const state = { user: null, exercises: [] };
const REQUIREMENTS = { password_change_required: "#/settings", mfa_setup_required: "#/settings", consent_required: "#/consent" };

export async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", "X-Requested-With": "RehabNet", ...(opts.headers || {}) };
  const res = await fetch(path, { ...opts, headers, credentials: "same-origin", body: opts.body && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body });
  const ct = res.headers.get("content-type") || "";
  const data = ct.includes("json") ? await res.json() : await res.blob();
  if (res.status === 401 && !path.startsWith("/api/auth") && path !== "/api/me") { state.user = null; location.hash = "#/login"; throw new Error("Please sign in again"); }
  if (res.status === 403 && data?.detail && REQUIREMENTS[data.detail.code]) {
    if (state.user) state.user.requirement = data.detail.code;
    location.hash = REQUIREMENTS[data.detail.code];
    throw new Error(data.detail.message);
  }
  if (!res.ok) {
    const d = data && data.detail;
    throw Object.assign(new Error((typeof d === "string" ? d : d?.message || d?.[0]?.msg) || "Something went wrong"), { code: d?.code, detail: d });
  }
  return data;
}

export async function logout() {
  try { await api("/api/auth/logout", { method: "POST" }); } catch { /* already signed out */ }
  state.user = null; state.notices = null; $("#notices").innerHTML = ""; location.hash = "#/login";
}

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const $ = (sel, el = document) => el.querySelector(sel);
export const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

export function toast(msg, ms = 2600) {
  const t = $("#toast"); t.innerHTML = `${icon("check-circle", "sm")}<span>${esc(msg)}</span>`; t.classList.add("show");
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), ms);
}

// score bands, the same everywhere: >= 80 good, >= 60 needs a look, below 60 needs a correction
export const scoreBand = (v) => (v == null ? "none" : v >= 80 ? "good" : v >= 60 ? "mid" : "bad");
export function scorePill(v) {
  return `<span class="score ${scoreBand(v)}">${v == null ? "–" : Math.round(v)}</span>`;
}
export const scoreColor = (v) => (v >= 80 ? "#067647" : v >= 60 ? "#b54708" : "#b42318");
export const scoreBg = (v) => (v >= 80 ? "#ecfdf3" : v >= 60 ? "#fffaeb" : "#fef3f2");

// ------------------------------------------------------------------ icons (inline SVG, 24x24 line icons)
const P = {
  home: '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/><path d="M10 21v-6h4v6"/>',
  users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21v-1a7 7 0 0 1 14 0v1"/>',
  library: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  "chevron-right": '<path d="m9 18 6-6-6-6"/>', "chevron-left": '<path d="m15 18-6-6 6-6"/>', "chevron-down": '<path d="m6 9 6 6 6-6"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
  lock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
  calendar: '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  "check-circle": '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  alert: '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  report: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/>',
  key: '<circle cx="7.5" cy="15.5" r="4.5"/><path d="m10.7 12.3 9.3-9.3M17 6l3 3M14 9l2 2"/>',
  play: '<path d="M7 4v16l13-8z"/>',
  camera: '<path d="M23 7 16 12l7 5z"/><rect x="1" y="5" width="15" height="14" rx="2"/>',
  upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5M12 3v12"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5M12 15V3"/>',
  "trend-up": '<path d="m23 6-9.5 9.5-5-5L1 18"/><path d="M17 6h6v6"/>',
  "trend-down": '<path d="m23 18-9.5-9.5-5 5L1 6"/><path d="M17 18h6v-6"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  chart: '<path d="M3 3v18h18"/><path d="M7 15l4-4 3 3 5-6"/>',
  edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
  trash: '<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6"/>',
  share: '<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="m8.6 13.5 6.8 4M15.4 6.5l-6.8 4"/>',
  archive: '<rect x="2" y="3" width="20" height="5" rx="1"/><path d="M4 8v13h16V8M10 12h4"/>',
  layers: '<path d="m12 2 10 5-10 5L2 7z"/><path d="m2 17 10 5 10-5M2 12l10 5 10-5"/>',
  eye: '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>',
  menu: '<path d="M3 6h18M3 12h18M3 18h18"/>',
  refresh: '<path d="M21 12a9 9 0 0 1-15.5 6.2L3 16"/><path d="M3 12A9 9 0 0 1 18.5 5.8L21 8"/><path d="M21 3v5h-5M3 21v-5h5"/>',
  record: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4" fill="currentColor"/>',
  heart: '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8l1 1.1L12 21l7.8-7.5 1-1.1a5.5 5.5 0 0 0 0-7.8z"/>',
  flag: '<path d="M4 22V4M4 4h13l-2 4 2 4H4"/>',
  sparkle: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6"/>',
  "file-text": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/>',
  sliders: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
};
export const icon = (name, cls = "") => `<svg class="icon ${cls}" data-i="${name}" viewBox="0 0 24 24" aria-hidden="true">${P[name] || ""}</svg>`;

// ------------------------------------------------------------------ small building blocks
const AV = ["#0d7a71", "#155eef", "#7a5af8", "#c11574", "#b54708", "#027a48", "#3538cd", "#d92d20"];
export function avatar(name, size = "") {
  const parts = String(name || "?").replace(/\(.*?\)/g, "").trim().split(/\s+/);
  const ini = ((parts[0] || "?")[0] + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
  let h = 0; for (const c of String(name)) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return `<span class="avatar ${size}" style="background:${AV[h % AV.length]}" aria-hidden="true">${esc(ini)}</span>`;
}
export function pageHead({ title, sub = "", crumbs = [], actions = "" }) {
  const c = crumbs.length ? `<nav class="crumbs" aria-label="Breadcrumb">${crumbs.map(([t, h], i) => (h ? `<a href="${h}">${esc(t)}</a>` : `<span>${esc(t)}</span>`) + (i < crumbs.length - 1 ? icon("chevron-right") : "")).join("")}</nav>` : "";
  return `<div class="page-head"><div class="titles">${c}<h1>${title}</h1>${sub ? `<div class="sub">${sub}</div>` : ""}</div>${actions ? `<div class="actions">${actions}</div>` : ""}</div>`;
}
export function kpi(label, value, { ic = "", foot = "" } = {}) {
  return `<div class="kpi"><div class="kpi-label">${ic ? icon(ic) : ""}${label}</div><div class="kpi-value">${value}</div>${foot ? `<div class="kpi-foot">${foot}</div>` : ""}</div>`;
}
export function delta(now, before, unit = "", { invert = false } = {}) {
  if (now == null || before == null) return '<span class="delta flat">no comparison yet</span>';
  const d = Math.round((now - before) * 10) / 10;
  const cls = d === 0 ? "flat" : (d > 0) !== invert ? "up" : "down";
  return `<span class="delta ${cls}">${d > 0 ? "+" : ""}${d}${unit}</span> <span>vs last week</span>`;
}
export function sparkline(values, { w = 96, h = 28 } = {}) {
  const v = (values || []).filter((x) => x != null);
  if (v.length < 2) return `<span class="subtle xs">${v.length ? "1 session" : "–"}</span>`;
  const lo = Math.min(...v, 40), hi = Math.max(...v, 100);
  const pts = v.map((y, i) => `${(i / (v.length - 1)) * (w - 4) + 2},${h - 3 - ((y - lo) / (hi - lo || 1)) * (h - 6)}`);
  const last = v[v.length - 1];
  return `<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-label="score trend"><polyline fill="none" stroke="${scoreColor(last)}" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" points="${pts.join(" ")}"/><circle cx="${pts[pts.length - 1].split(",")[0]}" cy="${pts[pts.length - 1].split(",")[1]}" r="2.6" fill="${scoreColor(last)}"/></svg>`;
}
export function ring(pct, { size = 96, stroke = 9, label = "", sub = "", color = "#0d7a71" } = {}) {
  const r = (size - stroke) / 2, c = 2 * Math.PI * r, p = Math.max(0, Math.min(100, pct || 0));
  return `<div class="ring" style="width:${size}px;height:${size}px"><svg width="${size}" height="${size}"><circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="#eef1f5" stroke-width="${stroke}"/>
    <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${color}" stroke-width="${stroke}" stroke-linecap="round" stroke-dasharray="${(c * p) / 100} ${c}"/></svg>
    <div class="ring-label"><b>${label}</b><span>${sub}</span></div></div>`;
}
export function bar(pct) {
  const cls = pct == null ? "" : pct >= 80 ? "p-good" : pct >= 50 ? "p-warn" : "p-bad";
  return pct == null ? '<span class="subtle">–</span>' : `<div class="bar-cell"><div class="progress ${cls}"><span style="width:${pct}%"></span></div><span class="xs muted num">${pct}%</span></div>`;
}
export function empty(title, text = "", { ic = "info", action = "" } = {}) {
  return `<div class="empty"><div class="icon-wrap">${icon(ic)}</div><h3>${title}</h3>${text ? `<p class="small">${text}</p>` : ""}${action}</div>`;
}
export function drawer(title, body, foot = "") {
  const back = document.createElement("div");
  back.className = "drawer-back";
  const d = document.createElement("aside");
  d.className = "drawer"; d.setAttribute("role", "dialog"); d.setAttribute("aria-modal", "true");
  d.innerHTML = `<div class="drawer-head"><h2>${title}</h2><button class="btn ghost icon-only" data-close aria-label="Close">${icon("x")}</button></div><div class="drawer-body">${body}</div>${foot ? `<div class="drawer-foot">${foot}</div>` : ""}`;
  document.body.append(back, d);
  const close = () => { back.remove(); d.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);
  back.onclick = close;
  d.querySelectorAll("[data-close]").forEach((b) => (b.onclick = close));
  return { el: d, close };
}

export function fmtDate(iso, withTime = true) {
  if (!iso) return "–";
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short" }) + (withTime ? " " + d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) : "");
}
// audit log entries in plain words (Settings, the administrator's access log)
const EVENT_TEXT = { login: "Signed in", login_mfa: "Signed in (two-factor)", login_failed: "Failed sign-in", login_failed_burst: "Many failed sign-ins",
  mfa_failed: "Wrong two-factor code", mfa_locked: "Two-factor locked after wrong codes", mfa_enabled: "Two-factor turned on", mfa_disabled: "Two-factor turned off",
  password_changed: "Password changed", sessions_revoked: "Other devices signed out", logout: "Signed out", reauth_failed: "Wrong password confirmation",
  temp_password_expired: "Expired temporary password used", consent_given: "Agreed to the privacy notice", consent_withdrawn: "Withdrew consent",
  consent_refused_age: "Refused: not an adult", data_exported: "Downloaded their data", nominee_set: "Named a person to act for them", nominee_removed: "Removed the person to act for them",
  request_made: "Sent a request", request_cancelled: "Cancelled a request", request_answered: "Answered a request", account_closed: "Closed an account",
  retention_erased: "Erased expired data", breach_notice_sent: "Sent a breach notice", breach_notice_seen: "Read a breach notice", breach_step: "Updated a breach record",
  patient_list_viewed: "Opened the patient list", overview_viewed: "Opened the overview", patient_viewed: "Opened a patient's record", progress_viewed: "Opened a patient's progress",
  session_viewed: "Opened a session", report_pdf: "Downloaded a report", baseline_viewed: "Opened a baseline", people_viewed: "Opened the list of accounts",
  requests_viewed: "Opened the requests", audit_viewed: "Opened the access log", patient_password_reset: "Reset a patient's password" };
export const eventText = (e) => EVENT_TEXT[e] || (e.charAt(0).toUpperCase() + e.slice(1)).replace(/_/g, " ");
export const device = (ua) => { ua = ua || ""; const b = /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Firefox\//.test(ua) ? "Firefox" : /Safari\//.test(ua) ? "Safari" : ua ? "Other client" : "Unknown";
  const o = /Windows/.test(ua) ? "Windows" : /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS" : /Mac OS/.test(ua) ? "macOS" : /Linux/.test(ua) ? "Linux" : ""; return o ? `${b} on ${o}` : b; };
export const sideText = (s) => ({ l: "left", r: "right" }[s] || "");
export const FACTOR = { form: "Form check", posture: "Movement path", similarity: "Movement shape", rom: "Range of motion", stability: "Stability", tempo: "Tempo", symmetry: "Symmetry" };

export function modal(html) {
  const back = document.createElement("div");
  back.className = "modal-back";
  back.innerHTML = `<div class="modal" role="dialog" aria-modal="true">${html}</div>`;
  document.body.appendChild(back);
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const close = () => { back.remove(); document.removeEventListener("keydown", onKey); };
  document.addEventListener("keydown", onKey);
  back.addEventListener("click", (e) => { if (e.target === back) close(); });
  back.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", close));
  return { el: back.firstElementChild, close };
}

// A yes / no question in a dialog (instead of the browser's confirm()). Resolves true for yes. The safe answer has focus.
export function askConfirm({ title, text = "", yes = "Yes", no = "Cancel", danger = true, ic = "alert" }) {
  return new Promise((resolve) => {
    let answered = false;
    const m = modal(`<div class="row" style="gap:14px;align-items:flex-start;flex-wrap:nowrap">
        <span class="confirm-icon ${danger ? "" : "calm"}">${icon(ic)}</span>
        <div><h2 style="margin:0 0 4px">${esc(title)}</h2>${text ? `<p class="muted" style="margin:0">${esc(text)}</p>` : ""}</div></div>
      <div class="row" style="justify-content:flex-end;margin-top:22px"><button class="btn secondary" data-close data-no>${esc(no)}</button><button class="btn ${danger ? "danger" : ""}" data-yes>${esc(yes)}</button></div>`);
    m.el.classList.add("modal-sm");
    const done = (v) => { if (answered) return; answered = true; m.close(); resolve(v); };
    m.el.querySelector("[data-yes]").onclick = () => done(true);
    m.el.querySelector("[data-no]").onclick = () => done(false);
    const watch = new MutationObserver(() => { if (!document.body.contains(m.el)) { watch.disconnect(); done(false); } });
    watch.observe(document.body, { childList: true });
    m.el.querySelector("[data-no]").focus();
  });
}

// ------------------------------------------------------------------ charts (plain SVG)
export function lineChart(series, { height = 220, ymin = 0, ymax = 100, ylabel = "", dates = true } = {}) {
  // series: [{name, color, points:[{x: Date|number, y: number}]}]
  const W = 720, H = height, L = 42, R = 30, T = 12, B = 30;
  const xs = series.flatMap((s) => s.points.map((p) => +p.x));
  if (!xs.length) return '<p class="muted">No data yet.</p>';
  let x0 = Math.min(...xs), x1 = Math.max(...xs);
  if (x1 === x0) { x0 -= 86400000; x1 += 86400000; }
  const sx = (x) => L + ((x - x0) / (x1 - x0)) * (W - L - R);
  const sy = (y) => T + (1 - (y - ymin) / (ymax - ymin)) * (H - T - B);
  let g = "";
  for (let v = ymin; v <= ymax; v += (ymax - ymin) / 4) {
    g += `<line x1="${L}" x2="${W - R}" y1="${sy(v)}" y2="${sy(v)}" stroke="#eef1f5"/><text x="${L - 6}" y="${sy(v) + 4}" text-anchor="end" font-size="11" fill="#98a2b3">${Math.round(v)}</text>`;
  }
  const ticks = 5;
  for (let i = 0; i <= ticks; i++) {
    const x = x0 + ((x1 - x0) * i) / ticks;
    const lab = dates ? new Date(x).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : Math.round(x);
    g += `<text x="${sx(x)}" y="${H - 8}" text-anchor="middle" font-size="11" fill="#98a2b3">${lab}</text>`;
  }
  let paths = "", legend = "";
  series.forEach((s, i) => {
    const pts = s.points.filter((p) => p.y !== null && p.y !== undefined && isFinite(p.y));
    if (!pts.length) return;
    paths += `<polyline class="draw" pathLength="1" style="--d:${i * 0.15}s" fill="none" stroke="${s.color}" stroke-width="${pts.length > 60 ? 1.6 : 2.4}" stroke-linejoin="round" points="${pts.map((p) => `${sx(+p.x)},${sy(p.y)}`).join(" ")}"/>`;
    if (pts.length <= 60) paths += pts.map((p) => `<circle cx="${sx(+p.x)}" cy="${sy(p.y)}" r="3.6" fill="${s.color}"><title>${esc(s.name)}: ${Math.round(p.y)}</title></circle>`).join("");
    legend += `<span class="row" style="gap:.3rem"><span style="width:12px;height:12px;border-radius:3px;background:${s.color};display:inline-block"></span>${esc(s.name)}</span>`;
  });
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(ylabel)} over time">${g}${paths}
    <text x="12" y="${T + 6}" font-size="11" fill="#98a2b3" transform="rotate(-90 12 ${H / 2}) translate(-${H / 2 - 20},0)">${esc(ylabel)}</text></svg>
    <div class="row small" style="margin-top:.3rem">${legend}</div>`;
}

export function barChart(items, { height = 160, max = 100, color = "#0F766E" } = {}) {
  // items: [{label, value}]
  const W = 720, H = height, B = 26, T = 10;
  if (!items.length) return "";
  const bw = (W - 20) / items.length;
  return `<svg class="chart" viewBox="0 0 ${W} ${H}">${items.map((it, i) => {
    const h = it.value == null ? 0 : (Math.min(it.value, max) / max) * (H - B - T);
    const x = 10 + i * bw;
    const bwi = Math.min(bw * 0.7, 56);
    return `<rect class="grow-bar" style="--d:${i * 0.04}s" x="${x + (bw - bwi) / 2}" y="${H - B - h}" width="${bwi}" height="${h}" rx="4" fill="${it.color || color}"><title>${esc(it.label)}: ${it.value ?? "–"}</title></rect>
      <text x="${x + bw / 2}" y="${H - 8}" text-anchor="middle" font-size="11" fill="#98a2b3">${esc(it.label)}</text>
      ${it.value != null ? `<text x="${x + bw / 2}" y="${H - B - h - 4}" text-anchor="middle" font-size="11" fill="#475467">${Math.round(it.value)}</text>` : ""}`;
  }).join("")}</svg>`;
}

// Every password field gets an eye: hold it (mouse, touch, or Space / Enter) to see what you typed; let go and it
// is hidden again. Added to fields as pages render them.
function addPasswordEyes(root) {
  const scope = root && root.querySelectorAll ? root : document;
  const list = [...scope.querySelectorAll('input[type="password"]:not([data-eye])')];
  if (root && root.matches && root.matches('input[type="password"]:not([data-eye])')) list.push(root);
  for (const inp of list) {
    inp.dataset.eye = "1";
    const wrap = document.createElement("span");
    wrap.className = "pw-wrap";
    inp.parentNode.insertBefore(wrap, inp);
    wrap.appendChild(inp);
    const b = document.createElement("button");
    b.type = "button"; b.className = "pw-eye"; b.tabIndex = 0;
    b.setAttribute("aria-label", "Hold to show the password"); b.title = "Hold to show the password";
    b.innerHTML = icon("eye", "sm");
    const show = (e) => { if (e) e.preventDefault(); inp.type = "text"; b.classList.add("on"); };
    const hide = () => { inp.type = "password"; b.classList.remove("on"); };
    b.addEventListener("pointerdown", (e) => { b.setPointerCapture?.(e.pointerId); show(e); });
    ["pointerup", "pointercancel", "lostpointercapture", "blur"].forEach((ev) => b.addEventListener(ev, hide));
    b.addEventListener("keydown", (e) => { if (e.key === " " || e.key === "Enter") show(e); });
    b.addEventListener("keyup", (e) => { if (e.key === " " || e.key === "Enter") hide(); });
    inp.form?.addEventListener("submit", hide, true);
    wrap.appendChild(b);
  }
}
if (typeof document !== "undefined") {
  const start = () => {
    addPasswordEyes(document);
    new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((n) => n.nodeType === 1 && addPasswordEyes(n))))
      .observe(document.body, { childList: true, subtree: true });
  };
  if (document.body) start(); else document.addEventListener("DOMContentLoaded", start);
}
