"""Milestone 8 - how good is an exercise the doctor records, compared with the built-in exercises?

Every built-in REHAB24-6 exercise is treated as if it were new. A "doctor recording" = one person's run of >= 5
consecutive correct repetitions in one camera stream filmed from the front or at 45 deg (what the recording wizard
asks for). From it alone rehabnet/core/custom.py builds the exercise (counting signal, definition, references, form
checks), with the doctor's answers taken from the dataset (body region, one side or both, which side, number of
repetitions). Everyone ELSE is then the patient:

  counting  : every other person's recording replayed frame by frame through the live engine under the Milestone 7
              conditions (as recorded, live combination, 1.5 poses/s, standing still, getting ready)
  scoring   : the other people's repetitions (cut by the custom counter) vs the physiotherapist labels
  injected  : known mistakes put into other people's CORRECT repetitions at the landmark level (upper body 20 deg
              forward, 15 deg sideways, half the range, twice as fast): detection rate vs the built-in pipeline
              (LOPO models from scripts/m9_baseline_eval.py)
  mistakes  : the doctor also records typical mistakes (the same person's incorrect repetitions; or their correct
              repetitions with an injected forward lean) - templates with the doctor's text
  learning  : the supervised v2 model trained on the labelled repetitions of 2 / 4 / 6 other patients

The form-check tolerances (spread between people, limits) are learned from these simulations. They are evaluated
leave-one-EXERCISE-out: an exercise is scored with tolerances learned on the other five, as for a truly new exercise;
the final tolerances (all six) are written to rehabnet/core/custom_calibration.json.
Outputs: results/m8/*.csv. Run: .venv\\Scripts\\python -P scripts/m8_custom_eval.py [workers]
"""
import json
import os
import pickle
import sys
import warnings

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from rehabnet.core.angles import ANGLE_NAMES  # noqa: E402
from rehabnet.core.exercises import EXERCISES  # noqa: E402

warnings.filterwarnings("ignore")
RES = os.path.join(ROOT, "results", "m8")
PROC = os.path.join(ROOT, "data", "processed")
MP = os.path.join(ROOT, "data", "mp_rehab24", "full_every3")
NA = len(ANGLE_NAMES)
REGION_OF = {"arm_abduction": "arms", "arm_vw": "arms", "pushup_table": "arms", "leg_abduction": "legs",
             "lunge": "legs", "squat": "legs"}
CONDITIONS = ["as recorded (10 fps)", "live combo: x1.5, range 0.6, 5 fps, noise", "very low fps 1.5 (slow laptop)",
              "idle, 0.35 cm jitter (false counts)", "real pre-exercise period (false counts)"]
INJECT = ("lean_fwd", "lean_side", "range_half", "fast_x2")
TARGET_GOOD = 0.75


# ------------------------------------------------------------------ data
def load():
    d = pickle.load(open(os.path.join(PROC, "rehab24_reps.pkl"), "rb"))
    reps, streams = d["reps"], d["streams"]
    sig = pickle.load(open(os.path.join(PROC, "rehab24_signals.pkl"), "rb"))["streams"]
    for st in streams:
        lab = {r["rep"]: r["correct"] for r in reps if r["video"] == st["video"] and r["cam"] == st["cam"]}
        st["gt_labels"] = [lab[k] for k in sorted(lab)][: len(st["gt_reps"])]
        st["S"] = sig[(st["video"], st["cam"])]
    return streams


def runs(labels, want):
    best, cur = [], []
    for i, l in enumerate(labels):
        if l == want:
            cur.append(i)
        else:
            best, cur = (cur if len(cur) > len(best) else best), []
    return cur if len(cur) > len(best) else best


def doctor_recordings(streams):
    out = []
    for st in streams:
        if st["view"] == "profile":
            continue
        run = runs(st["gt_labels"], 1)
        if len(run) < 5:
            continue
        g = st["gt_reps"]
        bad = runs(st["gt_labels"], 0)
        out.append(dict(exercise=st["exercise"], video=st["video"], cam=st["cam"], person=st["person"], side=st["side"],
                        view=st["view"], window=(max(0, g[run[0]][0] - 15), min(len(st["S"]), g[run[-1]][1] + 15)),
                        n=len(run), bad_window=(max(0, g[bad[0]][0] - 10), min(len(st["S"]), g[bad[-1]][1] + 10)) if len(bad) >= 3 else None,
                        n_bad=len(bad)))
    return out


