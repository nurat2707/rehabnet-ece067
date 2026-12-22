// Data protection pages (docs/DATA_PROTECTION.md): the privacy notice and consent, the patient's "My data", breach notices,
// and the administrator's pages (requests, breach notices, access log). app.js calls setup() with what these pages need.
import { $, $$, api, askConfirm, avatar, device, drawer, empty, esc, eventText, fmtDate, icon, kpi, logout, modal, pageHead, state, toast } from "./ui.js";

const app = $("#app");
let shell = () => {};
export const setup = (renderShell) => { shell = renderShell; };

const day = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "–");
const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;
const text = (t) => esc(t).replace(/\n/g, "<br>");
const KIND = { correction: ["Correction", "edit"], erasure: ["Erasure", "trash"], complaint: ["Complaint", "flag"] };

// ------------------------------------------------------------------ the notice, and consent to it
const LANG_KEY = "rn_notice_lang";
function chosenLanguage(langs) {
  let l = null;
  try { l = localStorage.getItem(LANG_KEY); } catch { /* storage blocked */ }
  l = l || (navigator.language || "en").slice(0, 2);
  return langs[l] ? l : "en";
}
const languageSwitch = (langs, cur) => `<div class="seg" role="group" aria-label="Language">${Object.entries(langs).map(([k, n]) => `<button type="button" data-lang="${k}" lang="${k}" class="${k === cur ? "on" : ""}" aria-pressed="${k === cur}">${esc(n.name)}</button>`).join("")}</div>`;
const noticeBody = (n, lang) => `<div class="notice-doc" lang="${lang}"><p>${esc(n.intro)}</p>${n.sections.map((s) => `<h3>${esc(s.h)}</h3><ul>${s.items.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>`).join("")}</div>`;
function onLanguage(redraw) {
  $$("[data-lang]", app).forEach((b) => (b.onclick = () => {
    try { localStorage.setItem(LANG_KEY, b.dataset.lang); } catch { /* storage blocked */ }
    redraw(b.dataset.lang);
  }));
}

export async function noticeView() {           // readable by anyone, also before signing in
  const n = await api("/api/privacy_notice");
  const draw = (lang) => {
    const t = n.languages[lang];
    app.innerHTML = `<div class="reading">${pageHead({ title: `<span lang="${lang}">${esc(t.title)}</span>`, sub: `Version ${esc(n.version)}`, actions: `<button class="btn secondary" id="nback">${icon("chevron-left", "sm")}Back</button>` })}
      ${languageSwitch(n.languages, lang)}<section class="panel mt"><div class="panel-body">${noticeBody(t, lang)}</div></section></div>`;
    $("#nback").onclick = () => (location.hash = !state.user ? "#/login" : state.user.role !== "patient" ? "#/" : state.user.consent === "given" ? "#/my-data" : "#/consent");
    onLanguage(draw);
  };
  draw(chosenLanguage(n.languages));
}

export async function consentView() {
  const u = state.user;
  if (u.role !== "patient" || u.consent === "given") { location.hash = "#/"; return; }
  const n = await api("/api/privacy_notice");
  const keep = { agree: false, adult: false, year: "" };           // survive a change of language
  const draw = (lang) => {
    const t = n.languages[lang];
    app.innerHTML = `<div class="reading">
      ${pageHead({ title: `<span lang="${lang}">${esc(t.title)}</span>`, actions: languageSwitch(n.languages, lang) })}
      ${u.consent === "withdrawn" ? `<div class="alert info" style="margin-bottom:16px" lang="${lang}">${icon("info")}<div>${esc(t.withdrawn)}</div></div>` : ""}
      <section class="panel"><div class="panel-body">${noticeBody(t, lang)}</div></section>
      <form id="cf" class="panel mt" lang="${lang}" novalidate><div class="panel-body">
        ${u.birth_year == null ? `<label for="cy" style="margin-top:0">${esc(t.birth_label)}</label><input id="cy" inputmode="numeric" maxlength="4" autocomplete="bday-year" style="max-width:140px" value="${esc(keep.year)}"><div class="help">${esc(t.birth_help)}</div>` : ""}
        <label class="check consent-check"><input type="checkbox" id="ca" ${keep.adult ? "checked" : ""}><span>${esc(t.adult)}</span></label>
        <label class="check consent-check"><input type="checkbox" id="cc" ${keep.agree ? "checked" : ""}><span>${esc(t.consent)}</span></label>
        <div class="error hide mt" id="cerr" role="alert"></div></div>
        <div class="panel-foot row spread"><button type="button" class="btn secondary" id="cno">${esc(t.decline)}</button><button class="btn" id="cyes" disabled>${esc(t.agree)}</button></div></form>
      <p class="small muted mt"><a href="#/my-data">My data</a>: download, correct or erase your data, or make a complaint. You do not need to agree for that.</p></div>`;
    const upd = () => {
      keep.agree = $("#cc").checked; keep.adult = $("#ca").checked; if ($("#cy")) keep.year = $("#cy").value.trim();
      $("#cyes").disabled = !(keep.agree && keep.adult && (u.birth_year != null || /^\d{4}$/.test(keep.year)));
    };
    $("#cf").oninput = upd; upd();
    onLanguage(draw);
    $("#cno").onclick = logout;
    $("#cf").onsubmit = async (e) => {
      e.preventDefault();
      if ($("#cyes").disabled) return;
      $("#cyes").disabled = true;
      try {
        state.user = await api("/api/me/consent", { method: "POST", body: { version: n.version, language: lang, agree: keep.agree, adult: keep.adult, birth_year: keep.year ? +keep.year : null } });
        toast("Thank you - your choice is saved");
        location.hash = "#/";
      } catch (ex) { upd(); const el = $("#cerr"); el.textContent = ex.message; el.classList.remove("hide"); }
    };
  };
  draw(chosenLanguage(n.languages));
}

// ------------------------------------------------------------------ breach notices, answers and open requests, on every page
export async function checkNotices() {
  const box = $("#notices"), u = state.user;
  if (!u || (u.requirement && u.requirement !== "consent_required")) { box.innerHTML = ""; state.notices = null; return; }
  let r;
  try { r = await api("/api/me/notices"); } catch { return; }          // the next page tries again
  if (state.user !== u && state.user?.id !== u.id) return;             // signed out meanwhile
  state.notices = r;
  $$("[data-count]").forEach((el) => { const n = r[el.dataset.count]; el.textContent = n; el.classList.toggle("hide", !n); });
  box.innerHTML = r.breaches.map((b) => `<section class="alert bad breach" role="alert">${icon("alert")}<div class="grow">
      <b>Important: ${esc(b.title)}</b>
      <p>${text(b.what)}</p>
      <dl class="kv"><dt>Found on</dt><dd>${fmtDate(b.discovered)}</dd><dt>What it may mean for you</dt><dd>${text(b.consequences)}</dd><dt>What we have done</dt><dd>${text(b.measures)}</dd><dt>What you can do</dt><dd>${text(b.advice)}</dd><dt>Questions</dt><dd>Contact ${esc(r.contact)}</dd></dl>
      <button class="btn small secondary" data-seen="${b.id}">${icon("check", "sm")}I have read this</button></div></section>`).join("");
  $$("[data-seen]", box).forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    try { await api(`/api/me/notices/${b.dataset.seen}/seen`, { method: "POST" }); b.closest(".breach").remove(); }
    catch (e) { b.disabled = false; toast(e.message, 5000); }
  }));
}

