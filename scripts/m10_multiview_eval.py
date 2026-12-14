"""Does a second camera view of the doctor's recording make a recorded exercise better?

Question: a doctor records an exercise facing the camera, then records it again from the side (the "another camera
view" option of the recording wizard). Do the patients' repetitions get counted and judged better?

REHAB24-6 filmed every session with two cameras at once; in most sessions one faced the person and the other was
side-on (profile). So a "doctor" = one person's run of >= 5 correct repetitions seen from the FRONT camera
(as in scripts/m8_custom_eval.py), and the extra recording = the same run seen from the SIDE camera. Everyone else
is the patient, replayed frame by frame through the real live engine (app/server/engine.py LiveSession), from
whichever camera they were filmed with (front, 45 deg or side).

Variants of the same exercise (rehabnet/core/custom.py, exactly as the app builds it):
  front      the front recording only (today's default)
  front+side both recordings pooled: references, counter limits and form-check tolerances from all repetitions
             (what the app does today when the doctor adds a camera view)
  matched    patients filmed side-on use the side recording's repetitions, everyone else the front ones (would need
             the app to pick the reference by the patient's camera angle)

Measured per patient camera view: repetitions found (recall) and precision of the count, AUC of the score vs the
physiotherapist labels, correct repetitions called good, incorrect repetitions given a correction.
Outputs: results/m10/multiview_reps.csv, multiview_counts.csv, multiview_summary.csv (doctors with a usable side
recording only, so the variants are compared on the same doctors)
Run: .venv\\Scripts\\python -P scripts/m10_multiview_eval.py [workers]
"""
import os
import sys
import warnings

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("REHABNET_ENV", "development")
warnings.filterwarnings("ignore")
from scripts.m8_custom_eval import MP, REGION_OF, doctor_recordings, load  # noqa: E402

RES = os.path.join(ROOT, "results", "m10")
CONDS = ["as recorded (10 fps)", "live combo: x1.5, range 0.6, 5 fps, noise"]
VARIANTS = ("front", "front+side", "matched")


def _probe():
    from app.server.engine import LiveSession

    class Probe(LiveSession):
        """The live session, also noting the time of every 10 Hz sample (to match repetitions to the annotations)."""
        def __post_init__(self):
            super().__post_init__()
            self.sample_t = []

        def _sample(self, w):
            self.sample_t.append(self._next_t - 100.0)
            return super()._sample(w)
    return Probe


def _segment_extra(S, ex, th, side, sided):
    """The extra recording cut by the exercise's own counter, outliers dropped (app/server/custom.py _segment)."""
    from rehabnet.core.custom import COUNT_FLOOR, COUNT_FLOOR_FRAC, _outliers, canonical_signals
    from rehabnet.core.angles import ANGLE_NAMES
    from rehabnet.core.pipeline import segment_stream
    C = canonical_signals(S, side, sided)
    segs = segment_stream(C, ex.key, "r" if sided else None, th, counter_kw=dict(floor=COUNT_FLOOR, floor_frac=COUNT_FLOOR_FRAC))
    reps = [(int(a), int(b)) for a, b, _ in segs]
    NA = len(ANGLE_NAMES)
    flags = _outliers([C[a: b + 1, :NA].mean(1) for a, b in reps]) if len(reps) >= 4 else [False] * len(reps)
    return [C[a: b + 1] for (a, b), f in zip(reps, flags) if not f and 0.8 <= (b - a + 1) / 10 <= 15]


def job(args):
    from app.server import engine
    from rehabnet.core.custom import analyse, build_models, canonical_signals, load_calibration, make_exercise
    from rehabnet.core.exercises import EXERCISES, count_series, register_custom
    from rehabnet.core.reps import LIVE_TAU, thresholds_from_reps
    from scripts.m7_counter_stress import CONDITIONS as M7C, stream_frames
    doc, S_front, S_side, others, seg_csv = args
    Probe = _probe()
    exn = doc["exercise"]
    sided, side = EXERCISES[exn].sided, doc["side"]
    a, b = doc["window"]
    an = analyse(S_front[a:b], doc["n"], REGION_OF[exn], sided, side)
    C = canonical_signals(S_front[a:b], side, sided)
    segs_f = [C[r["start"]: r["end"] + 1] for r in an["reps"] if not r["outlier"]]
    if len(segs_f) < 5:
        return [], []
    key = f"mv_{exn}_{doc['video']}"
    ex = make_exercise(key, exn, "", REGION_OF[exn], sided, an["weights"], an["center"], segs_f)
    register_custom(ex)
    th = thresholds_from_reps([count_series(ex, R, "r") for R in segs_f], tau=LIVE_TAU)
    segs_s = _segment_extra(S_side[a: min(b, len(S_side))], ex, th, side, sided)
    cal = load_calibration()
    models = {"front": build_models(ex, segs_f, cal=cal)}
    if len(segs_s) >= 3:
        models["front+side"] = build_models(ex, segs_f + segs_s, cal=cal)
        models["side"] = build_models(ex, segs_s, cal=cal)
    doctor = f"{doc['video']}_{doc['cam']}"
    rep_rows, count_rows = [], []
    for o in others:
        z = np.load(os.path.join(MP, f"Ex{o['ex']}", f"{o['video']}_{o['cam']}.npz"))
        seg = seg_csv[seg_csv.video_id == o["video"]].sort_values("repetition_number")
        sd = o["side"] if sided else None
        for cname in CONDS:
            frames, gt = stream_frames(z, seg, M7C[cname], seed=abs(hash((o["video"], o["cam"], cname))) % 2 ** 32)
            if len(frames) < 2:
                continue
            labels = o["gt_labels"] + [None] * (len(gt) - len(o["gt_labels"]))
            for var in VARIANTS:
                mk = {"front": "front", "front+side": "front+side",
                      "matched": "side" if o["view"] == "profile" else "front"}[var]
                if mk not in models:
                    continue
                engine.forget_custom(key)            # also drops the cached form check of the previous variant
                engine._CACHE["custom:" + key] = models[mk]
                live = Probe(key, sd, 100)
                for t, w in frames:
                    live.add_frame(t, w)
                res = live.finish()["reps"]
                st = live.sample_t
                used, tp = set(), 0
                for r in res:
                    if r["end"] >= len(st):
                        continue
                    mid = (st[r["start"]] + st[r["end"]]) / 2
                    hit = None
                    for k, (ga, gb) in enumerate(gt):
                        if k not in used and ga - 150 <= mid <= gb + 150:
                            hit = k
                            break
                    if hit is not None:
                        used.add(hit)
                        tp += 1
                    if cname == CONDS[0]:
                        flagged = any(m.get("severity", 0) > 0 for m in r["feedback"])
                        rep_rows.append(dict(doctor=doctor, exercise=exn, variant=var, patient=o["video"], cam=o["cam"],
                                             view=o["view"], label=None if hit is None else labels[hit],
                                             score=r["score"], flagged=flagged))
                count_rows.append(dict(doctor=doctor, exercise=exn, variant=var, condition=cname, patient=o["video"],
                                       cam=o["cam"], view=o["view"], gt=len(gt), counted=len(res), tp=tp,
                                       n_front=len(segs_f), n_side=len(segs_s)))
    print("done", doctor, len(segs_f), len(segs_s), flush=True)
    return rep_rows, count_rows


