// MediaPipe pose estimation in the browser (runs on the device; video never leaves it).
// Only the 33 body landmarks are sent to the server.
import { FilesetResolver, PoseLandmarker } from "/vendor/mediapipe/vision_bundle.mjs";

let landmarker = null;
let loading = null;
let current = null;

// Load the pose model ("full" or the faster "lite"). Calling it with another model swaps the model.
export async function loadPose(model = "full") {
  if (landmarker && current === model) return landmarker;
  if (loading && current === model) return loading;
  if (landmarker) { try { landmarker.close(); } catch (e) { /* already closed */ } landmarker = null; }
  current = model;
  loading = (async () => {
    const files = await FilesetResolver.forVisionTasks("/vendor/mediapipe/wasm");
    const make = (delegate) => PoseLandmarker.createFromOptions(files, {
      baseOptions: { modelAssetPath: `/vendor/mediapipe/pose_landmarker_${model}.task`, delegate },
      runningMode: "VIDEO", numPoses: 1,
      minPoseDetectionConfidence: 0.5, minPosePresenceConfidence: 0.5, minTrackingConfidence: 0.5,
    });
    try { landmarker = await make("GPU"); landmarker._delegate = "GPU"; }
    catch (e) { console.warn("GPU delegate failed, using CPU", e); landmarker = await make("CPU"); landmarker._delegate = "CPU"; }
    return landmarker;
  })();
  return loading;
}

let lastTs = 0;
export const poseInfo = () => (landmarker ? `${current} model, ${landmarker._delegate}` : "loading");
export const poseModel = () => current;

export function detect(video) {
  if (!landmarker) return null;
  let ts = performance.now();
  if (ts <= lastTs) ts = lastTs + 1;
  lastTs = ts;
  const r = landmarker.detectForVideo(video, ts);
  if (!r.landmarks || !r.landmarks.length) return null;
  return { img: r.landmarks[0], world: r.worldLandmarks[0] };
}

// Body yaw from the shoulder line in world coordinates: 0 deg = facing the camera, 90 deg = side-on.
export function cameraView(world) {
  const l = world[11], r = world[12];
  const dx = r.x - l.x, dz = r.z - l.z;
  const yaw = Math.atan2(Math.abs(dz), Math.abs(dx)) * 180 / Math.PI;
  return { yaw, view: yaw < 30 ? "front" : yaw < 60 ? "45°" : "side" };
}

// How well each of the 33 landmarks is seen: MediaPipe's visibility, 0 when it lies outside the picture. MediaPipe
// still guesses joints it cannot see (the legs of someone sitting close to a laptop); the server pauses counting while
// the joints an exercise is counted on are not seen, so those wobbling guesses are not counted as repetitions.
export function visibility(img) {
  return img.map((p) => (p.x >= -0.01 && p.x <= 1.01 && p.y >= -0.01 && p.y <= 1.01 ? Math.round((p.visibility ?? 1) * 100) / 100 : 0));
}

// Is the whole body in frame and visible?
export function framing(img) {
  const need = [11, 12, 23, 24, 25, 26, 27, 28];
  const vis = need.filter((i) => (img[i].visibility ?? 1) > 0.5 && img[i].x > 0.02 && img[i].x < 0.98 && img[i].y > 0.02 && img[i].y < 0.98).length;
  const ys = img.map((p) => p.y), h = Math.max(...ys) - Math.min(...ys);
  if (vis < need.length) return { ok: false, msg: "Step back so your whole body, including your feet, is in the picture." };
  if (h < 0.35) return { ok: false, msg: "Come a little closer to the camera." };
  return { ok: true, msg: "" };
}

// Mean brightness (0-255) of a video frame, from a tiny 32x18 copy. In the Milestone 5 robustness test the person
// was found in only 12 % of frames of video darkened to a mean of ~35, so below ~45 the patient is asked for more light.
const _lum = document.createElement("canvas");
_lum.width = 32; _lum.height = 18;
export function brightness(video) {
  const c = _lum.getContext("2d", { willReadFrequently: true });
  c.drawImage(video, 0, 0, 32, 18);
  const d = c.getImageData(0, 0, 32, 18).data;
  let s = 0;
  for (let i = 0; i < d.length; i += 4) s += 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
  return s / (d.length / 4);
}

const EDGES = [[11, 12], [11, 13], [13, 15], [12, 14], [14, 16], [11, 23], [12, 24], [23, 24], [23, 25], [25, 27], [24, 26], [26, 28], [27, 31], [28, 32]];

