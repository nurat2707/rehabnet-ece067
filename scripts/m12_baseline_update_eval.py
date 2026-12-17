"""Milestone 12 - when should the app suggest updating a patient's personal baseline, and does updating help?

The personal baseline (Milestones 4 and 9) is a snapshot of one supervised session. A patient whose range of motion
grows keeps being judged against the old, smaller range until the doctor sets a new baseline. Milestone 12 makes the
app suggest the update itself (app/server/baseline.py: update_due / update_suggestion); the doctor approves it.

Part A - the rule. Simulated patients (every REHAB24-6 person, exercise and side; counter thresholds from OTHER
people, data/processed/m9_folds.pkl). A session at range level R: one of the person's recordings (the same camera in every session of a patient) with
every annotated repetition scaled at the landmark level (Milestone 7/9 transform) to R x day factor x rep factor
(day ~ N(1, SIGMA_DAY), rep ~ N(1, 0.05)), counted by the live counter with the thresholds the app would use (personal
ones when the baseline range is limited). The session's range = median range of the counting movement over the
counted repetitions (app/server/baseline.py: session_count_rom). Scenarios:
  flat_<R>        baseline and 10 later sessions at R (the patient does not change)         -> any suggestion is false
  spike_0.4       flat at 0.4 with ONE session at 1.0 (one good day)                       -> any suggestion is false
  step_<a>_<b>    baseline + 3 sessions at a, then 8 sessions at b                          -> should suggest after the step
  gradual         0.4 rising linearly to 1.0 over 12 sessions
Rule: suggest when the last K sessions after the baseline (each with >= MIN_REPS counted repetitions) all moved at
least max(MIN_DEG, MARGIN x baseline range) more than the baseline. A grid of K / MARGIN / MIN_DEG is evaluated.

Part B - the benefit (deterministic, as scripts/m9_baseline_eval.py). Baseline from the first part of a person's
first recording at range r_b (0.4 / 0.6; doctor-approved = labelled correct). The patient has improved to full range:
  old      = that baseline, unchanged
  updated  = the same repetitions at full range, chosen as the app suggests them (all counted ones minus outliers)
  none     = no baseline
Test repetitions = the rest of the person's repetitions, at full range (correct and incorrect) and at the old range
r_b ("back to the old range" - what the patient could do before, no longer the most they can do).

Outputs: results/m12/update_sessions.csv.gz (every simulated session), update_rule_grid.csv (part A, per rule),
         update_benefit.csv, update_count.csv (part B). Chosen: K=3, MARGIN=0.3, MIN_DEG=8 (README)
Run: .venv\\Scripts\\python -P scripts/m12_baseline_update_eval.py [workers] [seeds]
"""
import os
import pickle
import sys
import warnings
import zlib

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from rehabnet.core.angles import ANGLE_NAMES  # noqa: E402
from rehabnet.core.exercises import EXERCISES, count_series  # noqa: E402
from rehabnet.core.pipeline import label_segments, segment_stream  # noqa: E402
from rehabnet.core.reps import LIVE_TAU, live_counter, match_reps, thresholds_from_reps  # noqa: E402

warnings.filterwarnings("ignore")
RES = os.path.join(ROOT, "results", "m12")
PROC = os.path.join(ROOT, "data", "processed")
MP = os.path.join(ROOT, "data", "mp_rehab24", "full_every3")
NA = len(ANGLE_NAMES)
SIGMA_DAY = (0.07, 0.12)
REP_SD = 0.05
MIN_REPS = 5
N_BL = 8

SCENARIOS = {
    "flat_0.4": [0.4] * 11, "flat_0.6": [0.6] * 11, "flat_1.0": [1.0] * 11,
    "spike_0.4": [0.4] * 3 + [1.0] + [0.4] * 7,
    "step_0.4_0.5": [0.4] * 4 + [0.5] * 8, "step_0.4_0.6": [0.4] * 4 + [0.6] * 8,
    "step_0.4_0.8": [0.4] * 4 + [0.8] * 8, "step_0.4_1.0": [0.4] * 4 + [1.0] * 8,
    "step_0.6_1.0": [0.6] * 4 + [1.0] * 8,
    "gradual": list(np.round(np.linspace(0.4, 1.0, 13), 3)),
}
STEP_AT = 4          # index of the first session after the step (index 0 = the baseline session)


