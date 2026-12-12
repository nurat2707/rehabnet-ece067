"""Milestone 6 - does the v2 quality model (rehabnet/core/quality.py) catch incorrect repetitions better than v1?

Same protocol as scripts/m3_live_eval.py (the live pipeline as the app runs it), leave-one-person-out:
for each REHAB24-6 camera stream the repetition counter thresholds and the v1 references come only from OTHER
people; the stream is cut by the live counter; each counted repetition gets the label of the annotated repetition
containing its peak. v1 = DTW/NCC/factor score + rule feedback. v2 = classifier trained only on OTHER people's
counted repetitions. Both are evaluated on exactly the same repetitions.

Metrics per exercise: AUC (score vs label), correct_told_good (share of correct reps with no correction),
incorrect_corrected (share of incorrect reps that got a correction), and v2's incorrect_corrected when its threshold
is set so it calls exactly as many correct reps good as v1 does (a like-for-like comparison).
Outputs: results/m6/quality_eval_reps.csv, quality_eval_summary.csv
Run: .venv\\Scripts\\python -P scripts/m6_quality_eval.py [--C 0.05] [--target-good 0.8]
"""
import argparse
import os
import pickle
import sys
import warnings

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from rehabnet.core.exercises import EXERCISES, angle_index  # noqa: E402
from rehabnet.core.feedback import feedback  # noqa: E402
from rehabnet.core.pipeline import label_segments, segment_stream  # noqa: E402
from rehabnet.core.quality import W_V1, QualityModel  # noqa: E402
from rehabnet.core.reps import LIVE_TAU, thresholds_from_reps  # noqa: E402
from rehabnet.core.scoring import ReferenceModel  # noqa: E402

warnings.filterwarnings("ignore")
RES = os.path.join(ROOT, "results", "m6")
CACHE = os.path.join(ROOT, "data", "processed", "m6_segments_v1.pkl")


def v1_segments():
    """Counted repetitions of every stream with their v1 score/feedback (expensive part, cached)."""
    if os.path.exists(CACHE):
        return pickle.load(open(CACHE, "rb"))
    d = pickle.load(open(os.path.join(ROOT, "data", "processed", "rehab24_reps.pkl"), "rb"))
    reps, streams = d["reps"], d["streams"]
    for st in streams:
        lab = {r["rep"]: r["correct"] for r in reps if r["video"] == st["video"] and r["cam"] == st["cam"]}
        st["gt_labels"] = [lab[k] for k in sorted(lab)][: len(st["gt_reps"])]
    rows, cache = [], {}
    for st in streams:
        exn, side, person = st["exercise"], st["side"], st["person"]
        key = (exn, side, person)
        if key not in cache:
            ex = EXERCISES[exn]
            idx = angle_index(ex.count_angle, side)
            th = thresholds_from_reps([np.nanmean(r["mp"][:, idx], 1) for r in reps if r["exercise"] == exn
                                       and r["side"] == side and r["person"] != person and r["correct"]], tau=LIVE_TAU)
            src = []
            for o in streams:
                if o["exercise"] == exn and o["side"] == side and o["person"] != person:
                    segs = segment_stream(o["mp"], exn, side, th)
                    labs = label_segments(segs, o["gt_reps"], o["gt_labels"])
                    src += [o["mp"][a:b + 1] for (a, b, _), lab in zip(segs, labs) if lab == 1]
            cache[key] = (th, ReferenceModel.build(exn, side, src, max_refs=80))
            print("v1 refs", exn, side, person, len(src), flush=True)
        th, model = cache[key]
        segs = segment_stream(st["mp"], exn, side, th)
        labs = label_segments(segs, st["gt_reps"], st["gt_labels"])
        for (a, b, r), lab in zip(segs, labs):
            A = st["mp"][a:b + 1]
            out = model.score(A)
            fb = feedback(out, exn, side)
            rows.append(dict(exercise=exn, side=side, person=person, video=st["video"], cam=st["cam"], view=st["view"],
                             label=lab, v1_score=out["score"], v1_good=fb[0]["code"] == "good",
                             v1_codes="+".join(m["code"] for m in fb), start=a, end=b, A=A))
    pickle.dump(rows, open(CACHE, "wb"))
    return rows


def auc(y, s):
    y, s = np.asarray(y), np.asarray(s, float)
    ok = np.isfinite(s)
    return roc_auc_score(y[ok], s[ok]) if len(set(y[ok])) == 2 else np.nan


