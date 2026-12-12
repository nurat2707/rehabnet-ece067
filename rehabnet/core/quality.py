"""Repetition quality model v2: posture features + a classifier learned from physiotherapist labels.

Why: the v1 score (scoring.py) collapses a repetition into six global factors (DTW distance, NCC, range of motion,
trunk stability, tempo, symmetry). A specific mistake - raising the arm forwards instead of sideways, leaning the
chest forward in a squat, hitching the hip in leg abduction - hardly moves those totals, so on REHAB24-6 only 42 %
of incorrect repetitions received a correction (scripts/m3_live_eval.py).

What: every repetition (10 Hz) is described signal by signal - joint angles (angles.py) and body-frame posture
signals (geometry.py), restricted to the body region that matters for the exercise:
  rest / peak / min / max / range of each signal, its time-normalised deviation (mean |diff| and mean diff) from
  the average correct repetition, the duration, and left-right differences for bilateral exercises.
A per-exercise L2 logistic regression trained on the REHAB24-6 correct/incorrect labels gives P(correct). It is
blended with the v1 score (rank-averaged through their distributions on held-out people, weight W_V1), the blend is
mapped to the 0-100 score and compared with a threshold set so that a chosen share of correct repetitions (on
held-out people) gets no correction. Feedback names the signals that push the repetition towards 'incorrect'.

Sided exercises are mirrored to one canonical side ('r' = the exercising side) so left and right train one model.
The fitted model is plain numpy: the app needs no scikit-learn at run time.
Validation (leave-one-person-out, live repetition counter): scripts/m6_quality_eval.py.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .angles import ANGLE_NAMES
from .exercises import count_series, ex_of, resolve
from .geometry import SIGNAL_NAMES, mirror_signals

N_CURVE = 20  # samples of the time-normalised curve
ALL_STATS = ("rest", "peak", "min", "max", "rom", "dev", "bias")
W_V1 = 0.3     # weight of the v1 score in the blend (chosen in scripts/m6_quality_explore.py)
GUARD_FALSE_ALARM = 0.01   # per guard measure: share of correct repetitions (new people) it may flag

_ARMS = [n for n in SIGNAL_NAMES if any(k in n for k in ("shoulder", "elbow", "wrist", "arm", "trunk", "head", "pelvis"))]
_LEGS = [n for n in SIGNAL_NAMES if any(k in n for k in ("hip", "knee", "ankle", "heel", "foot", "thigh", "trunk", "pelvis", "head"))]
REGION = {"arm_abduction": _ARMS, "arm_vw": _ARMS, "pushup_table": list(SIGNAL_NAMES), "leg_abduction": _LEGS,
          "lunge": _LEGS, "squat": _LEGS}


def region_signals(exercise) -> list:
    """Signals the quality model looks at: per built-in exercise, or from a custom exercise's body region."""
    ex = ex_of(exercise)
    if ex.key in REGION:
        return REGION[ex.key]
    return {"arms": _ARMS, "legs": _LEGS}.get(ex.region, list(SIGNAL_NAMES))


def guard_items(exercise: str):
    """Clinically key measures checked by the range guard: (name, [(signal, stat)...] averaged, bad direction).
    direction -1: too small is wrong, +1: too large is wrong, 0: both. Canonical side ('r' = exercising side)."""
    ex = ex_of(exercise)
    count = [(resolve(a, "r"), "rom") for a in ex.count_angle]
    return [("movement", count, 0), ("trunk_fwd", [("trunk_fwd", "max")], 1),
            ("trunk_side", [("trunk_side", "rom")], 1), ("trunk_lean", [("trunk_lean", "max")], 1)]


def canonical(A: np.ndarray, exercise: str, side: str | None) -> np.ndarray:
    """Mirror a left-sided repetition so the exercising side is always 'r'. A: (T, signals) with the columns of
    SIGNAL_NAMES (joint angles first)."""
    if ex_of(exercise).sided and side == "l":
        return mirror_signals(np.asarray(A))
    return np.asarray(A)


def _fill(A):
    A = np.array(A, float)
    t = np.arange(len(A))
    for j in range(A.shape[1]):
        m = np.isfinite(A[:, j])
        if m.any() and (~m).any():
            A[~m, j] = np.interp(t[~m], t[m], A[m, j])
        elif not m.any():
            A[:, j] = 0.0
    return A


