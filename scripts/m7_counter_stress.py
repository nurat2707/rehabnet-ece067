"""Milestone 7 - repetition counting under LIVE conditions (stress test on REHAB24-6).

Recorded videos are analysed at a fixed rate, with slow, full-range movements like the reference repetitions. A
live patient differs: the camera delivers as many frames as the device manages (often 3-10 per second with the full
pose model on a CPU, at irregular intervals), people move faster or with a smaller range than the references, and
the landmarks jitter more. Here every REHAB24-6 camera stream (MediaPipe world landmarks) is fed frame by frame to
the live engine (app/server/engine.py) under such conditions, and the counted repetitions are matched to the
annotated ones (a counted repetition matches an annotated one if its peak lies inside it).

Counter thresholds come from OTHER people (leave-one-person-out), as for a new patient.
Conditions (combinable): speed (x1.5 = 50 % faster), range (0.6 = 60 % of the movement), fps (frames per second
reaching the server, with +-30 % timing jitter), noise (landmark jitter in metres), idle (standing still, should give
0 reps). Output: results/m7/counter_stress_<tag>.csv and printed recall / precision / exact-count per condition.
Run: .venv\\Scripts\\python -P scripts/m7_counter_stress.py [tag]
"""
import os
import pickle
import sys
import warnings

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app.server.engine import LiveSession  # noqa: E402
from rehabnet.core.angles import angle_matrix, to_common  # noqa: E402
from rehabnet.core.exercises import EXERCISES, REHAB24, angle_index, count_value, side_from_subtype  # noqa: E402
from rehabnet.core.reps import thresholds_from_reps  # noqa: E402

warnings.filterwarnings("ignore")
MP = os.path.join(ROOT, "data", "mp_rehab24", "full_every3")
RES = os.path.join(ROOT, "results", "m7")

CONDITIONS = {
    "as recorded (10 fps)": dict(),
    "faster x1.5": dict(speed=1.5),
    "faster x2": dict(speed=2.0),
    "smaller range 0.6": dict(rng=0.6),
    "smaller range 0.4": dict(rng=0.4),
    "low fps 5 (jitter)": dict(fps=5),
    "low fps 3 (jitter)": dict(fps=3),
    "noisy landmarks (0.5 cm)": dict(noise=0.005),
    "live combo: x1.5, range 0.6, 5 fps, noise": dict(speed=1.5, rng=0.6, fps=5, noise=0.003),
    "very low fps 1.5 (slow laptop)": dict(fps=1.5),
    "idle, 0.35 cm jitter (false counts)": dict(idle=True, noise=0.0035),
    "real pre-exercise period (false counts)": dict(pre=True),
}


class Probe(LiveSession):
    """Live session that records the time of every 10 Hz sample and skips the (slow) scoring."""
    def __post_init__(self):
        super().__post_init__()
        self.sample_t = []

    def _sample(self, w):
        """Same as LiveSession._sample for counting (smoothing, angles, counter), without scoring."""
        self.sample_t.append(self._next_t - 100.0)
        sm = self._filter(w)
        a = angle_matrix(to_common(sm[None], "mediapipe"), up=np.array([0.0, -1.0, 0.0]))[0]
        self.counter.update(count_value(self.exercise, a, self.side))
        return []

    def _score(self, rep):
        return dict(type="rep_scored")


class LegacyProbe(Probe):
    """The engine's frame handling BEFORE Milestone 7: gaps > 500 ms resynchronised, short gaps filled by repeating
    the latest pose (no interpolation)."""
    def add_frame(self, t_ms, world):
        if world is None:
            return []
        if self._next_t is None:
            self._next_t = t_ms
        if t_ms < self._next_t - 1000:
            self._next_t = t_ms
        if t_ms < self._next_t:
            return []
        if t_ms - self._next_t > 500:
            self._next_t = t_ms
        while self._next_t <= t_ms:
            self._next_t += 1000.0 / 10
            self._sample(np.asarray(world, float))
        return []


