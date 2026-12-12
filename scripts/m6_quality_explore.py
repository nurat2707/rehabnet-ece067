"""Milestone 6 - model selection for the v2 quality model (leave-one-person-out, live-counter repetitions).
Compares feature sets / classifiers / C values and an ensemble with the v1 score. Uses the cache written by
m6_quality_eval.py. Output: results/m6/explore.csv
"""
import os
import pickle
import sys
import warnings

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from scipy.stats import rankdata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from rehabnet.core.exercises import EXERCISES  # noqa: E402
from rehabnet.core.quality import QualityModel, _curve, _fill, canonical  # noqa: E402

warnings.filterwarnings("ignore")
from rehabnet.core.angles import ANGLE_NAMES  # noqa: E402
from rehabnet.core.geometry import SIGNAL_NAMES  # noqa: E402
SIG = pickle.load(open(os.path.join(ROOT, "data", "processed", "rehab24_signals.pkl"), "rb"))["streams"]
rows = [r for r in pickle.load(open(os.path.join(ROOT, "data", "processed", "m6_segments_v1.pkl"), "rb")) if r["label"] is not None]
for r in rows:
    r["S"] = SIG[(r["video"], r["cam"])][r["start"]: r["end"] + 1]


SIGSETS = {"angles": ANGLE_NAMES, "angles+geom": SIGNAL_NAMES}
ARMS = [n for n in SIGNAL_NAMES if any(k in n for k in ("shoulder", "elbow", "wrist", "arm", "trunk", "head", "pelvis"))]
LEGS = [n for n in SIGNAL_NAMES if any(k in n for k in ("hip", "knee", "ankle", "heel", "foot", "trunk", "pelvis", "head"))]
REGION = {"arm_abduction": ARMS, "arm_vw": ARMS, "pushup_table": SIGNAL_NAMES, "leg_abduction": LEGS, "lunge": LEGS, "squat": LEGS}
# annotated repetitions (physiotherapist boundaries) as extra training data
_d = pickle.load(open(os.path.join(ROOT, "data", "processed", "rehab24_reps.pkl"), "rb"))
ANN = [dict(exercise=r["exercise"], side=r["side"], person=r["person"], label=r["correct"],
            S=SIG[(r["video"], r["cam"])][r["start"]: r["end"] + 1]) for r in _d["reps"]]
del _d
EXTRA_TRAIN = False


def fold_features(exn, tr, te, stats=None, sigset="angles+geom"):
    """Features with the reference curve (dev/bias) from the training fold only. Returns Xtr, ytr, Xte."""
    sig = REGION[exn] if sigset == "region" else SIGSETS[sigset]
    train = [(rows[i]["S"], rows[i]["side"], int(rows[i]["label"])) for i in tr]
    if EXTRA_TRAIN:
        tp = {rows[i]["person"] for i in te}
        train += [(a["S"], a["side"], a["label"]) for a in ANN if a["exercise"] == exn and a["person"] not in tp]
    tmp = QualityModel.fit(exn, train, C=1.0, signals=sig,
                           stats=tuple(stats or ("rest", "peak", "min", "max", "rom", "dev", "bias")))
    Xtr = np.array([tmp.features(A, sd) for A, sd, _ in train])
    Xte = np.array([tmp.features(rows[i]["S"], rows[i]["side"]) for i in te])
    return Xtr, np.array([y for _, _, y in train]), Xte


