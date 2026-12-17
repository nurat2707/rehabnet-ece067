"""Milestone 14: how wide must the v1 reference spread of a doctor-created exercise be? One person's repetitions are
very alike, so other people's correct repetitions scored 0 on movement path / shape / range. Doctor = the first front
recording of each REHAB24-6 exercise (as scripts/m14_wrong_exercise_eval.py); other people's CORRECT repetitions
(physiotherapist labels) of the same exercise are scored with the doctor's references. The span each factor needs
so that the median correct repetition of another person scores 75 (100 at the doctor's median, 50 at one span) is
reported; custom.MIN_SPAN uses these. Run: .venv\\Scripts\\python scripts\\m14_reference_spread_eval.py"""
import os, sys, pickle
import numpy as np, pandas as pd
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("REHABNET_ENV", "development")
from scripts.m14_wrong_exercise_eval import R_REGION, build, rehab_frames  # noqa: E402
from app.server import engine  # noqa: E402
from rehabnet.core.angles import ANGLE_NAMES  # noqa: E402
from rehabnet.core.exercises import EXERCISES  # noqa: E402
from rehabnet.core.scoring import LOWER_IS_BETTER  # noqa: E402

NA = len(ANGLE_NAMES)
d = pickle.load(open(os.path.join(ROOT, "data", "processed", "rehab24_reps.pkl"), "rb"))
seg = pd.read_csv(os.path.join(ROOT, "data", "rehab24_6", "Segmentation.csv"), sep=";")
streams = [s for s in d["streams"] if s["view"] == "front"]
rows = []
for exn in R_REGION:
    mine = [s for s in streams if s["exercise"] == exn]
    doc = mine[0]
    ex0 = EXERCISES[exn]
    side = doc["side"] if ex0.sided else None
    key = f"m14s_{exn}"
    build(key, exn, rehab_frames(doc), len(doc["gt_reps"]), R_REGION[exn], ex0.sided, side)
    ref = engine.custom_models(key)["refs"]["r" if ex0.sided else "both"]["model"]
    raw = pickle.load(open(os.path.join(engine.CUSTOM_DIR, key + ".pkl"), "rb"))["refs"]["r" if ex0.sided else "both"]["model"]
    for st in mine[1:]:
        if st["person"] == doc["person"] or (ex0.sided and st["side"] != side):
            continue
        S, T = engine.signals_and_times([(t, w) for t, w, v in rehab_frames(st)])
        T = np.array(T)
        for _, r in seg[seg.video_id == st["video"]].iterrows():
            if r.correctness != 1:
                continue
            m = (T >= r.first_frame * 1000 / 30) & (T <= r.last_frame * 1000 / 30)
            if m.sum() < 5:
                continue
            f = raw.factors(S[m][:, :NA])
            rows.append(dict(exercise=exn, person=st["person"], **{k: f.get(k) for k in ("posture", "similarity", "rom", "stability", "tempo")},
                             **{f"q50_{k}": raw.spread[k][0] for k in raw.spread}))
    print(exn, flush=True)
R = pd.DataFrame(rows)
need = {}
for k in ("posture", "similarity", "rom", "stability", "tempo"):
    per = []
    for exn, g in R.groupby("exercise"):
        v = g[k].dropna()
        if not len(v) or f"q50_{k}" not in g:
            continue
        q50 = g[f"q50_{k}"].iloc[0]
        dev = (np.median(v) - q50) if LOWER_IS_BETTER[k] else (q50 - np.median(v))
        per.append(max(dev, 0) / 0.5)
    need[k] = (round(float(np.median(per)), 3), [round(x, 2) for x in per])
print("span so that the median correct repetition of another person scores 75:", need)
R.to_csv(os.path.join(ROOT, "results", "m14", "reference_spread.csv"), index=False)
