"""Half repetitions: why they scored as well as full ones, and the check that now catches them.

Every REHAB24-6 repetition is scored by models trained on the OTHER people (data/processed/m9_folds.pkl, as in
scripts/m9_baseline_eval.py): the physiotherapist-labelled correct and incorrect repetitions, and the correct ones
with a mistake put in at the landmark level (scripts/m8_custom_eval.py: half the range, 20 deg forward lean, 15 deg
sideways lean, twice as fast).

Finding: half repetitions scored HIGHER than full ones (median 91 vs 82) and were flagged less often - the general
model judges posture, and people's normal range differs too much for a general range limit. What separates a half
repetition is the patient's OWN movement: compared with their recent full repetitions in the same session
(app/server/engine.py LiveSession._smaller_than_usual: < 60 % (leg abduction 50 %) of the median of the last 8 full
repetitions, from the 4th repetition on) -> flagged, score below 60, "Squat deeper - this one moved 40 deg, your others about 85 deg".

Outputs: results/m11/half_rep_scores.csv (per repetition), results/m11/half_rep_summary.csv
Run: .venv\\Scripts\\python -P scripts/m11_half_rep_eval.py
"""
import os
import pickle
import sys
import warnings

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
warnings.filterwarnings("ignore")
from app.server.engine import HALF_REP_MIN_PREV, half_rep_fraction  # noqa: E402
from rehabnet.core.angles import ANGLE_NAMES  # noqa: E402
from rehabnet.core.exercises import EXERCISES, count_series  # noqa: E402

NA = len(ANGLE_NAMES)
PROC = os.path.join(ROOT, "data", "processed")
RES = os.path.join(ROOT, "results", "m11")
KINDS = ["none", "range_half", "lean_fwd", "lean_side", "fast_x2"]


def rom(S, a, b, ex, side):
    if b - a < 4:
        return np.nan
    x = count_series(ex, S[a: b + 1, :NA], side)
    return float(np.nanpercentile(x, 95) - np.nanpercentile(x, 5)) if np.isfinite(x).any() else np.nan


def own_check(seq, exercise):
    """The live rule on a session's repetition sizes, in order: flagged as much smaller than the usual movement."""
    full, out = [], []
    for r in seq:
        if not np.isfinite(r):
            out.append(False)
            continue
        f = len(full) >= HALF_REP_MIN_PREV and r < half_rep_fraction(exercise) * np.median(full[-8:])
        out.append(bool(f))
        if not f:
            full.append(r)
    return out


def main():
    os.makedirs(RES, exist_ok=True)
    F = pickle.load(open(os.path.join(PROC, "m9_folds.pkl"), "rb"))
    d = pickle.load(open(os.path.join(PROC, "rehab24_reps.pkl"), "rb"))
    sig = pickle.load(open(os.path.join(PROC, "rehab24_signals.pkl"), "rb"))["streams"]
    inj = pickle.load(open(os.path.join(PROC, "m8_injected_signals.pkl"), "rb"))
    rows = []
    for st in d["streams"]:
        lab = {r["rep"]: r["correct"] for r in d["reps"] if r["video"] == st["video"] and r["cam"] == st["cam"]}
        labels = [lab[k] for k in sorted(lab)][: len(st["gt_reps"])]
        exn, side, person = st["exercise"], st["side"], st["person"]
        if (exn, side, person) not in F["v1"] or (exn, person) not in F["q"]:
            continue
        ref, q, ex = F["v1"][(exn, side, person)][1], F["q"][(exn, person)], EXERCISES[exn]
        S0 = sig[(st["video"], st["cam"])]
        r0 = [rom(S0, a, b, ex, side) for a, b in st["gt_reps"]]
        for kind in KINDS:
            S = S0 if kind == "none" else inj[(st["video"], st["cam"], kind)]
            for k, ((a, b), lab_k) in enumerate(zip(st["gt_reps"], labels)):
                if b - a < 4 or (kind != "none" and lab_k != 1):
                    continue
                seg = S[a: b + 1]
                o = q.assess(seg, side, ref.score(seg[:, :NA])["score"])
                rk = rom(S, a, b, ex, side)
                # this one repetition changed, the rest of the session as performed
                own = own_check(r0[:k] + [rk] + r0[k + 1:], exn)[k]
                rows.append(dict(exercise=exn, view=st["view"], person=person, video=st["video"], cam=st["cam"], rep=k,
                                 kind=kind if kind != "none" else ("correct" if lab_k == 1 else "incorrect"),
                                 score=o["score"], flagged=o["flagged"], own_small=own, rom=rk))
    R = pd.DataFrame(rows)
    R.to_csv(os.path.join(RES, "half_rep_scores.csv"), index=False)
    R["score_after"] = np.where(R.own_small, np.minimum(R.score, 59.0), R.score)
    R["flagged_after"] = R.flagged | R.own_small

    def summ(g):
        return pd.Series(dict(reps=len(g), flagged_before=g.flagged.mean(), flagged_after=g.flagged_after.mean(),
                              score80_before=(g.score >= 80).mean(), score80_after=(g.score_after >= 80).mean(),
                              median_before=g.score.median(), median_after=g.score_after.median()))
    S = R.groupby("kind").apply(summ).loc[["correct", "incorrect", "range_half", "lean_fwd", "lean_side", "fast_x2"]]
    S.to_csv(os.path.join(RES, "half_rep_summary.csv"))
    pd.set_option("display.width", 200)
    print(S.round(3).to_string())
    print(R[R.kind.isin(["correct", "range_half"])].groupby(["exercise", "kind"]).apply(summ)[
        ["flagged_before", "flagged_after", "median_before", "median_after"]].round(2).to_string())


if __name__ == "__main__":
    main()
