"""Milestone 14: does a repetition belong to the recorded exercise? Doctor-created exercises are built from one
person's video (REHAB24-6: one front recording per exercise; KIMORE RGB: the six expert videos), then every other
recording is replayed through the live engine: other people doing the same exercise (their repetitions must count)
and other exercises (they should not). For each counted repetition the movement of every joint is compared with
the doctor's. Poses: data/mp_rehab24 (REHAB24-6 RGB) and data/mp_kimore_rgb (scripts/m14_kimore_sample.py).
Run: .venv\\Scripts\\python scripts\\m14_wrong_exercise_eval.py results\\m14\\wrong_exercise_reps.csv"""
import os, sys, pickle, tempfile
import numpy as np, pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("REHABNET_ENV", "development")
os.environ["REHABNET_DATA_DIR"] = tempfile.mkdtemp(prefix="m14_wrong_")
os.makedirs(os.path.join(os.environ["REHABNET_DATA_DIR"], "custom"), exist_ok=True)
from app.server import engine  # noqa: E402
from app.server.custom import seen_angles, _swap  # noqa: E402
from rehabnet.core import custom as cc  # noqa: E402
from rehabnet.core.exercises import EXERCISES, register_custom  # noqa: E402
from scripts.m14_kimore_sample import DOCTOR, PATIENT, npz  # noqa: E402
REGION_K = {"Es1": "arms", "Es2": "trunk", "Es3": "trunk", "Es4": "trunk", "Es5": "legs"}
TRUE_K = {("Es1", "E_ID11"): 6, ("Es1", "E_ID12"): 5, ("Es2", "E_ID12"): 10, ("Es3", "E_ID12"): 7, ("Es4", "E_ID1"): 10,
          ("Es5", "E_ID1"): 6}
from app.server.config import CUSTOM_DIR  # noqa: E402
os.makedirs(CUSTOM_DIR, exist_ok=True)

MP = os.path.join(ROOT, "data", "mp_rehab24", "full_every3")
R_REGION = {"arm_abduction": "arms", "arm_vw": "arms", "pushup_table": "arms", "leg_abduction": "legs", "lunge": "legs", "squat": "legs"}


def rehab_frames(st):
    z = np.load(os.path.join(MP, f"Ex{st['ex']}", f"{st['video']}_{st['cam']}.npz"))
    hw = z["hw"].astype(float)
    out = []
    for f, w, im in zip(z["frame"], z["world"].astype(float), z["img"].astype(float)):
        if not np.isfinite(w).all():
            out.append((f * 1000 / 30, None, None)); continue
        x, y = im[:, 0] / hw[1], im[:, 1] / hw[0]
        ins = (x >= -0.01) & (x <= 1.01) & (y >= -0.01) & (y <= 1.01)
        out.append((f * 1000 / 30, w.tolist(), np.where(ins, im[:, 3], 0.0).tolist()))
    return out


def kimore_frames(es, sid):
    z = np.load(npz(es, sid))
    return [(float(t), w.tolist() if np.isfinite(w).all() else None, v.tolist() if np.isfinite(w).all() else None)
            for t, w, v in zip(z["t"], z["world"], z["vis"])]


def build(key, name, fr, n, region, sided, side):
    S = engine.signals_from_frames([(t, w) for t, w, v in fr])
    seen = seen_angles([v for t, w, v in fr])
    if sided and side == "l":
        seen = {_swap(a) for a in seen}
    an = cc.analyse(S, n, region, sided, side, seen=seen)
    C = cc.canonical_signals(S, side, sided)
    segs = [C[r["start"]: r["end"] + 1] for r in an["reps"] if not r["outlier"]]
    ex = cc.make_exercise(key, name, "", region, sided, an["weights"], an["center"], segs)
    register_custom(ex)
    models = cc.build_models(ex, segs)
    pickle.dump(models, open(os.path.join(CUSTOM_DIR, key + ".pkl"), "wb"))
    engine.forget_custom(key)
    return ex, models, an


def replay(key, side, fr):
    live = engine.LiveSession(key, side, 1000)
    for t, w, v in fr:
        live.add_frame(t, w, v)
    live.finish()
    return live.results, live.segments       # every scored repetition, also those taken back ("not_counted")


def main(out):
    d = pickle.load(open(os.path.join(ROOT, "data", "processed", "rehab24_reps.pkl"), "rb"))
    streams = [s for s in d["streams"] if s["view"] == "front"]
    docs = {}
    for exn in R_REGION:          # doctor: the first front recording of each exercise, its true count
        st = [s for s in streams if s["exercise"] == exn][0]
        ex0 = EXERCISES[exn]
        key = f"m14r_{exn}"
        build(key, exn, rehab_frames(st), len(st["gt_reps"]), R_REGION[exn], ex0.sided, st["side"] if ex0.sided else None)
        docs[key] = dict(src="REHAB24-6", exercise=exn, person=st["person"], side=st["side"] if ex0.sided else None)
    for es, sid in DOCTOR:
        key = f"m14k_{es}_{sid}"
        build(key, f"{es} {sid}", kimore_frames(es, sid), TRUE_K[(es, sid)], REGION_K[es], False, None)
        docs[key] = dict(src="KIMORE", exercise=es, person=sid, side=None)
    rows = []
    pats = [("REHAB24-6", s["exercise"], s["person"], s["video"], lambda s=s: rehab_frames(s)) for s in streams]
    pats += [("KIMORE", es, sid, f"{es}_{sid}", lambda es=es, sid=sid: kimore_frames(es, sid)) for es, sid in PATIENT + DOCTOR]
    for src, exn, person, vid, get in pats:
        fr = get()
        for key, dd in docs.items():
            if dd["src"] != src or (exn == dd["exercise"] and person == dd["person"]):
                continue                                         # the doctor's own recording
            reps, segs = replay(key, dd["side"], fr)
            q = engine.custom_models(key)["quality"]
            for r, seg in zip(reps, segs):
                rows.append(dict(src=src, exercise=dd["exercise"], patient_exercise=exn, same=exn == dd["exercise"],
                                 patient=person, video=vid, score=r["score"], taken_back=bool(r.get("not_counted")),
                                 **cc.match_features(q, np.asarray(seg, float), dd["side"])))
        print(src, exn, person, flush=True)
    R = pd.DataFrame(rows)
    R.to_csv(out, index=False)
    print(R.groupby(["src", "same"]).agg(reps=("score", "size"), taken_back=("taken_back", "mean")).round(3))


if __name__ == "__main__":
    main(sys.argv[1])
