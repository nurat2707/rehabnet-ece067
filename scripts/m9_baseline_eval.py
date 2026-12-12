"""Milestone 9 - does the personal baseline work with scoring v2, for patients with a limited range of motion?

The baseline (Milestone 4) exists so that a patient whose comfortable, doctor-approved range is smaller than the
reference is judged against their OWN movement. Since scoring v2 (Milestone 6) the shown score and feedback come from
the quality model + range guard, which compare with REHAB24-6 people only. This script measures what happens.

Simulated patients (leave-one-person-out, live repetition counter as in the app): every REHAB24-6 recording of a
person, with each annotated repetition scaled at the landmark level to `r` of its range (1.0 / 0.6 / 0.4; the
Milestone 7 "smaller range" transform: every landmark moves r times as far from the pose at the start of the rep).
Counter thresholds, v1 references and the v2 model come only from OTHER people.

  baseline session = the person's first recording (camera c17), until N_BL correct repetitions were counted
  test             = all the person's other counted repetitions (same side), excluding those repetitions in both cameras

Baseline rules:
  old : repetitions scoring >= 50 (the app's MIN_SCORE before this change); needs >= 5, else no baseline can be set
  new : the repetitions the doctor approves (here: the ones the physiotherapist labelled correct)
Scoring methods on the test repetitions:
  none     : no baseline (general v1 + general v2)
  old      : what the app did with a baseline: v1 with personal references, v2 general (if the old rule allowed one)
  new_<m>  : v1 with personal references + v2 personalised (QualityModel.personalise, mode m)
Counting: recall on the test part with the general counter thresholds vs personal thresholds (old / new rule).
Outputs: results/m9/baseline_reps.csv, baseline_summary.csv, baseline_count.csv
Run: .venv\\Scripts\\python -P scripts/m9_baseline_eval.py [workers]
"""
import os
import pickle
import sys
import warnings

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from rehabnet.core.angles import ANGLE_NAMES  # noqa: E402
from rehabnet.core.exercises import EXERCISES, angle_index  # noqa: E402
from rehabnet.core.pipeline import label_segments, segment_stream  # noqa: E402
from rehabnet.core.reps import LIVE_TAU, live_counter, match_reps, thresholds_from_reps  # noqa: E402

warnings.filterwarnings("ignore")
RES = os.path.join(ROOT, "results", "m9")
PROC = os.path.join(ROOT, "data", "processed")
MP = os.path.join(ROOT, "data", "mp_rehab24", "full_every3")
RANGES = (1.0, 0.6, 0.4)
N_BL = 8
NA = len(ANGLE_NAMES)
MODES = ("all", "moving", "count")


