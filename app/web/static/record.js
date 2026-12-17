// Recording a doctor-created exercise (Milestone 8): camera (or a video file) -> MediaPipe in the browser -> the 3-D
// body landmarks of every frame are uploaded when the doctor stops. As for patients, the video never leaves the
// device. Also: the animated figure used as the demonstration of a custom exercise.
import { api, esc, icon, pageHead, toast } from "./ui.js";
import { cameraView, detect, draw, framing, loadPose, poseInfo, visibility } from "./pose.js";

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
    actions: `<a class="btn secondary" href="#/custom/${cx.id}">${icon("chevron-left", "sm")}Back</a>` })}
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
      <button class="btn big block hide" id="go">${icon("record", "sm")}Start recording</button>
      <button class="btn danger big block hide" id="stop">${icon("check", "sm")}Stop and analyse</button>
      <div class="xs subtle" id="perf"></div>
    </aside>
  </div>`;
  const $ = (s) => root.querySelector(s);
  const vid = $("#vid"), cv = $("#cv"), ctx = cv.getContext("2d"), msg = $("#msg");
  let stream = null, frames = [], recording = false, source = "camera", t0 = 0, n = 0, okFrames = 0, last = 0, lastMsg = 0, fpsT = 0, fpsN = 0, fps = 0;
  let videoRec = null, fileUrl = null;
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
    cv.width = vid.videoWidth; cv.height = vid.videoHeight;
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
      fpsN++; if (now - fpsT > 2000) { fps = fpsN * 1000 / (now - fpsT); fpsT = now; fpsN = 0; }
      $("#perf").textContent = `Pose: ${poseInfo()}${fps ? `, ${fps.toFixed(0)} frames/s` : ""}`;
      if (res) {
        const f = framing(res.img);
        if (!f.ok && now - lastMsg > 4000) { show(f.msg); lastMsg = now; }
        const v = cameraView(res.world).view;
        if (f.ok && cx.view === "front" && v === "side" && now - lastMsg > 6000) { show("Face the camera (or turn only about 45°)."); lastMsg = now; }
        if (recording && f.ok) okFrames++;
      }
      if (recording && now - last >= 60) {
        last = now; frames.push(pose(now - t0, res)); n++;
        $("#clock").textContent = clock(now - t0); $("#frames").textContent = `${n} poses recorded`;
        if (fps && fps < 10 && now - lastMsg > 8000) { show(`Only ${fps.toFixed(0)} poses per second on this device - move slowly, or close other programs.`); lastMsg = now; }
      }
    }
    requestAnimationFrame(loop);
  }

  async function analyseVideo() {          // a video file: every 1/15 s of the video, in order
    recording = true; t0 = 0;
    const seek = (to) => new Promise((ok) => { vid.onseeked = () => ok(); vid.currentTime = to; });
    for (let t = 0; t < vid.duration; t += 1 / 15) {
      await seek(t);
      const res = detect(vid);
      draw(ctx, res?.img, cv.width, cv.height);
      if (res && framing(res.img).ok) okFrames++;
      frames.push(pose(t * 1000, res)); n++;
      if (n % 10 === 0) { $("#clock").textContent = clock(t * 1000); $("#frames").textContent = `${n} poses`; }
    }
    recording = false;
    await finish();
  }

  async function countdown() {
    $("#go").classList.add("hide");
    for (const k of [3, 2, 1]) { show(String(k), 0); await new Promise((r) => setTimeout(r, 900)); }
    show(mistake ? "Recording - show the mistake now." : "Recording - go!", 2000);
    frames = []; n = 0; okFrames = 0; t0 = performance.now(); last = 0; recording = true;
    videoRec = startVideoRecorder(stream);          // same clock as the landmarks: video time 0 = t0
    $("#stop").classList.remove("hide");
  }

  async function finish() {
    recording = false;
    $("#stop").classList.add("hide");
    let video = null;
    if (videoRec && videoRec.state !== "inactive") { videoRec.stop(); video = await videoRec.done; }
    videoRec = null;
    if (stream) stream.getTracks().forEach((t) => t.stop());
    stream = null;
    const nreps = +$("#nreps").value, text = mistake ? $("#mtext").value.trim() : "";
    if (!frames.length) { show("Nothing was recorded.", 0); return; }
    if (mistake && !text) { toast("Write the correction the patient should hear"); $("#stop").classList.remove("hide"); return; }
    if (okFrames < 0.6 * frames.length) toast("Your whole body was not in view for much of the recording - the analysis may fail.", 5000);
    show("Analysing your repetitions…", 0);
    try {
      const r = await api(`/api/custom_exercises/${cx.id}/recordings`, { method: "POST", body: { kind, n_reps: nreps, text, view: cx.view, frames } });
      if (video?.size) localVideos.set(r.id, { url: URL.createObjectURL(video), mirror: true, saved: false, type: video.type });
      else if (fileUrl) localVideos.set(r.id, { url: fileUrl, mirror: false, saved: true });
      onDone(r);
    } catch (e) { show(e.message, 0); $("#go").classList.remove("hide"); }
  }

  $("#cam").onclick = () => open("camera");
  $("#file").onchange = (e) => e.target.files[0] && open("file", e.target.files[0]);
  $("#go").onclick = () => (source === "camera" ? countdown() : ($("#go").classList.add("hide"), analyseVideo()));
  $("#stop").onclick = finish;
  window.addEventListener("hashchange", () => {
    recording = false;
    if (videoRec && videoRec.state !== "inactive") videoRec.stop();
    if (stream) stream.getTracks().forEach((t) => t.stop());
  }, { once: true });
}