# ------------------------------------------------------------------ injected mistakes (landmark level)
def _rot(P, c, axis, th):
    """Rotate points P (n,3) about the axis through c by th (Rodrigues)."""
    k = axis / (np.linalg.norm(axis) + 1e-12)
    v = P - c
    return c + v * np.cos(th) + np.cross(k, v) * np.sin(th) + np.outer(v @ k, k) * (1 - np.cos(th))


def inject_world(W, idx, kind):
    """Inject a mistake into frames idx (one repetition) of world landmarks W (T,33,3), growing with the movement."""
    W = W.copy()
    n = len(idx)
    k = max(1, n // 10)
    rest = np.nanmedian(np.concatenate([W[idx[:k]], W[idx[-k:]]]), 0)
    if kind == "range_half":
        W[idx] = rest + 0.5 * (W[idx] - rest)
        return W
    deg = {"lean_fwd": 20.0, "lean_side": 15.0}[kind]
    for j, i in enumerate(idx):
        w = W[i]
        if not np.isfinite(w).all():
            continue
        th = np.deg2rad(deg) * np.sin(np.pi * j / max(n - 1, 1))
        c = w[[23, 24]].mean(0)
        hip = w[23] - w[24]
        up = np.array([0.0, -1.0, 0.0])               # MediaPipe world y points down
        fwd = np.cross(hip, up)
        if fwd @ (w[0] - c) < 0:                      # towards the nose
            fwd = -fwd
        if kind == "lean_fwd":
            axis = np.cross(up, fwd)                  # rotating about it moves the head forwards
            if np.cross(axis, w[0] - c) @ fwd < 0:
                axis = -axis
        else:
            axis = fwd
        W[i, :23] = _rot(w[:23], c, axis, th)
    return W


def injected_signals(streams):
    """{(video, cam, kind): S} - every annotated CORRECT repetition of the stream with the mistake injected."""
    path = os.path.join(PROC, "m8_injected_signals.pkl")
    if os.path.exists(path):
        return pickle.load(open(path, "rb"))
    from scripts.m6_build_signals import signals_from_world
    out = {}
    for st in streams:
        z = np.load(os.path.join(MP, f"Ex{st['ex']}", f"{st['video']}_{st['cam']}.npz"))
        W0, F = z["world"].astype(float), z["frame"]
        fps = 30.0 / int(F[1] - F[0])
        for kind in INJECT:
            if kind == "fast_x2":      # time-compress each correct repetition (then hold the end pose)
                S = st["S"].copy()
                for (a, b), l in zip(st["gt_reps"], st["gt_labels"]):
                    if l != 1 or b - a < 6:
                        continue
                    seg = st["S"][a: b + 1]
                    m = (len(seg) + 1) // 2
                    t0, t1 = np.linspace(0, 1, len(seg)), np.linspace(0, 1, m)
                    S[a: a + m] = np.stack([np.interp(t1, t0, seg[:, j]) for j in range(seg.shape[1])], 1)
                    S[a + m: b + 1] = seg[-1]
                out[(st["video"], st["cam"], kind)] = S.astype(np.float32)
                continue
            W = W0
            for (a, b), l in zip(st["gt_reps"], st["gt_labels"]):
                if l == 1:
                    W = inject_world(W, np.arange(a, min(b, len(W) - 1) + 1), kind)
            out[(st["video"], st["cam"], kind)] = signals_from_world(W, fps)
        print("injected", st["video"], st["cam"], flush=True)
    pickle.dump(out, open(path, "wb"))
    return out


# ------------------------------------------------------------------ person-to-person spread of posture features
def feature_spread(streams, exclude=None):
    """{'signal|stat': s0}: how much the posture features of CORRECT repetitions of other people differ from one
    person's (beyond that person's own spread), pooled over exercises (except `exclude`) - used by the mistake
    templates of rehabnet/core/custom.py."""
    from rehabnet.core.quality import QualityModel, canonical, region_signals
    acc = {}
    for exn in EXERCISES:
        if exn == exclude:
            continue
        per = {}
        for st in streams:
            if st["exercise"] != exn:
                continue
            for (a, b), l in zip(st["gt_reps"], st["gt_labels"]):
                if l == 1 and b - a >= 5:
                    per.setdefault((st["person"], st["video"], st["cam"]), []).append(canonical(st["S"][a: b + 1], exn, st["side"]))
        docs = [k for k, v in per.items() if len(v) >= 5]
        for dk in docs[::2]:
            fx = QualityModel.extractor(exn, per[dk][:8], signals=region_signals(exn))
            Fd = np.array([fx.features(A, None) for A in per[dk][:8]])
            mu, var = Fd.mean(0), Fd.var(0)
            others = [A for k, v in per.items() if k[0] != dk[0] for A in v[:6]]
            Fo = np.array([fx.features(A, None) for A in others])
            r2 = np.maximum(((Fo - mu) ** 2).mean(0) - var, 0)
            for (n, stt), v in zip(fx.feat_names, r2):
                acc.setdefault(f"{n}|{stt}", []).append(v)
    return {k: float(np.sqrt(np.median(v))) for k, v in acc.items()}


# ------------------------------------------------------------------ one doctor recording
def _match(segs, gt_reps, gt_labels):
    out = []
    for a, b, r in segs:
        lab = None
        for k, ((ga, gb), gl) in enumerate(zip(gt_reps, gt_labels)):
            if ga <= r.peak <= gb:
                lab = (k, gl)
                break
        out.append(lab)
    return out


def _job(args):
    from app.server import engine
    from rehabnet.core.custom import CustomQuality, _check_values, analyse, build_models, canonical_signals, make_exercise
    from rehabnet.core.exercises import register_custom
    from rehabnet.core.pipeline import segment_stream
    from rehabnet.core.quality import QualityModel
    from scripts.m7_counter_stress import CONDITIONS as M7C, stream_frames
    doc, mine_streams, others, inj, seg_csv, s0f = args
    from rehabnet.core.custom import load_calibration
    cal = dict(load_calibration(), s0_feat=s0f)
    exn = doc["exercise"]
    ex0 = EXERCISES[exn]
    sided, side = ex0.sided, doc["side"]
    S = [s for s in mine_streams if s["video"] == doc["video"] and s["cam"] == doc["cam"]][0]["S"]
    a, b = doc["window"]
    an = analyse(S[a:b], doc["n"], REGION_OF[exn], sided, side)
    key = f"sim_{exn}_{doc['video']}_{doc['cam']}"
    info = dict(doctor=f"{doc['video']}_{doc['cam']}", exercise=exn, person=doc["person"], view=doc["view"],
                n_stated=doc["n"], n_found=an["n_found"], gates_ok=an["ok"], main="+".join(an["main"]))
    C = canonical_signals(S[a:b], side, sided)
    segs = [C[r["start"]: r["end"] + 1] for r in an["reps"] if not r["outlier"]]
    if len(segs) < 3:
        return info, [], [], [], []
    ex = make_exercise(key, exn, "", REGION_OF[exn], sided, an["weights"], an["center"], segs)
    register_custom(ex)
    models = build_models(ex, segs, cal=cal)
    engine._CACHE["custom:" + key] = models
    q: CustomQuality = models["quality"]
    info.update(key_angles="+".join(ex.key_angles), still="+".join(ex.stability_angles), cue=str(ex.side_cue),
                stats={k: (q.mu[k], q.sd[k]) for k in q.mu})

    def ref_for(sd):
        return models["refs"]["both" if not sided else (sd or "r")]

    def describe(Sx, sd, segs_x, gt_reps, gt_labels, extra):
        rows = []
        for (sa, sb, r), m in zip(segs_x, _match(segs_x, gt_reps, gt_labels)):
            A = Sx[sa: sb + 1]
            v1 = ref_for(sd)["model"].score(A[:, :NA])["score"]
            vals = _check_values(canonical_signals(A, sd, sided), q.main, q.still, q.pairs)
            vals["path"] = v1
            mk = q._mistake(A, sd)
            rows.append(dict(**extra, label=None if m is None else int(m[1]), gt_k=None if m is None else m[0],
                             v1=v1, mistake=None if mk is None else mk[0], **{f"v:{k}": v for k, v in vals.items()}))
        return rows

    # --- scoring on real labels + data for the learning stage
    score_rows, learn = [], []
    for o in others:
        sd = o["side"] if sided else None
        th = ref_for(sd)["thresholds"]
        segs_o = segment_stream(o["S"], key, sd, th, counter_kw=models["counter"])
        rows = describe(o["S"], sd, segs_o, o["gt_reps"], o["gt_labels"],
                        dict(doctor=info["doctor"], exercise=exn, person=o["person"], video=o["video"], cam=o["cam"], inj="none"))
        score_rows += rows
        for (sa, sb, r), row in zip(segs_o, rows):
            if row["label"] is not None:
                learn.append((o["S"][sa: sb + 1], sd, row["label"], o["person"], row["v1"]))
        # injected mistakes in the correct repetitions
        for kind in INJECT:
            Si = inj[(o["video"], o["cam"], kind)]
            segs_i = segment_stream(Si, key, sd, th, counter_kw=models["counter"])
            score_rows += [r_ for r_ in describe(Si, sd, segs_i, o["gt_reps"], o["gt_labels"],
                                                 dict(doctor=info["doctor"], exercise=exn, person=o["person"], video=o["video"],
                                                      cam=o["cam"], inj=kind)) if r_["label"] == 1]
    # --- the doctor's own mistake recordings: (a) their incorrect repetitions, (b) their correct ones leaning forward
    mistake_info = []
    if doc["bad_window"] is not None:
        ba, bb = doc["bad_window"]
        Cb = canonical_signals(S[ba:bb], side, sided)
        segs_b = segment_stream(Cb, key, "r" if sided else None, models["thresholds"], counter_kw=models["counter"])
        mreps = [Cb[x: y + 1] for x, y, _ in segs_b]
        mistake_info.append(dict(kind="own_incorrect", n=len(mreps), reps=mreps))
    lean = inj[(doc["video"], doc["cam"], "lean_fwd")]
    Cl = canonical_signals(lean[a:b], side, sided)
    segs_l = segment_stream(Cl, key, "r" if sided else None, models["thresholds"], counter_kw=models["counter"])
    mistake_info.append(dict(kind="lean_demo", n=len(segs_l), reps=[Cl[x: y + 1] for x, y, _ in segs_l]))
    for mi in mistake_info:
        q2 = pickle.loads(pickle.dumps(q))
        q2.mistakes = []
        ok = q2.add_mistake(mi["reps"], "r" if sided else None, mi["kind"]) if mi["reps"] else False
        for row in score_rows:
            if not ok:
                row[f"mp:{mi['kind']}"] = row[f"mc:{mi['kind']}"] = np.nan
        if ok:
            # re-match every scored repetition against this template
            idx = 0
            for o in others:
                sd = o["side"] if sided else None
                th = ref_for(sd)["thresholds"]
                for Sx, inj_kind in [(o["S"], "none")] + [(inj[(o["video"], o["cam"], k)], k) for k in INJECT]:
                    segs_x = segment_stream(Sx, key, sd, th, counter_kw=models["counter"])
                    labs = _match(segs_x, o["gt_reps"], o["gt_labels"])
                    for (sa, sb, r), m in zip(segs_x, labs):
                        if inj_kind != "none" and (m is None or m[1] != 1):
                            continue
                        mm = q2.mistake_match(Sx[sa: sb + 1], sd)
                        score_rows[idx][f"mp:{mi['kind']}"] = mm[0][0] if mm else np.nan
                        score_rows[idx][f"mc:{mi['kind']}"] = mm[0][1] if mm else np.nan
                        idx += 1
    # --- counting under live conditions (frame-by-frame through the live engine)
    count_rows = []
    for o in others:
        z = np.load(os.path.join(MP, f"Ex{o['ex']}", f"{o['video']}_{o['cam']}.npz"))
        seg = seg_csv[seg_csv.video_id == o["video"]].sort_values("repetition_number")
        for cname in CONDITIONS:
            frames, gt = stream_frames(z, seg, M7C[cname], seed=abs(hash((o["video"], o["cam"], cname))) % 2 ** 32)
            if len(frames) < 2:
                continue
            live = _CountProbe(key, o["side"] if sided else None, 100)
            for tt, w in frames:
                live.add_frame(tt, w)
            st = live.sample_t
            peaks = [st[r.peak] for r in live.counter.reps if r.peak < len(st)]
            used, tp = set(), 0
            for p in peaks:
                for k, (ga, gb) in enumerate(gt):
                    if k not in used and ga - 150 <= p <= gb + 150:
                        used.add(k)
                        tp += 1
                        break
            count_rows.append(dict(doctor=info["doctor"], exercise=exn, condition=cname, video=o["video"], cam=o["cam"],
                                   person=o["person"], gt=len(gt), counted=len(peaks), tp=tp,
                                   minutes=(frames[-1][0] - frames[0][0]) / 60000))
    # --- learning stage: supervised model from k labelled patients
    learn_rows = []
    persons = sorted({x[3] for x in learn})
    for k in (2, 4, 6):
        if len(persons) < k + 1:
            continue
        rng = np.random.default_rng(len(persons) * 7 + k)
        tr_p = set(rng.choice(persons, k, replace=False).tolist())
        tr = [x for x in learn if x[3] in tr_p]
        te = [x for x in learn if x[3] not in tr_p]
        if len({x[2] for x in tr}) < 2 or len({x[2] for x in te}) < 2:
            continue
        try:
            m = QualityModel.fit(key, tr)
        except Exception:
            continue
        for x in te:
            o = m.assess(x[0], x[1], x[4])
            learn_rows.append(dict(doctor=info["doctor"], exercise=exn, k=k, person=x[3], label=x[2], p=o["blend"], flagged=o["flagged"]))
    return info, score_rows, count_rows, learn_rows, [dict(kind=mi["kind"], n=mi["n"]) for mi in mistake_info]


def _probe_class():
    from app.server.engine import LiveSession, signal_row
    from rehabnet.core.exercises import count_value

    class CountProbe(LiveSession):
        """Live session that only counts (no scoring) and records the time of every 10 Hz sample."""
        def __post_init__(self):
            super().__post_init__()
            self.sample_t = []

        def _sample(self, w):
            self.sample_t.append(self._next_t - 100.0)
            a = signal_row(self._filter, w)[:NA]
            self.counter.update(count_value(self.exercise, a, self.side))
            return []

        def _score(self, rep):
            return dict(type="rep_scored")
    return CountProbe


class _Lazy:
    cls = None

    def __call__(self, *a, **k):
        if _Lazy.cls is None:
            _Lazy.cls = _probe_class()
        return _Lazy.cls(*a, **k)


_CountProbe = _Lazy()


# ------------------------------------------------------------------ calibration of the form checks
def kind_of(k):
    from rehabnet.core.custom import CHECKS
    return CHECKS["still" if k.startswith("still:") else k]


def z_table(df, doc_stats, s0):
    """Signed z of every check for every scored repetition. doc_stats: doctor -> {check: (mu, sd)}."""
    cols = [c for c in df.columns if c.startswith("v:")]
    Z = {}
    for c in cols:
        k = c[2:]
        kind, _ = kind_of(k)
        mu = df.doctor.map(lambda d: doc_stats[d].get(k, (np.nan, 0))[0])
        sd = df.doctor.map(lambda d: doc_stats[d].get(k, (np.nan, 0))[1])
        Z[k] = (df[c] - mu) / np.sqrt(sd ** 2 + s0[kind] ** 2)
    return pd.DataFrame(Z, index=df.index)


def exceed(Z, limits):
    E = pd.DataFrame(index=Z.index)
    for k in Z.columns:
        kind, direction = kind_of(k)
        lo, hi = limits[kind]
        z = Z[k]
        if direction == 1:
            E[k] = z.clip(lower=0) / hi
        elif direction == -1:
            E[k] = (-z).clip(lower=0) / lo
        else:
            E[k] = np.where(z > 0, z / hi, -z / lo)
    return E


def calibrate(train, doc_stats, target_good=TARGET_GOOD):
    """s0 per check kind = spread between people of correct repetitions (beyond the doctor's own spread); limits =
    a common quantile of each check's bad-direction z over correct repetitions of new people, chosen so that
    target_good of them get no correction (the built-in exercises use the same target)."""
    ok = train[(train.label == 1) & (train.inj == "none")]
    resid = {}
    for c in [c for c in ok.columns if c.startswith("v:")]:
        k = c[2:]
        kind, _ = kind_of(k)
        for d, g in ok.groupby("doctor"):
            mu, sd = doc_stats[d].get(k, (np.nan, 0))
            v = g[c].dropna()
            if len(v) >= 5 and np.isfinite(mu):
                resid.setdefault(kind, []).append(max(np.mean((v - mu) ** 2) - sd ** 2, 0.0))
    s0 = {kind: float(np.sqrt(np.median(v))) + 1e-6 for kind, v in resid.items()}
    Z = z_table(ok, doc_stats, s0)

    def limits_at(qn):
        lim = {}
        for kind in s0:
            cols = [k for k in Z.columns if kind_of(k)[0] == kind]
            zz = Z[cols].to_numpy().ravel()
            zz = zz[np.isfinite(zz)]
            pos, neg = zz[zz > 0], -zz[zz < 0]
            hi = float(np.quantile(pos, qn)) if len(pos) > 10 else 3.0
            lo = float(np.quantile(neg, qn)) if len(neg) > 10 else 3.0
            lim[kind] = (max(lo, 1.0), max(hi, 1.0))
        return lim
    lo_q, hi_q = 0.5, 0.9999
    for _ in range(30):
        mid = (lo_q + hi_q) / 2
        good = (exceed(Z, limits_at(mid)).max(1) <= 1).mean()
        if good < target_good:
            lo_q = mid
        else:
            hi_q = mid
    return dict(s0=s0, limit={k: list(v) for k, v in limits_at(hi_q).items()}, quantile=hi_q)


TEMPLATE_FALSE_ALARM = 0.05   # a recorded-mistake template may fire on at most this share of correct repetitions
GROSS = 1.5      # a check this far beyond its limit triggers its correction whatever the weighted decision says


def kind_features(Z):
    """Per check kind: the largest deviation in its BAD direction (two-sided checks: _lo and _hi separately)."""
    F = pd.DataFrame(index=Z.index)
    for k in Z.columns:
        kind, d = kind_of(k)
        z = Z[k]
        cols = [(f"{kind}_lo", (-z).clip(lower=0)), (f"{kind}_hi", z.clip(lower=0))] if d == 0 else [(kind, (d * z).clip(lower=0))]
        for name, v in cols:
            F[name] = np.maximum(F[name], v.fillna(0)) if name in F else v.fillna(0)
    return F.fillna(0)


def fit_weights(train, stats, cal, target_good=TARGET_GOOD):
    """How much each kind of check matters, learned from the physiotherapist labels of OTHER exercises (logistic
    regression on the bad-direction deviations). A deviation may only count against a repetition: checks with a
    positive weight are dropped (in REHAB24-6 a smaller or slower repetition than the demonstration was more often
    labelled correct - a dataset trait, not a rule to teach). Threshold: target_good of correct repetitions pass."""
    from sklearn.linear_model import LogisticRegression
    ok = train[train.inj == "none"]
    F = kind_features(z_table(ok, stats, cal["s0"])).clip(0, 10)
    use = list(F.columns)
    while True:
        lr = LogisticRegression(C=0.3, max_iter=2000).fit(F[use], ok.label)
        bad = [c for c, w in zip(use, lr.coef_[0]) if w > 0]
        if not bad:
            break
        use = [c for c in use if c not in bad]
    w = dict(zip(use, map(float, lr.coef_[0])))
    out = dict(weights=w, intercept=float(lr.intercept_[0]), gross=GROSS)
    p = predict_p(F, out)
    e = exceed(z_table(ok, stats, cal["s0"]), {k: tuple(v) for k, v in cal["limit"].items()}).max(1)
    good = ok.label == 1
    lo, hi = 0.0, 1.0
    for _ in range(40):            # threshold on p so that target_good of the correct repetitions get no correction
        mid = (lo + hi) / 2
        frac = ((p[good] >= mid) & (e[good] <= GROSS)).mean()
        if frac > target_good:
            lo = mid
        else:
            hi = mid
    out["p_threshold"] = lo
    out["p_ok_median"] = float(np.median(p[good]))
    return out


def template_thresholds(train, kind="lean_demo"):
    """(projection, cosine) thresholds of the mistake templates: among the settings that fire on at most
    TEMPLATE_FALSE_ALARM of the correct repetitions of new people, the one that recognises most of the demonstrated
    mistake (forward lean injected into other people's correct repetitions)."""
    ok = train[(train.inj == "none") & (train.label == 1)]
    lean = train[train.inj == "lean_fwd"]
    best = (0.0, 1.0, 0.6)
    for pt in np.arange(0.3, 2.01, 0.05):
        for ct in np.arange(0.3, 0.96, 0.05):
            fa = ((ok[f"mp:{kind}"] >= pt) & (ok[f"mc:{kind}"] >= ct)).mean()
            if fa > TEMPLATE_FALSE_ALARM:
                continue
            det = ((lean[f"mp:{kind}"] >= pt) & (lean[f"mc:{kind}"] >= ct)).mean()
            if det > best[0]:
                best = (float(det), float(pt), float(ct))
    return dict(mistake_proj=best[1], mistake_cos=best[2])


def predict_p(F, wcal):
    x = sum(F[k].clip(0, 10) * w for k, w in wcal["weights"].items() if k in F) + wcal["intercept"]
    return 1 / (1 + np.exp(-x))


def decide(df, stats, cal):
    Z = z_table(df, stats, cal["s0"])
    e = exceed(Z, {k: tuple(v) for k, v in cal["limit"].items()}).max(1)
    p = predict_p(kind_features(Z), cal)
    return p, e, (p < cal["p_threshold"]) | (e > cal["gross"])


# ------------------------------------------------------------------ main
def main():
    from multiprocessing import Pool
    from sklearn.metrics import roc_auc_score
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    os.makedirs(RES, exist_ok=True)
    streams = load()
    inj = injected_signals(streams)
    docs = doctor_recordings(streams)
    seg_csv = pd.read_csv(os.path.join(ROOT, "data", "rehab24_6", "Segmentation.csv"), sep=";")
    cache = os.path.join(PROC, "m8_jobs.pkl")
    if os.path.exists(cache):
        res = pickle.load(open(cache, "rb"))
    else:
        jobs = []
        s0f = {exn: feature_spread(streams, exclude=exn) for exn in EXERCISES}
        for doc in docs:
            mine = [s for s in streams if s["video"] == doc["video"] and s["cam"] == doc["cam"]]
            others = [s for s in streams if s["exercise"] == doc["exercise"] and s["person"] != doc["person"]]
            sub_inj = {k: v for k, v in inj.items() if any(k[0] == o["video"] and k[1] == o["cam"] for o in others + mine)}
            jobs.append((doc, mine, others, sub_inj, seg_csv[seg_csv.video_id.isin({o["video"] for o in others})], s0f[doc["exercise"]]))
        with Pool(workers) as pool:
            res = pool.map(_job, jobs, chunksize=1)
        pickle.dump(res, open(cache, "wb"))
    info = pd.DataFrame([r[0] for r in res])
    S = pd.DataFrame([x for r in res for x in r[1]])
    CN = pd.DataFrame([x for r in res for x in r[2]])
    L = pd.DataFrame([x for r in res for x in r[3]])
    stats = {i["doctor"]: i["stats"] for i in (r[0] for r in res) if "stats" in i}
    info.drop(columns=["stats"], errors="ignore").to_csv(os.path.join(RES, "doctors.csv"), index=False)
    # ---------------- counting
    m7 = pd.read_csv(os.path.join(ROOT, "results", "m7", "counter_stress_app.csv"))
    crow = []
    for c in CONDITIONS:
        g = CN[CN.condition == c]
        b = m7[m7.condition == c]
        false = "false counts" in c
        crow.append(dict(condition=c,
                         custom=(g.counted.sum() / g.minutes.sum()) if false else g.tp.sum() / g["gt"].sum(),
                         builtin=(b.counted.sum() / b.minutes.sum()) if false else b.tp.sum() / b["gt"].sum(),
                         custom_precision=np.nan if false else g.tp.sum() / max(g.counted.sum(), 1),
                         builtin_precision=np.nan if false else b.tp.sum() / max(b.counted.sum(), 1)))
    count_sum = pd.DataFrame(crow)
    per_ex = CN[CN.condition == CONDITIONS[0]].groupby("exercise").apply(lambda g: g.tp.sum() / g["gt"].sum()).rename("custom")
    per_ex_b = m7[m7.condition == CONDITIONS[0]].groupby("exercise").apply(lambda g: g.tp.sum() / g["gt"].sum()).rename("builtin")
    count_ex = pd.concat([per_ex, per_ex_b], axis=1)
    # ---------------- scoring: leave-one-exercise-out calibration
    S = S[S.label.notna()].copy()
    S["label"] = S.label.astype(int)
    out_rows, inj_rows, cals = [], [], {}
    m6 = pd.read_csv(os.path.join(ROOT, "results", "m6", "quality_eval_summary.csv"))
    builtin_inj = _builtin_injected(streams, inj)
    for exn in EXERCISES:
        tr, te = S[S.exercise != exn], S[S.exercise == exn].copy()
        cal = calibrate(tr, stats)
        cal.update(fit_weights(tr, stats, cal))
        cal.update(template_thresholds(tr))
        cals[exn] = cal
        te["p"], te["e"], te["flag"] = decide(te, stats, cal)
        for mk in ("own_incorrect", "lean_demo"):
            # a template only names the problem of a repetition the decision flagged (rehabnet/core/custom.py)
            te[f"named_{mk}"] = te.flag & (te[f"mp:{mk}"] >= cal["mistake_proj"]) & (te[f"mc:{mk}"] >= cal["mistake_cos"])
        real = te[te.inj == "none"]
        ok, bad = real[real.label == 1], real[real.label == 0]
        aucs = [roc_auc_score(g.label, g.p) for _, g in real.groupby("doctor") if g.label.nunique() == 2]
        b = m6[m6.exercise == exn].iloc[0]
        out_rows.append(dict(exercise=exn, doctors=real.doctor.nunique(), custom_auc=np.mean(aucs),
                             custom_correct_good=1 - ok.flag.mean(), custom_incorrect_corrected=bad.flag.mean(),
                             correct_given_lean_text=ok["named_lean_demo"].mean(),
                             builtin_auc=b.v2_auc, builtin_correct_good=b.v2_correct_told_good,
                             builtin_incorrect_corrected=b.v2_incorrect_corrected, builtin_v1_auc=b.v1_auc))
        for kind in INJECT:
            g = te[te.inj == kind]
            bi = builtin_inj[(builtin_inj.exercise == exn) & (builtin_inj.inj == kind)]
            inj_rows.append(dict(exercise=exn, mistake=kind, custom_detected=g.flag.mean(), builtin_detected=bi.flagged.mean(),
                                 detected_with_doctor_text=g["named_lean_demo"].sum() / max(g.flag.sum(), 1)))
    sc = pd.DataFrame(out_rows)
    sc.loc[len(sc)] = dict(exercise="MEAN", **sc.drop(columns="exercise").mean())
    ij = pd.DataFrame(inj_rows)
    ij_sum = ij.groupby("mistake")[["custom_detected", "builtin_detected", "detected_with_doctor_text"]].mean()
    # learning stage
    lr = []
    for (exn, k), g in L.groupby(["exercise", "k"]):
        aucs = [roc_auc_score(x.label, x.p) for _, x in g.groupby("doctor") if x.label.nunique() == 2]
        ok, bad = g[g.label == 1], g[g.label == 0]
        lr.append(dict(exercise=exn, k=k, auc=np.mean(aucs), correct_good=1 - ok.flagged.mean(), incorrect_corrected=bad.flagged.mean()))
    lr = pd.DataFrame(lr)
    lr_sum = lr.groupby("k")[["auc", "correct_good", "incorrect_corrected"]].mean()
    # final calibration from all six exercises
    final = calibrate(S, stats)
    final.update(fit_weights(S, stats, final))
    final["s0_feat"] = feature_spread(streams)
    final.update(template_thresholds(S))
    json.dump(dict(final, note="learned by scripts/m8_custom_eval.py on REHAB24-6 (all six exercises)"),
              open(os.path.join(ROOT, "rehabnet", "core", "custom_calibration.json"), "w"), indent=1)
    for name, df_ in (("counting", count_sum), ("counting_per_exercise", count_ex), ("scoring", sc),
                      ("injected", ij), ("injected_summary", ij_sum), ("learning", lr), ("learning_summary", lr_sum)):
        df_.round(4).to_csv(os.path.join(RES, f"{name}.csv"))
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    print("doctor recordings:", len(info), "| repetitions found = stated:", (info.n_found == info.n_stated).mean().round(3),
          "| gates passed:", info.gates_ok.mean().round(3))
    print(count_sum.round(3).to_string(index=False))
    print(count_ex.round(3).to_string())
    print(sc.round(3).to_string(index=False))
    print(ij_sum.round(3).to_string())
    print(lr_sum.round(3).to_string())
    print("final calibration:", json.dumps(final))


def _builtin_injected(streams, inj):
    """The built-in pipeline (LOPO fold models of scripts/m9_baseline_eval.py) on the injected repetitions."""
    path = os.path.join(RES, "builtin_injected.csv")
    if os.path.exists(path):
        return pd.read_csv(path)
    from rehabnet.core.feedback import feedback  # noqa: F401
    from rehabnet.core.pipeline import segment_stream
    folds = pickle.load(open(os.path.join(PROC, "m9_folds.pkl"), "rb"))
    rows = []
    for st in streams:
        exn, side, person = st["exercise"], st["side"], st["person"]
        th, v1m = folds["v1"][(exn, side, person)]
        qm = folds["q"][(exn, person)]
        for kind in INJECT:
            Si = inj[(st["video"], st["cam"], kind)]
            segs = segment_stream(Si[:, :NA], exn, side, th)
            for (a, b, r), m in zip(segs, _match(segs, st["gt_reps"], st["gt_labels"])):
                if m is None or m[1] != 1:
                    continue
                A = Si[a: b + 1]
                o = qm.assess(A, side, v1_score=v1m.score(A[:, :NA])["score"])
                rows.append(dict(exercise=exn, video=st["video"], cam=st["cam"], inj=kind, flagged=o["flagged"]))
        print("builtin injected", st["video"], st["cam"], flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(path, index=False)
    return df


if __name__ == "__main__":
    main()