def stream_frames(z, seg, cond, seed):
    """(t_ms, world or None) of one stream under a condition, + annotated reps as (t0, t1) in ms."""
    rng = np.random.default_rng(seed)
    F, W = z["frame"], z["world"].astype(float)
    speed = cond.get("speed", 1.0)
    t = F * 1000.0 / 30 / speed
    gt = [(a * 1000 / 30 / speed, b * 1000 / 30 / speed) for a, b in zip(seg.first_frame, seg.last_frame)]
    if cond.get("rng", 1.0) != 1.0:
        W = W.copy()
        for a, b in zip(seg.first_frame, seg.last_frame):
            idx = np.where((F >= a) & (F <= b))[0]
            if len(idx) < 2:
                continue
            k = max(1, len(idx) // 10)
            rest = np.nanmedian(np.concatenate([W[idx[:k]], W[idx[-k:]]]), 0)    # pose at the start/end of the rep
            W[idx] = rest + cond["rng"] * (W[idx] - rest)
    if cond.get("idle"):
        W = np.repeat(W[np.where(~np.isnan(W).all((1, 2)))[0][:1]], len(W), 0)   # standing still, no movement
    if cond.get("noise"):
        W = W + rng.normal(0, cond["noise"], W.shape)
    if cond.get("fps"):
        # resample to an irregular camera clock: frames every 1/fps s +- 30 %, latest pose at that time
        dt = 1000.0 / cond["fps"]
        ts, x = [], t[0]
        while x <= t[-1]:
            ts.append(x)
            x += dt * rng.uniform(0.7, 1.3)
        idx = np.clip(np.searchsorted(t, ts, side="right") - 1, 0, len(t) - 1)
        t, W = np.array(ts), W[idx]
    if cond.get("pre"):
        # the real recording before the first repetition: getting ready, fidgeting - every count is a false one
        keep = t < (seg.first_frame.min() - 15) * 1000.0 / 30
        t, W = t[keep], W[keep]
    out = [(float(tt), None if np.isnan(w).all() else w.tolist()) for tt, w in zip(t, W)]
    if cond.get("idle") or cond.get("pre"):
        gt = []
    return out, gt


VARIANTS = {
    # name: (engine frame handling, counter, smoothing tau of counter + thresholds)
    "before": ("legacy", "fixed", 0.8),
    "interp_fixed_tau0.8": ("interp", "fixed", 0.8),
    "interp_fixed_tau0.3": ("interp", "fixed", 0.3),
    "interp_adaptive_tau0.3": ("interp", "adaptive", 0.3),
    "interp_adaptive_tau0.5": ("interp", "adaptive", 0.5),
    "interp_adaptive_tau0.4": ("interp", "adaptive", 0.4),
    "app": ("interp", "live", 0.4),          # exactly what the app runs (rehabnet.core.reps.live_counter)
}


def _job(args):
    """All conditions for one recording (both cameras)."""
    from rehabnet.core.reps import AdaptiveRepCounter, RepCounter, RepThresholds, live_counter
    vid, exid, seg, th0, variant, conditions, counter_kw = args
    engine, counter, tau = VARIANTS[variant]
    th = RepThresholds(th0["rest"], th0["peak"], tau=tau)
    exn, side, person = REHAB24[int(exid)], side_from_subtype(seg.exercise_subtype.iloc[0]), int(seg.person_id.iloc[0])
    rows = []
    for cam in ("c17", "c18"):
        z = np.load(os.path.join(MP, f"Ex{exid}", f"{vid}_{cam}.npz"))
        for cname, cond in conditions.items():
            frames, gt = stream_frames(z, seg, cond, seed=abs(hash((vid, cam, cname))) % 2**32)
            if len(frames) < 2:
                continue
            live = (LegacyProbe if engine == "legacy" else Probe)(exn, side, 100, thresholds=th)
            live.counter = (AdaptiveRepCounter(th, **counter_kw) if counter == "adaptive" else
                            live_counter(th, **counter_kw) if counter == "live" else RepCounter(th))
            for tt, w in frames:
                live.add_frame(tt, w)
            st = live.sample_t
            peaks = [st[r.peak] for r in live.counter.reps if r.peak < len(st)]
            used, tp = set(), 0
            for p in peaks:
                for k, (a, b) in enumerate(gt):
                    if k not in used and a - 150 <= p <= b + 150:
                        used.add(k)
                        tp += 1
                        break
            rows.append(dict(condition=cname, exercise=exn, video=vid, cam=cam, person=person, gt=len(gt),
                             counted=len(peaks), tp=tp, minutes=(frames[-1][0] - frames[0][0]) / 60000))
    return rows


def run(variant="before", conditions=CONDITIONS, workers=8, counter_kw=None, tag=None):
    from multiprocessing import Pool
    seg_all = pd.read_csv(os.path.join(ROOT, "data", "rehab24_6", "Segmentation.csv"), sep=";")
    reps = pickle.load(open(os.path.join(ROOT, "data", "processed", "rehab24_reps.pkl"), "rb"))["reps"]
    tau = VARIANTS[variant][2]
    th_cache, jobs = {}, []
    for (vid, exid), seg in seg_all.groupby(["video_id", "exercise_id"]):
        exn, side, person = REHAB24[int(exid)], side_from_subtype(seg.exercise_subtype.iloc[0]), int(seg.person_id.iloc[0])
        key = (exn, side, person)
        if key not in th_cache:   # counter thresholds from OTHER people's correct repetitions
            idx = angle_index(EXERCISES[exn].count_angle, side)
            th = thresholds_from_reps([np.nanmean(r["mp"][:, idx], 1) for r in reps if r["exercise"] == exn
                                       and r["side"] == side and r["person"] != person and r["correct"]], tau=tau)
            th_cache[key] = dict(rest=th.rest, peak=th.peak)
        jobs.append((vid, exid, seg.sort_values("repetition_number"), th_cache[key], variant, conditions, counter_kw or {}))
    with Pool(workers) as pool:
        rows = [r for rr in pool.map(_job, jobs, chunksize=1) for r in rr]
    df = pd.DataFrame(rows)
    os.makedirs(RES, exist_ok=True)
    tag = tag or variant
    df.to_csv(os.path.join(RES, f"counter_stress_{tag}.csv"), index=False)
    return summarise(df, tag)


def summarise(df, tag):
    out = []
    for c, g in df.groupby("condition", sort=False):
        n_gt, n_c, tp = g["gt"].sum(), g["counted"].sum(), g["tp"].sum()
        idle = n_gt == 0
        out.append(dict(variant=tag, condition=c, annotated=n_gt, counted=n_c,
                        recall=np.nan if idle else tp / n_gt,
                        precision=np.nan if idle else tp / max(n_c, 1),
                        exact_sets=np.nan if idle else (g["counted"] == g["gt"]).mean(),
                        within1=np.nan if idle else ((g["counted"] - g["gt"]).abs() <= 1).mean(),
                        false_per_min=n_c / g["minutes"].sum() if idle else np.nan))
    s = pd.DataFrame(out)
    pd.set_option("display.width", 250)
    print(s.round(3).to_string())
    return s


if __name__ == "__main__":
    variant = sys.argv[1] if len(sys.argv) > 1 else "before"
    only = sys.argv[2].split(",") if len(sys.argv) > 2 and sys.argv[2] else None
    conds = {k: v for k, v in CONDITIONS.items() if only is None or any(o in k for o in only)}
    kw = dict(a.split("=") for a in sys.argv[3:])
    kw = {k: float(v) for k, v in kw.items()}
    run(variant, conds, counter_kw=kw, tag=variant + "".join(f"_{k}{v}" for k, v in kw.items()))
