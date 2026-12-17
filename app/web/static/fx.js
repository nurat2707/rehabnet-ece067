// Micro-interactions: click ripples, a cursor spotlight on cards, magnetic big buttons, numbers that count up, a
// cursor-following tab underline and confetti for a great session. Pure decoration: everything here is skipped when the
// user asks the system for reduced motion, and nothing in the app depends on it.
const reduced = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const fine = () => window.matchMedia("(hover: hover) and (pointer: fine)").matches;

// ------------------------------------------------------------------ ripple on press
const RIPPLE = ".btn, .seg button, .tabs button, .sb-link, .list-item.click, tr.click, .choice label";
document.addEventListener("pointerdown", (e) => {
  if (reduced() || e.button !== 0) return;
  const el = e.target.closest(RIPPLE);
  if (!el || el.disabled) return;
  const host = el.tagName === "TR" ? el.firstElementChild : el;     // a table row cannot hold a span: use its first cell
  if (!host) return;
  const r = host.getBoundingClientRect();
  const d = Math.max(el.getBoundingClientRect().width, r.height) * 2.2;
  const box = document.createElement("span");                         // clips the ripple to the element's shape
  box.className = "ripple-box";
  const s = document.createElement("span");
  s.className = "ripple";
  s.style.cssText = `width:${d}px;height:${d}px;left:${e.clientX - r.left - d / 2}px;top:${e.clientY - r.top - d / 2}px`;
  box.appendChild(s);
  host.classList.add("ripple-host");
  host.appendChild(box);
  s.addEventListener("animationend", () => box.remove());
}, { passive: true });

// ------------------------------------------------------------------ spotlight + magnetic buttons (mouse only)
const SPOT = ".kpi, .ex-card, .card, .login-card";
let raf = 0, last = null;
document.addEventListener("pointermove", (e) => {
  if (reduced() || !fine()) return;
  last = e;
  if (raf) return;
  raf = requestAnimationFrame(() => {
    raf = 0;
    const ev = last;
    const card = ev.target.closest && ev.target.closest(SPOT);
    if (card) {
      const r = card.getBoundingClientRect();
      card.style.setProperty("--mx", `${ev.clientX - r.left}px`);
      card.style.setProperty("--my", `${ev.clientY - r.top}px`);
    }
    const mag = ev.target.closest && ev.target.closest(".btn.big, .btn.magnet");
    document.querySelectorAll(".btn.is-magnet").forEach((b) => {
      if (b !== mag) { b.classList.remove("is-magnet"); b.style.removeProperty("--tx"); b.style.removeProperty("--ty"); }
    });
    if (mag && !mag.disabled) {
      const r = mag.getBoundingClientRect();
      mag.classList.add("is-magnet");
      mag.style.setProperty("--tx", `${((ev.clientX - r.left) / r.width - 0.5) * 8}px`);
      mag.style.setProperty("--ty", `${((ev.clientY - r.top) / r.height - 0.5) * 6}px`);
    }
  });
}, { passive: true });

// ------------------------------------------------------------------ tabs: a sliding underline that follows the active tab
function placeInk(tabs) {
  let ink = tabs.querySelector(".tab-ink");
  if (!ink) {
    ink = document.createElement("span");
    ink.className = "tab-ink";
    tabs.appendChild(ink);
  }
  const a = tabs.querySelector("button.active");
  if (!a) { ink.style.opacity = "0"; return; }
  ink.style.opacity = "1";
  ink.style.width = `${a.offsetWidth}px`;
  ink.style.transform = `translateX(${a.offsetLeft}px)`;
}

// ------------------------------------------------------------------ numbers count up when they appear
function countUp(el) {
  if (el.dataset.counted) return;
  el.dataset.counted = "1";
  const node = [...el.childNodes].find((n) => n.nodeType === 3 && n.textContent.trim());
  if (!node) return;
  const txt = node.textContent;
  const m = txt.match(/^(\s*)(-?\d+(?:\.\d+)?)(.*)$/s);
  if (!m) return;
  const end = parseFloat(m[2]), dec = (m[2].split(".")[1] || "").length;
  if (!isFinite(end) || Math.abs(end) < 2) return;
  const t0 = performance.now(), dur = 700;
  const step = (t) => {
    const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
    node.textContent = `${m[1]}${(end * e).toFixed(dec)}${m[3]}`;
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

const within = (root, sel) => [...(root.matches(sel) ? [root] : []), ...root.querySelectorAll(sel)];
function enhance(root) {
  if (!(root instanceof Element)) return;
  if (!reduced()) within(root, ".kpi-value, .ring-label b").forEach(countUp);
  within(root, ".tabs").forEach((t) => {
    if (t.dataset.ink) return;
    t.dataset.ink = "1";
    requestAnimationFrame(() => placeInk(t));
    new MutationObserver(() => placeInk(t)).observe(t, { subtree: true, attributes: true, attributeFilter: ["class"] });
  });
}
new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach(enhance))).observe(document.body, { childList: true, subtree: true });
window.addEventListener("resize", () => document.querySelectorAll(".tabs").forEach(placeInk));
enhance(document.body);

// ------------------------------------------------------------------ confetti
export function celebrate({ count = 140, colors = ["#0d7a71", "#2dd4bf", "#f79009", "#155eef", "#7a5af8", "#17b26a"] } = {}) {
  if (reduced()) return;
  const c = document.createElement("canvas");
  c.className = "confetti";
  const dpr = window.devicePixelRatio || 1;
  c.width = innerWidth * dpr;
  c.height = innerHeight * dpr;
  document.body.appendChild(c);
  const g = c.getContext("2d");
  g.scale(dpr, dpr);
  const parts = Array.from({ length: count }, (_, i) => {
    const left = i % 2 === 0;                           // two cannons, bottom left and bottom right
    const a = (left ? -60 : -120) * Math.PI / 180 + (Math.random() - 0.5) * 0.9;
    const v = 9 + Math.random() * 9;
    return { x: left ? 0 : innerWidth, y: innerHeight * 0.85, vx: Math.cos(a) * v, vy: Math.sin(a) * v,
      w: 6 + Math.random() * 6, h: 4 + Math.random() * 4, r: Math.random() * 6, vr: (Math.random() - 0.5) * 0.4,
      color: colors[i % colors.length] };
  });
  const t0 = performance.now();
  const frame = (t) => {
    const age = (t - t0) / 1000;
    g.clearRect(0, 0, innerWidth, innerHeight);
    g.globalAlpha = Math.max(0, 1 - Math.max(0, age - 1.8) / 1.2);
    for (const p of parts) {
      p.vy += 0.32; p.vx *= 0.985; p.vy *= 0.985;
      p.x += p.vx; p.y += p.vy; p.r += p.vr;
      g.save();
      g.translate(p.x, p.y);
      g.rotate(p.r);
      g.fillStyle = p.color;
      g.fillRect(-p.w / 2, -p.h / 2, p.w, p.h * Math.abs(Math.cos(p.r * 2)));
      g.restore();
    }
    if (age < 3) requestAnimationFrame(frame); else c.remove();
  };
  requestAnimationFrame(frame);
}