// ------------------------------------------------------------------ patient: My data
const statusBadge = (r) => ({ open: `<span class="badge ${r.overdue ? "bad" : "warn"}">${r.overdue ? "Overdue" : "Open"}</span>`, done: `<span class="badge good">${r.kind === "complaint" ? "Answered" : "Done"}</span>`,
  refused: '<span class="badge bad">Refused</span>', cancelled: '<span class="badge">Cancelled</span>' }[r.status]);
const changeList = (r) => (r.changes.length ? `<div class="small">${r.changes.map((c) => `${esc(c.label)}: <span class="muted">${esc(c.before ?? "") || "empty"}</span> → <b>${esc(c.after) || "empty"}</b>`).join("<br>")}</div>` : "");

export async function myDataView() {
  const d = await api("/api/me/data");
  const p = d.profile, h = d.holds, c = d.consent;
  const open = (k) => d.requests.some((r) => r.kind === k && r.status === "open");
  app.innerHTML = `
  ${pageHead({ title: "My data", sub: "What RehabNet stores about you, who has seen it, and what you can do about it.", actions: `<button class="btn" id="dl">${icon("download", "sm")}Download my data</button>` })}
  ${c.state === "given" ? "" : `<div class="alert ${c.state === "withdrawn" ? "warn" : "info"}" style="margin-bottom:16px">${icon("info")}<div class="grow">${c.state === "withdrawn" ? `<b>You withdrew your consent on ${day(c.withdrawn)}.</b> Your doctor can no longer open your record. It is erased on ${day(c.erase_on)} unless you agree again.` : "<b>You have not agreed to the privacy notice yet.</b> You can use this page anyway."}</div><a class="btn small" href="#/consent">Read and agree</a></div>`}
  <div class="grid g2">
    <section class="panel"><div class="panel-head"><h2>What we store</h2><button class="btn small secondary" id="fix" ${open("correction") ? "disabled title='Your last correction request is still open'" : ""}>${icon("edit", "sm")}Ask for a correction</button></div><div class="panel-body">
      <div class="kv"><span>Name</span><span>${esc(p.full_name)}</span><span>Username</span><span>${esc(p.username)}</span><span>Year of birth</span><span>${p.birth_year ?? "–"}</span><span>Condition</span><span>${esc(p.condition || "–")}</span><span>Doctor</span><span>${esc(p.doctor || "–")}</span><span>Account since</span><span>${day(p.created)}</span>
        <span>Prescriptions</span><span>${h.prescriptions}</span><span>Exercise sessions</span><span>${h.sessions}${h.deleted_sessions ? ` <span class="muted">+ ${h.deleted_sessions} deleted, waiting to be erased</span>` : ""}</span><span>Personal baselines</span><span>${h.baselines}</span></div></div>
      <div class="panel-foot xs muted">The camera video is never stored. The download holds everything, including the measurements of every session.</div></section>
    <section class="panel"><div class="panel-head"><h2>Your consent</h2>${{ given: '<span class="badge good"><span class="dot good"></span>Given</span>', withdrawn: '<span class="badge bad">Withdrawn</span>', needed: '<span class="badge warn">Not given yet</span>' }[c.state]}</div><div class="panel-body">
      ${c.state === "given" ? `<p class="small" style="margin-top:0">You agreed on ${day(c.at)}${c.language ? ` (${esc(c.language)})` : ""}. You can withdraw at any time. Then you cannot record sessions, your doctor cannot open your record, and it is erased after a year unless you agree again.</p>` : `<p class="small" style="margin-top:0">Without your consent you cannot record sessions${c.state === "withdrawn" ? " and your doctor cannot open your record" : ""}.</p>`}
      <div class="row mt"><a class="btn secondary" href="#/notice">${icon("file-text", "sm")}Read the privacy notice</a>${c.state === "given" ? '<button class="btn danger-outline" id="wd">Withdraw consent</button>' : ""}</div></div></section>
    <section class="panel"><div class="panel-head"><h2>Someone to act for you</h2>${d.nominee ? '<button class="btn small ghost" id="nomdel">Remove</button>' : ""}</div><form id="nom"><div class="panel-body">
      <p class="small muted" style="margin-top:0">This person may use your rights over this data if you die or can no longer act yourself. They get no access now.</p>
      <div class="form-grid"><div><label>Name</label><input name="name" required minlength="2" maxlength="120" value="${esc(d.nominee?.name)}"></div><div><label>Relationship</label><input name="relationship" required minlength="2" maxlength="60" placeholder="e.g. daughter" value="${esc(d.nominee?.relationship)}"></div></div>
      <label>Phone or email</label><input name="contact" required minlength="5" maxlength="120" value="${esc(d.nominee?.contact)}"></div>
      <div class="panel-foot row" style="justify-content:flex-end"><button class="btn">Save</button></div></form></section>
    <section class="panel"><div class="panel-head"><h2>Requests and complaints</h2></div>
      ${d.requests.length ? `<div class="list">${d.requests.map((r) => `<div class="list-item" style="align-items:flex-start">${icon(KIND[r.kind][1])}<div class="grow"><div class="title">${KIND[r.kind][0]} ${statusBadge(r)}${r.new ? ' <span class="badge accent">new answer</span>' : ""}</div>
        <div class="meta">Sent ${day(r.created)}${r.status === "open" ? ` · answer by ${day(r.due)}` : ` · closed ${day(r.closed)}`}</div>${changeList(r)}${r.message ? `<div class="small">${text(r.message)}</div>` : ""}${r.response ? `<div class="answer small"><b>Answer:</b> ${text(r.response)}</div>` : ""}</div>
        ${r.status === "open" ? `<button class="btn small ghost" data-cancel="${r.id}">Cancel</button>` : ""}</div>`).join("")}</div>` : `<div class="panel-body small muted">Nothing sent yet. Every request is answered within ${d.answer_days} days.</div>`}
      <div class="panel-foot row"><button class="btn small secondary" id="cmp">${icon("flag", "sm")}Make a complaint</button><button class="btn small danger-outline" id="era" ${open("erasure") ? "disabled title='Your erasure request is still open'" : ""}>${icon("trash", "sm")}Ask to erase my data</button></div></section>
  </div>
  <section class="panel mt"><div class="panel-head"><h2>Who opened your record</h2><span class="hint">latest first</span></div>
    ${d.access.length ? `<div class="table-wrap"><table><thead><tr><th>When</th><th>Who</th><th>What</th></tr></thead><tbody>${d.access.map((a) => `<tr><td class="muted" style="white-space:nowrap">${fmtDate(a.at)}</td><td>${esc(a.who)}${a.role === "admin" ? ' <span class="badge">administrator</span>' : ""}</td><td>${esc(a.what)}</td></tr>`).join("")}</tbody></table></div>` : empty("Nobody yet", "Every time someone else opens your record it is listed here.", { ic: "eye" })}</section>
  <p class="small muted mt">Questions about your data: ${esc(d.contact)}. If an answer does not settle your complaint, you can complain to the Data Protection Board of India.</p>`;
  checkNotices();                          // the answers count as read now
  const again = async (msg) => { toast(msg, 4000); state.user = await api("/api/me"); shell(); await myDataView(); };
  const act = (fn) => async (e) => { e?.preventDefault?.(); try { await fn(e); } catch (ex) { toast(ex.message, 6000); } };

  $("#dl").onclick = act(async () => {
    const b = $("#dl"); b.disabled = true;
    try {
      const url = URL.createObjectURL(new Blob([JSON.stringify(await api("/api/me/data/export"), null, 1)], { type: "application/json" }));
      const a = document.createElement("a"); a.href = url; a.download = `rehabnet-my-data-${p.username}.json`; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      toast("Your data was downloaded");
    } finally { b.disabled = false; }
  });
  if ($("#wd")) $("#wd").onclick = act(async () => {
    if (!await askConfirm({ title: "Withdraw your consent?", text: "You will not be able to record sessions and your doctor will not be able to open your record. It is erased after one year. Until then you can agree again and carry on where you stopped.", yes: "Withdraw consent" })) return;
    await api("/api/me/consent/withdraw", { method: "POST" });
    await again("Your consent is withdrawn");
  });
  $("#nom").onsubmit = act(async (e) => { await api("/api/me/nominee", { method: "PUT", body: Object.fromEntries(new FormData(e.target)) }); await again("Saved"); });
  if ($("#nomdel")) $("#nomdel").onclick = act(async () => { await api("/api/me/nominee", { method: "DELETE" }); await again("Removed"); });
  $$("[data-cancel]", app).forEach((b) => (b.onclick = act(async () => {
    if (!await askConfirm({ title: "Cancel this request?", yes: "Cancel request", no: "Keep it" })) return;
    await api(`/api/me/requests/${b.dataset.cancel}`, { method: "DELETE" });
    await again("Request cancelled");
  })));
  const send = (m, body) => async (e) => {
    e.preventDefault();
    const btn = $("form .btn:not([data-close])", m.el); btn.disabled = true;
    try { await api("/api/me/requests", { method: "POST", body: body(Object.fromEntries(new FormData(e.target))) }); m.close(); await again("Sent to the administrator"); }
    catch (ex) { btn.disabled = false; const el = $(".error", m.el); el.textContent = ex.message; el.classList.remove("hide"); }
  };
  const foot = (label, cls = "") => `<div class="error hide mt" role="alert"></div><div class="row" style="justify-content:flex-end;margin-top:20px"><button type="button" class="btn secondary" data-close>Cancel</button><button class="btn ${cls}">${label}</button></div>`;
  $("#fix").onclick = () => {
    const m = modal(`<h2>Ask for a correction</h2><p class="small muted">Change what is wrong. The administrator checks it and makes the change.</p><form novalidate>
      <label>Full name</label><input name="full_name" maxlength="120" value="${esc(p.full_name)}">
      <label>Year of birth</label><input name="birth_year" inputmode="numeric" maxlength="4" value="${p.birth_year ?? ""}">
      <label>Condition</label><input name="condition" maxlength="200" value="${esc(p.condition || "")}">
      <label>Reason <span class="subtle">(optional)</span></label><textarea name="message" rows="3" maxlength="2000"></textarea>${foot("Send request")}</form>`);
    $("form", m.el).onsubmit = send(m, (f) => {
      if (f.birth_year && !/^\d{4}$/.test(f.birth_year.trim())) throw new Error("Enter the year of birth as four digits.");
      return { kind: "correction", message: f.message, full_name: f.full_name, condition: f.condition, birth_year: f.birth_year ? +f.birth_year : null };
    });
  };
  $("#cmp").onclick = () => {
    const m = modal(`<h2>Make a complaint</h2><p class="small muted">It goes to the administrator, not to your doctor. You get an answer here within ${d.answer_days} days.</p><form novalidate>
      <label>What went wrong?</label><textarea name="message" rows="5" maxlength="2000"></textarea>${foot("Send complaint")}</form>`);
    $("form", m.el).onsubmit = send(m, (f) => ({ kind: "complaint", message: f.message }));
    $("textarea", m.el).focus();
  };
  $("#era").onclick = () => {
    const m = modal(`<h2>Ask to erase your data</h2><p class="small">When the administrator approves this, your account closes at once: you can no longer sign in and your doctor no longer sees you. Everything about you is erased for good one year later, because the law requires us to keep it for that year.</p><p class="small muted">Download your data first if you want a copy.</p><form novalidate>
      <label>Reason <span class="subtle">(optional)</span></label><textarea name="message" rows="3" maxlength="2000"></textarea>${foot("Send erasure request", "danger")}</form>`);
    $("form", m.el).onsubmit = send(m, (f) => ({ kind: "erasure", message: f.message }));
  };
}