def evaluate(rows, df, w_v1, target_good, C):
    """Leave-one-person-out: the v2 model (incl. its threshold calibration) is trained on other people only."""
    out = pd.DataFrame(index=df.index, columns=["p", "blend", "score", "good", "msgs"], dtype=object)
    for exn in EXERCISES:
        sel = np.where((df.exercise == exn) & df.label.notna())[0]
        for p in sorted(df.person[sel].unique()):
            tr = [i for i in sel if df.person[i] != p]
            te = np.where((df.exercise == exn) & (df.person == p))[0]
            m = QualityModel.fit(exn, [(rows[i]["S"], rows[i]["side"], int(df.label[i]), rows[i]["person"],
                                        rows[i]["v1_score"]) for i in tr], C=C, target_good=target_good, w_v1=w_v1)
            for i in te:
                o = m.assess(rows[i]["S"], rows[i]["side"], rows[i]["v1_score"])
                out.loc[i] = [o["p_correct"], o["blend"], o["score"], not o["flagged"], " | ".join(x["text"] for x in o["feedback"])]
        print("v2", exn, "w_v1", w_v1, flush=True)
    return out


def summarise(lab, tag):
    rows = []
    for exn, g in list(lab.groupby("exercise")) + [("ALL", lab)]:
        ok, bad = g[g.label == 1], g[g.label == 0]
        aucs = [auc(x.label, x[f"{tag}_blend"]) for _, x in lab.groupby("exercise")] if exn == "ALL" else None
        v1a = [auc(x.label, x.v1_score) for _, x in lab.groupby("exercise")] if exn == "ALL" else None
        # like-for-like: corrections when v2 calls exactly as many correct reps good as v1 (uses test labels; for
        # comparison only - the deployed threshold gives the *_told_good / *_corrected columns)
        if exn == "ALL":
            like = np.average([((x[x.label == 0][f"{tag}_blend"]) < np.quantile(x[x.label == 1][f"{tag}_blend"],
                                1 - x[x.label == 1].v1_good.mean())).mean() for _, x in lab.groupby("exercise")],
                              weights=[(x.label == 0).sum() for _, x in lab.groupby("exercise")])
        else:
            like = (bad[f"{tag}_blend"] < np.quantile(ok[f"{tag}_blend"], 1 - ok.v1_good.mean())).mean()
        rows.append(dict(exercise=exn, reps=len(g), incorrect=len(bad),
                         v1_auc=np.mean(v1a) if v1a else auc(g.label, g.v1_score),
                         v2_auc=np.mean(aucs) if aucs else auc(g.label, g[f"{tag}_blend"]),
                         v1_correct_told_good=ok.v1_good.mean(), v1_incorrect_corrected=1 - bad.v1_good.mean(),
                         v2_correct_told_good=ok[f"{tag}_good"].mean(), v2_incorrect_corrected=1 - bad[f"{tag}_good"].mean(),
                         v2_corrected_at_v1_good_rate=like,
                         v1_mean_correct=ok.v1_score.mean(), v1_mean_incorrect=bad.v1_score.mean(),
                         v2_mean_correct=ok[f"{tag}_score"].mean(), v2_mean_incorrect=bad[f"{tag}_score"].mean()))
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--C", type=float, default=0.03)
    ap.add_argument("--target-good", type=float, default=0.75)
    a = ap.parse_args()
    os.makedirs(RES, exist_ok=True)
    rows = v1_segments()
    sig = pickle.load(open(os.path.join(ROOT, "data", "processed", "rehab24_signals.pkl"), "rb"))["streams"]
    for r in rows:
        r["S"] = sig[(r["video"], r["cam"])][r["start"]: r["end"] + 1]
    df = pd.DataFrame([{k: v for k, v in r.items() if k not in ("A", "S")} for r in rows])
    for tag, w in (("v2", None), ("v2noblend", 0.0)):
        o = evaluate(rows, df, W_V1 if w is None else w, a.target_good, a.C)
        for c in o.columns:
            df[f"{tag}_{c}"] = o[c]
    df.to_csv(os.path.join(RES, "quality_eval_reps.csv"), index=False)
    lab = df[df.label.notna()].copy()
    lab["label"] = lab.label.astype(int)
    for tag in ("v2", "v2noblend"):
        lab[f"{tag}_good"] = lab[f"{tag}_good"].astype(bool)
        for c in ("blend", "score", "p"):
            lab[f"{tag}_{c}"] = lab[f"{tag}_{c}"].astype(float)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    for tag in ("v2", "v2noblend"):
        s = summarise(lab, tag)
        s.round(3).to_csv(os.path.join(RES, f"quality_eval_summary{'' if tag == 'v2' else '_noblend'}.csv"), index=False)
        print("\n==", tag, "(v2 = posture model blended with v1)" if tag == "v2" else "(posture model alone)")
        print(s.round(3).to_string())


if __name__ == "__main__":
    main()