def load_streams():
    d = pickle.load(open(os.path.join(PROC, "rehab24_reps.pkl"), "rb"))
    reps, streams = d["reps"], d["streams"]
    for st in streams:
        lab = {r["rep"]: r["correct"] for r in reps if r["video"] == st["video"] and r["cam"] == st["cam"]}
        st["gt_labels"] = [lab[k] for k in sorted(lab)][: len(st["gt_reps"])]
    return streams


def world(st):
    z = np.load(os.path.join(MP, f"Ex{st['ex']}", f"{st['video']}_{st['cam']}.npz"))
    W, F = z["world"].astype(float), z["frame"]
    return W, 30.0 / int(F[1] - F[0])


def scaled(W, fps, gt_reps, factors):
    """Signals with repetition i scaled to factors[i] of its range (landmark level, as scripts/m9_baseline_eval.py)."""
    from scripts.m6_build_signals import signals_from_world
    Wr = W.copy()
    for (a, b), r in zip(gt_reps, factors):
        idx = np.arange(a, min(b, len(W) - 1) + 1)
        if len(idx) < 2:
            continue
        k = max(1, len(idx) // 10)
        rest = np.nanmedian(np.concatenate([W[idx[:k]], W[idx[-k:]]]), 0)
        Wr[idx] = rest + r * (W[idx] - rest)
    return signals_from_world(Wr, fps)


def rom_of(seg, exn, side):
    c = count_series(exn, seg, side)
    return float(np.nanmax(c) - np.nanmin(c)) if len(c) and np.isfinite(c).any() else np.nan


def use_personal(pth, th):
    """app/server/baseline.py personal_thresholds: personal thresholds only for a clearly smaller range."""
    return pth if pth is not None and abs(pth.peak - pth.rest) < 0.7 * abs(th.peak - th.rest) else th


# ------------------------------------------------------------------ part A
def _traj_job(args):
    from app.server.baseline import select_baseline_reps
    exn, side, person, mine, th, seeds = args
    rows = []
    W = [world(st) for st in mine]
    for sigma in SIGMA_DAY:
        for name, levels in SCENARIOS.items():
            if sigma != SIGMA_DAY[0] and not name.startswith(("flat", "spike")):
                continue
            for seed in range(seeds):
                rng = np.random.default_rng(zlib.crc32(f"{exn}|{side}|{person}|{name}|{sigma}|{seed}".encode()))
                th_use = th
                cams = sorted({st["cam"] for st in mine})
                cam = cams[seed % len(cams)]        # a patient keeps the same camera set-up between sessions
                pool = [j for j, st in enumerate(mine) if st["cam"] == cam]
                for i, R in enumerate(levels):
                    j = pool[int(rng.integers(len(pool)))]
                    st, (Wj, fps) = mine[j], W[j]
                    day = R * max(0.5, rng.normal(1, sigma))
                    f = np.clip(day * rng.normal(1, REP_SD, len(st["gt_reps"])), 0.15, 1.15)
                    S = scaled(Wj, fps, st["gt_reps"], f)
                    segs = segment_stream(S[:, :NA], exn, side, th_use)
                    parts = [S[a:b + 1] for a, b, _ in segs]
                    if i == 0:     # the baseline session: the app's default choice of repetitions
                        keep = select_baseline_reps(parts, exn, side)[:15] if len(parts) >= 3 else []
                        chosen = [parts[k] for k in keep]
                        if len(chosen) < MIN_REPS:
                            break
                        rom = float(np.nanmedian([rom_of(p, exn, side) for p in chosen]))
                        pth = thresholds_from_reps([count_series(exn, p, side) for p in chosen], tau=LIVE_TAU)
                        th_use = use_personal(pth, th)
                    else:
                        r = [rom_of(p, exn, side) for p in parts]
                        rom = float(np.nanmedian(r)) if r else np.nan
                    rows.append(dict(exercise=exn, side=side, person=person, scenario=name, sigma=sigma, seed=seed,
                                     view=st["view"], i=i, level=R, rom=round(rom, 2), n=len(parts)))
    return rows


def first_suggestion(roms, ns, k, margin, min_deg):
    """Index of the session at which the rule first suggests an update (None = never). roms[0] = the baseline."""
    base, ok = roms[0], []
    need = base + max(min_deg, margin * base)
    for i in range(1, len(roms)):
        if ns[i] < MIN_REPS or not np.isfinite(roms[i]):
            continue                    # too few repetitions: the session is not used either way
        ok.append(roms[i] >= need)
        if len(ok) >= k and all(ok[-k:]):
            return i
    return None


def grid(df):
    out = []
    groups = [(key, g.sort_values("i")) for key, g in df.groupby(["exercise", "side", "person", "scenario", "sigma", "seed"], dropna=False)]
    for k in (2, 3, 4):
        for margin in (0.1, 0.15, 0.2, 0.25, 0.3):
            for min_deg in (5, 8, 10):
                res = {}
                for (exn, side, person, scen, sigma, seed), g in groups:
                    s = first_suggestion(g["rom"].to_numpy(), g["n"].to_numpy(), k, margin, min_deg)
                    res.setdefault((scen, sigma), []).append(s)
                row = dict(k=k, margin=margin, min_deg=min_deg)
                for (scen, sigma), lst in res.items():
                    tag = f"{scen}@{sigma}"
                    if scen.startswith(("flat", "spike")):
                        row[f"false_{tag}"] = np.mean([s is not None for s in lst])
                    elif scen.startswith("step"):
                        row[f"early_{tag}"] = np.mean([s is not None and s < STEP_AT for s in lst])
                        hit = [s - STEP_AT + 1 for s in lst if s is not None and s >= STEP_AT]
                        row[f"found_{tag}"] = len(hit) / len(lst)
                        row[f"delay_{tag}"] = float(np.median(hit)) if hit else np.nan
                    else:
                        lv = SCENARIOS["gradual"]
                        row[f"found_{tag}"] = np.mean([s is not None for s in lst])
                        row[f"level_at_{tag}"] = float(np.median([lv[s] for s in lst if s is not None])) if any(
                            s is not None for s in lst) else np.nan
                out.append(row)
    return pd.DataFrame(out)


# ------------------------------------------------------------------ part B
def _benefit_job(args):
    from app.server.baseline import select_baseline_reps
    from rehabnet.core.scoring import ReferenceModel
    from scripts.m9_baseline_eval import size_complaint
    from rehabnet.core.feedback import feedback
    exn, side, person, rb, mine_rb, mine_1, th, v1m, qm = args

    def items_of(mine):
        out = []
        for st in mine:
            S = st["S"]
            segs = segment_stream(S[:, :NA], exn, side, th)
            for (a, b, _), l in zip(segs, label_segments(segs, st["gt_reps"], st["gt_labels"])):
                out.append(dict(video=st["video"], cam=st["cam"], a=a, b=b, label=l, S=S[a:b + 1]))
        return out

    it_rb, it_1 = items_of(mine_rb), items_of(mine_1)
    first = sorted({(st["video"], st["cam"]) for st in mine_1})[0]
    bl, n_ok = [], 0
    for it in [x for x in it_rb if (x["video"], x["cam"]) == first]:
        if n_ok >= N_BL:
            break
        bl.append(it)
        n_ok += it["label"] == 1
    old = [it for it in bl if it["label"] == 1][:15]
    if len(old) < 5:
        return [], []
    cal_end = max(it["b"] for it in bl)
    span = [it for it in it_1 if (it["video"], it["cam"]) == first and it["a"] <= cal_end]
    keep = select_baseline_reps([it["S"] for it in span], exn, side)[:15] if len(span) >= 3 else []
    upd = [span[k] for k in keep]
    if len(upd) < 5:
        return [], []

    def models(chosen):
        v1p = ReferenceModel.build(exn, side, list(v1m.reps) + [it["S"][:, :NA] for it in chosen] * 3, max_refs=10_000)
        return v1p, qm.personalise([it["S"] for it in chosen], side, mode="count")

    M = {"none": (v1m, qm, False), "old": (*models(old), True), "updated": (*models(upd), True)}

    def score(it, k):
        mv, mq, personal = M[k]
        out = mv.score(it["S"][:, :NA])
        o = mq.assess(it["S"], side, v1_score=out["score"])
        tip = [] if personal else feedback(out, exn, side)
        return o["score"], o["flagged"], size_complaint(o["feedback"] if o["flagged"] else tip)

    rows = []
    for test, items in (("full", it_1), ("old_range", it_rb)):
        for it in items:
            if it["label"] is None or (it["video"] == first[0] and it["a"] <= cal_end):
                continue
            row = dict(exercise=exn, side=side, person=person, r_b=rb, test=test, label=int(it["label"]))
            for k in M:
                row[f"{k}_score"], row[f"{k}_flag"], row[f"{k}_size"] = score(it, k)
            rows.append(row)
    # counting at full range: general / old personal / updated personal thresholds
    th_of = lambda ch: use_personal(thresholds_from_reps([count_series(exn, it["S"], side) for it in ch], tau=LIVE_TAU), th)  # noqa: E731
    crow = []
    for st in mine_1:
        start = cal_end + 1 if st["video"] == first[0] else 0
        sig = count_series(exn, st["S"][start:, :NA], side)
        gt = [(ga - start, gb - start) for ga, gb in st["gt_reps"] if ga >= start]
        if not gt:
            continue
        for name, t in (("general", th), ("old", th_of(old)), ("updated", th_of(upd))):
            rc = live_counter(t)
            for x in sig:
                rc.update(x)
            crow.append(dict(exercise=exn, person=person, r_b=rb, thresholds=name, **match_reps(rc.reps, gt)))
    return rows, crow


def main():
    from multiprocessing import Pool
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    seeds = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    os.makedirs(RES, exist_ok=True)
    streams = load_streams()
    folds = pickle.load(open(os.path.join(PROC, "m9_folds.pkl"), "rb"))
    from scripts.m9_baseline_eval import scaled_signals
    S = scaled_signals()

    # part A
    jobs = []
    for (exn, side, person), (th, _) in folds["v1"].items():
        mine = [s for s in streams if s["exercise"] == exn and s["side"] == side and s["person"] == person]
        jobs.append((exn, side, person, mine, th, seeds))
    with Pool(workers) as pool:
        res = pool.map(_traj_job, jobs, chunksize=1)
    df = pd.DataFrame([x for r in res for x in r])
    df.to_csv(os.path.join(RES, "update_sessions.csv.gz"), index=False)
    g = grid(df)
    g.round(3).to_csv(os.path.join(RES, "update_rule_grid.csv"), index=False)

    # part B
    jobs = []
    for (exn, side, person), (th, v1m) in folds["v1"].items():
        own = [s for s in streams if s["exercise"] == exn and s["side"] == side and s["person"] == person]
        pack = lambda r: [dict(video=s["video"], cam=s["cam"], gt_reps=s["gt_reps"], gt_labels=s["gt_labels"],  # noqa: E731
                               S=S[(s["video"], s["cam"], r)]) for s in own]
        for rb in (0.4, 0.6):
            jobs.append((exn, side, person, rb, pack(rb), pack(1.0), th, v1m, folds["q"][(exn, person)]))
    with Pool(workers) as pool:
        res = pool.map(_benefit_job, jobs, chunksize=1)
    b = pd.DataFrame([x for r, _ in res for x in r])
    c = pd.DataFrame([x for _, cc in res for x in cc])
    out = []
    for (rb, test), gg in b.groupby(["r_b", "test"]):
        for lab, h in gg.groupby("label"):
            row = dict(r_b=rb, test=test, label=lab, reps=len(h), people=h.person.nunique())
            for k in ("none", "old", "updated"):
                row[f"{k}_flagged"] = h[f"{k}_flag"].mean()
                row[f"{k}_told_bigger"] = h[f"{k}_size"].mean()
                row[f"{k}_median_score"] = h[f"{k}_score"].median()
            out.append(row)
    pd.DataFrame(out).round(3).to_csv(os.path.join(RES, "update_benefit.csv"), index=False)
    cc = c.groupby(["r_b", "thresholds"]).apply(lambda h: pd.Series(dict(
        recall=h["tp"].sum() / h["gt"].sum(), precision=h["tp"].sum() / max(1, h["pred"].sum())))).round(3)
    cc.to_csv(os.path.join(RES, "update_count.csv"))
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 60)
    print(pd.DataFrame(out).round(3).to_string(index=False))
    print(cc)


if __name__ == "__main__":
    main()