// ------------------------------------------------------------------ doctor: a patient who withdrew their consent
export function closedRecordView(pid, d) {
  app.innerHTML = `${pageHead({ crumbs: [["Patients", "#/patients"], [d.name]], title: esc(d.name) })}
    <section class="panel">${empty("This record is closed", `${esc(d.name)} withdrew their consent on ${day(d.since)}. You can open the record again if they agree again at their next sign-in.`, { ic: "lock", action: `<button class="btn secondary" id="rst">${icon("key", "sm")}Reset password</button>` })}</section>`;
  $("#rst").onclick = async () => {
    if (!await askConfirm({ title: "Reset the password?", text: "Their current password stops working and they are signed out everywhere.", yes: "Reset password" })) return;
    try {
      const r = await api(`/api/patients/${pid}/reset_password`, { method: "POST" });
      modal(`<h2>New temporary password</h2><p class="muted">Give it to ${esc(d.name)}; they choose their own password at the next sign-in.</p><p class="mt"><span class="code" style="font-size:16px">${esc(r.temporary_password)}</span></p><div class="row" style="justify-content:flex-end;margin-top:16px"><button class="btn" data-close>Done</button></div>`);
    } catch (e) { toast(e.message, 5000); }
  };
}

// ------------------------------------------------------------------ administrator: requests
export async function adminHome() {
  const [s, rs] = await Promise.all([api("/api/admin/summary"), api("/api/admin/requests")]);
  let filter = "open";
  app.innerHTML = `
  ${pageHead({ title: "Requests", sub: "Patients' corrections, erasure requests and complaints. The law gives 90 days to answer." })}
  ${state.user.mfa_enabled ? "" : `<div class="alert warn" style="margin-bottom:16px">${icon("shield")}<div><b>Two-factor sign-in is off.</b> <a href="#/settings">Turn it on</a> to protect this account.</div></div>`}
  <div class="kpis">
    ${kpi("Open requests", s.open, { ic: "file-text", foot: s.overdue ? `<span style="color:var(--bad)">${s.overdue} overdue</span>` : s.due_soon ? `${s.due_soon} due within 14 days` : "none overdue" })}
    ${kpi("Consent given", `${s.consent.given}<small> / ${s.patients}</small>`, { ic: "check-circle", foot: `${s.consent.needed} not agreed yet · ${s.consent.withdrawn} withdrawn` })}
    ${kpi("Waiting to be erased", s.waiting_accounts, { ic: "trash", foot: `${s.waiting_accounts === 1 ? "account" : "accounts"} · ${plural(s.waiting_sessions, "deleted session")}` })}
    ${kpi("Breach notices", s.breaches, { ic: "alert", foot: '<a href="#/admin/breaches">See the notices</a>' })}
  </div>
  <section class="panel mt"><div class="panel-head"><div class="seg">${[["open", "Open"], ["closed", "Closed"]].map(([k, t]) => `<button data-f="${k}" class="${k === filter ? "on" : ""}">${t}</button>`).join("")}</div></div><div id="rq"></div></section>`;
  const draw = () => {
    const rows = rs.filter((r) => (r.status === "open") === (filter === "open"));
    $("#rq").innerHTML = rows.length ? `<div class="list">${rows.map((r) => `<div class="list-item" style="align-items:flex-start">${icon(KIND[r.kind][1])}<div class="grow"><div class="title">${KIND[r.kind][0]} · ${esc(r.patient.full_name)} ${statusBadge(r)}</div>
        <div class="meta">${r.patient.username ? `@${esc(r.patient.username)} · ` : ""}${r.doctor ? `${esc(r.doctor)} · ` : ""}sent ${day(r.created)}${r.status === "open" ? ` · answer by <b>${day(r.due)}</b>` : ` · closed ${day(r.closed)}${r.answered_by ? ` by ${esc(r.answered_by)}` : ""}`}</div>
        ${changeList(r)}${r.message ? `<div class="small">${text(r.message)}</div>` : ""}${r.response ? `<div class="answer small"><b>Answer:</b> ${text(r.response)}</div>` : ""}</div>
        ${r.status === "open" ? `<button class="btn small" data-ans="${r.id}">Answer</button>` : ""}</div>`).join("")}</div>`
      : filter === "open" ? empty("No open requests", "Patients send them from My data.", { ic: "check-circle" }) : empty("Nothing closed yet", "", { ic: "file-text" });
    $$("[data-ans]", app).forEach((b) => (b.onclick = () => answerDialog(rs.find((r) => r.id === +b.dataset.ans))));
  };
  draw();
  $$("[data-f]", app).forEach((b) => (b.onclick = () => { filter = b.dataset.f; $$("[data-f]", app).forEach((x) => x.classList.toggle("on", x === b)); draw(); }));
}

