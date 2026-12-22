// RehabNet single-page app: shell, routing, sign-in, doctor portal, patient portal (design: docs/ui_redesign_plan.md).
import { $, api, askConfirm, avatar, bar, barChart, delta, device, drawer, empty, esc, eventText, fmtDate, icon, kpi, lineChart, logout, modal, pageHead, ring,
  scoreBand, scoreColor, scorePill, sideText, sparkline, state, toast, FACTOR } from "./ui.js";
import "./fx.js";
import { liveView } from "./live.js";
import { accessLogView, adminHome, breachesView, checkNotices, closedRecordView, consentView, myDataView, noticeView, setup } from "./privacy.js";
import { deleteExercise, figure, localVideos, recordView } from "./record.js";

const app = $("#app");
const COLORS = ["#0d7a71", "#155eef", "#b54708", "#7a5af8", "#c11574", "#027a48"];
const STATUS = { draft: ["Draft", ""], published: ["Published", "good"], archived: ["Archived", "bad"] };
const REGION_TEXT = { arms: "Arms and shoulders", legs: "Legs and hips", trunk: "Trunk", whole: "Whole body" };
const REGION_HELP = { arms: "Shoulders, elbows", legs: "Hips, knees, legs", trunk: "Bending, upper body", whole: "All joints" };

