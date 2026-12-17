// Recording a doctor-created exercise (Milestone 8): camera (or a video file) -> MediaPipe in the browser -> the 3-D
// body landmarks of every frame are uploaded when the doctor stops. As for patients, the video never leaves the
// device. Also: the animated figure used as the demonstration of a custom exercise.
import { api, askConfirm, esc, icon, pageHead, toast } from "./ui.js";
import { cameraView, detect, draw, eachVideoFrame, loadPose, overlayPacer, poseInfo, visibility } from "./pose.js";

// Videos of the doctor's recordings, kept only in this browser tab (never uploaded) for the review screen:
// recording id -> { url, mirror, saved }. The landmark times are on the same clock as the video (0 = start).
export const localVideos = new Map();

function startVideoRecorder(stream) {
  if (!window.MediaRecorder) return null;
  const type = ["video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm", "video/mp4"].find((t) => MediaRecorder.isTypeSupported(t));
  try {
    const rec = new MediaRecorder(stream, { ...(type ? { mimeType: type } : {}), videoBitsPerSecond: 1_500_000 });
    const chunks = [];
    rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    rec.done = new Promise((ok) => (rec.onstop = () => ok(new Blob(chunks, { type: rec.mimeType || "video/webm" }))));
    rec.start(1000);
    return rec;
  } catch { return null; }
}

// Delete a doctor-created exercise (from its page or its recording page). Always possible: prescriptions,
// recordings, models and baselines go; sessions patients already did stay in their history under its name.
export async function deleteExercise(cx) {
  const parts = ["Its recordings and models are deleted"];
  if (cx.assignments) parts.push(`it is removed from ${cx.assignments} patient program${cx.assignments > 1 ? "s" : ""}`);
  let text = parts.join(", ") + ".";
  if (cx.sessions) text += cx.sessions > 1 ? ` The ${cx.sessions} sessions patients already did stay in their history.` : " The session a patient already did stays in their history.";
  const ok = await askConfirm({ title: `Delete “${cx.name}”?`, text: text + " This cannot be undone.", yes: "Delete exercise", ic: "trash" });
  if (!ok) return false;
  try { await api(`/api/custom_exercises/${cx.id}`, { method: "DELETE" }); }
  catch (e) { toast(e.message, 5000); return false; }
  toast("Exercise deleted");
  location.hash = "#/library";
  return true;
}

// Is the part of the body the exercise is recorded for in the picture? (landmarks inside the picture and seen)
const REGION_NEEDS = {
  arms: [11, 12, 13, 14, 15, 16, 23, 24], legs: [11, 12, 23, 24, 25, 26, 27, 28], trunk: [11, 12, 23, 24],
  whole: [11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28],
};
const REGION_WORDS = { arms: "your arms and hips", legs: "your whole legs, including your feet", trunk: "your shoulders and hips", whole: "your whole body, including your feet" };
function inView(img, region) {
  return (REGION_NEEDS[region] || REGION_NEEDS.whole).every((i) => {
    const p = img[i];
    return (p.visibility ?? 1) > 0.5 && p.x > 0.01 && p.x < 0.99 && p.y > 0.01 && p.y < 0.99;
  });
}

const EDGES = [[11, 12], [11, 13], [13, 15], [12, 14], [14, 16], [11, 23], [12, 24], [23, 24], [23, 25], [25, 27], [24, 26], [26, 28], [27, 31], [28, 32], [0, 11], [0, 12]];