function answerDialog(r) {
  const what = { correction: "Accepting makes the change straight away.", complaint: "Your answer is shown to the patient under My data.",
    erasure: "Accepting closes the account at once: the patient cannot sign in and their doctor no longer sees them. Everything is erased one year later." }[r.kind];
  const m = modal(`<h2>${KIND[r.kind][0]}: ${esc(r.patient.full_name)}</h2>${changeList(r)}${r.message ? `<p class="small">${text(r.message)}</p>` : ""}<p class="small muted">${what}</p>
    <form novalidate><label>Answer to the patient ${r.kind === "complaint" ? "" : '<span class="subtle">(needed when you refuse)</span>'}</label><textarea name="response" rows="4" maxlength="2000"></textarea>
    <div class="error hide mt" role="alert"></div><div class="row" style="justify-content:flex-end;margin-top:20px"><button type="button" class="btn secondary" data-close>Cancel</button>
    ${r.kind === "complaint" ? '<button type="button" class="btn" data-do="1">Send answer</button>' : `<button type="button" class="btn danger-outline" data-do="0">Refuse</button><button type="button" class="btn ${r.kind === "erasure" ? "danger" : ""}" data-do="1">${r.kind === "erasure" ? "Close the account" : "Accept and change"}</button>`}</div></form>`);
  $("form", m.el).onsubmit = (e) => e.preventDefault();
  $$("[data-do]", m.el).forEach((b) => (b.onclick = async () => {
    $$("[data-do]", m.el).forEach((x) => (x.disabled = true));
    try {
      await api(`/api/admin/requests/${r.id}/answer`, { method: "POST", body: { accept: b.dataset.do === "1", response: $("textarea", m.el).value } });
      m.close(); toast("Answer sent"); checkNotices(); await adminHome();
    } catch (ex) { $$("[data-do]", m.el).forEach((x) => (x.disabled = false)); const el = $(".error", m.el); el.textContent = ex.message; el.classList.remove("hide"); }
  }));
}