export function draw(ctx, img, w, h, highlight = null) {
  ctx.clearRect(0, 0, w, h);
  if (!img) return;
  ctx.lineWidth = Math.max(3, w / 240);
  ctx.lineCap = "round";
  for (const [a, b] of EDGES) {
    const p = img[a], q = img[b];
    if ((p.visibility ?? 1) < 0.3 || (q.visibility ?? 1) < 0.3) continue;
    ctx.strokeStyle = highlight && (highlight.includes(a) || highlight.includes(b)) ? "#F59E0B" : "rgba(45,212,191,.95)";
    ctx.beginPath(); ctx.moveTo(p.x * w, p.y * h); ctx.lineTo(q.x * w, q.y * h); ctx.stroke();
  }
  ctx.fillStyle = "#fff";
  for (const i of [0, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28]) {
    const p = img[i];
    if ((p.visibility ?? 1) < 0.3) continue;
    ctx.beginPath(); ctx.arc(p.x * w, p.y * h, Math.max(3, w / 300), 0, Math.PI * 2); ctx.fill();
  }
}

// Landmarks per body-part word used in feedback text, to highlight the joint the message is about.
export const PART_JOINTS = {
  "upper body": [11, 12, 23, 24], chest: [11, 12, 23, 24], hips: [23, 24], "standing knee": [25, 26],
  "left knee": [25], "right knee": [26], "front knee": [25, 26], "back knee": [25, 26], knee: [25, 26],
  "left elbow": [13], "right elbow": [14], elbow: [13, 14], arm: [11, 12, 13, 14, 15, 16], "left arm": [11, 13, 15],
  "right arm": [12, 14, 16], leg: [23, 24, 25, 26, 27, 28],
};

// Every `step` seconds of a video file, in order: onFrame(t) runs with the video showing time t (seconds).
// The video PLAYS (slowed down if the pose model cannot keep up) and frames are taken as they are shown -
// seeking to each frame instead was very slow on full-HD files with few key frames (1/12 of real time).
// running() false stops early. A hidden page pauses the video; it continues when the page is shown again.
// Falls back to seeking where requestVideoFrameCallback is missing.
export async function eachVideoFrame(vid, step, onFrame, running = () => true) {
  const dur = vid.duration;
  if (!("requestVideoFrameCallback" in HTMLVideoElement.prototype)) {
    const seek = (to) => new Promise((ok) => { vid.onseeked = () => ok(); vid.currentTime = to; });
    for (let t = 0; running() && t < dur; t += step) { await seek(t); await onFrame(t); }
    return;
  }
  vid.muted = true;
  vid.pause();
  // back to the start; seeking can lower readyState, and "loadeddata" fires only once: wait for the seek itself
  if (vid.currentTime > 0) await new Promise((ok) => { vid.addEventListener("seeked", ok, { once: true }); vid.currentTime = 0; });
  if (vid.readyState < 2) await new Promise((ok) => vid.addEventListener("canplay", ok, { once: true }));
  let next = 0, last = null, rate = 1, done = false, nPose = 0, ema = step;
  const onVis = () => { if (!document.hidden && !done && running()) vid.play().catch(() => {}); else vid.pause(); };
  document.addEventListener("visibilitychange", onVis);
  try {
    await new Promise((resolve) => {
      const finish = () => { done = true; vid.pause(); resolve(); };
      vid.onended = finish;
      const cb = async (now, meta) => {
        if (done) return;
        if (!running()) { finish(); return; }
        const t = meta.mediaTime;
        if (t + 1e-3 >= next) {
          try { await onFrame(t); } catch (e) { console.error(e); }      // one bad frame must not stop the analysis
          next = Math.max(next + step, t + step * 0.5);
          // keep up: poses must come every `step` of video - slow the video down while they come further apart,
          // speed it up again quickly when they keep up (the first poses of a video are slow while the GPU warms up)
          if (last !== null && ++nPose > 5) {
            ema = 0.8 * ema + 0.2 * (t - last);          // average spacing of the poses, in seconds of video
            if (ema > step * 1.25) rate = Math.max(0.07, rate * Math.max(0.6, step * 1.1 / ema));   // browsers: >= 1/16
            else if (ema < step * 1.1) rate = Math.min(1, rate * 1.15);
            if (Math.abs(rate - vid.playbackRate) > 0.02) { try { vid.playbackRate = rate; } catch { /* out of range */ } }
          }
          last = t;
        }
        if (t >= dur - step / 2) { finish(); return; }
        vid.requestVideoFrameCallback(cb);
      };
      vid.requestVideoFrameCallback(cb);
      vid.playbackRate = 1;
      vid.play().catch(finish);
    });
  } finally {
    document.removeEventListener("visibilitychange", onVis);
    vid.onended = null;
  }
}

// While a video file is analysed: should the skeleton be drawn now? About 7 times a second - unless redrawing the
// overlay stalls the video (3 times > 250 ms until the next frame: seen on software-rendered browsers, where it
// slowed the analysis 6-fold); then never again in this analysis. Call once per pose with performance.now().
export function overlayPacer(minMs = 140) {
  let drawn = -1e9, prev = null, lastDrew = false, slow = 0;
  const pace = (now) => {
    if (prev !== null && lastDrew && now - prev > 250) slow++;
    prev = now; lastDrew = false;
    if (slow >= 3) return false;
    if (now - drawn > minMs) { drawn = now; lastDrew = true; return true; }
    return false;
  };
  pace.off = () => slow >= 3;
  return pace;
}