def _curve(A, n=N_CURVE):
    T = len(A)
    if T < 2:
        return np.repeat(A[:1], n, 0)
    t0, t1 = np.linspace(0, 1, T), np.linspace(0, 1, n)
    return np.stack([np.interp(t1, t0, A[:, j]) for j in range(A.shape[1])], 1)


def _peak_index(A, exercise, direction):
    return int(np.argmax(direction * count_series(exercise, A, "r")))


def _cdf(sorted_vals, v):
    return float(np.searchsorted(sorted_vals, v, side="right") / max(len(sorted_vals), 1))


# ------------------------------------------------------------------ feedback text
def message(exercise: str, name: str, stat: str, sign: float) -> str | None:
    """Plain-language correction for a signal (canonical side: 'r' = the exercising side for sided exercises).
    sign > 0: the repetition's value is larger than in correct repetitions."""
    ex = ex_of(exercise)
    sided = ex.sided
    side_of = name[:2] if name[:2] in ("l_", "r_") else ""
    if sided:
        limb = "" if side_of == "r_" else "other "
    else:
        limb = {"l_": "left ", "r_": "right "}.get(side_of, "")
    base = name[2:] if side_of else name
    arm, leg, knee = f"{limb}arm", f"{limb}leg", f"{limb}knee"
    moving_arm = sided and side_of == "r_" or not sided
    if base in ("trunk_fwd", "trunk_lean"):
        if exercise in ("squat", "lunge"):
            return "Keep your chest up - you leaned forward more than in a correct repetition." if sign > 0 else \
                "Sit back a little more, as in the demonstration."
        return "Keep your upper body upright - don't lean." if sign > 0 else None
    if base == "trunk_side":
        return "Keep your upper body upright - don't lean to the side."
    if base == "pelvis_tilt":
        return "Keep your hips level - don't hitch or drop one hip."
    if base == "shoulder_tilt":
        return "Keep your shoulders level - don't shrug or tilt."
    if base == "head_fwd":
        return "Keep your head in line with your body - look straight ahead."
    if base in ("wrist_fwd", "elbow_fwd", "arm_plane"):
        if not moving_arm:
            return f"Keep your {arm} still by your side."
        if exercise == "arm_vw":
            return f"Keep your {arm} in line with your body - not in front of it." if sign > 0 else \
                f"Bring your {arm} slightly forward, as in the demonstration."
        if exercise == "pushup_table":
            return "Keep your elbows at the angle shown in the demonstration." if sign > 0 else None
        return f"Raise your {arm} out to the side, not forwards." if sign > 0 else \
            f"Raise your {arm} slightly more in front of you, as in the demonstration."
    if base in ("wrist_up", "elbow_up", "shoulder"):
        if not moving_arm:
            return f"Keep your {arm} still by your side."
        if exercise == "pushup_table":
            return "Keep your shoulders and arms steady - move only at the elbows."
        if stat in ("rest", "min"):
            return f"Lower your {arm} fully between repetitions." if sign > 0 else None
        return f"Raise your {arm} higher." if sign < 0 else f"Don't raise your {arm} so high - keep it controlled."
    if base in ("wrist_out", "elbow_out"):
        if not moving_arm:
            return f"Keep your {arm} still by your side."
        if exercise == "pushup_table":
            return "Keep your elbows closer to your body." if sign > 0 else "Place your hands a little wider."
        return f"Move your {arm} further out to the side." if sign < 0 else f"Keep your {arm} a little closer to your body."
    if base == "elbow":
        if exercise in ("pushup_table", "arm_vw") and stat not in ("rest",):
            more = (sign > 0) != (stat == "rom")
            return f"Bend your {limb}elbow{'s' if not limb else ''} more." if more else f"Don't bend your {limb}elbow so far - keep it controlled."
        return f"Keep your {limb}elbow straight." if sign < 0 else None
    if exercise == "pushup_table" and base in ("knee", "hip", "knee_fwd", "ankle_fwd", "heel_lift", "foot_up", "knee_out",
                                              "ankle_out", "knee_over_toe", "hip_abd_l", "hip_abd_r"):
        return "Keep your body in a straight line and your feet still - move only your arms."
    if base == "knee_width_ratio":
        return "Push your knees outwards - don't let them cave in." if sign < 0 else "Keep your knees in line with your feet."
    if base == "knee_over_toe":
        return f"Don't let your {knee} travel past your toes - sit back." if sign > 0 else None
    if base == "heel_lift":
        return "Keep your heels on the floor." if sign > 0 else None
    if base in ("knee_out", "ankle_out", "hip_abd_r", "hip_abd_l", "abd_r", "abd_l") or name.startswith("hip_abd"):
        if exercise == "leg_abduction":
            lifting = name in ("hip_abd_r", "r_knee_out", "r_ankle_out")
            if lifting:
                return "Lift your leg further out to the side." if sign < 0 else "Don't swing your leg too far - keep it controlled."
            return "Keep your standing leg straight and still."
        return f"Keep your {knee} in line with your foot." if sign < 0 else f"Keep your {knee} in line with your foot - don't let it drift out."
    if base in ("knee_fwd", "ankle_fwd", "foot_up"):
        if exercise == "leg_abduction":
            return "Lift your leg straight out to the side, not forwards or backwards." if side_of == "r_" else \
                "Keep your standing leg straight and still."
        if exercise == "lunge":
            return "Take a longer step and lower straight down." if sign < 0 else "Keep your front knee above your ankle."
        return "Keep your feet flat and still."
    if base == "knee":
        if exercise == "squat" or exercise == "lunge":
            deeper = (sign > 0) != (stat == "rom")
            return f"Bend your {knee} more - go a little lower." if deeper else f"Don't bend your {knee} so far - keep it controlled."
        return f"Keep your {knee} straight." if sign < 0 else None
    if base == "hip":
        if exercise in ("squat", "lunge"):
            return "Sit back with your hips, as in the demonstration." if (sign > 0) != (stat == "rom") else \
                "Keep your chest up - don't fold forward at the hips."
        return "Keep your body straight at the hips." if sign < 0 else None
    return None