// ------------------------------------------------------------------ administrator: breach notices
const STEPS = [["certin", "Report to CERT-In", "within 6 hours", "certin_due"], ["board", "Tell the Data Protection Board", "without delay", null], ["report", "Detailed report to the Board", "within 72 hours", "report_due"]];
export async function breachesView() {
  const bs = await api("/api/admin/breaches");
  const step = (b, [k, name, limit, due]) => {
    const at = b[k + "_at"], late = !at && due && Date.parse(b[due]) < Date.now();
    return `<div class="list-item"><span>${icon(at ? "check-circle" : "clock")}</span><div class="grow"><div class="title">${name}${late ? ' <span class="badge bad">late</span>' : ""}</div><div class="meta">${at ? `done ${fmtDate(at)}` : `${limit}${due ? ` · by ${fmtDate(b[due])}` : ""}`}</div></div><button class="btn small ${at ? "ghost" : "secondary"}" data-b="${b.id}" data-step="${k}" data-done="${at ? 0 : 1}">${at ? "Undo" : "Mark as done"}</button></div>`;
  };
  app.innerHTML = `
  ${pageHead({ title: "Breach notices", sub: "If personal data was lost, seen or changed by someone who should not have, tell the affected people without delay.", actions: `<button class="btn" id="nb">${icon("plus", "sm")}New breach notice</button>` })}
  ${bs.length ? `<div class="stack">${bs.map((b) => `<section class="panel"><div class="panel-head"><h2>${esc(b.title)}</h2><span class="hint">${b.seen} of ${b.recipients} confirmed reading it</span></div>
    <div class="panel-body"><dl class="kv"><dt>Found on</dt><dd>${fmtDate(b.discovered)}</dd><dt>Sent</dt><dd>${fmtDate(b.sent)}${b.sent_by ? ` by ${esc(b.sent_by)}` : ""}</dd><dt>What happened</dt><dd>${text(b.what)}</dd><dt>Consequences</dt><dd>${text(b.consequences)}</dd><dt>What was done</dt><dd>${text(b.measures)}</dd><dt>Advice given</dt><dd>${text(b.advice)}</dd></dl>
    ${b.unreachable.length ? `<div class="alert warn mt">${icon("alert")}<div><b>Contact by phone or letter:</b> ${b.unreachable.map(esc).join(", ")}. Their accounts are closed, so they cannot see the notice.</div></div>` : ""}</div>
    <div class="list" style="border-top:1px solid var(--border)">${STEPS.map((x) => step(b, x)).join("")}</div></section>`).join("")}</div>`
    : `<section class="panel">${empty("No breaches recorded", "Hopefully it stays that way.", { ic: "shield" })}</section>`}
  <p class="small muted mt">The app shows the notice to the affected people. The reports to CERT-In and the Board are made outside the app; tick them off here.</p>`;
  $("#nb").onclick = breachForm;
  $$("[data-step]", app).forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    try { await api(`/api/admin/breaches/${b.dataset.b}/step`, { method: "POST", body: { step: b.dataset.step, done: b.dataset.done === "1" } }); await breachesView(); }
    catch (e) { b.disabled = false; toast(e.message, 5000); }
  }));
}