// Animated stick figure of a typical repetition from the doctor's recording (front projection of the 3-D landmarks).
export async function figure(el, url, { mirror = false, height = 220 } = {}) {
  let d;
  try { d = await api(url); } catch { el.innerHTML = '<p class="muted small">No demonstration yet.</p>'; return; }
  const fr = d.frames || [];
  if (!fr.length) { el.innerHTML = '<p class="muted small">No demonstration yet.</p>'; return; }
  el.innerHTML = `<canvas class="figure" width="360" height="${height}" style="width:100%;max-width:360px;background:#0f172a;border-radius:10px" aria-label="Demonstration of the exercise"></canvas>`;
  const cv = el.querySelector("canvas"), ctx = cv.getContext("2d");
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  for (const f of fr) for (const [x, y] of f) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
  const pad = 0.12, sc = Math.min(cv.width / ((x1 - x0) * (1 + 2 * pad)), cv.height / ((y1 - y0) * (1 + 2 * pad)));
  const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
  const P = (p) => [cv.width / 2 + (mirror ? -1 : 1) * (p[0] - cx) * sc, cv.height / 2 + (p[1] - cy) * sc];
  let i = 0;
  const step = () => {
    if (!document.body.contains(cv)) return;
    const f = fr[i % fr.length];
    ctx.clearRect(0, 0, cv.width, cv.height);
    ctx.lineCap = "round"; ctx.lineWidth = 5; ctx.strokeStyle = "#2DD4BF";
    for (const [a, b] of EDGES) { const p = P(f[a]), q = P(f[b]); ctx.beginPath(); ctx.moveTo(...p); ctx.lineTo(...q); ctx.stroke(); }
    ctx.fillStyle = "#fff";
    const h = P(f[0]); ctx.beginPath(); ctx.arc(h[0], h[1], 9, 0, 7); ctx.fill();
    i++;
    setTimeout(() => requestAnimationFrame(step), 1000 / (d.fps || 10) * (i % fr.length === 0 ? 8 : 1));   // pause at the end
  };
  step();
}