@dataclass
class QualityModel:
    exercise: str
    direction: float                       # +1 if the counting angle rises towards the peak
    signals: list = field(default_factory=list)
    stats: tuple = ALL_STATS
    feat_names: list = field(default_factory=list)
    ref_curve: np.ndarray = None           # (N_CURVE, n_signals) mean correct repetition (canonical side)
    mu: np.ndarray = None
    sd: np.ndarray = None
    mu_ok: np.ndarray = None               # mean features of correct repetitions (explanations)
    coef: np.ndarray = None
    intercept: float = 0.0
    w_v1: float = W_V1
    q_p: np.ndarray = None                 # sorted held-out P(correct) of training reps (blend CDF)
    q_v1: np.ndarray = None                # sorted v1 scores of training reps (blend CDF)
    sd_ok: np.ndarray = None               # feature spread of correct repetitions (range guard)
    guard_lim: dict = field(default_factory=dict)  # guard measure -> (low z limit, high z limit)
    threshold: float = 0.5                 # blend value below which a repetition gets a correction
    ok_median: float = 0.8                 # median blend value of correct repetitions (score calibration)
    n_train: int = 0
    delta: np.ndarray = None               # personal baseline: feature shift (patient's baseline mean - correct mean)
    n_personal: int = 0                    # number of baseline repetitions behind `delta`

    # ---------------------------------------------------------------- features
    def features(self, A: np.ndarray, side: str | None) -> np.ndarray:
        A = _fill(canonical(A, self.exercise, side))
        ex = ex_of(self.exercise)
        X = A[:, [SIGNAL_NAMES.index(a) for a in self.signals]]
        p = _peak_index(A, self.exercise, self.direction)
        k = max(1, len(X) // 6)
        rest = 0.5 * (np.median(X[:k], 0) + np.median(X[-k:], 0))
        peak = X[max(0, p - 1): min(len(X), p + 2)].mean(0)
        mn, mx = np.percentile(X, 5, 0), np.percentile(X, 95, 0)
        C = _curve(X)
        ref = self.ref_curve if self.ref_curve is not None else C
        vals = dict(rest=rest, peak=peak, min=mn, max=mx, rom=mx - mn, dev=np.mean(np.abs(C - ref), 0),
                    bias=np.mean(C - ref, 0))
        f = [vals[s] for s in self.stats] + [[len(A) / 10.0]]
        if ex.symmetric_pairs:
            f.append([np.mean(np.abs(A[:, ANGLE_NAMES.index(a)] - A[:, ANGLE_NAMES.index(b)])) for a, b in ex.symmetric_pairs])
        return np.concatenate([np.ravel(v) for v in f]).astype(float)

    def _x(self, A, side, raw=None) -> np.ndarray:
        """Features as the model sees them. With a personal baseline (`delta` = patient's approved mean - correct
        mean) a value anywhere between the patient's baseline and the typical correct value counts as typical, and
        a deviation is measured from whichever of the two is nearer: a limited range the doctor accepted is not a
        mistake, moving further towards the normal range (progress) is not penalised, and moving less than at
        baseline - or a posture error beyond both - still is."""
        x = self.features(A, side) if raw is None else raw
        d = getattr(self, "delta", None)
        if d is None:
            return x
        mu = self.mu_ok
        b = mu + d
        inside = (x >= np.minimum(mu, b)) & (x <= np.maximum(mu, b))
        beyond_baseline = np.where(d > 0, x > b, x < b)
        return np.where(inside, mu, np.where(beyond_baseline, x - d, x))

    def personalise(self, reps, side, mode: str = "all", shrink: float = 2.0) -> "QualityModel":
        """Copy of the model for one patient (Milestone 4 baseline, made to work with v2): `reps` are the patient's
        repetitions that the doctor approved (arrays with the SIGNAL_NAMES columns). The features are re-centred on
        their mean, shrunk towards the population for few repetitions (n / (n + shrink)), so a limited but accepted
        range of motion is not reported as a mistake, while a repetition that differs from the patient's OWN
        approved movement still is. Spreads, weights and the threshold stay those learned on REHAB24-6.
        mode: 'all' = every feature, 'moving' = only features of signals that move in the exercise (and duration),
        'count' = only the counting signal(s) and duration.
        Chosen with scripts/m9_baseline_eval.py."""
        import copy
        X = np.array([self.features(A, side) for A in reps if len(A) >= 3])
        m = copy.copy(self)
        if len(X) == 0:
            return m
        n = len(X)
        d = (n / (n + shrink)) * (X.mean(0) - self.mu_ok)
        if mode == "count":      # only the counting movement itself (its range / end points) and the duration
            cs = {resolve(a, "r") for a in ex_of(self.exercise).count_angle}
            keep = np.array([stat == "duration" or name in cs for name, stat in self.feat_names])
            d = np.where(keep, d, 0.0)
        elif mode == "moving":
            pos = {f: i for i, f in enumerate(self.feat_names)}
            keep = np.zeros(len(d), bool)
            for i, (name, stat) in enumerate(self.feat_names):
                if stat == "duration":
                    keep[i] = True
                elif (name, "rom") in pos and (name, "rest") in pos:
                    r, q = pos[(name, "rom")], pos[(name, "rest")]
                    keep[i] = self.mu_ok[r] > 3 * self.sd_ok[q]
            d = np.where(keep, d, 0.0)
        m.delta, m.n_personal = d, n
        return m

    def _names(self):
        names = [(a, s) for s in self.stats for a in self.signals] + [("duration", "duration")]
        return names + [(f"{a}|{b}", "sym") for a, b in ex_of(self.exercise).symmetric_pairs]

    # ---------------------------------------------------------------- training (offline, needs scikit-learn)
    @classmethod
    def extractor(cls, exercise, ok, signals=None, stats=ALL_STATS) -> "QualityModel":
        """Feature extractor only (no classifier) from correct repetitions `ok` (canonical side, SIGNAL_NAMES columns):
        the direction of the movement and the average correct curve. Used by _fit_core and by the doctor-created
        exercises' mistake templates (rehabnet/core/custom.py)."""
        ok = [_fill(A) for A in ok]
        cs = [count_series(exercise, A, "r") for A in ok]
        mid = np.mean([np.mean(c[len(c) // 3: 2 * len(c) // 3 + 1]) for c in cs])
        ends = np.mean([np.mean(np.r_[c[:2], c[-2:]]) for c in cs])
        m = cls(ex_of(exercise).key, 1.0 if mid >= ends else -1.0, signals=list(signals or region_signals(exercise)),
                stats=tuple(stats))
        si = [SIGNAL_NAMES.index(n) for n in m.signals]
        m.ref_curve = np.mean([_curve(A[:, si]) for A in ok], 0)
        m.feat_names = m._names()
        return m

    @classmethod
    def _fit_core(cls, exercise, reps, C, signals, stats):
        from sklearn.linear_model import LogisticRegression
        m = cls.extractor(exercise, [canonical(r[0], exercise, r[1]) for r in reps if r[2] == 1], signals, stats)
        X = np.array([m.features(r[0], r[1]) for r in reps])
        y = np.array([r[2] for r in reps])
        m.mu, m.sd = X.mean(0), X.std(0) + 1e-6
        lr = LogisticRegression(C=C, max_iter=3000).fit((X - m.mu) / m.sd, y)
        m.coef, m.intercept = lr.coef_[0], float(lr.intercept_[0])
        m.mu_ok = X[y == 1].mean(0)
        m.sd_ok = X[y == 1].std(0) + 1e-6
        m.n_train = len(reps)
        return m

    @classmethod
    def fit(cls, exercise, reps, C=0.03, target_good=0.75, signals=None, stats=ALL_STATS, w_v1=W_V1):
        """reps: list of (A (T, SIGNAL_NAMES) at 10 Hz, side, label 1/0, person id, v1 score or None).
        The blend CDFs and the threshold come from held-out predictions (inner leave-one-person-out), so the share
        of correct repetitions called good on NEW people is close to target_good."""
        signals = signals or region_signals(exercise)
        m = cls._fit_core(exercise, reps, C, signals, stats)
        persons = sorted({r[3] for r in reps})
        p_oof = np.full(len(reps), np.nan)
        z_oof = {}
        for p in persons:
            tr = [r for r in reps if r[3] != p]
            if len({r[2] for r in tr}) < 2:
                continue
            mi = cls._fit_core(exercise, tr, C, signals, stats)
            for i, r in enumerate(reps):
                if r[3] == p:
                    p_oof[i] = mi.predict(r[0], r[1])
                    for k, v in mi.guard_z(r[0], r[1]).items():
                        z_oof.setdefault(k, {})[i] = v
        y = np.array([r[2] for r in reps])
        v1 = np.array([np.nan if r[4] is None else r[4] for r in reps], float)
        ok = np.isfinite(p_oof)
        m.q_p = np.sort(p_oof[ok])
        m.w_v1 = w_v1 if np.isfinite(v1).all() else 0.0
        m.q_v1 = np.sort(v1[np.isfinite(v1)]) if m.w_v1 else np.array([])
        b = np.array([m.blend(p_oof[i], v1[i]) for i in range(len(reps)) if ok[i]])
        yb = y[ok]
        m.threshold = float(np.quantile(b[yb == 1], 1 - target_good))
        m.ok_median = float(np.median(b[yb == 1]))
        m.guard_lim = {}
        for name, _, direction in guard_items(exercise):
            zc = np.array([v for i, v in z_oof.get(name, {}).items() if y[i] == 1 and np.isfinite(v)])
            if len(zc) < 20:
                continue
            lo = min(-2.0, float(np.quantile(zc, GUARD_FALSE_ALARM))) if direction <= 0 else -np.inf
            hi = max(2.0, float(np.quantile(zc, 1 - GUARD_FALSE_ALARM))) if direction >= 0 else np.inf
            m.guard_lim[name] = (lo, hi)
        return m

    # ---------------------------------------------------------------- range guard
    def guard_z(self, A, side, x=None) -> dict:
        """Signed deviation (in SDs of correct repetitions) of each key measure: {name: z}."""
        if self.sd_ok is None:
            return {}
        x = self._x(A, side) if x is None else x
        pos = {n: i for i, n in enumerate(self.feat_names)}
        out = {}
        for name, feats, _ in guard_items(self.exercise):
            idx = [pos[f] for f in feats if f in pos]
            if idx:
                out[name] = float((x[idx].mean() - self.mu_ok[idx].mean()) / self.sd_ok[idx].mean())
        return out

    def guard(self, A, side, x=None):
        """Key measure furthest beyond its limit: (exceedance = |z| / limit (>1 = flag), name, sign, value, correct mean)."""
        raw = self.features(A, side) if x is None else x
        x = self._x(A, side, raw=raw)
        ref = raw - x + self.mu_ok          # the value each feature is compared with (baseline or typical correct)
        pos = {n: i for i, n in enumerate(self.feat_names)}
        best = (0.0, None, 0.0, 0.0, 0.0)
        for name, z in self.guard_z(A, side, x).items():
            lo, hi = self.guard_lim.get(name, (-np.inf, np.inf))
            e = z / hi if z > 0 and np.isfinite(hi) else (z / lo if z < 0 and np.isfinite(lo) else 0.0)
            if e > best[0]:
                feats = [pos[f] for f in dict((n, f) for n, f, _ in guard_items(self.exercise))[name] if f in pos]
                # shown values: the repetition as measured, and its target (the patient's baseline if personalised)
                best = (float(e), name, float(np.sign(z)), float(raw[feats].mean()), float(ref[feats].mean()))
        return best

    def guard_message(self, item, sign, value, want):
        ex = self.exercise
        if item == "movement":
            if sign < 0:
                text = {"arm_abduction": "Raise your arm higher", "leg_abduction": "Lift your leg further out to the side",
                        "squat": "Squat a little deeper", "lunge": "Sink a little lower into the lunge",
                        "pushup_table": "Bend your elbows more to bring your chest closer",
                        "arm_vw": "Pull your elbows further down into the W"}.get(ex, "Make the movement bigger")
            else:
                text = "Control the movement - you moved further than needed"
            return f"{text} (moved {value:.0f}\u00b0, aim for about {want:.0f}\u00b0)."
        return message(ex, item, "max", 1.0)

    # ---------------------------------------------------------------- inference (numpy only)
    def predict(self, A, side) -> float:
        z = (self._x(A, side) - self.mu) / self.sd
        return float(1 / (1 + np.exp(-(z @ self.coef + self.intercept))))

    def blend(self, p: float, v1_score: float | None) -> float:
        cp = _cdf(self.q_p, p) if self.q_p is not None and len(self.q_p) else p
        if not self.w_v1 or v1_score is None or not np.isfinite(v1_score) or not len(self.q_v1):
            return cp
        return (1 - self.w_v1) * cp + self.w_v1 * _cdf(self.q_v1, v1_score)

    def score(self, b: float) -> float:
        """0-100: a typical correct repetition ~90, the correction threshold = 60."""
        t, m = self.threshold, max(self.ok_median, self.threshold + 1e-3)
        if b >= m:
            return float(min(100.0, 90 + 10 * (b - m) / max(1 - m, 1e-6)))
        if b >= t:
            return float(60 + 30 * (b - t) / (m - t))
        return float(max(0.0, 60 * b / max(t, 1e-6)))

    def explain(self, A, side, top=3):
        """Signals pushing the repetition towards 'incorrect': [(signal, stat, sign vs correct reps, contribution)].
        For the curve deviation ('dev', no direction) the direction comes from the signal's mean difference."""
        x = self._x(A, side)
        contrib = self.coef * (x - self.mu_ok) / self.sd
        pos = {n: i for i, n in enumerate(self.feat_names)}
        out, seen = [], set()
        for i in np.argsort(contrib):
            if contrib[i] >= 0 or len(out) >= top:
                break
            name, stat = self.feat_names[i]
            if name in seen or stat == "duration":
                continue
            seen.add(name)
            j = pos.get((name, "bias"), i) if stat == "dev" else i
            out.append((name, stat, float(np.sign(x[j] - self.mu_ok[j]) or 1.0), float(contrib[i])))
        return out

    def assess(self, A, side, v1_score: float | None = None) -> dict:
        p = self.predict(A, side)
        b = self.blend(p, v1_score)
        e, item, gsign, gval, gwant = self.guard(A, side)
        guarded = e > 1.0
        flagged = b < self.threshold or guarded
        msgs = []
        if guarded:
            msgs.append(dict(code=f"guard:{item}", severity=2, text=self.guard_message(item, gsign, gval, gwant)))
        if flagged:
            for name, stat, sign, c in self.explain(A, side):
                text = "Move both sides evenly - one side is doing more than the other." if stat == "sym" else \
                    message(self.exercise, name, stat, sign)
                if text and all(m["text"] != text for m in msgs):
                    msgs.append(dict(code=f"q:{name}:{stat}", severity=2 if b < self.threshold / 2 else 1, text=text))
        score = self.score(b)
        if guarded:
            score = min(score, 59.0 / e)
        return dict(p_correct=p, blend=b, score=score, flagged=bool(flagged), guarded=bool(guarded), feedback=msgs[:2])