async function breachForm() {
  let people;
  try { people = (await api("/api/admin/people")).filter((p) => p.id !== state.user.id); } catch (e) { toast(e.message, 5000); return; }
  const local = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  const area = (name, label, hint, rows = 2) => `<label>${label}</label><textarea name="${name}" rows="${rows}" maxlength="3000" placeholder="${hint}"></textarea>`;
  const dr = drawer("New breach notice", `<form id="bf" novalidate>
      <label>Title</label><input name="title" maxlength="150" placeholder="e.g. Someone else signed in to a doctor's account">
      <label>When did you find out?</label><input name="discovered" type="datetime-local" value="${local}" max="${local}">
      ${area("what", "What happened", "Nature, extent and time of the breach, in plain words", 3)}${area("consequences", "What it may mean for them", "e.g. The person may have seen your exercise scores")}
      ${area("measures", "What you have done", "e.g. We blocked the account and changed all keys")}${area("advice", "What they can do", "e.g. Choose a new password")}
      <label>Who is affected?</label><div class="seg" id="aff"><button type="button" data-a="patients" class="on">All patients</button><button type="button" data-a="everyone">Everyone</button><button type="button" data-a="selected">Choose people</button></div>
      <div id="pick" class="hide mt"><div class="search">${icon("search")}<input id="pq" placeholder="Search by name" aria-label="Search people"></div>
        <div class="pick-list">${people.map((p) => `<label class="check" data-n="${esc(`${p.full_name} ${p.username}`.toLowerCase())}"><input type="checkbox" value="${p.id}"><span>${esc(p.full_name)} <span class="muted small">@${esc(p.username)} · ${p.role}${p.closed ? " · closed" : ""}</span></span></label>`).join("")}</div></div>
      <div class="error hide mt" role="alert"></div></form>`, `<button class="btn secondary" data-close>Cancel</button><button class="btn danger" id="bsend">Send notice</button>`);
  const el = dr.el; let aff = "patients";
  $$("[data-a]", el).forEach((b) => (b.onclick = () => { aff = b.dataset.a; $$("[data-a]", el).forEach((x) => x.classList.toggle("on", x === b)); $("#pick", el).classList.toggle("hide", aff !== "selected"); }));
  $("#pq", el).oninput = (e) => { const q = e.target.value.trim().toLowerCase(); $$("[data-n]", el).forEach((l) => l.classList.toggle("hide", !l.dataset.n.includes(q))); };
  $("#bf", el).onsubmit = (e) => { e.preventDefault(); $("#bsend", el).click(); };
  $("#bsend", el).onclick = async () => {
    const f = Object.fromEntries(new FormData($("#bf", el))), err = $(".error", el);
    const fail = (t) => { err.textContent = t; err.classList.remove("hide"); err.scrollIntoView({ block: "nearest" }); };
    err.classList.add("hide");
    const ids = $$(".pick-list input:checked", el).map((x) => +x.value);
    const missing = [["title", "Enter a title.", 3], ["what", "Describe what happened in a few words more.", 10], ["consequences", "Describe what it may mean for them.", 5], ["measures", "Describe what you have done.", 5], ["advice", "Describe what they can do.", 5]].find(([k, , n]) => f[k].trim().length < n);
    if (missing) return fail(missing[1]);
    if (!f.discovered) return fail("Enter when you found out.");
    if (aff === "selected" && !ids.length) return fail("Choose at least one person.");
    const n = aff === "selected" ? ids.length : people.filter((p) => aff === "everyone" || p.role === "patient").length;
    if (!await askConfirm({ title: `Send to ${plural(n, "person", "people")}?`, text: "They see the notice on every page until they confirm that they read it. It cannot be taken back.", yes: "Send notice" })) return;
    $("#bsend", el).disabled = true;
    try { await api("/api/admin/breaches", { method: "POST", body: { ...f, discovered: new Date(f.discovered).toISOString(), affected: aff, user_ids: aff === "selected" ? ids : [] } }); dr.close(); toast("Notice sent"); await breachesView(); }
    catch (e) { $("#bsend", el).disabled = false; fail(e.message); }
  };
}