def run(name, make, stats=None, ens=0.0, sigset="angles+geom"):
    out = []
    for exn in EXERCISES:
        idx = [i for i, r in enumerate(rows) if r["exercise"] == exn]
        persons = sorted({rows[i]["person"] for i in idx})
        pred = {}
        for p in persons:
            tr = [i for i in idx if rows[i]["person"] != p]
            te = [i for i in idx if rows[i]["person"] == p]
            Xtr, ytr, Xte = fold_features(exn, tr, te, stats, sigset)
            mu, sd = Xtr.mean(0), Xtr.std(0) + 1e-6
            clf = make().fit((Xtr - mu) / sd, ytr)
            pt = clf.predict_proba((Xte - mu) / sd)[:, 1]
            ptr = clf.predict_proba((Xtr - mu) / sd)[:, 1]
            thr = np.quantile(ptr[ytr == 1], 0.2)
            for i, v in zip(te, pt):
                pred[i] = (v, v >= thr)
        y = np.array([int(rows[i]["label"]) for i in idx])
        p = np.array([pred[i][0] for i in idx])
        v1 = np.array([rows[i]["v1_score"] for i in idx])
        if ens:
            p = (1 - ens) * rankdata(p) / len(p) + ens * rankdata(v1) / len(v1)
        v1good = np.array([rows[i]["v1_good"] for i in idx])
        q = np.quantile(p[y == 1], 1 - v1good[y == 1].mean())
        out.append(dict(variant=name, exercise=exn, auc=roc_auc_score(y, p), v1_auc=roc_auc_score(y, v1),
                        corrected_at_v1_rate=(p[y == 0] < q).mean(), v1_corrected=1 - v1good[y == 0].mean(),
                        n_bad=(y == 0).sum()))
    df = pd.DataFrame(out)
    tot = dict(variant=name, exercise="ALL", auc=df.auc.mean(), v1_auc=df.v1_auc.mean(),
               corrected_at_v1_rate=np.average(df.corrected_at_v1_rate, weights=df.n_bad),
               v1_corrected=np.average(df.v1_corrected, weights=df.n_bad), n_bad=df.n_bad.sum())
    df = pd.concat([df, pd.DataFrame([tot])])
    print(name, " | ".join(f"{e[:6]} {a:.3f}" for e, a in zip(df.exercise, df.auc)),
          f"| corrected {tot['corrected_at_v1_rate']:.3f}", flush=True)
    return df


LR = lambda C: (lambda: LogisticRegression(C=C, max_iter=3000))  # noqa: E731
NOCURVE = ("rest", "peak", "min", "max", "rom")
res = []
which = sys.argv[1] if len(sys.argv) > 1 else "main"
if which == "main":
    res.append(run("angles  LR C=0.03 all", LR(0.03), sigset="angles"))
    res.append(run("angles  LR C=0.03 nocurve", LR(0.03), stats=NOCURVE, sigset="angles"))
    for C in (0.01, 0.03, 0.1):
        res.append(run(f"geom    LR C={C} all", LR(C)))
        res.append(run(f"geom    LR C={C} nocurve", LR(C), stats=NOCURVE))
    res.append(run("geom    RF nocurve", lambda: RandomForestClassifier(500, min_samples_leaf=5, max_features=0.2, n_jobs=-1, random_state=0), stats=NOCURVE))
    res.append(run("geom    HGB nocurve", lambda: HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=200, l2_regularization=1.0, random_state=0), stats=NOCURVE))
    res.append(run("geom    LR C=0.03 nocurve + v1 0.3", LR(0.03), stats=NOCURVE, ens=0.3))
if which == "more":
    for w in (0.2, 0.3, 0.5):
        res.append(run(f"geom    LR C=0.03 all + v1 {w}", LR(0.03), ens=w))
    res.append(run("region  LR C=0.03 all", LR(0.03), sigset="region"))
    res.append(run("region  LR C=0.03 all + v1 0.3", LR(0.03), sigset="region", ens=0.3))
    EXTRA_TRAIN = True
    res.append(run("geom+ann LR C=0.03 all", LR(0.03)))
    res.append(run("geom+ann LR C=0.03 all + v1 0.3", LR(0.03), ens=0.3))
    res.append(run("geom+ann LR C=0.03 nocurve + v1 0.3", LR(0.03), stats=NOCURVE, ens=0.3))
    res.append(run("region+ann LR C=0.03 all + v1 0.3", LR(0.03), sigset="region", ens=0.3))
os.makedirs(os.path.join(ROOT, "results", "m6"), exist_ok=True)
pd.concat(res).round(3).to_csv(os.path.join(ROOT, "results", "m6", f"explore_{which}.csv"), index=False)