def auc(y, s):
    y, s = np.asarray(y), np.asarray(s)
    pos, neg = s[y == 1], s[y == 0]
    if not len(pos) or not len(neg):
        return np.nan
    return float((np.sum(pos[:, None] > neg[None]) + 0.5 * np.sum(pos[:, None] == neg[None])) / (len(pos) * len(neg)))


def summarise(R, K):
    rows = []
    for view in ["front", "half-profile", "profile", "all"]:
        for var in VARIANTS:
            r = R[(R.variant == var) & ((R.view == view) | (view == "all")) & R.label.notna()]
            out = dict(patient_view=view, variant=var, reps_scored=len(r))
            if len(r):
                # AUC per doctor, then averaged (each doctor's exercise is a separate scale)
                aucs = [auc(g.label, g.score) for _, g in r.groupby("doctor")]
                out.update(auc=np.nanmean(aucs), correct_called_good=1 - r[r.label == 1].flagged.mean(),
                           incorrect_corrected=r[r.label == 0].flagged.mean())
            for cname in CONDS:
                k = K[(K.variant == var) & (K.condition == cname) & ((K.view == view) | (view == "all"))]
                if len(k):
                    short = "recorded" if cname == CONDS[0] else "live"
                    out[f"recall_{short}"] = k["tp"].sum() / k["gt"].sum()
                    out[f"precision_{short}"] = k["tp"].sum() / max(1, k["counted"].sum())
            rows.append(out)
    return pd.DataFrame(rows)


def summary_from_files():
    """Re-make multiview_summary.csv from the saved per-repetition / per-stream results (no re-run)."""
    R = pd.read_csv(os.path.join(RES, "multiview_reps.csv"))
    K = pd.read_csv(os.path.join(RES, "multiview_counts.csv"))
    both = set(K[K.variant == "front+side"].doctor)
    S = summarise(R[R.doctor.isin(both)], K[K.doctor.isin(both)])
    S.to_csv(os.path.join(RES, "multiview_summary.csv"), index=False)
    return S


def main():
    from multiprocessing import Pool
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else max(1, os.cpu_count() - 1)
    os.makedirs(RES, exist_ok=True)
    streams = load()
    seg_csv = pd.read_csv(os.path.join(ROOT, "data", "rehab24_6", "Segmentation.csv"), sep=";")
    by = {(s["video"], s["cam"]): s for s in streams}
    jobs = []
    for d in doctor_recordings(streams):
        if d["view"] != "front":
            continue
        side_st = [s for s in streams if s["video"] == d["video"] and s["view"] == "profile"]
        if not side_st:
            continue
        others = [s for s in streams if s["exercise"] == d["exercise"] and s["person"] != d["person"]]
        jobs.append((d, by[(d["video"], d["cam"])]["S"], side_st[0]["S"],
                     [dict(video=o["video"], cam=o["cam"], ex=o["ex"], view=o["view"], side=o["side"],
                           gt_labels=o["gt_labels"]) for o in others], seg_csv))
    jobs = jobs[: int(os.environ.get("M10_LIMIT", len(jobs)))]        # quick check: M10_LIMIT=2
    print(len(jobs), "doctors (front camera, with a side camera of the same session)", flush=True)
    with Pool(workers) as p:
        out = p.map(job, jobs, chunksize=1)
    R = pd.DataFrame([r for a, _ in out for r in a])
    K = pd.DataFrame([r for _, b in out for r in b])
    R.to_csv(os.path.join(RES, "multiview_reps.csv"), index=False)
    K.to_csv(os.path.join(RES, "multiview_counts.csv"), index=False)
    # compare like with like: only doctors whose side recording gave >= 3 repetitions (all three variants exist)
    both = set(K[K.variant == "front+side"].doctor)
    print(f"{K.doctor.nunique()} doctors, {len(both)} with a usable side recording", flush=True)
    S = summarise(R[R.doctor.isin(both)], K[K.doctor.isin(both)])
    S.to_csv(os.path.join(RES, "multiview_summary.csv"), index=False)
    pd.set_option("display.width", 200)
    print(S.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