// ------------------------------------------------------------------ administrator: access log
export async function accessLogView() {
  const people = await api("/api/admin/people");
  const opts = (roles) => people.filter((p) => roles.includes(p.role)).map((p) => `<option value="${p.id}">${esc(p.full_name)} (@${esc(p.username)})</option>`).join("");
  app.innerHTML = `
  ${pageHead({ title: "Access log", sub: "Who opened or changed what, when and from where. Entries cannot be edited here." })}
  <section class="panel"><div class="panel-head" style="justify-content:flex-start;flex-wrap:wrap"><label class="inline">Patient <select id="fp"><option value="">All</option>${opts(["patient"])}</select></label><label class="inline">Done by <select id="fu"><option value="">Anyone</option>${opts(["doctor", "admin", "patient"])}</select></label></div>
    <div class="table-wrap"><table><thead><tr><th>When</th><th>Who</th><th>What</th><th>Patient</th><th>Details</th><th>From</th></tr></thead><tbody id="log"></tbody></table></div>
    <div class="panel-foot center" id="more"></div></section>`;
  let last = null, turn = 0;
  const load = async (fresh) => {
    const mine = ++turn;                                  // a newer choice wins over a slow older answer
    const q = new URLSearchParams();
    if ($("#fp").value) q.set("patient_id", $("#fp").value);
    if ($("#fu").value) q.set("user_id", $("#fu").value);
    if (!fresh && last) q.set("before", last);
    let r;
    try { r = await api(`/api/admin/audit?${q}`); } catch (e) { toast(e.message, 5000); return; }
    if (mine !== turn || !$("#log")) return;
    const rows = r.rows.map((x) => `<tr><td class="muted" style="white-space:nowrap">${fmtDate(x.at)}</td><td>${x.who ? `${esc(x.who.name)} <span class="xs muted">${esc(x.who.role)}</span>` : '<span class="muted">system</span>'}</td><td>${esc(eventText(x.event))}</td><td>${x.patient ? esc(x.patient.name) : "–"}</td>
      <td class="small muted detail">${/^,[\d,]*,$/.test(x.detail) ? plural(x.detail.split(",").filter(Boolean).length, "patient") : esc(x.detail)}</td><td class="small muted">${x.ip ? `${esc(x.ip)}${x.device ? ` · ${esc(device(x.device))}` : ""}` : "–"}</td></tr>`).join("");
    if (fresh) $("#log").innerHTML = rows || '<tr><td colspan="6" class="muted center">No entries</td></tr>';
    else $("#log").insertAdjacentHTML("beforeend", rows);
    last = r.rows.length ? r.rows[r.rows.length - 1].id : null;
    $("#more").innerHTML = r.more ? '<button class="btn small secondary" id="mb">Load more</button>' : '<span class="xs muted">End of the log</span>';
    if (r.more) $("#mb").onclick = () => load(false);
  };
  $("#fp").onchange = $("#fu").onchange = () => load(true);
  await load(true);
}