// The recording screen. kind: "correct" (the exercise done well) or "mistake" (a typical mistake + its correction).
export function recordView(root, { cx, kind, planned = 8, onDone, stepper = "" }) {
  const mistake = kind === "mistake";
  root.innerHTML = `
  ${pageHead({ crumbs: [["Exercise library", "#/library"], [cx.name, `#/custom/${cx.id}`], [mistake ? "Record a mistake" : "Record"]],
    title: mistake ? "Record a typical mistake" : `Record: ${esc(cx.name)}`,
    sub: mistake ? "Show the mistake the way patients make it, and write the correction they should hear." : "Your repetitions become the reference for your patients.",
    actions: `<a class="btn secondary" href="#/custom/${cx.id}">${icon("chevron-left", "sm")}Back</a>
      <button class="btn danger-outline" id="delx">${icon("trash", "sm")}Delete exercise</button>` })}
  ${stepper}
  <div class="live">
    <div>
      <div class="stage"><video id="vid" playsinline muted></video><canvas id="cv"></canvas>
        <div class="badge hide" id="badge"></div><div class="overlay-msg hide" id="msg"></div></div>
      <section class="panel mt" id="setup"><div class="panel-head"><h2>How to record</h2><span class="hint">${icon("lock", "sm")} only body landmarks are uploaded</span></div>
        <div class="panel-body"><ul class="checklist" style="margin:0">
          <li>${icon("camera")}<span>Place the camera ${cx.view === "45°" ? "at about <b>45°</b> to you" : "<b>in front of you</b>"}, 2–3 m away, so it sees your <b>whole body</b>. Good, even light.</span></li>
          <li>${icon(mistake ? "flag" : "activity")}<span>${mistake ? "Do the exercise <b>with the mistake</b> you want the system to recognise, the way a patient typically makes it" : `Do <b>${planned} slow, correct repetitions</b>${cx.sided ? ` with your <b>${cx.side === "l" ? "left" : "right"}</b> side` : ""}, exactly as you want your patients to do them`}.</span></li>
          <li>${icon("clock")}<span>Start and end at the starting position, and <b>pause briefly there between repetitions</b> - this is how the repetitions are found.</span></li>
          <li>${icon("record")}<span><b>On your own?</b> Click Start, then step back: recording starts by itself when the camera sees you (with a spoken countdown), and stops by itself when you walk back to the laptop.</span></li>
        </ul></div>
        <div class="panel-foot row"><button class="btn big" id="cam">${icon("camera", "sm")}Use the camera</button>
          <label class="btn secondary" style="margin:0">${icon("upload", "sm")}Use a video file<input type="file" id="file" accept="video/*" class="hide"></label></div>
      </section>
    </div>
    <aside class="stack">
      <section class="panel"><div class="panel-body center"><div class="kpi-label" style="justify-content:center">${icon("record")}Recording</div>
        <div class="counter mt-s num" id="clock">0:00</div><div class="small muted" id="frames">not started</div></div></section>
      <section class="panel"><div class="panel-body">
        <label style="margin-top:0">Repetitions you ${mistake ? "will do" : "did"}</label><input type="number" id="nreps" min="${mistake ? 0 : 1}" max="60" value="${mistake ? 5 : planned}">
        <div class="help">Used to check that every repetition was found.</div>
        ${mistake ? `<label>What should the patient hear?</label><textarea id="mtext" rows="3" maxlength="300" placeholder="e.g. Keep your back straight - don't round it."></textarea>` : ""}</div></section>
      <div class="alert warn hide" id="view"></div>
      <button class="btn big block hide" id="go">${icon("record", "sm")}Start recording</button>
      <button class="btn danger big block hide" id="stop">${icon("check", "sm")}Stop and analyse</button>
      <div class="xs subtle" id="perf"></div>
    </aside>
  </div>`;
  const $ = (s) => root.querySelector(s);
  const vid = $("#vid"), cv = $("#cv"), ctx = cv.getContext("2d"), msg = $("#msg");
  let stream = null, frames = [], recording = false, source = "camera", t0 = 0, n = 0, okFrames = 0, last = 0, lastMsg = 0, fpsT = 0, fpsN = 0, fps = 0;
  let videoRec = null, fileUrl = null, seenSince = 0, busy = false;
  // hands-free for a doctor recording alone: "waiting" = Start was clicked, recording begins by itself once the
  // camera sees the body part (then a spoken 5-4-3-2-1); "recording" stops by itself when they leave the picture
  // (walking back to the laptop) - the walk is cut off
  let phase = "idle", outSince = 0, lastIn = 0, autoStopped = false;
  const say = (text) => {
    if (!("speechSynthesis" in window)) return;
    speechSynthesis.cancel(); const u = new SpeechSynthesisUtterance(text); u.rate = 1.05; speechSynthesis.speak(u);
  };
  const need = REGION_WORDS[cx.region] || REGION_WORDS.whole;
  const show = (t, ms = 3500) => { msg.textContent = t; msg.classList.remove("hide"); clearTimeout(msg._h); if (ms) msg._h = setTimeout(() => msg.classList.add("hide"), ms); };
  const world = (res) => res ? res.world.map((p) => [+p.x.toFixed(4), +p.y.toFixed(4), +p.z.toFixed(4)]) : null;
  // one pose for the server: time, world landmarks, and how well each landmark is seen (0 = outside the picture),
  // so joints the camera cannot see are never taken as the moving joints
  const pose = (ms, res) => [Math.round(ms), world(res), res ? visibility(res.img) : null];
  const clock = (ms) => { const s = Math.floor(ms / 1000); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };

  async function open(kindSrc, file) {
    source = kindSrc;
    $("#setup").classList.add("hide");
    show("Loading the pose model…", 0);
    try {
      if (kindSrc === "camera") {
        stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: "user" }, audio: false });
        vid.srcObject = stream; vid.classList.add("mirror"); cv.classList.add("mirror");
        await loadPose("full"); await vid.play();
      } else {
        vid.src = fileUrl = URL.createObjectURL(file);
        await new Promise((ok, bad) => { vid.onloadeddata = ok; vid.onerror = () => bad(new Error("unsupported video")); });
        await loadPose("full");
      }
    } catch (e) { show("Could not start: " + e.message, 0); $("#setup").classList.remove("hide"); return; }
    // the skeleton overlay: at most 960 px wide (a full-HD overlay cost more than the pose model on some devices)
    { const k = Math.min(1, 960 / (vid.videoWidth || 960)); cv.width = Math.round(vid.videoWidth * k); cv.height = Math.round(vid.videoHeight * k); }
    msg.classList.add("hide");
    $("#go").classList.remove("hide");
    if (source === "camera") requestAnimationFrame(loop);
    else { $("#go").textContent = "Analyse the video"; }
  }

  function loop() {
    if (!document.body.contains(root) || (!stream && source === "camera")) return;
    if (vid.readyState >= 2) {
      const res = detect(vid);
      draw(ctx, res?.img, cv.width, cv.height);
      const now = performance.now();
      if (!fpsT) fpsT = now;
      fpsN++; if (now - fpsT > 2000) { fps = fpsN * 1000 / (now - fpsT); fpsT = now; fpsN = 0; }
      $("#perf").textContent = `Pose: ${poseInfo()}${fps ? `, ${fps.toFixed(0)} frames/s` : ""}`;
      const ok = !!res && inView(res.img, cx.region);
      seenSince = ok ? seenSince || now : 0;
      if (ok) lastIn = now;
      updateGate(now, ok);
      if (res && ok) {
        const v = cameraView(res.world).view;
        if (cx.view === "front" && v === "side" && now - lastMsg > 6000) { show("Face the camera (or turn only about 45°)."); lastMsg = now; }
      }
      if (recording && ok) okFrames++;
      if (recording && now - last >= 60) {
        last = now; frames.push(pose(now - t0, res)); n++;
        $("#clock").textContent = clock(now - t0); $("#frames").textContent = `${n} poses recorded`;
        if (fps && fps < 10 && now - lastMsg > 8000) { show(`Only ${fps.toFixed(0)} poses per second on this device - move slowly, or close other programs.`); lastMsg = now; }
      }
    }
    requestAnimationFrame(loop);
  }

  // Start can always be clicked (the doctor is at the laptop, too close to be seen); recording then begins by itself
  // once the body part is in the picture (1 s steady), and stops by itself when the doctor leaves it for 2.5 s.
  function updateGate(now, ok) {
    const box = $("#view");
    const tell = (t) => { box.textContent = t; box.classList.remove("hide"); };
    if (phase === "recording") {
      outSince = ok ? 0 : outSince || now;
      if (ok) box.classList.add("hide");
      else tell(`Not in view - the camera needs to see ${need}. Leaving the picture for a few seconds stops the recording.`);
      if (outSince && now - outSince > 2500 && now - t0 > 4000) { autoStopped = true; finish(); }
      return;
    }
    if (phase === "waiting") {
      if (seenSince && now - seenSince > 1000) countdown();
      else tell(`Get into position - recording starts by itself when the camera sees ${need}.`);
      return;
    }
    if (phase === "idle" && !busy && !$("#go").classList.contains("hide")) {
      $("#go").disabled = false;
      if (seenSince) box.classList.add("hide");
      else tell(`Click Start, then get into position: recording starts by itself when the camera sees ${need}.`);
    }
  }

  function resetCounters() {
    frames = []; n = 0; okFrames = 0;
    $("#clock").textContent = "0:00"; $("#frames").textContent = "not started";
  }

  // after a recording that could not be used: the camera stays on, ready for another try
  function readyAgain(text) {
    busy = false; phase = "idle";
    $("#stop").innerHTML = `${icon("check", "sm")}Stop and analyse`;
    resetCounters();
    show(text, 0);
    if (source === "camera" && stream) { $("#go").innerHTML = `${icon("record", "sm")}Record again`; $("#go").classList.remove("hide"); }
    else { $("#setup").classList.remove("hide"); $("#go").classList.add("hide"); ctx.clearRect(0, 0, cv.width, cv.height); }
  }

  async function analyseVideo() {          // a video file: every 1/15 s of the video, in order
    recording = true; t0 = 0;
    const pace = overlayPacer();
    let hidden = false;
    await eachVideoFrame(vid, 1 / 15, (t) => {
      const res = detect(vid);
      if (pace(performance.now())) draw(ctx, res?.img, cv.width, cv.height);
      else if (pace.off() && !hidden) { hidden = true; ctx.clearRect(0, 0, cv.width, cv.height); $("#perf").textContent = "Skeleton hidden so the analysis keeps up on this device."; }
      frames.push(pose(t * 1000, res)); n++;
      if (n % 10 === 0) { $("#clock").textContent = clock(t * 1000); $("#frames").textContent = `${n} poses`; }
    }, () => document.body.contains(root));
    recording = false;
    await finish();
  }

  // Start clicked: wait (hands-free) until the camera sees the body part
  function waitForPosition() {
    if (!stream) { readyAgain("The camera is off - choose “Use the camera” again."); return; }
    $("#go").classList.add("hide"); busy = true; phase = "waiting"; autoStopped = false;
    $("#stop").innerHTML = `${icon("x", "sm")}Cancel`; $("#stop").classList.remove("hide");
    say(`Get into position. Recording starts when I can see ${need}.`);
  }

  // spoken 5-4-3-2-1 (the doctor may be across the room); back to waiting if they leave the picture
  async function countdown() {
    phase = "countdown";
    for (const k of [5, 4, 3, 2, 1]) {
      if (phase !== "countdown") return;                         // cancelled
      if (!seenSince) { phase = "waiting"; show("", 1); return; }
      show(String(k), 0); say(String(k));
      await new Promise((r) => setTimeout(r, 1000));
    }
    if (phase !== "countdown") return;
    show(mistake ? "Recording - show the mistake now." : "Recording - go!", 2500);
    say(mistake ? "Go - show the mistake." : `Go. Do ${$("#nreps").value} repetitions, then walk back to the laptop.`);
    resetCounters(); t0 = performance.now(); last = 0; recording = true; phase = "recording"; outSince = 0;
    videoRec = startVideoRecorder(stream);          // same clock as the landmarks: video time 0 = t0
    $("#stop").innerHTML = `${icon("check", "sm")}Stop and analyse`;
  }

  async function finish() {
    if (phase === "waiting" || phase === "countdown") { readyAgain("Cancelled."); return; }   // the Cancel button
    if (phase === "busy") return;
    const left = source === "camera" && lastIn && performance.now() - lastIn > 1500;
    recording = false; busy = true; phase = "busy";
    $("#stop").classList.add("hide");
    $("#view").classList.add("hide");
    // the doctor walked back to the laptop: cut the walk (from 1 s before they left the picture)
    if (left) { const cut = lastIn - t0 - 1000; frames = frames.filter((f) => f[0] <= cut); }
    if (autoStopped) say("Stopped. Analysing.");
    let video = null;
    if (videoRec && videoRec.state !== "inactive") { videoRec.stop(); video = await videoRec.done; }
    videoRec = null;
    const nreps = +$("#nreps").value, text = mistake ? $("#mtext").value.trim() : "";
    if (!frames.length) { readyAgain("Nothing was recorded - try again."); return; }
    if (mistake && !text) { readyAgain("Write the correction the patient should hear, then record again."); $("#mtext").focus(); return; }
    show("Analysing your repetitions…", 0);
    try {
      const r = await api(`/api/custom_exercises/${cx.id}/recordings`, { method: "POST", body: { kind, n_reps: nreps, text, view: cx.view, frames } });
      if (stream) stream.getTracks().forEach((t) => t.stop());          // accepted: the camera can go
      stream = null;
      if (video?.size) localVideos.set(r.id, { url: URL.createObjectURL(video), mirror: true, saved: false, type: video.type });
      else if (fileUrl) localVideos.set(r.id, { url: fileUrl, mirror: false, saved: true });
      onDone(r);
    } catch (e) { readyAgain(e.message); }
  }

  $("#delx").onclick = async () => {
    if (recording) return toast("Stop the recording first");
    if (await deleteExercise(cx) && stream) stream.getTracks().forEach((t) => t.stop());
  };
  $("#cam").onclick = () => open("camera");
  $("#file").onchange = (e) => e.target.files[0] && open("file", e.target.files[0]);
  $("#go").onclick = () => (source === "camera" ? waitForPosition() : ($("#go").classList.add("hide"), busy = true, phase = "file", analyseVideo()));
  $("#stop").onclick = finish;
  window.addEventListener("hashchange", () => {
    recording = false;
    if (videoRec && videoRec.state !== "inactive") videoRec.stop();
    if (stream) stream.getTracks().forEach((t) => t.stop());
  }, { once: true });
}