// ------------------------------------------------------------------ router
const routes = [
  [/^#\/login$/, loginView],
  [/^#\/settings$/, settingsView],
  [/^#\/library$/, libraryView],
  [/^#\/patients$/, patientsView],
  [/^#\/patient\/(\d+)$/, (m) => patientView(+m[1])],
  [/^#\/patient\/(\d+)\/(ov|ex|se|bl)$/, (m) => patientView(+m[1], m[2])],
  [/^#\/session\/(\d+)$/, (m) => sessionView(+m[1])],
  [/^#\/do\/(\d+)$/, (m) => doView(+m[1])],
  [/^#\/try\/([a-z0-9_]+)$/, (m) => tryView(m[1])],
  [/^#\/custom\/new$/, () => customNewView()],
  [/^#\/custom\/(\d+)$/, (m) => customView(+m[1])],
  [/^#\/custom\/(\d+)\/record\/(correct|mistake)$/, (m) => customRecordView(+m[1], m[2])],
  [/^#\/progress$/, () => myProgressView()],
  [/^#\/consent$/, consentView],
  [/^#\/notice$/, noticeView],
  [/^#\/my-data$/, myDataView],
  [/^#\/admin\/breaches$/, breachesView],
  [/^#\/admin\/log$/, accessLogView],
  [/^#\/?$/, homeView],
];

// where a requirement the server reports is dealt with ("#/" when there is none)
const requirementPage = (r) => (!r ? "#/" : r === "consent_required" ? "#/consent" : "#/settings");

async function router() {
  const h = location.hash || "#/";
  if (!state.user) {
    try { state.user = await api("/api/me"); } catch { state.user = null; }       // the session cookie decides
  }
  if (!state.user && h !== "#/login" && h !== "#/notice") { location.hash = "#/login"; return; }
  if (state.user && h === "#/login") { location.hash = "#/"; return; }
  const req = state.user?.requirement;                                                             // the server enforces it too
  if (req && !(req === "consent_required" ? ["#/consent", "#/notice", "#/my-data", "#/settings"] : ["#/settings"]).includes(h)) { location.hash = requirementPage(req); return; }
  renderShell();
  checkNotices();
  document.body.classList.remove("nav-open");
  for (const [re, fn] of routes) {
    const m = h.match(re);
    if (m) {
      app.innerHTML = `<div class="stack" aria-busy="true"><div class="skel" style="width:220px;height:24px"></div><div class="skel" style="height:120px"></div><div class="skel" style="height:260px"></div></div>`;
      try { await fn(m); } catch (e) { app.innerHTML = `<div class="alert bad">${icon("alert")}<div>${esc(e.message)}</div></div>`; }
      app.focus({ preventScroll: true });
      window.scrollTo(0, 0);
      return;
    }
  }
  location.hash = "#/";
}
window.addEventListener("hashchange", router);

// ------------------------------------------------------------------ shell (sidebar)
function renderShell() {
  const u = state.user;
  document.body.classList.toggle("auth", !u);
  const sb = $("#sidebar");
  if (!u) { sb.innerHTML = ""; return; }
  const h = location.hash || "#/";
  const active = (href, also = []) => (h === href || also.some((p) => h.startsWith(p)) ? "active" : "");
  const link = (href, ic, text, also = [], extra = "") => `<a class="sb-link ${active(href, also)}" href="${href}">${icon(ic)}<span>${text}</span>${extra}</a>`;
  const count = (k) => `<span class="count hot ${state.notices?.[k] ? "" : "hide"}" data-count="${k}">${state.notices?.[k] || ""}</span>`;
  const nav = u.role === "admin"
    ? `<div class="sb-section">Administration</div><nav class="sb-nav">${link("#/", "file-text", "Requests", [], count("open_requests"))}${link("#/admin/breaches", "alert", "Breach notices")}${link("#/admin/log", "eye", "Access log")}</nav>`
    : u.role === "doctor"
    ? `<div class="sb-section">Clinic</div><nav class="sb-nav">${link("#/", "home", "Overview")}${link("#/patients", "users", "Patients", ["#/patient/", "#/session/"])}${link("#/library", "library", "Exercise library", ["#/custom", "#/try"])}</nav>`
    : u.requirement === "consent_required" ? ""
    : `<div class="sb-section">My rehabilitation</div><nav class="sb-nav">${link("#/", "home", "Today", ["#/do/"])}${link("#/progress", "chart", "My progress", ["#/session/"])}</nav>`;
  sb.innerHTML = `<a class="sb-brand" href="#/"><span class="logo">${brandMark()}</span><span>RehabNet<small>${{ doctor: "Clinician portal", admin: "Administration" }[u.role] || "Patient app"}</small></span></a>
    ${nav}
    <div class="sb-section">Account</div><nav class="sb-nav">${u.role === "patient" ? link("#/my-data", "shield", "My data", ["#/notice"], count("replies")) : ""}${link("#/settings", "settings", "Settings")}</nav>
    <div class="sb-foot">
      <div class="sb-user">${avatar(u.full_name, "sm")}<div class="who"><b>${esc(u.full_name)}</b><span>${ROLE[u.role]}</span></div>
        <button id="logoutBtn" title="Sign out" aria-label="Sign out">${icon("logout")}</button></div>
      <div class="sb-secure">${icon("lock", "sm")}<span>${u.mfa_enabled ? "Two-factor sign-in on" : "Data encrypted at rest"}</span></div>
    </div>`;
  $("#logoutBtn").onclick = confirmSignOut;
}
setup(renderShell);
const ROLE = { doctor: "Doctor", patient: "Patient", admin: "Administrator" };
const brandMark = () => '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path pathLength="1" d="M3 15l5-7 4 5 3-4 6 8"/></svg>';
// sidebar on narrow screens: the menu button opens it; a tap outside it, Escape or choosing a page closes it
const setNav = (open) => {
  document.body.classList.toggle("nav-open", open);
  $("#navToggle").setAttribute("aria-expanded", String(open));
};
$("#navToggle").onclick = () => setNav(!document.body.classList.contains("nav-open"));
$("#navScrim").onclick = () => setNav(false);
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && document.body.classList.contains("nav-open")) setNav(false); });

function confirmSignOut() {
  setNav(false);
  const m = modal(`<div class="row" style="gap:14px;align-items:flex-start;flex-wrap:nowrap">
      <span class="confirm-icon">${icon("logout")}</span>
      <div><h2 style="margin:0 0 4px">Sign out?</h2><p class="muted" style="margin:0">You will need your password${state.user?.mfa_enabled ? " and a two-factor code" : ""} to sign in again.</p></div></div>
    <div class="row" style="justify-content:flex-end;margin-top:22px"><button class="btn secondary" data-close id="soNo">No, stay signed in</button><button class="btn danger" id="soYes">Yes, sign out</button></div>`);
  m.el.classList.add("modal-sm");
  $("#soYes", m.el).onclick = () => { m.close(); logout(); };
  $("#soNo", m.el).focus();
}

const greet = () => { const h = new Date().getHours(); return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"; };
const firstName = (n) => String(n || "").replace(/^(dr\.?)\s+/i, "").split(" ")[0];
const today = () => new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
const bandText = { good: "Good", mid: "Needs a look", bad: "Needs correction", none: "–" };

// ------------------------------------------------------------------ sign in
async function loginView() {
  state.user = null;
  renderShell();
  app.innerHTML = `
  <div class="auth-wrap">
    <section class="auth-side">
      <a class="sb-brand" href="#/login"><span class="logo">${brandMark()}</span><span>RehabNet<small>Remote physiotherapy</small></span></a>
      <h1>Home exercise, measured like it was in the clinic.</h1>
      <p class="lead">Patients exercise in front of any webcam. RehabNet counts every repetition, checks the form against correct demonstrations and gives feedback as they move. You see the progress.</p>
      <div class="auth-points">
        <div>${icon("activity")}<span><b>Live counting and feedback</b>Pose estimation runs on the patient's device, the video never leaves it.</span></div>
        <div>${icon("layers")}<span><b>Your own exercises</b>Record an exercise yourself; it becomes the reference for your patients.</span></div>
        <div>${icon("shield")}<span><b>Secure by design</b>Encrypted health data, two-factor sign-in and an audit log of every access.</span></div>
      </div>
      <div class="auth-foot">ECE-067 · RehabNet</div>
    </section>
    <section class="auth-main">
      <div class="auth-card">
        <h2>Sign in</h2><p class="muted">Doctors and patients use the same sign-in.</p>
        <form id="f" novalidate>
          <label for="u">Username</label><input id="u" autocomplete="username" required autofocus>
          <label for="p">Password</label><input id="p" type="password" autocomplete="current-password" required>
          <div id="mfa" class="hide"><label for="c">Authentication code</label><input id="c" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="6-digit code">
            <div class="help">Open your authenticator app and enter the current code.</div></div>
          <div id="err" class="error hide mt-s"></div>
          <button class="btn big block" style="margin-top:20px">Sign in</button>
        </form>
        <p class="xs subtle mt-l">${icon("lock", "sm")} Your session is encrypted. Forgot your password? Ask your doctor to reset it. <a href="#/notice">Privacy notice</a></p>
      </div>
    </section>
  </div>`;
  let mfaToken = null;
  $("#f").onsubmit = async (e) => {
    e.preventDefault();
    const err = $("#err"); err.classList.add("hide");
    try {
      let r;
      if (mfaToken) r = await api("/api/auth/mfa/verify", { method: "POST", body: { code: $("#c").value, mfa_token: mfaToken } });
      else r = await api("/api/auth/login", { method: "POST", body: { username: $("#u").value, password: $("#p").value } });
      if (r.mfa_required) { mfaToken = r.mfa_token; $("#mfa").classList.remove("hide"); $("#c").focus(); return; }
      state.user = r.user;
      if (r.user.requirement === "mfa_setup_required") toast("Turn on two-factor sign-in first");
      if (r.user.requirement === "password_change_required") toast("Please choose your own password");
      location.hash = r.user.requirement ? requirementPage(r.user.requirement) : "#/";
    } catch (ex) { err.innerHTML = `${icon("alert", "sm")}<span>${esc(ex.message)}</span>`; err.classList.remove("hide"); }
  };
}

// ------------------------------------------------------------------ home
async function homeView() {
  if (state.user.role === "admin") return adminHome();
  if (state.user.role === "doctor") return doctorHome();
  return patientHome();
}

// ------------------------------------------------------------------ doctor: overview
async function doctorHome() {
  const o = await api("/api/overview");
  const u = state.user;
  app.innerHTML = `
  ${pageHead({ title: `${greet()}, ${esc(u.full_name.split(" ").slice(0, 2).join(" "))}`, sub: today(),
    actions: `<a class="btn secondary" href="#/custom/new">${icon("record")}Record an exercise</a><button class="btn" id="add">${icon("plus")}New patient</button>` })}
  ${u.mfa_enabled ? "" : `<div class="alert warn" style="margin-bottom:16px">${icon("shield")}<div><b>Two-factor sign-in is off.</b> Your account can open patient records - <a href="#/settings">turn it on</a> to protect them.</div></div>`}
  <div class="kpis">
    ${kpi("Active patients", `${o.active}<small> / ${o.patients}</small>`, { ic: "users", foot: "with an exercise program" })}
    ${kpi("Sessions this week", o.sessions_week, { ic: "activity", foot: delta(o.sessions_week, o.sessions_prev) })}
    ${kpi("Average score", o.score_week == null ? "–" : Math.round(o.score_week), { ic: "target", foot: delta(o.score_week, o.score_prev) })}
    ${kpi("Adherence this week", o.adherence == null ? "–" : `${o.adherence}<small>%</small>`, { ic: "calendar", foot: "sessions done of those planned" })}
  </div>
  <div class="split mt">
    <section class="panel"><div class="panel-head"><h2>Recent sessions</h2><a class="btn ghost small" href="#/patients">All patients ${icon("chevron-right", "sm")}</a></div>
      ${o.recent.length ? `<div class="table-wrap"><table><thead><tr><th>Patient</th><th>Exercise</th><th>Repetitions</th><th>Score</th><th>When</th></tr></thead><tbody>
      ${o.recent.map((x) => `<tr class="click" data-href="#/session/${x.id}"><td><div class="cell-user">${avatar(x.patient_name, "sm")}<b>${esc(x.patient_name)}</b></div></td>
        <td>${esc(x.name)}${x.side ? ` <span class="muted">(${sideText(x.side)})</span>` : ""}</td><td class="num">${x.reps} / ${x.target_reps}</td><td>${scorePill(x.mean_score)}</td><td class="muted">${fmtDate(x.started)}</td></tr>`).join("")}
      </tbody></table></div>` : empty("No sessions in the last two weeks", "Sessions appear here as soon as your patients exercise.", { ic: "activity" })}</section>
    <section class="panel"><div class="panel-head"><h2>Needs attention</h2><span class="badge ${o.attention.length ? "warn" : "good"}">${o.attention.length}</span></div>
      ${o.attention.length ? `<div class="list">${o.attention.map((a) => `<div class="list-item click" data-href="#/patient/${a.id}${a.tab ? "/" + a.tab : ""}">${avatar(a.name, "sm")}<div class="grow"><div class="title">${esc(a.name)}</div><div class="meta">${esc(a.reason)}</div></div><span class="dot ${a.level === "warn" ? "d-warn" : a.level}"></span></div>`).join("")}</div>`
        : empty("All on track", "No patient needs follow-up right now.", { ic: "check-circle" })}</section>
  </div>`;
  app.querySelectorAll("[data-href]").forEach((el) => (el.onclick = () => (location.hash = el.dataset.href)));
  $("#add").onclick = newPatientDialog;
}

// ------------------------------------------------------------------ doctor: patients
async function patientsView() {
  const ps = await api("/api/patients");
  const attention = (p) => p.assignments && (p.last_session == null || (p.adherence_week != null && p.adherence_week < 50) || (p.score_trend != null && p.score_trend <= -8));
  let filter = "all", q = "";
  app.innerHTML = `
  ${pageHead({ title: "Patients", sub: `${ps.length} patient${ps.length === 1 ? "" : "s"} under your care`, actions: `<button class="btn" id="add">${icon("plus")}New patient</button>` })}
  <section class="panel">
    <div class="panel-head"><div class="search" style="width:min(320px,100%)">${icon("search")}<input id="q" placeholder="Search by name, username or condition" aria-label="Search patients"></div>
      <div class="seg" role="tablist">${[["all", "All"], ["attention", "Needs attention"], ["inactive", "No program"]].map(([k, t]) => `<button data-f="${k}" class="${k === "all" ? "on" : ""}">${t}</button>`).join("")}</div></div>
    <div id="tbl"></div>
  </section>`;
  const draw = () => {
    const rows = ps.filter((p) => (filter === "all" || (filter === "attention" ? attention(p) : !p.assignments && p.consent !== "withdrawn"))
      && (!q || `${p.full_name} ${p.username} ${p.condition || ""}`.toLowerCase().includes(q)));
    $("#tbl").innerHTML = rows.length ? `<div class="table-wrap"><table><thead><tr><th>Patient</th><th>Condition</th><th>Program</th><th>This week</th><th>Score trend</th><th>Last score</th><th>Last session</th></tr></thead><tbody>
      ${rows.map((p) => `<tr class="click" data-id="${p.id}"><td><div class="cell-user">${avatar(p.full_name)}<div><b>${esc(p.full_name)}</b><span class="sub">${esc(p.username)}</span></div></div></td>${p.consent === "withdrawn" ? '<td colspan="6"><span class="badge bad">Consent withdrawn</span> <span class="small muted">record closed</span></td></tr>' : `
        <td>${p.condition ? esc(p.condition) : '<span class="subtle">–</span>'}</td>
        <td>${p.assignments ? `${p.assignments} exercise${p.assignments > 1 ? "s" : ""}` : '<span class="badge">none</span>'}</td>
        <td>${bar(p.adherence_week)}</td><td>${sparkline(p.recent_scores)}</td><td>${scorePill(p.last_score)}</td>
        <td class="muted">${p.last_session ? fmtDate(p.last_session) : "never"}</td></tr>`}`).join("")}</tbody></table></div>`
      : empty(ps.length ? "No patients match" : "No patients yet", ps.length ? "Try another search or filter." : "Add your first patient to prescribe exercises.", { ic: "users", action: ps.length ? "" : '<button class="btn" id="add2">New patient</button>' });
    app.querySelectorAll("tr[data-id]").forEach((tr) => (tr.onclick = () => (location.hash = "#/patient/" + tr.dataset.id)));
    if ($("#add2")) $("#add2").onclick = newPatientDialog;
  };
  draw();
  $("#q").oninput = (e) => { q = e.target.value.trim().toLowerCase(); draw(); };
  app.querySelectorAll("[data-f]").forEach((b) => (b.onclick = () => { filter = b.dataset.f; app.querySelectorAll("[data-f]").forEach((x) => x.classList.toggle("on", x === b)); draw(); }));
  $("#add").onclick = newPatientDialog;
}

function newPatientDialog() {
  const m = modal(`<h2>New patient</h2><p class="muted small">The patient signs in with a temporary password and chooses their own the first time.</p><form id="np">
    <div class="form-grid"><div><label>Full name</label><input name="full_name" required></div>
    <div><label>Username</label><input name="username" required pattern="[a-zA-Z0-9_.\\-]{3,}" title="at least 3 letters, digits, dots, - or _" placeholder="e.g. a.raman"></div></div>
    <div class="form-grid"><div><label>Condition <span class="subtle">(optional)</span></label><input name="condition" placeholder="e.g. knee replacement"></div>
    <div><label>Year of birth <span class="subtle">(optional)</span></label><input name="birth_year" inputmode="numeric" maxlength="4" pattern="[0-9]{4}" title="four digits, e.g. 1965"><div class="help">Adults only (18 or older)</div></div></div>
    <div class="error hide mt" id="e"></div>
    <div class="row" style="margin-top:20px;justify-content:flex-end"><button type="button" class="btn secondary" data-close>Cancel</button><button class="btn">Create patient</button></div></form>`);
  m.el.querySelector("#np").onsubmit = async (ev) => {
    ev.preventDefault();
    const fd = Object.fromEntries(new FormData(ev.target));
    if (!fd.birth_year) delete fd.birth_year; else fd.birth_year = +fd.birth_year;
    try {
      const r = await api("/api/patients", { method: "POST", body: fd });
      m.el.innerHTML = `<div class="row" style="gap:.8rem">${avatar(r.patient.full_name, "lg")}<div><h2 style="margin:0">Patient created</h2><div class="muted">${esc(r.patient.full_name)}</div></div></div>
        <p class="mt">Give these sign-in details to the patient. They will choose their own password and read the privacy notice the first time.</p>
        <div class="kv mt"><span>Username</span><span class="code">${esc(r.patient.username)}</span><span>Temporary password</span><span class="code">${esc(r.temporary_password)}</span></div>
        <div class="row" style="margin-top:20px;justify-content:flex-end"><a class="btn" href="#/patient/${r.patient.id}" data-close>Open patient</a></div>`;
      m.el.querySelector("[data-close]").addEventListener("click", m.close);
    } catch (e) { const el = m.el.querySelector("#e"); el.textContent = e.message; el.classList.remove("hide"); }
  };
}

// ------------------------------------------------------------------ doctor: one patient
async function patientView(pid, tab = "ov") {
  let d, prog, exs;
  try { [d, prog, exs] = await Promise.all([api(`/api/patients/${pid}`), api(`/api/patients/${pid}/progress`), api("/api/exercises")]); }
  catch (e) { if (e.code === "consent_withdrawn") return closedRecordView(pid, e.detail); throw e; }
  state.exercises = exs;
  const p = d.patient;
  const active = d.assignments.filter((a) => a.active);
  const meta = [p.condition && esc(p.condition), p.birth_year && `born ${p.birth_year}`, `@${esc(p.username)}`].filter(Boolean).join(" · ");
  app.innerHTML = `
  ${pageHead({ crumbs: [["Patients", "#/patients"], [p.full_name]],
    title: `<span class="row" style="gap:.9rem">${avatar(p.full_name, "lg")}<span>${esc(p.full_name)}<span class="sub" style="display:block;font-size:14px;font-weight:400;color:var(--muted);margin-top:2px">${meta}</span></span></span>`,
    actions: `<button class="btn secondary" id="pdf">${icon("download")}Report</button><button class="btn secondary" id="reset">${icon("key")}Reset password</button><button class="btn" id="prescribe">${icon("plus")}Prescribe exercise</button>` })}
  ${p.consent === "needed" ? `<div class="alert info" style="margin-bottom:16px">${icon("info")}<div>${esc(p.full_name)} has not agreed to the current privacy notice yet. They are asked at their next sign-in, before they can start a session.</div></div>` : ""}
  <div class="tabs" role="tablist">
    <button data-t="ov">${icon("chart", "sm")}Overview</button><button data-t="ex">${icon("layers", "sm")}Program <span class="count">${active.length}</span></button>
    <button data-t="se">${icon("activity", "sm")}Sessions <span class="count">${d.sessions.length}</span></button><button data-t="bl">${icon("target", "sm")}Baselines <span class="count${(d.baselines || []).some((b) => b.update) ? " hot" : ""}">${(d.baselines || []).length}</span></button></div>
  <section id="t-ov"></section><section id="t-ex" class="hide"></section><section id="t-se" class="hide"></section><section id="t-bl" class="hide"></section>`;
  const show = (t) => {
    app.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("active", x.dataset.t === t));
    ["ov", "ex", "se", "bl"].forEach((k) => $("#t-" + k).classList.toggle("hide", k !== t));
  };
  app.querySelectorAll(".tabs button").forEach((b) => (b.onclick = () => show(b.dataset.t)));
  show(tab);
  $("#pdf").onclick = async () => window.open(URL.createObjectURL(await api(`/api/patients/${pid}/report.pdf`)), "_blank");
  $("#reset").onclick = async () => {
    if (!confirm("Create a new temporary password for this patient? Their current password stops working.")) return;
    const r = await api(`/api/patients/${pid}/reset_password`, { method: "POST" });
    modal(`<h2>New temporary password</h2><p class="muted">Give it to ${esc(p.full_name)}; they choose their own password at the next sign-in.</p><p class="mt"><span class="code" style="font-size:16px">${esc(r.temporary_password)}</span></p><div class="row" style="justify-content:flex-end;margin-top:16px"><button class="btn" data-close>Done</button></div>`);
  };
  $("#prescribe").onclick = () => prescribeDrawer(pid, exs);
  renderOverview($("#t-ov"), prog, d);
  renderAssignments($("#t-ex"), pid, d.assignments);
  renderSessions($("#t-se"), d.sessions);
  $("#t-bl").innerHTML = baselineCard(d, prog);
  app.querySelectorAll("[data-blgo]").forEach((b) => (b.onclick = () => show("bl")));
  app.querySelectorAll("[data-blupd]").forEach((b) => (b.onclick = async () => {
    const bl = d.baselines.find((x) => x.id === +b.dataset.blupd);
    let pv;
    try { pv = await api(`/api/patients/${pid}/baselines/${bl.id}/update`); } catch (e) { toast(e.message, 4000); return; }
    const ok = await askConfirm({ title: "Update the baseline?", ic: "target", yes: "Yes, update", no: "Cancel", danger: false,
      text: `${bl.name}: the new baseline uses ${pv.reps} repetitions from the last ${pv.sessions.length} sessions, leaving out outliers, half repetitions and repetitions you marked incorrect. Its range is ${Math.round(pv.count_rom)}°, replacing ${Math.round(pv.old_count_rom)}°.` });
    if (!ok) return;
    try { const r = await api(`/api/patients/${pid}/baselines/${bl.id}/update`, { method: "POST" }); toast(`Baseline updated (${r.reps} repetitions)`); patientView(pid, "bl"); }
    catch (e) { toast(e.message, 4000); }
  }));
  app.querySelectorAll("[data-blnot]").forEach((b) => (b.onclick = async () => {
    try { await api(`/api/patients/${pid}/baselines/${b.dataset.blnot}/dismiss`, { method: "POST" }); toast("Suggestion hidden - it comes back if the next sessions are again clearly beyond the baseline"); patientView(pid, "bl"); }
    catch (e) { toast(e.message, 4000); }
  }));
  app.querySelectorAll("[data-blclear]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Clear this personal baseline? Later sessions will be scored against the general references only.")) return;
    try { await api(`/api/patients/${pid}/baseline/${b.dataset.blclear}`, { method: "DELETE" }); toast("Baseline cleared"); patientView(pid, "bl"); }
    catch (e) { toast(e.message, 4000); }
  }));
}

function renderOverview(el, prog, d) {
  const wk = prog.weeks.filter((w) => w.planned);
  const last = wk.length ? wk[wk.length - 1].adherence : null;
  const recent = d.sessions.slice(0, 5).map((x) => x.mean_score).filter((v) => v != null);
  const avg = recent.length ? Math.round(recent.reduce((a, b) => a + b, 0) / recent.length) : null;
  const ups = (d.baselines || []).filter((b) => b.update);
  el.innerHTML = `
  ${ups.length ? `<div class="alert info" style="margin-bottom:16px">${icon("trend-up")}<div class="grow"><b>Range of motion has grown beyond the baseline</b> – ${ups.map((b) => `${esc(b.name)} +${Math.round(b.update.gain)}°`).join(", ")}. Updating the baseline keeps the score judging against what the patient can do now.</div><button class="btn small" data-blgo>Review</button></div>` : ""}
  <div class="kpis">
    ${kpi("Sessions", prog.total_sessions, { ic: "activity", foot: d.sessions[0] ? `last ${fmtDate(d.sessions[0].started)}` : "none yet" })}
    ${kpi("Adherence this week", last == null ? "–" : `${last}<small>%</small>`, { ic: "calendar", foot: "of planned sessions" })}
    ${kpi("Recent score", avg == null ? "–" : avg, { ic: "target", foot: avg == null ? "" : `${bandText[scoreBand(avg)]} · last ${recent.length} sessions` })}
    ${kpi("Active exercises", d.assignments.filter((a) => a.active).length, { ic: "layers", foot: `${(d.baselines || []).length} personal baseline${(d.baselines || []).length === 1 ? "" : "s"}` })}
  </div>
  <section class="panel mt"><div class="panel-head"><h2>Session score over time</h2><span class="hint">0–100 per session</span></div><div class="panel-body">
    ${lineChart(prog.exercises.map((e, i) => ({ name: e.name, color: COLORS[i % COLORS.length], points: e.series.map((p) => ({ x: new Date(p.date), y: p.score })) })), { ylabel: "score" })}</div></section>
  <div class="grid g2 mt">
    <section class="panel"><div class="panel-head"><h2>Progress by exercise</h2></div>
      ${prog.exercises.length ? `<div class="table-wrap"><table><thead><tr><th>Exercise</th><th class="r">Sessions</th><th>First 3</th><th>Last 3</th><th>Trend</th><th>Range of motion</th></tr></thead><tbody>
      ${prog.exercises.map((e) => `<tr><td><b>${esc(e.name)}</b></td><td class="r num">${e.sessions}</td><td>${scorePill(e.first_avg)}</td><td>${scorePill(e.last_avg)}</td>
        <td>${trendText(e.score_trend, e.score_trend_per_week)}</td><td>${e.baseline && e.rom_last_avg != null ? `<span class="num">${Math.round(e.rom_last_avg)}°</span> <span class="xs muted">(${e.rom_vs_baseline >= 0 ? "+" : ""}${Math.round(e.rom_vs_baseline)}° vs baseline)</span>` : trendText(e.rom_trend, e.rom_trend_per_week)}</td></tr>`).join("")}
      </tbody></table></div>` : empty("No sessions yet", "Progress appears after the first session.", { ic: "chart" })}</section>
    <section class="panel"><div class="panel-head"><h2>Adherence</h2><span class="hint">last 8 weeks</span></div><div class="panel-body">
      ${wk.length ? barChart(wk.map((w) => ({ label: w.week_start.slice(5), value: w.adherence, color: w.adherence >= 80 ? "#17b26a" : w.adherence >= 50 ? "#f79009" : "#f04438" })))
        : empty("No program yet", "Prescribe an exercise to start tracking adherence.", { ic: "calendar" })}
      <p class="xs muted">Sessions done as a percentage of the sessions prescribed per week.</p></div></section>
  </div>`;
}

function baselineCard(d, prog) {
  const bl = d.baselines || [];
  const rom = Object.fromEntries(prog.exercises.map((e) => [e.exercise, e]));
  return `<section class="panel"><div class="panel-head"><h2>Personal baselines</h2><span class="hint">Set from a supervised session · Sessions tab</span></div>
    ${bl.length ? `<div class="table-wrap"><table><thead><tr><th>Exercise</th><th>Since</th><th class="r">Repetitions</th><th>Baseline range</th><th>Recent range</th><th></th></tr></thead><tbody>
    ${bl.map((b) => { const e = rom[b.exercise] || {}; return `<tr><td><b>${esc(b.name)}</b>${b.side ? ` <span class="muted">(${sideText(b.side)})</span>` : ""}
      ${b.personalises_form ? "" : '<div class="xs" style="color:var(--warn);margin-top:3px">Set before the form-check update - set it again from a recent session.</div>'}
      ${b.updated_from && b.updated_from.count_rom != null ? `<div class="xs muted" style="margin-top:3px">Updated from ${Math.round(b.updated_from.count_rom)}° (${fmtDate(b.updated_from.created)}) using ${(b.session_ids || []).length} sessions</div>` : ""}</td>
      <td class="muted">${fmtDate(b.created)}</td><td class="r num">${b.reps}</td><td class="num">${b.count_rom == null ? "–" : Math.round(b.count_rom) + "°"}</td>
      <td>${e.rom_last_avg == null ? "–" : `<span class="num">${Math.round(e.rom_last_avg)}°</span> <span class="xs ${e.rom_vs_baseline >= 0 ? "" : "muted"}" style="${e.rom_vs_baseline >= 0 ? "color:var(--good)" : ""}">(${e.rom_vs_baseline >= 0 ? "+" : ""}${Math.round(e.rom_vs_baseline)}°)</span>`}</td>
      <td class="r"><div class="row" style="justify-content:flex-end">${b.session_id ? `<a class="btn small secondary" href="#/session/${b.session_id}">Source session</a>` : ""}<button class="btn small danger-outline" data-blclear="${esc(b.exercise)}">Clear</button></div></td></tr>
      ${b.update ? `<tr class="bl-up"><td colspan="6"><div class="alert info">${icon("trend-up")}<div class="grow"><b>Update suggested.</b> The last ${b.update.sessions.length} sessions all moved clearly more than the baseline: about ${Math.round(b.update.recent_rom)}° against ${Math.round(b.update.count_rom)}° (+${Math.round(b.update.gain)}°).
        <div class="xs" style="margin-top:4px">Sessions: ${b.update.sessions.map((id, i) => `<a href="#/session/${id}">${i + 1}</a>`).join(" · ")}</div></div>
        <div class="row" style="gap:.5rem;flex-shrink:0"><button class="btn small secondary" data-blnot="${b.id}">Not now</button><button class="btn small" data-blupd="${b.id}">Update baseline</button></div></div></td></tr>` : ""}`; }).join("")}
    </tbody></table></div>` : empty("No personal baseline", "Open a supervised session and approve its repetitions to judge this patient against their own movement.", { ic: "target" })}
    <div class="panel-foot xs muted">With a baseline, an accepted smaller range of motion is no longer reported as a mistake; posture errors still are. When the patient's last 3 sessions all move clearly more than the baseline (at least 30 % and 8° more), an update is suggested here; nothing changes until you accept it.</div></section>`;
}

const trendText = (label, v) => {
  const c = label === "improving" ? "good" : label === "getting worse" ? "bad" : "";
  const ic = label === "improving" ? icon("trend-up", "sm") : label === "getting worse" ? icon("trend-down", "sm") : "";
  return `<span class="badge ${c}">${ic}${esc(label)}</span>${v != null ? ` <span class="xs muted num">${v > 0 ? "+" : ""}${v}/wk</span>` : ""}`;
};

function renderAssignments(el, pid, asg) {
  el.innerHTML = `<section class="panel"><div class="panel-head"><h2>Exercise program</h2><button class="btn small" id="prescribe2">${icon("plus", "sm")}Prescribe exercise</button></div>
    ${asg.length ? `<div class="table-wrap"><table><thead><tr><th>Exercise</th><th>Side</th><th>Dose</th><th>Per week</th><th>Notes</th><th>Status</th><th></th></tr></thead><tbody>
    ${asg.map((a) => `<tr><td><b>${esc(a.name)}</b>${a.custom ? ' <span class="badge accent">custom</span>' : ""}</td><td>${sideText(a.side) || '<span class="subtle">both</span>'}</td>
      <td class="num">${a.sets} × ${a.reps}</td><td class="num">${a.per_week}×</td><td class="small muted" style="max-width:260px">${esc(a.notes) || "–"}</td>
      <td>${a.active ? '<span class="badge good"><span class="dot good"></span>Active</span>' : '<span class="badge">Stopped</span>'}</td>
      <td class="r"><div class="row" style="justify-content:flex-end;flex-wrap:nowrap"><button class="btn small ghost" data-edasg="${a.id}" title="Change the dose, side or notes" aria-label="Edit ${esc(a.name)}">${icon("edit", "sm")}Edit</button><button class="btn small secondary" data-tog="${a.id}" data-act="${a.active}">${a.active ? "Stop" : "Restart"}</button>
        <button class="btn small ghost" data-rmasg="${a.id}" data-name="${esc(a.name)}" title="Remove from the program" aria-label="Remove ${esc(a.name)} from the program">${icon("trash", "sm")}</button></div></td></tr>`).join("")}
    </tbody></table></div>` : empty("Nothing prescribed yet", "Build this patient's program from the exercise library or your own recorded exercises.", { ic: "layers", action: '<button class="btn" id="prescribe3">Prescribe exercise</button>' })}</section>`;
  ["#prescribe2", "#prescribe3"].forEach((id) => { const b = $(id, el); if (b) b.onclick = () => $("#prescribe").click(); });
  el.querySelectorAll("[data-rmasg]").forEach((b) => (b.onclick = async () => {
    const ok = await askConfirm({ title: `Remove ${b.dataset.name}?`, text: "It disappears from the patient's program. Sessions already done stay in their history. To pause it instead, use Stop.", yes: "Remove" });
    if (!ok) return;
    try { await api(`/api/assignments/${b.dataset.rmasg}`, { method: "DELETE" }); toast("Removed from the program"); patientView(pid, "ex"); }
    catch (e) { toast(e.message, 5000); }
  }));
  el.querySelectorAll("[data-edasg]").forEach((b) => (b.onclick = () => editAssignment(pid, asg.find((a) => a.id === +b.dataset.edasg))));
  el.querySelectorAll("[data-tog]").forEach((b) => (b.onclick = async () => {
    try { await api(`/api/assignments/${b.dataset.tog}`, { method: "PATCH", body: { active: b.dataset.act !== "true" } }); }
    catch (e) { toast(e.message, 5000); return; }
    patientView(pid, "ex");
  }));
}

// Change a prescription after a few sessions: dose, sessions per week, side, notes. Sessions already done keep theirs.
function editAssignment(pid, a) {
  const sided = a.side === "l" || a.side === "r";
  const dr = drawer(`Edit: ${esc(a.name)}`, `<form id="ef">
      ${sided ? `<label>Side</label><div class="seg" id="eside"><button type="button" data-s="r" class="${a.side === "r" ? "on" : ""}">Right</button><button type="button" data-s="l" class="${a.side === "l" ? "on" : ""}">Left</button></div><input type="hidden" name="side" value="${a.side}">` : ""}
      <div class="form-grid"><div><label>Sets</label><input name="sets" type="number" min="1" max="10" value="${a.sets}"></div><div><label>Repetitions per set</label><input name="reps" type="number" min="1" max="50" value="${a.reps}"></div>
        <div><label>Sessions per week</label><input name="per_week" type="number" min="1" max="14" value="${a.per_week}"></div></div>
      <label>Notes for the patient</label><textarea name="notes" rows="3" maxlength="1000">${esc(a.notes || "")}</textarea>
      <p class="xs muted">The patient sees the change from their next session. Sessions already done keep the dose they were done with.</p>
    </form>`, `<button class="btn secondary" data-close>Cancel</button><button class="btn" id="esave">${icon("check", "sm")}Save changes</button>`);
  const el = dr.el;
  el.querySelectorAll("[data-s]").forEach((b) => (b.onclick = () => { el.querySelectorAll("[data-s]").forEach((x) => x.classList.toggle("on", x === b)); el.querySelector('[name="side"]').value = b.dataset.s; }));
  $("#esave", el).onclick = async () => {
    const fd = Object.fromEntries(new FormData($("#ef", el)));
    ["sets", "reps", "per_week"].forEach((k) => (fd[k] = +fd[k]));
    if (!sided) delete fd.side;
    try { await api(`/api/assignments/${a.id}`, { method: "PATCH", body: fd }); dr.close(); toast("Prescription updated"); patientView(pid, "ex"); }
    catch (e) { toast(e.message, 5000); }
  };
}

function prescribeDrawer(pid, exs) {
  const opts = exs.filter((e) => !e.custom || e.status === "published");
  const dr = drawer("Prescribe an exercise", `<form id="af">
      <label>Exercise</label><select name="exercise" id="exsel">
        <optgroup label="Built-in">${opts.filter((e) => !e.custom).map((e) => `<option value="${e.key}">${esc(e.name)}</option>`).join("")}</optgroup>
        ${opts.some((e) => e.custom) ? `<optgroup label="Your exercises">${opts.filter((e) => e.custom).map((e) => `<option value="${e.key}">${esc(e.name)}</option>`).join("")}</optgroup>` : ""}</select>
      <div id="exprev" class="mt"></div>
      <div id="sidebox"><label>Side</label><div class="seg" id="sideseg"><button type="button" data-s="r" class="on">Right</button><button type="button" data-s="l">Left</button></div><input type="hidden" name="side" value="r"></div>
      <div class="form-grid"><div><label>Sets</label><input name="sets" type="number" min="1" max="10" value="2"></div><div><label>Repetitions per set</label><input name="reps" type="number" min="1" max="50" value="10"></div>
        <div><label>Sessions per week</label><input name="per_week" type="number" min="1" max="14" value="5"></div></div>
      <label>Notes for the patient</label><textarea name="notes" rows="3" placeholder="e.g. Stop if you feel sharp pain."></textarea>
    </form>`, `<button class="btn secondary" data-close>Cancel</button><button class="btn" id="save">${icon("check", "sm")}Add to program</button>`);
  const el = dr.el, exsel = $("#exsel", el);
  const upd = () => {
    const e = exs.find((x) => x.key === exsel.value);
    $("#sidebox", el).classList.toggle("hide", !e.sided);
    $("#exprev", el).innerHTML = `<div class="ex-card"><div class="ex-media" id="pm">${e.demo ? `<video src="${e.demo}" autoplay muted loop playsinline></video>` : ""}</div>
      <div class="ex-body"><div class="row spread"><h3>${esc(e.name)}</h3>${e.custom ? '<span class="badge accent">your exercise</span>' : '<span class="badge">built-in</span>'}</div><p>${esc(e.instructions)}</p>
      <div class="ex-meta"><span class="badge">${icon("camera", "sm")}${esc(e.view)}</span>${e.sided ? '<span class="badge">one side</span>' : ""}</div></div></div>`;
    if (e.custom) figure($("#pm", el), e.demo_figure, { height: 220 });
  };
  exsel.onchange = upd; upd();
  el.querySelectorAll("[data-s]").forEach((b) => (b.onclick = () => { el.querySelectorAll("[data-s]").forEach((x) => x.classList.toggle("on", x === b)); el.querySelector('[name="side"]').value = b.dataset.s; }));
  $("#save", el).onclick = async () => {
    const fd = Object.fromEntries(new FormData($("#af", el)));
    ["sets", "reps", "per_week"].forEach((k) => (fd[k] = +fd[k]));
    try { await api(`/api/patients/${pid}/assignments`, { method: "POST", body: fd }); dr.close(); toast("Exercise added to the program"); patientView(pid, "ex"); }
    catch (e) { toast(e.message, 4000); }
  };
}

function renderSessions(el, ss) {
  el.innerHTML = `<section class="panel"><div class="panel-head"><h2>Sessions</h2><span class="hint">${ss.length} recorded</span></div>
    ${ss.length ? `<div class="table-wrap"><table><thead><tr><th>Date</th><th>Exercise</th><th class="r">Repetitions</th><th>Score</th><th class="r">Consistency</th><th>Weakest</th><th>Camera</th></tr></thead><tbody>
    ${ss.map((x) => `<tr class="click" data-id="${x.id}"><td>${fmtDate(x.started)}</td><td><b>${esc(x.name)}</b>${x.side ? ` <span class="muted">(${sideText(x.side)})</span>` : ""}</td><td class="r num">${x.reps} / ${x.target_reps}</td><td>${scorePill(x.mean_score)}</td>
      <td class="r num">${x.consistency == null ? "–" : Math.round(x.consistency)}</td><td>${esc(FACTOR[x.weakest] || "–")}</td><td class="muted">${esc(x.camera_view || "–")}${x.source === "video" ? " · video" : ""}</td></tr>`).join("")}
    </tbody></table></div>` : empty("No sessions yet", "The patient's sessions appear here.", { ic: "activity" })}</section>`;
  el.querySelectorAll("tr[data-id]").forEach((tr) => (tr.onclick = () => (location.hash = "#/session/" + tr.dataset.id)));
}

// ------------------------------------------------------------------ session
// patients may delete their own session for 24 h (to redo it); doctors any session of their patients (server checks)
const canDelete = (x) => state.user.role === "doctor" || Date.now() - Date.parse(x.ended || x.started) < 24 * 3600e3;

async function deleteSession(x, after) {
  const doc = state.user.role === "doctor";
  const ok = await askConfirm({ title: "Delete this session?", text: `${x.reps} repetition${x.reps === 1 ? "" : "s"} of ${x.name} from ${fmtDate(x.started)} will be removed from ${doc ? "the patient's" : "your"} history and progress at once, and erased for good after a year. This cannot be undone.`, yes: "Delete session" });
  if (!ok) return false;
  try { await api(`/api/sessions/${x.id}`, { method: "DELETE" }); toast("Session deleted"); after(); return true; }
  catch (e) { toast(e.message, 6000); return false; }
}

async function sessionView(sid) {
  const x = await api(`/api/sessions/${sid}`);
  const d = x.data || {};
  const reps = d.reps || [];
  const isDoc = state.user.role === "doctor";
  const f = d.summary?.factors || {};
  const traceKeys = Object.keys(d.trace || {});
  const crumbs = isDoc ? [["Patients", "#/patients"], ["Patient", `#/patient/${x.patient_id}`], ["Session"]] : [["My progress", "#/progress"], ["Session"]];
  app.innerHTML = `
  ${pageHead({ crumbs, title: `${esc(x.name)}${x.side ? ` <span class="muted" style="font-weight:500">(${sideText(x.side)})</span>` : ""}`,
    sub: `${fmtDate(x.started)} · ${d.duration_s ? Math.round(d.duration_s) + " s" : ""} · camera ${esc(x.camera_view || "–")}${x.source === "video" ? " · from a video" : ""}`,
    actions: `${canDelete(x) ? `<button class="btn danger-outline" id="delSession">${icon("trash", "sm")}Delete session</button>` : ""}<button class="btn secondary" id="backBtn">${icon("chevron-left", "sm")}Back</button>` })}
  <div class="kpis">
    ${kpi("Repetitions", `${x.reps}<small> / ${x.target_reps}</small>`, { ic: "activity", foot: x.reps >= x.target_reps ? "target reached" : `${x.target_reps - x.reps} short of the target` })}
    ${kpi("Average score", `<span style="color:${scoreColor(x.mean_score ?? 0)}">${x.mean_score == null ? "–" : Math.round(x.mean_score)}</span>`, { ic: "target", foot: bandText[scoreBand(x.mean_score)] })}
    ${kpi("Consistency", x.consistency == null ? "–" : Math.round(x.consistency), { ic: "sliders", foot: "how alike the repetitions were" })}
    ${kpi("Weakest factor", esc(FACTOR[x.weakest] || "–"), { ic: "flag", foot: "focus for next time" })}
  </div>
  <div class="grid g2 mt">
    <section class="panel"><div class="panel-head"><h2>Score per repetition</h2></div><div class="panel-body">${barChart(reps.map((r) => ({ label: String(r.n), value: r.score, color: scoreColor(r.score) })))}</div></section>
    <section class="panel"><div class="panel-head"><h2>Score breakdown</h2></div><div class="panel-body">
      <table>${Object.entries(f).filter(([, v]) => v != null).map(([k, v]) => `<tr><td style="padding-left:0">${FACTOR[k] || k}</td><td style="width:50%"><div class="progress"><span style="width:${v}%;background:${scoreColor(v)}"></span></div></td><td class="r num" style="padding-right:0">${Math.round(v)}</td></tr>`).join("")}</table>
      <p class="xs muted mt-s">The score is the form check; the other rows are shown for information.</p></div></section>
  </div>
  ${traceKeys.length ? `<section class="panel mt"><div class="panel-head"><h2>Joint angles during the session</h2><span class="hint">degrees over seconds</span></div><div class="panel-body">
    ${lineChart(traceKeys.map((k, i) => ({ name: k.replace(/_/g, " "), color: COLORS[i % COLORS.length], points: d.trace[k].map((v, j) => ({ x: j / d.trace_rate, y: v })) })), { ymin: 0, ymax: 180, ylabel: "degrees", dates: false, height: 240 })}</div></section>` : ""}
  <section class="panel mt"><div class="panel-head"><h2>Repetitions and feedback</h2>${isDoc && x.custom ? '<span class="hint">Your judgements train this exercise\'s form check</span>' : ""}</div>
    <div class="table-wrap"><table><thead><tr><th>#</th><th>Score</th><th class="r">Duration</th><th>Range of motion</th><th>Feedback given</th>${isDoc && x.custom ? "<th>Your judgement</th>" : ""}</tr></thead><tbody>
    ${reps.map((r) => `<tr><td class="num muted">${r.n}</td><td>${scorePill(r.score)}</td><td class="r num">${r.duration.toFixed(1)} s</td>
      <td class="small">${Object.entries(r.rom || {}).filter(([k]) => (r.ref_rom || {})[k] > 15).map(([k, v]) => `${k.replace(/_/g, " ")} <span class="num">${Math.round(v)}°</span> <span class="subtle">(${x.custom ? "demo" : "ref"} ${Math.round(r.ref_rom[k])}°)</span>`).join("<br>")}</td>
      <td class="small" style="max-width:360px">${r.feedback.map((m) => esc(m.text)).join("<br>")}</td>${isDoc && x.custom ? `<td><div class="seg">${[[1, "Correct"], [0, "Incorrect"]].map(([v, t]) => `<button class="${(x.labels || {})[r.n] === v ? "on" : ""}" data-lab="${r.n}" data-v="${v}">${t}</button>`).join("")}</div></td>` : ""}</tr>`).join("")}
    </tbody></table></div></section>
  ${isDoc && reps.length ? `<section class="panel mt" id="blbox"><div class="panel-head"><h2>Use as personal baseline</h2><span class="hint">replaces an earlier baseline for this exercise</span></div><div class="panel-body">
    <p class="small" style="margin-top:0">If you supervised this session and the movement is what you want from this patient, approve its repetitions. Later sessions of ${esc(x.name.toLowerCase())}${x.side ? ` (${sideText(x.side)})` : ""} are then judged against the patient's own movement: a smaller range you accept is no longer reported as a mistake, posture errors still are, and the counter adapts to their range.</p>
    <div class="row mt" id="blreps" style="gap:.5rem 1.1rem">${reps.map((r) => `<label class="check"><input type="checkbox" value="${r.n}" checked> #${r.n} ${scorePill(r.score)}</label>`).join("")}</div></div>
    <div class="panel-foot row spread"><span class="small muted" id="blnote"></span><button class="btn" id="bl">${icon("check", "sm")}Use ticked repetitions as baseline</button></div></section>` : ""}`;
  $("#backBtn").onclick = () => history.back();
  const del = $("#delSession");
  if (del) del.onclick = () => deleteSession(x, () => { location.hash = isDoc ? `#/patient/${x.patient_id}` : "#/progress"; });
  app.querySelectorAll("[data-lab]").forEach((b) => (b.onclick = async () => {
    const cur = (x.labels || {})[b.dataset.lab];
    const v = cur === +b.dataset.v ? null : +b.dataset.v;           // clicking the active one clears it
    const r = await api(`/api/sessions/${sid}/labels`, { method: "PUT", body: { labels: { [b.dataset.lab]: v } } });
    x.labels = r.labels;
    app.querySelectorAll(`[data-lab="${b.dataset.lab}"]`).forEach((o) => o.classList.toggle("on", r.labels[o.dataset.lab] === +o.dataset.v));
  }));
  if (isDoc && reps.length) {
    const boxes = [...app.querySelectorAll("#blreps input")];
    const note = () => { const n = boxes.filter((b) => b.checked).length; $("#blnote").textContent = `${n} of ${boxes.length} repetitions approved${n < 5 ? " - at least 5 needed" : ""}`; $("#bl").disabled = n < 5; };
    boxes.forEach((b) => (b.onchange = note));
    api(`/api/patients/${x.patient_id}/baseline/${sid}/suggest`).then((r) => {   // untick outliers by default
      const keep = new Set(r.reps);
      boxes.forEach((b) => (b.checked = keep.has(+b.value)));
      note();
    }).catch(note);
    $("#bl").onclick = async () => {
      const chosen = boxes.filter((b) => b.checked).map((b) => +b.value);
      try { const r = await api(`/api/patients/${x.patient_id}/baseline/${sid}`, { method: "POST", body: { reps: chosen } }); toast(`Baseline saved (${r.reps} repetitions)`); }
      catch (e) { toast(e.message, 4000); }
    };
  }
}

// ------------------------------------------------------------------ exercise library
async function libraryView() {
  const exs = (state.exercises = await api("/api/exercises"));
  const isDoc = state.user.role === "doctor";
  const mine = isDoc ? await api("/api/custom_exercises") : [];
  const items = [
    ...mine.map((c) => ({ kind: c.mine ? "mine" : "shared", key: c.key, name: c.name, text: c.instructions, c })),
    ...exs.filter((e) => !e.custom).map((e) => ({ kind: "builtin", key: e.key, name: e.name, text: e.instructions, e })),
  ];
  let filter = "all", q = "";
  const n = (k) => items.filter((i) => i.kind === k).length;
  app.innerHTML = `
  ${pageHead({ title: "Exercise library", sub: "Built-in exercises with reference recordings, and exercises you recorded yourself.",
    actions: isDoc ? `<a class="btn" href="#/custom/new">${icon("record")}Create an exercise</a>` : "" })}
  <div class="row spread" style="margin-bottom:16px">
    <div class="tabs" style="margin:0;border:0">${[["all", "All", items.length], ["builtin", "Built-in", n("builtin")], ...(isDoc ? [["mine", "My exercises", n("mine")], ["shared", "Shared with me", n("shared")]] : [])]
      .map(([k, t, c]) => `<button data-f="${k}" class="${k === "all" ? "active" : ""}">${t} <span class="count">${c}</span></button>`).join("")}</div>
    <div class="search" style="width:min(280px,100%)">${icon("search")}<input id="q" placeholder="Search exercises" aria-label="Search exercises"></div></div>
  <div id="lib"></div>`;
  const card = (it) => {
    if (it.kind === "builtin") {
      const e = it.e;
      return `<article class="ex-card"><div class="ex-media">${e.demo ? `<video src="${e.demo}" autoplay muted loop playsinline></video>` : ""}<span class="tag badge">Built-in</span></div>
        <div class="ex-body"><h3>${esc(e.name)}</h3><p>${esc(e.instructions)}</p>
        <div class="ex-meta"><span class="badge">${icon("camera", "sm")}${esc(e.view)}</span>${e.sided ? '<span class="badge">left or right</span>' : ""}</div>
        <div class="ex-actions"><a class="btn secondary small" href="#/try/${e.key}">${icon("play", "sm")}Try it</a></div></div></article>`;
    }
    const c = it.c;
    return `<article class="ex-card"><div class="ex-media" ${c.built ? `data-fig="/api/custom_exercises/${c.id}/demo"` : ""}>${c.built ? "" : `<div class="small center" style="color:#aeb8c8">${icon("record", "lg")}<div>Not recorded yet</div></div>`}<span class="tag badge ${STATUS[c.status][1]}">${STATUS[c.status][0]}</span></div>
      <div class="ex-body"><h3>${esc(c.name)}</h3><p>${esc(c.instructions || "No instructions yet.")}</p>
      <div class="ex-meta"><span class="badge">${esc(REGION_TEXT[c.region])}</span>${c.sided ? '<span class="badge">one side</span>' : ""}${c.assignments ? `<span class="badge accent">prescribed ${c.assignments}×</span>` : ""}${c.mine ? "" : '<span class="badge info">shared</span>'}</div>
      <div class="ex-actions">${c.mine ? `<a class="btn small" href="#/custom/${c.id}">${icon("edit", "sm")}Open</a>` : ""}${c.built && c.status !== "archived" ? `<a class="btn secondary small" href="#/try/${c.key}">${icon("play", "sm")}Try it</a>` : ""}</div></div></article>`;
  };
  const draw = () => {
    const rows = items.filter((i) => (filter === "all" || i.kind === filter) && (!q || `${i.name} ${i.text}`.toLowerCase().includes(q)));
    $("#lib").innerHTML = rows.length ? `<div class="ex-grid">${rows.map(card).join("")}</div>`
      : (filter === "mine" && !q ? `<section class="panel">${empty("You have not recorded an exercise yet", "Perform an exercise in front of the webcam; your repetitions become the reference that counts and checks your patients.", { ic: "record", action: '<a class="btn" href="#/custom/new">Create an exercise</a>' })}</section>`
        : `<section class="panel">${empty("No exercises match", "Try another search or filter.", { ic: "search" })}</section>`);
    app.querySelectorAll("[data-fig]").forEach((el) => figure(el, el.dataset.fig, { height: 220 }));
  };
  draw();
  $("#q").oninput = (e) => { q = e.target.value.trim().toLowerCase(); draw(); };
  app.querySelectorAll("[data-f]").forEach((b) => (b.onclick = () => { filter = b.dataset.f; app.querySelectorAll("[data-f]").forEach((x) => x.classList.toggle("active", x === b)); draw(); }));
}

async function tryView(key) {
  if (!state.exercises.length) state.exercises = await api("/api/exercises");
  // no side for one-sided exercises: the server detects which side is moving (Milestone 7)
  await liveView(app, { exercise: key, side: null, target: 10 });
}

// ------------------------------------------------------------------ doctor-created exercises (Milestone 8)
function stepper(cur, done = []) {
  const steps = [["Details", "name, body part"], ["Record", "your repetitions"], ["Review", "repetitions found"], ["Build & check", "self-check"], ["Publish", "prescribe it"]];
  return `<ol class="stepper" style="list-style:none;padding:0">${steps.map(([t, s], i) => `<li class="step ${done.includes(i) ? "done" : ""} ${i === cur ? "current" : ""}"><span class="n">${done.includes(i) ? icon("check", "sm") : i + 1}</span><span><b>${t}</b><span>${s}</span></span></li>`).join("")}</ol>`;
}

async function customNewView() {
  app.innerHTML = `
  ${pageHead({ crumbs: [["Exercise library", "#/library"], ["New exercise"]], title: "Create an exercise", sub: "Describe it, then record yourself doing it. Your repetitions become the reference for your patients." })}
  ${stepper(0)}
  <form id="f" class="split">
    <section class="panel"><div class="panel-head"><h2>Exercise details</h2></div><div class="panel-body">
      <label style="margin-top:0">Name</label><input name="name" required minlength="2" maxlength="80" placeholder="e.g. Seated knee extension">
      <label>Instructions for the patient</label><textarea name="instructions" rows="3" maxlength="2000" placeholder="What to do, and what to watch out for"></textarea>
      <label>Which body part does it train?</label>
      <div class="choice">${Object.entries(REGION_TEXT).map(([k, t], i) => `<label><input type="radio" name="region" value="${k}" ${i === 1 ? "checked" : ""}><span><b>${t}</b><span class="d">${REGION_HELP[k]}</span></span></label>`).join("")}</div>
      <div class="help">Repetitions are counted from this body part, so arm movements during a leg exercise do not disturb the count.</div>
      <label>One side at a time?</label>
      <div class="choice"><label><input type="radio" name="sided" value="0" checked><span><b>No</b><span class="d">Both sides together, or the trunk</span></span></label>
        <label><input type="radio" name="sided" value="1"><span><b>Yes</b><span class="d">Left or right - the other side is mirrored</span></span></label></div>
      <div id="sidebox" class="hide"><label>Which side will you demonstrate with?</label><div class="seg" id="sideseg"><button type="button" data-s="r" class="on">Right</button><button type="button" data-s="l">Left</button></div><input type="hidden" name="side" value="r"></div>
      <label>Camera position (for you and your patients)</label>
      <div class="choice"><label><input type="radio" name="view" value="front" checked><span><b>Facing the camera</b><span class="d">Best for most exercises</span></span></label>
        <label><input type="radio" name="view" value="45°"><span><b>At about 45°</b><span class="d">When the movement is forwards</span></span></label></div>
      <div class="help">Side-on recordings measure joints less reliably from one camera.</div>
      <div id="err" class="error hide mt"></div></div>
      <div class="panel-foot row" style="justify-content:flex-end"><a class="btn secondary" href="#/library">Cancel</a><button class="btn">${icon("record", "sm")}Continue to recording</button></div></section>
    <aside class="panel"><div class="panel-head"><h2>How it works</h2></div><div class="panel-body">
      <ul class="checklist" style="margin:0">
        <li>${icon("record")}<span><b>Record</b> about 8 slow, correct repetitions with your webcam - or use a video file.</span></li>
        <li>${icon("eye")}<span><b>Review</b> the repetitions found and untick any slip.</span></li>
        <li>${icon("check-circle")}<span><b>Build</b> - your own recording is replayed through the live system as a check.</span></li>
        <li>${icon("users")}<span><b>Publish</b> and prescribe it like a built-in exercise.</span></li>
      </ul>
      <div class="divider"></div><p class="xs muted" style="margin:0">${icon("lock", "sm")} Only body landmarks are uploaded - never video.</p></div></aside>
  </form>`;
  const f = $("#f");
  f.querySelectorAll('[name="sided"]').forEach((r) => (r.onchange = () => $("#sidebox").classList.toggle("hide", f.sided.value !== "1")));
  f.querySelectorAll("[data-s]").forEach((b) => (b.onclick = () => { f.querySelectorAll("[data-s]").forEach((x) => x.classList.toggle("on", x === b)); f.side.value = b.dataset.s; }));
  f.onsubmit = async (e) => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(f));
    const body = { name: d.name, instructions: d.instructions, region: d.region, sided: d.sided === "1", side: d.sided === "1" ? d.side : null, view: d.view };
    try { const cx = await api("/api/custom_exercises", { method: "POST", body }); location.hash = `#/custom/${cx.id}/record/correct`; }
    catch (ex) { $("#err").textContent = ex.message; $("#err").classList.remove("hide"); }
  };
}

async function customRecordView(cid, kind) {
  const cx = await api(`/api/custom_exercises/${cid}`);
  recordView(app, { cx, kind, stepper: kind === "correct" ? stepper(1, [0]) : "", onDone: (r) => { toast(r.analysis.ok ? "Recording analysed" : "Recording analysed - please check it"); location.hash = `#/custom/${cid}`; } });
}

// ---- reviewing a recording: the counting signal with the repetitions found (shaded), synced to the doctor's video.
// The video exists only in this browser tab (record.js keeps it in memory); without it the graph still works.
const repTimes = (an) => {
  const x = an.trace || [], t = an.trace_t?.length === x.length ? an.trace_t : x.map((_, i) => i * 100);
  return { x, t, reps: an.reps.map((r) => ({ ...r, ts: r.t_start ?? t[r.start] ?? 0, te: r.t_end ?? t[Math.min(r.end, t.length - 1)] ?? 0 })) };
};
const mmss = (ms) => { const s = Math.max(0, ms / 1000); return `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, "0")}`; };

function traceChart(an, inc) {
  const { x, t, reps } = repTimes(an);
  if (!x.length) return "";
  const W = 720, H = 150, top = 18, bot = 22, T0 = t[0], T1 = t[t.length - 1] || 1;
  const lo = Math.min(...x), hi = Math.max(...x);
  const sx = (ms) => ((ms - T0) / (T1 - T0 || 1)) * W, sy = (v) => top + (1 - (v - lo) / (hi - lo || 1)) * (H - top - bot - 4);
  const step = (T1 - T0) > 60000 ? 10000 : 5000;
  const ticks = [];
  for (let m = Math.ceil(T0 / step) * step; m <= T1; m += step) if (sx(m) > 12 && sx(m) < W - 12) ticks.push(`<line x1="${sx(m)}" x2="${sx(m)}" y1="${H - bot}" y2="${H - bot + 4}" class="rv-axis"/><text x="${sx(m)}" y="${H - 6}" class="rv-tick">${m / 1000}s</text>`);
  // a line broken where the person was out of view (time gap), so nothing is drawn that was not measured
  const pts = [];
  x.forEach((v, i) => { if (i && t[i] - t[i - 1] > 400) pts.push(null); pts.push(`${sx(t[i]).toFixed(1)},${sy(v).toFixed(1)}`); });
  const lines = pts.join(" ").split(" null ").map((p) => `<polyline class="rv-line" points="${p.replace(/null ?/g, "")}"/>`).join("");
  const bands = reps.map((r) => `<g class="rv-rep ${inc.includes(r.i) ? "" : "off"} ${r.outlier ? "odd" : ""}" data-rep="${r.i}">
      <rect x="${sx(r.ts)}" y="0" width="${Math.max(3, sx(r.te) - sx(r.ts))}" height="${H - bot}" rx="4"/>
      <text x="${(sx(r.ts) + sx(r.te)) / 2}" y="12">${r.i + 1}</text></g>`).join("");
  return `<svg class="chart rv-chart" viewBox="0 0 ${W} ${H}" data-t0="${T0}" data-t1="${T1}" data-w="${W}" role="img"
      aria-label="Movement over time with the ${reps.length} repetitions found; click to play that moment">${bands}
    <line x1="0" x2="${W}" y1="${H - bot}" y2="${H - bot}" class="rv-axis"/>${ticks.join("")}${lines}
    <line class="rv-head hide" x1="0" x2="0" y1="0" y2="${H - bot}"/></svg>`;
}

function recordingCard(cx, r, idx) {
  const an = r.analysis || { reps: [], gates: [] };
  const inc = r.included || an.reps.filter((x) => !x.outlier).map((x) => x.i);
  const { reps } = repTimes(an);
  const title = r.kind === "mistake" ? `Typical mistake` : idx === 0 ? "Main recording" : "Extra camera view - not used";
  return `<section class="panel mt"><div class="panel-head"><div><h3 style="margin:0">${title}</h3>${r.kind === "mistake" ? `<div class="small muted">“${esc(r.text)}”</div>` : ""}</div>
    <div class="row">${an.ok ? '<span class="badge good">' + icon("check", "sm") + "Usable</span>" : '<span class="badge warn">' + icon("alert", "sm") + "Check</span>"}${idx === 0 && cx.status !== "draft" ? "" : `<button class="btn small ghost" data-delrec="${r.id}" data-main="${idx === 0 ? 1 : 0}" aria-label="Delete recording">${icon("trash", "sm")}</button>`}</div></div>
    <div class="panel-body rv" data-rid="${r.id}">
    <div class="row small" style="gap:1.2rem"><span><span class="muted">Found</span> <b class="num">${an.n_found}</b>${r.n_stated ? ` <span class="muted">of ${r.n_stated} stated</span>` : ""}${idx === 0 && cx.status !== "draft" ? "" : ` <button class="btn small ghost" data-count="${r.id}" data-n="${r.n_stated || an.n_found}" data-found="${an.n_found}">${icon("edit", "sm")}Change the number</button>`}</span><span><span class="muted">Length</span> <b class="num">${an.seconds || "?"} s</b></span>${an.main_text ? `<span><span class="muted">Counted on</span> <b>${esc(an.main_text.join(" + "))}</b></span>` : ""}</div>
    ${an.gates.map((g) => `<div class="alert ${g.ok ? "info" : "warn"} mt-s">${icon(g.ok ? "info" : "alert", "sm")}<span>${esc(g.text)}</span></div>`).join("")}
    <div class="rv-media mt hide"><video playsinline muted preload="auto"></video><span class="rv-now badge"></span></div>
    <div class="mt">${traceChart(an, inc)}</div>
    <div class="row rv-bar mt-s">
      <button class="btn small secondary rv-play" disabled>${icon("play", "sm")}<span>Play</span></button>
      <button class="btn small ghost rv-all" disabled>Play the repetitions</button>
      <div class="seg rv-speed" aria-label="Playback speed"><button data-v="0.5">0.5×</button><button data-v="1" class="on">1×</button><button data-v="2">2×</button></div>
      <span class="grow"></span>
      <span class="xs muted rv-src"></span>
      <label class="btn small ghost rv-open" style="margin:0">${icon("upload", "sm")}<span>Open the video</span><input type="file" accept="video/*" class="hide"></label>
      <a class="btn small ghost rv-save hide" download>${icon("download", "sm")}Save the video</a>
    </div>
    <div class="rv-reps mt-s">${reps.map((x) => `<div class="rv-chip ${x.outlier ? "odd" : ""}" data-rep="${x.i}">
        <label class="check small"><input type="checkbox" data-inc="${r.id}" value="${x.i}" ${inc.includes(x.i) ? "checked" : ""} aria-label="Use repetition ${x.i + 1} as a reference"></label>
        <button class="rv-go" data-rep="${x.i}" title="Play repetition ${x.i + 1}">${icon("play", "sm")}<b>#${x.i + 1}</b> <span class="muted num">${x.duration} s</span></button>
        ${x.outlier ? '<span class="badge bad">differs</span>' : ""}</div>`).join("")}</div>
    <p class="xs muted" style="margin-bottom:0">Click a shaded repetition (or its ▶) to watch it. Untick any repetition that should not be a reference, e.g. a slip. Changes apply when you rebuild.</p></div></section>`;
}

function wireReview(box, r) {
  const an = r.analysis;
  if (!an?.reps) return;
  const { reps } = repTimes(an);
  const svg = box.querySelector(".rv-chart"), head = box.querySelector(".rv-head"), media = box.querySelector(".rv-media");
  const v = media.querySelector("video"), now = box.querySelector(".rv-now");
  const play = box.querySelector(".rv-play"), all = box.querySelector(".rv-all"), src = box.querySelector(".rv-src"), save = box.querySelector(".rv-save");
  if (!svg) return;
  const T0 = +svg.dataset.t0, T1 = +svg.dataset.t1, W = +svg.dataset.w;
  let queue = [], stopAt = null, raf = 0;
  const setHead = (ms) => {
    const xx = Math.max(0, Math.min(W, ((ms - T0) / (T1 - T0 || 1)) * W));
    head.setAttribute("x1", xx); head.setAttribute("x2", xx); head.classList.remove("hide");
    const cur = reps.find((p) => ms >= p.ts && ms <= p.te);
    box.querySelectorAll("[data-rep]").forEach((el) => el.classList.toggle("cur", !!cur && +el.dataset.rep === cur.i));
    now.textContent = `${mmss(ms)}${cur ? ` · repetition ${cur.i + 1}` : ""}`;
  };
  const update = () => {
    const ms = v.currentTime * 1000;
    setHead(ms);
    if (stopAt != null && ms >= stopAt) {
      const next = queue.shift();
      if (next) { v.currentTime = next.ts / 1000; stopAt = next.te; }
      else { v.pause(); stopAt = null; }
    }
  };
  const tick = () => { update(); if (!v.paused) raf = requestAnimationFrame(tick); };
  v.addEventListener("timeupdate", update);       // also when animation frames are throttled (background tab)
  const hasVideo = () => !media.classList.contains("hide") && v.readyState >= 1;
  const seek = (ms) => { setHead(ms); if (hasVideo()) v.currentTime = Math.max(0, ms / 1000); };
  const playRange = (list) => {
    if (!list.length) return;
    const [first, ...rest] = list;
    seek(first.ts);
    if (!hasVideo()) return;
    queue = rest; stopAt = first.te;
    v.play();
  };
  const msAt = (ev) => { const b = svg.getBoundingClientRect(); return T0 + ((ev.clientX - b.left) / b.width) * (T1 - T0); };
  svg.style.cursor = "pointer";
  svg.addEventListener("click", (ev) => {
    const g = ev.target.closest(".rv-rep");
    if (g) playRange([reps[+g.dataset.rep]]);
    else { stopAt = null; queue = []; seek(msAt(ev)); }
  });
  box.querySelectorAll(".rv-go").forEach((b) => (b.onclick = () => playRange([reps[+b.dataset.rep]])));
  box.querySelectorAll("[data-inc]").forEach((c) => c.addEventListener("change", () => svg.querySelector(`.rv-rep[data-rep="${c.value}"]`)?.classList.toggle("off", !c.checked)));
  play.onclick = () => { if (v.paused) { stopAt = null; queue = []; v.play(); } else v.pause(); };
  all.onclick = () => playRange(reps.filter((p) => box.querySelector(`[data-inc][value="${p.i}"]`)?.checked));
  box.querySelectorAll(".rv-speed [data-v]").forEach((b) => (b.onclick = () => {
    v.playbackRate = +b.dataset.v;
    box.querySelectorAll(".rv-speed [data-v]").forEach((x) => x.classList.toggle("on", x === b));
  }));
  v.onplay = () => { play.querySelector("span").textContent = "Pause"; cancelAnimationFrame(raf); raf = requestAnimationFrame(tick); };
  v.onpause = () => { play.querySelector("span").textContent = "Play"; cancelAnimationFrame(raf); setHead(v.currentTime * 1000); };
  v.onseeked = () => { if (v.paused) setHead(v.currentTime * 1000); };

  const attach = (entry) => {
    v.src = entry.url;
    v.classList.toggle("mirror", !!entry.mirror);
    media.classList.remove("hide");
    play.disabled = all.disabled = false;
    // a camera recording made in the browser has no duration until it has been scanned once
    v.onloadedmetadata = () => { if (v.duration === Infinity) { v.currentTime = 1e9; v.ontimeupdate = () => { v.ontimeupdate = null; v.currentTime = 0; }; } };
    src.textContent = entry.saved ? "" : "Video kept only in this browser tab - never uploaded.";
    if (!entry.saved) { save.href = entry.url; save.download = `recording-${r.id}.${(entry.type || "").includes("mp4") ? "mp4" : "webm"}`; save.classList.remove("hide"); }
    box.querySelector(".rv-open span").textContent = "Open another video";
  };
  const known = localVideos.get(r.id);
  if (known) attach(known);
  else src.textContent = "No video in this tab (only landmarks are stored). Open the video file to watch the repetitions.";
  box.querySelector(".rv-open input").onchange = (e) => {
    const f = e.target.files[0];
    if (!f) return;
    const entry = { url: URL.createObjectURL(f), mirror: false, saved: true };
    localVideos.set(r.id, entry);
    attach(entry);
  };
}

const CHECK_LABELS = [["range", "How far they move"], ["trunk", "Upper-body posture (lean, level hips and shoulders)"],
  ["still", "Joints you kept still stay still"], ["tempo", "Pace (seconds per repetition)"], ["symmetry", "Both sides move evenly"],
  ["path", "The movement follows your demonstration"]];

async function customView(cid) {
  const cx = await api(`/api/custom_exercises/${cid}`);
  const rep = cx.report, recs = cx.recordings || [];
  const correct = recs.filter((r) => r.kind === "correct");
  const L = cx.learning || {};
  const done = [0, ...(correct.length ? [1, 2] : []), ...(rep?.count_ok ? [3] : []), ...(cx.status === "published" ? [4] : [])];
  const cur = !correct.length ? 1 : !rep ? 3 : cx.status === "draft" ? 4 : -1;
  const yes = (ok) => (ok ? `<span class="badge good">${icon("check", "sm")}ok</span>` : `<span class="badge warn">${icon("alert", "sm")}check</span>`);
  app.innerHTML = `
  ${pageHead({ crumbs: [["Exercise library", "#/library"], [cx.name]], title: `${esc(cx.name)} <span class="badge ${STATUS[cx.status][1]}" style="vertical-align:middle">${STATUS[cx.status][0]}</span>`,
    sub: `${esc(REGION_TEXT[cx.region])} · ${cx.sided ? `one side (demonstrated with the ${cx.side === "l" ? "left" : "right"})` : "both sides"} · camera ${esc(cx.view)}${cx.assignments ? ` · prescribed ${cx.assignments}×` : ""}`,
    actions: `${cx.built ? `<a class="btn secondary" href="#/try/${cx.key}">${icon("play", "sm")}Try it live</a>` : ""}
      ${cx.status === "draft" ? `<button class="btn" id="pub" ${cx.built ? "" : "disabled"}>${icon("upload", "sm")}Publish</button>` : ""}
      ${cx.status === "archived" ? `<button class="btn secondary" id="unarch">${icon("refresh", "sm")}Restore</button>` : ""}
      <button class="btn danger-outline" id="del">${icon("trash", "sm")}Delete exercise</button>` })}
  ${stepper(cur, done)}
  <div class="split">
    <div>
      <section class="panel"><div class="panel-head"><h2>Recordings</h2><div class="row">
        ${correct.length ? "" : `<a class="btn small" href="#/custom/${cid}/record/correct">${icon("record", "sm")}Record the exercise</a>`}
        ${correct.length ? `<a class="btn small secondary" href="#/custom/${cid}/record/mistake">${icon("flag", "sm")}Record a typical mistake</a>` : ""}</div></div>
        ${recs.length ? `<div class="panel-body small muted" style="padding-top:14px;padding-bottom:14px">A recorded mistake lets the system tell the patient your correction in your words. ${cx.status === "draft" ? "To record the exercise again, delete the main recording first." : "To record the exercise again, delete it (top right) and create it again - patients' past sessions stay in their history."}</div>`
          : empty("No recording yet", "Record yourself doing the exercise to build it.", { ic: "record", action: `<a class="btn" href="#/custom/${cid}/record/correct">Record the exercise</a>` })}</section>
      ${recs.map((r) => recordingCard(cx, r, correct.indexOf(r))).join("")}
    </div>
    <aside class="stack">
      <section class="panel"><div class="panel-head"><h2>Build &amp; check</h2><button class="btn small" id="build" ${correct.length ? "" : "disabled"}>${icon("refresh", "sm")}${cx.built ? "Rebuild" : "Build"}</button></div>
        ${rep ? `<div class="list">
          <div class="list-item"><div class="grow"><div class="title">Your recording counted</div><div class="meta">${rep.counted} of ${rep.stated} repetitions</div></div>${yes(rep.count_ok)}</div>
          <div class="list-item"><div class="grow"><div class="title">Your repetitions scored as good</div><div class="meta">${rep.own_good} of ${rep.counted} · average ${rep.own_mean_score ?? "–"}</div></div>${yes(rep.own_good >= Math.ceil(rep.counted * 0.7))}</div>
          ${(rep.mistakes || []).map((m) => `<div class="list-item"><div class="grow"><div class="title">Mistake recognised</div><div class="meta">“${esc(m.text)}” · ${m.flagged} of ${m.reps} flagged${m.with_text ? `, ${m.with_text} with your words` : ""}</div></div>${yes(m.flagged >= Math.ceil(m.reps * 0.6))}</div>`).join("")}
          <div class="list-item"><dl class="kv small" style="margin:0"><dt>Main movement</dt><dd>${esc((rep.joints?.main || []).join(" + "))}</dd><dt>Moving joints</dt><dd>${esc((rep.joints?.moving || []).join(", "))}</dd><dt>Should stay still</dt><dd>${esc((rep.joints?.still || []).join(", "))}</dd><dt>References</dt><dd>${rep.n_reps} repetitions</dd>${rep.learned ? "<dt>Form check</dt><dd>trained on your judgements</dd>" : ""}</dl></div>
        </div>` : `<div class="panel-body small muted">Builds the counter, the references and the form checks from your recordings, then replays your own recording through the live system as a check.</div>`}</section>
      ${cx.built ? `<section class="panel"><div class="panel-head"><h2>Demonstration</h2><span class="hint">what patients see</span></div><div class="ex-media" id="fig" style="border-radius:0 0 12px 12px"></div></section>` : ""}
      <section class="panel"><div class="panel-head"><h2>Settings</h2></div><div class="panel-body">
        <label style="margin-top:0">Form-check strictness</label><div class="seg" id="strict">${["lenient", "normal", "strict"].map((k) => `<button data-v="${k}" class="${cx.strictness === k ? "on" : ""}">${k[0].toUpperCase() + k.slice(1)}</button>`).join("")}</div>
        <label class="mt">What patients must do like you</label>
        <div class="help" style="margin-top:0">Untick what may differ, e.g. upper-body lean if patients can squat in their own style. Their repetitions are still counted.</div>
        <div class="mt-s" id="checks" style="display:grid;gap:6px">${CHECK_LABELS.map(([k, t]) => `<label class="check small"><input type="checkbox" value="${k}" ${(cx.checks_off || []).includes(k) ? "" : "checked"}> ${t}</label>`).join("")}</div>
        <label class="check mt"><input type="checkbox" id="shared" ${cx.shared ? "checked" : ""}> Share with the other doctors once published</label>
        <div class="divider"></div>
        <div class="row">${cx.status === "published" ? `<button class="btn small secondary" id="arch">${icon("archive", "sm")}Archive</button>` : ""}</div></div></section>
      <section class="panel"><div class="panel-head"><h2>Learning from your judgements</h2></div><div class="panel-body">
        <p class="small" style="margin-top:0">Subtle mistakes need examples. Mark patients' repetitions correct or incorrect in their sessions; with ${L.needed?.reps ?? 40} judged (${L.needed?.incorrect ?? 10} incorrect, ${L.needed?.patients ?? 2} patients) the form check is trained on them.</p>
        <div class="progress mt-s"><span style="width:${Math.min(100, Math.round(100 * (L.labelled || 0) / (L.needed?.reps || 40)))}%"></span></div>
        <div class="row spread xs muted mt-s"><span>${L.labelled ?? 0} judged · ${L.incorrect ?? 0} incorrect · ${L.patients ?? 0} patients</span><span>${L.trained ? "trained" : "not trained yet"}</span></div>
        <button class="btn small secondary mt" id="train" ${L.ready ? "" : "disabled"}>${icon("sparkle", "sm")}Train the form check</button></div></section>
    </aside>
  </div>`;
  if (cx.built) figure($("#fig"), `/api/custom_exercises/${cid}/demo`, { height: 220 });
  recs.forEach((r) => { const box = app.querySelector(`.rv[data-rid="${r.id}"]`); if (box) wireReview(box, r); });
  const reload = () => customView(cid);
  const act = (id, fn) => { const el = $(id); if (el) el.onclick = async () => { el.disabled = true; try { await fn(); } catch (e) { toast(e.message, 5000); } el.disabled = false; }; };
  act("#build", async () => { toast("Building and checking - this takes a few seconds…", 6000); await api(`/api/custom_exercises/${cid}/build`, { method: "POST" }); toast("Built and checked"); reload(); });
  act("#pub", async () => { await api(`/api/custom_exercises/${cid}/publish`, { method: "POST" }); toast("Published - you can now prescribe it"); reload(); });
  act("#arch", async () => {
    const ok = await askConfirm({ title: "Archive this exercise?", danger: false, ic: "archive", yes: "Archive",
      text: `Patients can no longer do it${cx.assignments ? `: it is paused in ${cx.assignments} patient program${cx.assignments > 1 ? "s" : ""}` : ""}. Restore it to resume it.` });
    if (!ok) return;
    await api(`/api/custom_exercises/${cid}/archive`, { method: "POST" }); toast("Archived"); reload();
  });
  act("#unarch", async () => {
    const r = await api(`/api/custom_exercises/${cid}/unarchive`, { method: "POST" });
    toast(r.status === "published" ? `Restored${r.assignments ? ` - back in ${r.assignments} patient program${r.assignments > 1 ? "s" : ""}` : ""}` : "Restored as a draft - record it again", 5000);
    reload();
  });
  act("#del", () => deleteExercise(cx));
  act("#train", async () => { const r = await api(`/api/custom_exercises/${cid}/train`, { method: "POST" }); toast(`Trained on ${r.reps} judged repetitions`); reload(); });
  app.querySelectorAll("#strict [data-v]").forEach((b) => (b.onclick = async () => {
    try { await api(`/api/custom_exercises/${cid}`, { method: "PATCH", body: { strictness: b.dataset.v } }); toast("Strictness saved"); reload(); } catch (ex) { toast(ex.message); }
  }));
  app.querySelectorAll("#checks input").forEach((c) => (c.onchange = async () => {
    const off = [...app.querySelectorAll("#checks input")].filter((x) => !x.checked).map((x) => x.value);
    try { await api(`/api/custom_exercises/${cid}`, { method: "PATCH", body: { checks_off: off } }); toast(cx.built ? "Saved - the form check was rebuilt" : "Saved"); reload(); }
    catch (ex) { toast(ex.message, 5000); c.checked = !c.checked; }
  }));
  $("#shared").onchange = async (e) => { await api(`/api/custom_exercises/${cid}`, { method: "PATCH", body: { shared: e.target.checked } }); toast("Saved"); };
  app.querySelectorAll("[data-count]").forEach((b) => (b.onclick = () => {
    const found = +b.dataset.found;
    const m = modal(`<h2 style="margin:0 0 6px">How many repetitions did you do?</h2>
      <p class="muted small" style="margin:0 0 12px">The recording is analysed again with this number: it decides which movement is counted. ${found ? `The analysis found ${found}.` : ""}</p>
      <input type="number" min="1" max="60" value="${b.dataset.n}" id="newn" style="max-width:120px">
      <div class="row" style="justify-content:flex-end;margin-top:18px"><button class="btn secondary" data-close>Cancel</button><button class="btn" id="saven">Analyse again</button></div>`);
    const inp = m.el.querySelector("#newn"); inp.focus(); inp.select();
    m.el.querySelector("#saven").onclick = async () => {
      const n = Math.round(+inp.value);
      if (!(n >= 1 && n <= 60)) { inp.focus(); return; }
      m.el.querySelector("#saven").disabled = true;
      try {
        const r = await api(`/api/custom_exercises/${cid}/recordings/${b.dataset.count}/count`, { method: "POST", body: { n_reps: n } });
        m.close(); toast(r.analysis.n_found === n ? `Found ${n} repetitions - build again to apply` : `Found ${r.analysis.n_found} of ${n} - check the repetitions`, 5000); reload();
      } catch (e) { m.close(); toast(e.message, 6000); }
    };
  }));
  app.querySelectorAll("[data-delrec]").forEach((b) => (b.onclick = async () => {
    const main = b.dataset.main === "1";
    const ok = await askConfirm({ title: "Delete this recording?", yes: "Delete recording", ic: "trash",
      text: main ? "The exercise will need to be recorded and built again before it can be used." : "" });
    if (!ok) return;
    try { await api(`/api/custom_exercises/${cid}/recordings/${b.dataset.delrec}`, { method: "DELETE" }); reload(); } catch (e) { toast(e.message, 5000); }
  }));
  app.querySelectorAll("[data-inc]").forEach((b) => (b.onchange = async () => {
    const rid = b.dataset.inc;
    const included = [...app.querySelectorAll(`[data-inc="${rid}"]`)].filter((x) => x.checked).map((x) => +x.value);
    await api(`/api/custom_exercises/${cid}/recordings/${rid}`, { method: "PATCH", body: { included } });
    toast("Saved - rebuild to apply");
  }));
}

// ------------------------------------------------------------------ patient
async function patientHome() {
  const [asg, ss] = await Promise.all([api("/api/my/assignments"), api("/api/my/sessions")]);
  state.exercises = await api("/api/exercises");
  const u = state.user;
  const todayDone = asg.filter((a) => a.done_today > 0).length;
  const planned = asg.reduce((s, a) => s + a.per_week, 0), doneWk = asg.reduce((s, a) => s + Math.min(a.done_this_week, a.per_week), 0);
  const last = ss[0];
  app.innerHTML = `
  ${pageHead({ title: `${greet()}, ${esc(firstName(u.full_name))}`, sub: asg.length ? `${today()} · ${todayDone} of ${asg.length} exercise${asg.length > 1 ? "s" : ""} done today` : today() })}
  ${u.must_change_pw ? `<div class="alert warn" style="margin-bottom:16px">${icon("key")}<div>You are using a temporary password. <a href="#/settings">Choose your own password</a>.</div></div>` : ""}
  <div class="split">
    <section class="panel"><div class="panel-head"><h2>Today's plan</h2><span class="hint">from your doctor</span></div>
      ${asg.length ? `<div class="list">${asg.map((a) => {
        const e = state.exercises.find((x) => x.key === a.exercise);
        return `<div class="list-item plan-item" style="align-items:stretch;gap:16px;padding:16px 20px">
          <div class="ex-media" style="width:150px;flex:none;border-radius:8px" ${e?.custom ? `data-fig="${esc(e.demo_figure)}" data-mirror="${e.sided && a.side && a.side !== e.side_rec ? 1 : 0}"` : ""}>${e?.demo ? `<video src="${e.demo}" autoplay muted loop playsinline></video>` : ""}</div>
          <div class="grow" style="display:flex;flex-direction:column;gap:4px">
            <div class="row spread"><span class="title" style="font-size:15px">${esc(a.name)}${a.side ? ` <span class="muted" style="font-weight:500">(${sideText(a.side)} side)</span>` : ""}</span>${a.done_today ? `<span class="badge good">${icon("check", "sm")}Done today</span>` : ""}</div>
            <div class="meta">${a.sets} sets × ${a.reps} repetitions · ${a.per_week}× per week · this week ${a.done_this_week} of ${a.per_week}</div>
            ${a.notes ? `<div class="small" style="color:var(--text-2)">${icon("info", "sm")} ${esc(a.notes)}</div>` : ""}
            <div class="row mt-s"><a class="btn ${a.done_today ? "secondary" : ""}" href="#/do/${a.id}">${icon("play", "sm")}${a.done_today ? "Do it again" : "Start exercise"}</a></div>
          </div></div>`;
      }).join("")}</div>` : empty("No exercises yet", "Your doctor has not prescribed any exercises yet.", { ic: "layers" })}</section>
    <aside class="stack">
      <section class="panel"><div class="panel-head"><h2>This week</h2></div><div class="panel-body row" style="gap:20px;flex-wrap:nowrap">
        ${ring(planned ? Math.round(100 * doneWk / planned) : 0, { label: `${doneWk}/${planned}`, sub: "sessions" })}
        <div class="small muted">${planned ? (doneWk >= planned ? "You have done everything planned this week - well done." : `${planned - doneWk} more session${planned - doneWk > 1 ? "s" : ""} planned this week.`) : "Nothing planned yet."}</div></div></section>
      <section class="panel"><div class="panel-head"><h2>Last session</h2>${last ? `<a class="btn ghost small" href="#/session/${last.id}">Details ${icon("chevron-right", "sm")}</a>` : ""}</div>
        ${last ? `<div class="panel-body row" style="gap:16px"><div class="kpi-value" style="margin:0;color:${scoreColor(last.mean_score ?? 0)}">${last.mean_score == null ? "–" : Math.round(last.mean_score)}</div>
          <div><b>${esc(last.name)}</b><div class="small muted">${fmtDate(last.started)} · ${last.reps} repetitions</div></div></div>` : `<div class="panel-body small muted">Your first session will show here.</div>`}</section>
    </aside>
  </div>
  <section class="panel mt"><div class="panel-head"><h2>Recent sessions</h2><a class="btn ghost small" href="#/progress">My progress ${icon("chevron-right", "sm")}</a></div>
    ${ss.length ? `<div class="table-wrap"><table><thead><tr><th>Date</th><th>Exercise</th><th class="r">Repetitions</th><th>Score</th></tr></thead><tbody>
    ${ss.slice(0, 8).map((x) => `<tr class="click" data-id="${x.id}"><td>${fmtDate(x.started)}</td><td><b>${esc(x.name)}</b></td><td class="r num">${x.reps} / ${x.target_reps}</td><td>${scorePill(x.mean_score)}</td></tr>`).join("")}
    </tbody></table></div>` : empty("No sessions yet", "Start one of today's exercises.", { ic: "activity" })}</section>`;
  app.querySelectorAll("tr[data-id]").forEach((tr) => (tr.onclick = () => (location.hash = "#/session/" + tr.dataset.id)));
  app.querySelectorAll("[data-fig]").forEach((el) => figure(el, el.dataset.fig, { mirror: el.dataset.mirror === "1", height: 200 }));
}

async function doView(aid) {
  const asg = await api("/api/my/assignments");
  const a = asg.find((x) => x.id === aid);
  if (!a) throw new Error("Exercise not found");
  await liveView(app, { assignment: a });
}

async function myProgressView() {
  const prog = await api(`/api/patients/${state.user.id}/progress`);
  const wk = prog.weeks.filter((w) => w.planned);
  app.innerHTML = `
  ${pageHead({ title: "My progress", sub: `${prog.total_sessions} session${prog.total_sessions === 1 ? "" : "s"} so far`, actions: `<button class="btn secondary" id="pdf">${icon("download", "sm")}Download report</button>` })}
  <section class="panel"><div class="panel-head"><h2>Session score over time</h2><span class="hint">0–100</span></div><div class="panel-body">
    ${lineChart(prog.exercises.map((e, i) => ({ name: e.name, color: COLORS[i % COLORS.length], points: e.series.map((p) => ({ x: new Date(p.date), y: p.score })) })), { ylabel: "score" })}</div></section>
  <div class="kpis mt">${prog.exercises.map((e) => kpi(esc(e.name), e.last_avg == null ? "–" : Math.round(e.last_avg), { ic: "activity", foot: `${trendText(e.score_trend, null)} <span>${e.sessions} sessions</span>` })).join("")}</div>
  ${wk.length ? `<section class="panel mt"><div class="panel-head"><h2>Sessions per week</h2><span class="hint">done of planned</span></div><div class="panel-body">
    ${barChart(wk.map((w) => ({ label: w.week_start.slice(5), value: w.adherence, color: w.adherence >= 80 ? "#17b26a" : w.adherence >= 50 ? "#f79009" : "#f04438" })))}</div></section>` : ""}`;
  $("#pdf").onclick = async () => window.open(URL.createObjectURL(await api(`/api/patients/${state.user.id}/report.pdf`)), "_blank");
}

// ------------------------------------------------------------------ account
async function settingsView() {
  const u = (state.user = await api("/api/me"));
  renderShell();
  const [sessions, activity] = await Promise.all([api("/api/me/sessions"), api("/api/me/activity")]);
  const mfaLocked = u.role !== "patient" && u.mfa_required;
  app.innerHTML = `
  ${pageHead({ title: "Settings", sub: "Your sign-in and security." })}
  ${u.requirement === "password_change_required" ? `<div class="alert warn" style="margin-bottom:16px">${icon("key")}<div><b>Choose your own password to continue.</b> You signed in with a temporary password.</div></div>` : ""}
  ${u.requirement === "mfa_setup_required" ? `<div class="alert warn" style="margin-bottom:16px">${icon("shield")}<div><b>Turn on two-factor sign-in to continue.</b> It is compulsory for doctors and administrators because these accounts can open patients' data.</div></div>` : ""}
  <div class="grid g2">
    <section class="panel"><div class="panel-head"><h2>Password</h2></div><form id="pw"><div class="panel-body">
      <label style="margin-top:0">Current password</label><input type="password" name="old_password" required autocomplete="current-password">
      <label>New password</label><input type="password" name="new_password" minlength="12" maxlength="128" required autocomplete="new-password">
      <div class="help">At least 12 characters. A short sentence is easy to remember and hard to guess; avoid common passwords and your username. Other devices are signed out when you change it.</div></div>
      <div class="panel-foot row" style="justify-content:flex-end"><button class="btn">Change password</button></div></form></section>
    <section class="panel"><div class="panel-head"><h2>Two-factor sign-in</h2>${u.mfa_enabled ? '<span class="badge good"><span class="dot good"></span>On</span>' : '<span class="badge warn">Off</span>'}</div><div class="panel-body">
      <p class="small" style="margin-top:0">Signing in then also needs a 6-digit code from an authenticator app (Google Authenticator, Microsoft Authenticator, …) on your phone. Each code works once.</p>
      <div id="mfabox">${u.mfa_enabled
        ? (mfaLocked ? `<p class="small muted">${icon("lock", "sm")} Compulsory for doctors and administrators. To move it to a new phone, set it up again below.</p><button class="btn secondary" id="mfaon">${icon("refresh", "sm")}Set up on a new phone</button>`
          : `<form id="mfaoff"><label>Password</label><input type="password" name="password" required autocomplete="current-password"><label>Current code</label><div class="row" style="flex-wrap:nowrap"><input name="code" inputmode="numeric" maxlength="6" required placeholder="6-digit code"><button class="btn secondary">Turn off</button></div></form>`)
        : `<button class="btn" id="mfaon">${icon("shield", "sm")}Set up two-factor sign-in</button>`}</div></div></section>
    <section class="panel"><div class="panel-head"><h2>Signed-in devices</h2>${sessions.length > 1 ? '<button class="btn small secondary" id="others">Sign out other devices</button>' : ""}</div>
      <div class="list">${sessions.map((x) => `<div class="list-item">${icon(x.current ? "check-circle" : "user")}<div class="grow"><div class="title">${esc(device(x.device))}${x.current ? ' <span class="badge good">this device</span>' : ""}</div><div class="meta">${esc(x.ip || "")} · signed in ${fmtDate(x.created)} · last active ${fmtDate(x.last_seen)}</div></div></div>`).join("")}</div></section>
    <section class="panel"><div class="panel-head"><h2>Recent security activity</h2><span class="hint">tell your doctor or admin about anything you don't recognise</span></div>
      ${activity.length ? `<div class="table-wrap"><table><tbody>${activity.slice(0, 10).map((e) => `<tr><td class="muted" style="white-space:nowrap">${fmtDate(e.at)}</td><td>${/failed|locked|expired/.test(e.event) ? '<span class="dot bad"></span> ' : ""}${esc(eventText(e.event))}</td><td class="small muted">${esc(e.ip || "")} · ${esc(device(e.device))}</td></tr>`).join("")}</tbody></table></div>` : empty("No activity yet", "", { ic: "shield" })}</section>
    <section class="panel"><div class="panel-head"><h2>Profile</h2></div><div class="panel-body"><div class="row" style="gap:14px">${avatar(u.full_name, "lg")}<div><b>${esc(u.full_name)}</b><div class="small muted">@${esc(u.username)} · ${ROLE[u.role]}</div></div></div></div></section>
  </div>`;
  $("#pw").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const r = await api("/api/me/password", { method: "POST", body: Object.fromEntries(new FormData(e.target)) });
      toast(r.other_sessions_signed_out ? `Password changed - ${r.other_sessions_signed_out} other device(s) signed out` : "Password changed");
      state.user = await api("/api/me"); location.hash = requirementPage(state.user.requirement);
      if (location.hash === "#/settings") settingsView();
    } catch (ex) { toast(ex.message, 5000); }
  };
  if ($("#others")) $("#others").onclick = async () => { const r = await api("/api/me/sessions/revoke_others", { method: "POST" }); toast(`${r.signed_out} other device(s) signed out`); settingsView(); };
  if ($("#mfaon")) $("#mfaon").onclick = () => {
    $("#mfabox").innerHTML = `<form id="mfapw"><label style="margin-top:0">Confirm your password to continue</label><div class="row" style="flex-wrap:nowrap"><input type="password" name="password" required autocomplete="current-password"><button class="btn">Continue</button></div></form>`;
    $("#mfapw").onsubmit = async (ev) => {
      ev.preventDefault();
      let r;
      try { r = await api("/api/me/mfa/setup", { method: "POST", body: Object.fromEntries(new FormData(ev.target)) }); } catch (ex) { toast(ex.message, 5000); return; }
      $("#mfabox").innerHTML = `<div class="row" style="align-items:flex-start;gap:16px;flex-wrap:nowrap"><img src="data:image/png;base64,${r.qr_png_b64}" alt="QR code for the authenticator app" width="150" height="150" style="border:1px solid var(--border);border-radius:8px">
        <div><p class="small" style="margin-top:0"><b>1.</b> Scan the code with your authenticator app, or enter the key <span class="code">${esc(r.secret)}</span>.</p>
        <form id="mfaen"><label><b>2.</b> Enter the 6-digit code it shows</label><div class="row" style="flex-wrap:nowrap"><input name="code" inputmode="numeric" maxlength="6" required><button class="btn">Turn on</button></div></form></div></div>`;
      $("#mfaen").onsubmit = async (e) => {
        e.preventDefault();
        try { await api("/api/me/mfa/enable", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); toast("Two-factor sign-in is on"); state.user = await api("/api/me"); location.hash = "#/"; }
        catch (ex) { toast(ex.message, 5000); }
      };
    };
  };
  if ($("#mfaoff")) $("#mfaoff").onsubmit = async (e) => {
    e.preventDefault();
    try { await api("/api/me/mfa/disable", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); toast("Two-factor sign-in is off"); settingsView(); }
    catch (ex) { toast(ex.message, 5000); }
  };
}

router();
