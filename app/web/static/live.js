// Live exercise session: camera (or a video file) -> MediaPipe in the browser -> landmarks to the server over a
// WebSocket -> repetition count, score and feedback back from the server.
import { api, askConfirm, esc, icon, pageHead, scoreBg, scoreColor, scorePill, sideText, state, toast, FACTOR } from "./ui.js";
import { celebrate } from "./fx.js";
import { brightness, cameraView, detect, draw, eachVideoFrame, framing, loadPose, overlayPacer, poseInfo, poseModel, visibility, PART_JOINTS } from "./pose.js";

// one pose for the server: world landmarks (metres) + how well each landmark is seen (see pose.js visibility)
const frameMsg = (t, res, view) => JSON.stringify({ type: "frame", t, view,
  w: res ? res.world.map((p) => [+p.x.toFixed(4), +p.y.toFixed(4), +p.z.toFixed(4)]) : null, v: res ? visibility(res.img) : null });

const VIEW_OK = { "45°": ["45°", "front"], front: ["front", "45°"], "front or 45°": ["front", "45°"], "45° or side": ["45°", "side"], "side or 45°": ["side", "45°"] };

export async function liveView(root, opts) {
  const { assignment = null, exercise = null, side = null, target = 10, onDone = null } = opts;
  const again = () => liveView(root, opts);           // the same exercise from the start (redo)
  const exList = state.exercises.length ? state.exercises : (state.exercises = await api("/api/exercises"));
  const exKey = assignment ? assignment.exercise : exercise;
  const ex = exList.find((e) => e.key === exKey);
  const tgt = assignment ? assignment.sets * assignment.reps : target;
  const sd = assignment ? assignment.side : side;
  let samples = [];
  try { samples = await api("/api/samples"); } catch { /* optional */ }

  const back = assignment ? "#/" : (state.user?.role === "doctor" ? (ex.custom ? `#/custom/${ex.id}` : "#/library") : "#/");
  root.innerHTML = `
  ${pageHead({ crumbs: assignment ? [["Today", "#/"], [ex.name]] : [["Exercise library", "#/library"], [ex.name], ["Try it"]],
    title: `${esc(ex.name)} <span class="muted" id="sideLbl" style="font-weight:500">${sd ? `(${sideText(sd)} side)` : ""}</span>`,
    sub: assignment ? `${assignment.sets} sets × ${assignment.reps} repetitions${assignment.notes ? " · " + esc(assignment.notes) : ""}` : "Live analysis - nothing is saved to a patient's record.",
    actions: `<a class="btn secondary" href="${back}">${icon("chevron-left", "sm")}Back</a>` })}
  <div class="live">
    <div>
      <div class="stage" id="stage">
        <video id="vid" playsinline muted></video>
        <canvas id="cv"></canvas>
        <div class="badge hide" id="badge"></div>
        <div class="hud hide" id="hud"><div class="l">Repetitions</div><div class="n"><span id="hudCount">0</span><small> / ${tgt}</small></div></div>
        <div class="overlay-msg hide" id="msg"></div>
      </div>
      <section class="panel mt" id="setup"><div class="panel-head"><h2>Before you start</h2><label class="check small"><input type="checkbox" id="speak" checked> Read feedback aloud</label></div>
        <div class="panel-body">
        <p style="margin-top:0">${esc(ex.instructions)}</p>
        <ul class="checklist">
          <li>${icon("camera")}<span>Place the camera so it sees your <b>whole body</b>, about 2–3 m away.</span></li>
          <li>${icon("user")}<span>Face the camera <b>${esc(ex.view)}</b>${sd ? `, exercising your <b>${sideText(sd)}</b> side` : ""}.</span></li>
          <li>${icon("sparkle")}<span>Good, even light helps - avoid a bright window behind you.</span></li>
        </ul></div>
        <div class="panel-foot row">
          <button class="btn big" id="useCam">${icon("play", "sm")}Start with camera</button>
          <label class="btn secondary" style="margin:0">${icon("upload", "sm")}Use a video file<input type="file" id="file" accept="video/*" class="hide"></label>
          ${samples.filter((s) => s.exercise === exKey).map((s) => `<button class="btn ghost small" data-sample="${esc(s.url)}">${icon("eye", "sm")}Demo: ${esc(s.label)}</button>`).join("")}
        </div>
      </section>
    </div>
    <aside class="stack">
      <section class="panel"><div class="panel-body center">
        <div class="kpi-label" style="justify-content:center">${icon("activity")}Repetitions</div>
        <div class="counter mt-s"><span id="count">0</span><span class="muted" style="font-size:24px;font-weight:500"> / ${tgt}</span></div>
        <div class="small muted" id="setinfo">${assignment ? `${assignment.sets} sets × ${assignment.reps}` : ""}</div>
        <div class="kpi-label mt" style="justify-content:space-between"><span>Movement</span><span class="xs subtle">rest → full</span></div>
        <div class="gauge mt-s" title="How far you are into the movement"><span id="gauge" style="width:0%"></span></div>
      </div></section>
      <section class="panel"><div class="panel-head"><h3>Last repetition</h3><span id="lastScore"></span></div>
        <div class="panel-body" id="lastFb" style="color:var(--muted)">Waiting for your first repetition…</div></section>
      <section class="panel"><div class="panel-head"><h3>This session</h3></div><div class="panel-body"><div class="rep-list" id="reps"></div></div></section>
      <button class="btn danger big block hide" id="stop">${icon("check", "sm")}Finish session</button>
      <button class="btn secondary block hide" id="restart">${icon("refresh", "sm")}Start over</button>
      <div class="xs subtle" id="perf"></div>
    </aside>
  </div>`;

  const vid = root.querySelector("#vid"), cv = root.querySelector("#cv"), ctx = cv.getContext("2d");
  const msgEl = root.querySelector("#msg"), badge = root.querySelector("#badge");
  let ws = null, running = false, source = "camera", stream = null, lastSend = 0, count = 0, ended = false;
  let highlight = null, highlightUntil = 0, frames = 0, tStart = 0, detectMs = 0, lastFramingMsg = 0;
  // live frame rate: the counter needs several poses per second; a slow device gets the faster "lite" model
  let fpsWin = { t: 0, f: 0 }, liveFps = 0, switching = false, slowWarned = false;
  const win = {};

  const say = (text) => {
    if (!root.querySelector("#speak")?.checked || !("speechSynthesis" in window)) return;
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text.replace(/\(.*?\)/g, ""));
    u.rate = 1.0; speechSynthesis.speak(u);
  };
  const showMsg = (text, ms = 3500) => {
    msgEl.textContent = text; msgEl.classList.remove("hide");
    clearTimeout(msgEl._h); if (ms) msgEl._h = setTimeout(() => msgEl.classList.add("hide"), ms);
  };

  async function start(kind, url = null, file = null) {
    source = kind;
    root.querySelector("#setup").classList.add("hide");
    showMsg("Loading the pose model…", 0);
    try {
      if (kind === "camera") {
        stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: "user" }, audio: false });
        vid.srcObject = stream; vid.classList.add("mirror"); cv.classList.add("mirror");
      } else {
        vid.src = url || URL.createObjectURL(file); vid.loop = false;
        await new Promise((ok, bad) => { vid.onloadeddata = ok; vid.onerror = () => bad(new Error("unsupported video")); });
      }
      await loadPose("full");
      if (kind === "camera") await vid.play();   // a video file starts once the server is ready (see onEvent)
    } catch (e) {
      showMsg(kind === "camera" ? "Could not open the camera: " + e.message + ". Check the browser's camera permission." : "Could not play the video: " + e.message, 0);
      root.querySelector("#setup").classList.remove("hide");
      return;
    }
    // the skeleton overlay: at most 960 px wide (a full-HD overlay cost more than the pose model on some devices)
    { const k = Math.min(1, 960 / (vid.videoWidth || 960)); cv.width = Math.round(vid.videoWidth * k); cv.height = Math.round(vid.videoHeight * k); }
    ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/session");
    ws.onopen = () => ws.send(JSON.stringify({ type: "start", assignment_id: assignment?.id, exercise: exKey, side: sd, target: tgt, source: kind === "camera" ? "camera" : "video" }));
    ws.onmessage = (ev) => onEvent(JSON.parse(ev.data));
    ws.onclose = () => { if (!ended) { running = false; showMsg("Connection to the server was lost. Your repetitions so far are saved.", 0); } };
    root.querySelector("#stop").classList.remove("hide");
    root.querySelector("#restart").classList.remove("hide");
    vid.onended = () => finish();
    if (kind !== "camera") {
      // A video file is analysed frame by frame: pause it while the page is hidden (browsers stop animation
      // there) and slow playback down if this device cannot analyse frames fast enough, so no movement is skipped.
      document.addEventListener("visibilitychange", () => {
        if (!running) return;
        if (document.hidden) vid.pause(); else vid.play().catch(() => {});
      });
    }
  }

  function onEvent(e) {
    if (e.type === "ready") {
      running = true; tStart = performance.now();
      showMsg(kindIntro(), 4000);
      badge.textContent = e.personal ? "Using your personal baseline" : (source === "camera" ? "Live" : "Analysing video");
      badge.classList.remove("hide"); root.querySelector("#hud").classList.remove("hide");
      if (source === "camera") requestAnimationFrame(loop);
      else stepVideo();
    } else if (e.type === "error") {
      showMsg(e.message, 0);
    } else if (e.type === "tick") {
      root.querySelector("#gauge").style.width = Math.max(0, Math.min(100, e.progress * 100)) + "%";
    } else if (e.type === "rep_counted") {
      count = e.count; root.querySelector("#count").textContent = count; root.querySelector("#hudCount").textContent = count;
      if (navigator.vibrate) navigator.vibrate(60);
      if (count === tgt) { say("Well done, that was your last repetition."); showMsg("Target reached! You can finish the session.", 5000); }
      else if (assignment && assignment.sets > 1 && count % assignment.reps === 0 && count < tgt) {
        const t = `Set ${count / assignment.reps} of ${assignment.sets} done - take a short rest, then carry on.`;
        showMsg(t, 5000); say(t);
      }
    } else if (e.type === "rep_scored") {
      addRep(e);
    } else if (e.type === "not_this_exercise") {
      count = e.count; root.querySelector("#count").textContent = count; root.querySelector("#hudCount").textContent = count;
      e.removed.forEach((n) => root.querySelector(`#reps .rep-item[data-n="${n}"]`)?.remove());
      const t = `That doesn't look like ${e.name} - follow the demonstration. Those ${e.removed.length > 1 ? `${e.removed.length} repetitions were` : "repetition was"} not counted.`;
      showMsg(t, 6000); say(t);
    } else if (e.type === "side") {
      showMsg(`Detected your ${sideText(e.side)} side.`, 3000);
      root.querySelector("#sideLbl").textContent = `(${sideText(e.side)} side)`;
    } else if (e.type === "wrong_side") {
      const t = `I'm counting your ${sideText(e.side)} ${e.limb} - please use your ${sideText(e.side)} ${e.limb}.`;
      showMsg(t, 4500); say(t);
    } else if (e.type === "not_visible") {
      showMsg(`Counting paused: I can't see your ${e.part}. Move back so the camera sees your ${e.part}.`, 3200);
    } else if (e.type === "no_person") {
      showMsg("I can't see you - step back into the picture.");
    } else if (e.type === "summary" && e.discarded) {
      ended = true; stopMedia(); toast("Session discarded - start again when you are ready"); again();
    } else if (e.type === "summary") {
      ended = true; showSummary(e);
    }
  }

  const kindIntro = () => (source === "camera" ? "Start when you are ready - I'll count and give feedback." : "Analysing the video…");

  function addRep(r) {
    const fb = r.feedback[0];
    const ls = root.querySelector("#lastScore");
    ls.innerHTML = `<span class="score-chip" style="background:${scoreBg(r.score)};color:${scoreColor(r.score)}">${Math.round(r.score)}</span>`;
    root.querySelector("#lastFb").innerHTML = r.feedback.map((m) => `<div>${esc(m.text)}</div>`).join("");
    root.querySelector("#reps").insertAdjacentHTML("afterbegin", `<div class="rep-item" data-n="${r.n}"><span class="score-chip" style="background:${scoreBg(r.score)};color:${scoreColor(r.score)}">${Math.round(r.score)}</span><div class="small"><b>Rep ${r.n}</b> · ${r.duration.toFixed(1)} s<br>${esc(fb.text)}</div></div>`);
    if (fb.code !== "good") {
      showMsg(fb.text, 4000); say(fb.text);
      const part = Object.keys(PART_JOINTS).sort((a, b) => b.length - a.length).find((p) => fb.text.toLowerCase().includes(p));
      highlight = part ? PART_JOINTS[part] : null; highlightUntil = performance.now() + 3000;
    } else if (r.n % 3 === 0) { say("Good"); }
  }

  // A video file is analysed at 15 poses per second of video, in order, whatever the device's speed: the video
  // plays (slowed down when needed) and a pose is taken every 1/15 s of it (pose.js eachVideoFrame).
  async function stepVideo() {
    const pace = overlayPacer();
    let hidden = false;
    await eachVideoFrame(vid, 1 / 15, (t) => {
      const t0 = performance.now();
      const res = detect(vid);
      detectMs = 0.9 * detectMs + 0.1 * (performance.now() - t0); frames++;
      if (pace(t0)) draw(ctx, res?.img, cv.width, cv.height, performance.now() < highlightUntil ? highlight : null);
      else if (pace.off() && !hidden) { hidden = true; ctx.clearRect(0, 0, cv.width, cv.height); }
      if (ws && ws.readyState === 1) ws.send(frameMsg(t * 1000, res, res ? cameraView(res.world).view : null));
      if (frames % 15 === 0) root.querySelector("#perf").textContent = `Video ${Math.round(t)} / ${Math.round(vid.duration)} s analysed · pose ${detectMs.toFixed(0)} ms/frame${vid.playbackRate < 0.95 ? ` · playing at ${Math.round(vid.playbackRate * 100)}%` : ""}${hidden ? " · skeleton hidden so the analysis keeps up" : ""}`;
    }, () => running);
    if (running) finish();
  }

  async function checkSpeed() {
    const now = performance.now();
    if (!fpsWin.t) { fpsWin = { t: now, f: frames }; return; }
    if (now - fpsWin.t < 2000) return;
    liveFps = (frames - fpsWin.f) * 1000 / (now - fpsWin.t);
    fpsWin = { t: now, f: frames };
    if (liveFps < 12 && poseModel() === "full" && !switching) {
      switching = true;                          // too few poses per second for reliable counting
      await loadPose("lite");
      switching = false; fpsWin = { t: 0, f: 0 };
    } else if (liveFps < 5 && poseModel() === "lite" && !slowWarned) {
      slowWarned = true;
      showMsg("This device is slow, so please move steadily and pause briefly at the top and bottom of each repetition.", 7000);
    }
  }

  function loop() {
    if (!running) return;
    if (switching) { requestAnimationFrame(loop); return; }
    if (source === "camera") checkSpeed();
    if (vid.readyState >= 2 && !vid.paused) {
      const t0 = performance.now();
      const res = detect(vid);
      detectMs = 0.9 * detectMs + 0.1 * (performance.now() - t0); frames++;
      draw(ctx, res?.img, cv.width, cv.height, performance.now() < highlightUntil ? highlight : null);
      const now = source === "camera" ? performance.now() : vid.currentTime * 1000;
      if (now - lastSend >= 60 || now < lastSend) {
        lastSend = now;
        let view = null;
        if (source === "camera" && performance.now() - lastFramingMsg > 5000 && frames % 5 === 0 && brightness(vid) < 45) {
          showMsg("The room is too dark for me to see you well - please turn on a light or face a window.", 5000);
          lastFramingMsg = performance.now();
        } else if (res) {
          view = cameraView(res.world).view;
          const f = framing(res.img);
          if (!f.ok && performance.now() - lastFramingMsg > 5000) { showMsg(f.msg); lastFramingMsg = performance.now(); }
          const ok = VIEW_OK[ex.view] || [ex.view];
          if (f.ok && !ok.includes(view) && performance.now() - lastFramingMsg > 8000) {
            showMsg(`For this exercise, turn so the camera sees you ${ex.view} (now: ${view}).`); lastFramingMsg = performance.now();
          }
        }
        if (ws && ws.readyState === 1) ws.send(frameMsg(now, res, view));
      }
      if (frames % 10 === 0) {
        root.querySelector("#perf").textContent = `Pose: ${detectMs.toFixed(0)} ms/frame (${landmarkerInfo()})` + (source !== "camera" && vid.playbackRate < 1 ? ` · video slowed to ${Math.round(vid.playbackRate * 100)}%` : "");
        if (source !== "camera") {
          // need at least ~15 analysed frames per second of video: measure it and slow the video if needed
          const vt = vid.currentTime, dv = vt - (win.vt ?? vt), df = frames - (win.f ?? frames);
          if (dv > 0.5) {
            const fpsVideo = df / dv;
            let rate = vid.playbackRate;
            if (fpsVideo < 13) rate = Math.max(0.2, rate * fpsVideo / 15);
            else if (fpsVideo > 22 && rate < 1) rate = Math.min(1, rate * 1.25);
            if (Math.abs(rate - vid.playbackRate) > 0.05) vid.playbackRate = rate;
          }
          win.vt = vt; win.f = frames;
        }
      }
    }
    requestAnimationFrame(loop);
  }
  const landmarkerInfo = () => `${poseInfo()}${liveFps ? `, ${liveFps.toFixed(0)} frames/s` : ""}`;

  function finish() {
    if (ended) return;
    running = false;
    if (ws && ws.readyState === 1) { ws.send(JSON.stringify({ type: "end" })); showMsg("Saving your session…", 0); }
    else showSummary({ reps: 0 });
    stopMedia();
  }
  function stopMedia() {
    vid.pause();
    if (stream) stream.getTracks().forEach((t) => t.stop());
    if ("speechSynthesis" in window) speechSynthesis.cancel();
  }

  function showSummary(s) {
    stopMedia();
    if (!document.body.contains(root) || !root.querySelector("#setup")) return;   // the page was left: already saved
    msgEl.classList.add("hide");
    const box = document.createElement("section");
    box.className = "panel mt";
    if (!s.reps) {
      box.innerHTML = `<div class="panel-body">${'<div class="empty"><div class="icon-wrap">' + icon("info") + '</div><h3>No repetitions recorded</h3><p class="small">Nothing was saved. ' + (s.not_counted ? `The ${s.not_counted} movement${s.not_counted > 1 ? "s" : ""} seen did not look like this exercise - follow the demonstration.` : "Check that the camera sees your whole body and try again.") + '</p>'}<a class="btn mt" href="${back}">Back</a></div></div>`;
    } else {
      const f = s.factors || {};
      box.innerHTML = `<div class="panel-head"><h2>${icon("check-circle")} Session complete</h2>${scorePill(s.mean_score)}</div><div class="panel-body">
        <div class="kpis">
          <div class="kpi"><div class="kpi-label">Repetitions</div><div class="kpi-value">${s.reps}<small> / ${tgt}</small></div></div>
          <div class="kpi"><div class="kpi-label">Average score</div><div class="kpi-value" style="color:${scoreColor(s.mean_score)}">${Math.round(s.mean_score)}</div></div>
          <div class="kpi"><div class="kpi-label">Consistency</div><div class="kpi-value">${Math.round(s.consistency)}</div></div>
        </div>
        <table class="mt">${Object.entries(f).filter(([, v]) => v != null).map(([k, v]) => `<tr><td style="padding-left:0">${FACTOR[k] || k}</td><td style="width:55%"><div class="progress"><span style="width:${v}%;background:${scoreColor(v)}"></span></div></td><td class="r num" style="padding-right:0">${Math.round(v)}</td></tr>`).join("")}</table>
        ${s.weakest ? `<div class="alert info mt">${icon("flag", "sm")}<span>Focus for next time: <b>${esc(FACTOR[s.weakest] || s.weakest)}</b>.</span></div>` : ""}</div>
        <div class="panel-foot row" style="justify-content:flex-end;flex-wrap:wrap">
          ${s.session_id ? `<button class="btn danger-outline" id="delSess">${icon("trash", "sm")}Delete this session</button>` : ""}
          <span class="grow"></span>
          <button class="btn secondary" id="redo">${icon("refresh", "sm")}Do it again</button><a class="btn" href="${back}">Done</a></div>`;
      toast("Session saved");
    }
    root.querySelector("#setup").replaceWith(box);
    if (s.reps >= 3 && s.mean_score >= 85) setTimeout(() => celebrate(), 250);   // a great session deserves confetti
    root.querySelector("#stop").classList.add("hide");
    root.querySelector("#restart").classList.add("hide");
    const redo = box.querySelector("#redo");
    if (redo) redo.onclick = again;
    const del = box.querySelector("#delSess");
    if (del) del.onclick = async () => {
      const ok = await askConfirm({ title: "Delete this session?", text: `Its ${s.reps} repetition${s.reps === 1 ? "" : "s"} will be removed from your history and progress. You can do the exercise again afterwards.`, yes: "Delete session" });
      if (!ok) return;
      try { await api(`/api/sessions/${s.session_id}`, { method: "DELETE" }); toast("Session deleted"); again(); }
      catch (e) { toast(e.message, 6000); }
    };
    if (onDone) onDone(s);
  }

  root.querySelector("#useCam").onclick = () => start("camera");
  root.querySelector("#file").onchange = (e) => e.target.files[0] && start("file", null, e.target.files[0]);
  root.querySelectorAll("[data-sample]").forEach((b) => (b.onclick = () => start("sample", b.dataset.sample)));
  root.querySelector("#stop").onclick = finish;
  root.querySelector("#restart").onclick = async () => {
    const ok = await askConfirm({ title: "Start over?", text: `The ${count} repetition${count === 1 ? "" : "s"} so far will not be saved, and counting starts again from 0.`, yes: "Start over" });
    if (!ok || ended) return;
    running = false;
    if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "discard" }));
    else { ended = true; stopMedia(); again(); }
  };
  window.addEventListener("hashchange", () => { if (running) finish(); stopMedia(); }, { once: true });
}