# ------------------------------------------------------------------ data
def scaled_signals():
    """{(video, cam, r): (T, SIGNAL_NAMES)} - signals of every stream with its annotated repetitions scaled to r."""
    path = os.path.join(PROC, "m9_scaled_signals.pkl")
    if os.path.exists(path):
        return pickle.load(open(path, "rb"))
    from scripts.m6_build_signals import signals_from_world
    d = pickle.load(open(os.path.join(PROC, "rehab24_reps.pkl"), "rb"))
    base = pickle.load(open(os.path.join(PROC, "rehab24_signals.pkl"), "rb"))["streams"]
    out = {}
    for st in d["streams"]:
        z = np.load(os.path.join(MP, f"Ex{st['ex']}", f"{st['video']}_{st['cam']}.npz"))
        W, F = z["world"].astype(float), z["frame"]
        fps = 30.0 / int(F[1] - F[0])
        for r in RANGES:
            if r == 1.0:
                out[(st["video"], st["cam"], r)] = base[(st["video"], st["cam"])]
                continue
            Wr = W.copy()
            for a, b in st["gt_reps"]:
                idx = np.arange(a, min(b, len(W) - 1) + 1)
                if len(idx) < 2:
                    continue
                k = max(1, len(idx) // 10)
                rest = np.nanmedian(np.concatenate([W[idx[:k]], W[idx[-k:]]]), 0)
                Wr[idx] = rest + r * (W[idx] - rest)
            out[(st["video"], st["cam"], r)] = signals_from_world(Wr, fps)
        print("signals", st["video"], st["cam"], flush=True)
    pickle.dump(out, open(path, "wb"))
    return out


def fold_models():
    """Per (exercise, side, person): counter thresholds + v1 references from OTHER people; per (exercise, person):
    the v2 quality model trained on OTHER people (exactly as scripts/m6_quality_eval.py)."""
    path = os.path.join(PROC, "m9_folds.pkl")
    if os.path.exists(path):
        return pickle.load(open(path, "rb"))
    from rehabnet.core.quality import QualityModel
    from rehabnet.core.scoring import ReferenceModel
    d = pickle.load(open(os.path.join(PROC, "rehab24_reps.pkl"), "rb"))
    reps, streams = d["reps"], d["streams"]
    rows = pickle.load(open(os.path.join(PROC, "m6_segments_v1.pkl"), "rb"))
    sig = pickle.load(open(os.path.join(PROC, "rehab24_signals.pkl"), "rb"))["streams"]
    v1, q = {}, {}
    for (exn, side, person) in sorted({(s["exercise"], s["side"], s["person"]) for s in streams}, key=str):
        idx = angle_index(EXERCISES[exn].count_angle, side)
        th = thresholds_from_reps([np.nanmean(r["mp"][:, idx], 1) for r in reps if r["exercise"] == exn
                                   and r["side"] == side and r["person"] != person and r["correct"]], tau=LIVE_TAU)
        src = []
        for o in streams:
            if o["exercise"] == exn and o["side"] == side and o["person"] != person:
                lab = {r["rep"]: r["correct"] for r in reps if r["video"] == o["video"] and r["cam"] == o["cam"]}
                gl = [lab[k] for k in sorted(lab)][: len(o["gt_reps"])]
                segs = segment_stream(o["mp"], exn, side, th)
                src += [o["mp"][a:b + 1] for (a, b, _), l in zip(segs, label_segments(segs, o["gt_reps"], gl)) if l == 1]
        v1[(exn, side, person)] = (th, ReferenceModel.build(exn, side, src, max_refs=80))
        if (exn, person) not in q:
            tr = [(sig[(r["video"], r["cam"])][r["start"]: r["end"] + 1], r["side"], int(r["label"]), r["person"], r["v1_score"])
                  for r in rows if r["exercise"] == exn and r["label"] is not None and r["person"] != person]
            q[(exn, person)] = QualityModel.fit(exn, tr)
        print("fold", exn, side, person, len(src), flush=True)
    out = dict(v1=v1, q=q)
    pickle.dump(out, open(path, "wb"))
    return out


# ------------------------------------------------------------------ one simulated patient
def size_complaint(msgs):
    """Feedback asking for a bigger movement (what a limited-range patient should not hear after a baseline)."""
    return any(m["code"] in ("guard:movement", "rom") or any(w in m["text"] for w in (
        "higher", "further", "deeper", "lower into", "Bend your", "bigger", "more to bring")) for m in msgs)


def _job(args):
    from rehabnet.core.feedback import feedback
    from rehabnet.core.scoring import ReferenceModel
    exn, side, person, r, mine, th, v1m, qm = args
    ex = EXERCISES[exn]
    idx = angle_index(ex.count_angle, side)
    items = []   # counted repetitions of this person: (stream key, a, b, label, peak, S)
    for st in mine:
        S = st["S"]
        segs = segment_stream(S[:, :NA], exn, side, th)
        for (a, b, rep), l in zip(segs, label_segments(segs, st["gt_reps"], st["gt_labels"])):
            items.append(dict(video=st["video"], cam=st["cam"], a=a, b=b, label=l, S=S[a:b + 1]))
    first = sorted({(st["video"], st["cam"]) for st in mine})[0]
    # the supervised session: counted repetitions of the first recording until N_BL correct ones were done
    bl_items, n_ok = [], 0
    for it in [it for it in items if (it["video"], it["cam"]) == first]:
        if n_ok >= N_BL:
            break
        bl_items.append(it)
        n_ok += it["label"] == 1
    if len(bl_items) < 5:
        return [], []
    cal_end = max(it["b"] for it in bl_items)

    def score(it, model, quality, personal=False):
        """As app/server/engine.py: flagged -> v2 feedback; good -> v1 size tip, except with a personal baseline."""
        out = model.score(it["S"][:, :NA])
        msgs = feedback(out, exn, side)
        o = quality.assess(it["S"], side, v1_score=out["score"])
        tip = [] if personal else msgs
        return o["score"], o["flagged"], size_complaint(o["feedback"] if o["flagged"] else tip)

    for it in bl_items:
        it["score_none"] = score(it, v1m, qm)[0]
    # old rule: score >= 50, at least 5, best 15
    old = sorted([it for it in bl_items if it["score_none"] >= 50], key=lambda x: -x["score_none"])[:15]
    old_ok = len(old) >= 5
    # new rule: doctor-approved (= labelled correct) minus outliers
    appr = [it for it in bl_items if it["label"] == 1]
    new = appr[:15]          # the doctor's ticks are used as given (app/server/baseline.py, MAX_REPS)
    new_ok = len(new) >= 5
    models = {"none": (v1m, qm)}
    if old_ok:
        models["old"] = (ReferenceModel.build(exn, side, list(v1m.reps) + [it["S"][:, :NA] for it in old] * 3, max_refs=10_000), qm)
    if new_ok:
        v1p = ReferenceModel.build(exn, side, list(v1m.reps) + [it["S"][:, :NA] for it in new] * 3, max_refs=10_000)
        for m in MODES:
            models[f"new_{m}"] = (v1p, qm.personalise([it["S"] for it in new], side, mode=m))
    rows = []
    for it in items:
        if it["label"] is None or (it["video"] == first[0] and it["a"] <= cal_end):
            continue
        row = dict(exercise=exn, side=side, person=person, r=r, video=it["video"], cam=it["cam"], label=int(it["label"]),
                   old_ok=old_ok, new_ok=new_ok, n_old=len(old), n_new=len(new))
        for k in ("none", "old") + tuple(f"new_{m}" for m in MODES):
            mv, mq = models.get(k) or models["none"]     # no baseline could be set -> the patient gets the default
            row[f"{k}_score"], row[f"{k}_flag"], row[f"{k}_size"] = score(it, mv, mq, personal=k.startswith("new") and k in models)
        rows.append(row)
    # counting on the test part of each stream: general vs personal thresholds
    count_rows = []
    sig_bl = [np.nanmean(it["S"][:, idx], 1) for it in bl_items]
    th_old = thresholds_from_reps([np.nanmean(it["S"][:, idx], 1) for it in old]) if old_ok else None
    th_new = thresholds_from_reps([np.nanmean(it["S"][:, idx], 1) for it in new], tau=LIVE_TAU) if new_ok else None
    use = lambda t: t if t is not None and abs(t.peak - t.rest) < 0.7 * abs(th.peak - th.rest) else th  # noqa: E731
    for st in mine:
        start = cal_end + 1 if st["video"] == first[0] else 0
        sig = np.nanmean(st["S"][start:, idx], 1)
        gt = [(ga - start, gb - start) for ga, gb in st["gt_reps"] if ga >= start]
        if not gt:
            continue
        for name, t in (("general", th), ("old", use(th_old)), ("new", use(th_new))):
            rc = live_counter(t)
            for x in sig:
                rc.update(x)
            m = match_reps(rc.reps, gt)
            count_rows.append(dict(exercise=exn, person=person, r=r, video=st["video"], cam=st["cam"], thresholds=name, **m))
    del sig_bl
    return rows, count_rows


def summarise(df):
    out = []
    methods = ("none", "old") + tuple(f"new_{m}" for m in MODES)
    for (r, exn), g in list(df.groupby(["r", "exercise"])) + [((r, "ALL"), g) for r, g in df.groupby("r")]:
        ok, bad = g[g.label == 1], g[g.label == 0]
        row = dict(r=r, exercise=exn, correct=len(ok), incorrect=len(bad),
                   old_baseline_possible=g.drop_duplicates(["person", "side"]).old_ok.mean(),
                   new_baseline_possible=g.drop_duplicates(["person", "side"]).new_ok.mean())
        for k in methods:
            row[f"{k}_correct_good"] = 1 - ok[f"{k}_flag"].mean()
            row[f"{k}_incorrect_corrected"] = bad[f"{k}_flag"].mean()
            row[f"{k}_correct_told_bigger"] = ok[f"{k}_size"].mean()
            row[f"{k}_mean_score_correct"] = ok[f"{k}_score"].mean()
        out.append(row)
    return pd.DataFrame(out)


def main():
    from multiprocessing import Pool
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    os.makedirs(RES, exist_ok=True)
    S = scaled_signals()
    folds = fold_models()
    d = pickle.load(open(os.path.join(PROC, "rehab24_reps.pkl"), "rb"))
    reps, streams = d["reps"], d["streams"]
    for st in streams:
        lab = {r["rep"]: r["correct"] for r in reps if r["video"] == st["video"] and r["cam"] == st["cam"]}
        st["gt_labels"] = [lab[k] for k in sorted(lab)][: len(st["gt_reps"])]
    jobs = []
    for (exn, side, person), (th, v1m) in folds["v1"].items():
        for r in RANGES:
            mine = [dict(video=s["video"], cam=s["cam"], gt_reps=s["gt_reps"], gt_labels=s["gt_labels"],
                         S=S[(s["video"], s["cam"], r)]) for s in streams
                    if s["exercise"] == exn and s["side"] == side and s["person"] == person]
            jobs.append((exn, side, person, r, mine, th, v1m, folds["q"][(exn, person)]))
    with Pool(workers) as pool:
        res = pool.map(_job, jobs, chunksize=1)
    df = pd.DataFrame([x for rr, _ in res for x in rr])
    cdf = pd.DataFrame([x for _, cc in res for x in cc])
    df.to_csv(os.path.join(RES, "baseline_reps.csv"), index=False)
    s = summarise(df)
    s.round(3).to_csv(os.path.join(RES, "baseline_summary.csv"), index=False)
    c = cdf.groupby(["r", "thresholds"]).apply(lambda g: pd.Series(dict(
        recall=g["tp"].sum() / g["gt"].sum(), precision=g["tp"].sum() / max(1, g["pred"].sum())))).round(3)
    c.to_csv(os.path.join(RES, "baseline_count.csv"))
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 40)
    cols = ["r", "exercise", "correct", "incorrect", "old_baseline_possible", "new_baseline_possible"]
    for k in ("none", "old") + tuple(f"new_{m}" for m in MODES):
        print(f"\n== {k}")
        print(s[cols + [c_ for c_ in s.columns if c_.startswith(k + "_")]].round(3).to_string(index=False))
    print(c)


if __name__ == "__main__":
    main()
