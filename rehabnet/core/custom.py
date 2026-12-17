"""Doctor-created exercises (Milestone 8): from a recording of the doctor's repetitions to an exercise definition,
counter, references and form checks. Design and the analysis behind every choice: docs/custom_exercises_design.md;
validation on REHAB24-6: scripts/m8_custom_eval.py.

Input: the doctor's recording as 10 Hz signal rows (SIGNAL_NAMES columns; produced by the live engine's own pipeline,
app/server/engine.py signals_from_frames), the number of repetitions the doctor performed, the body region the
exercise trains (arms / legs / trunk / whole), and whether it is done with one side (and which).

Counting signal: a weighted combination of the region's joint angles. Seeds (single joints, principal movements)
are tried; the one that reproduces the stated number of repetitions with the largest movement cuts the repetitions,
and the final weights are the dominant direction of the AVERAGE repetition (time-normalised), so movement that does
not repeat with every repetition (fidgeting) averages out. On REHAB24-6 this found 91 % of other people's
repetitions (built-in exercises: 94 %) at the same precision.

Everything is stored for the canonical side 'r' (= the exercising side): a left-side recording is mirrored.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

import numpy as np

from .angles import ANGLE_NAMES
from .exercises import ANGLE_MIRROR, Exercise, _swap
from .geometry import SIGNAL_NAMES, mirror_signals
from .reps import LIVE_TAU, RepThresholds, live_counter, smooth, thresholds_from_reps, trim_rep

NA = len(ANGLE_NAMES)
REGION_ANGLES = {
    "arms": ["l_elbow", "r_elbow", "l_shoulder", "r_shoulder"],
    "legs": ["l_hip", "r_hip", "l_knee", "r_knee", "hip_abd_l", "hip_abd_r", "thigh_spread"],
    "trunk": ["trunk_lean", "l_hip", "r_hip"],
    "whole": list(ANGLE_NAMES),
}
REGION_TEXT = {"arms": "arms and shoulders", "legs": "legs and hips", "trunk": "trunk", "whole": "whole body"}
# posture signals that may also count a trunk exercise (Milestone 14): bending sideways, twisting, bending forward -
# joint angles alone do not see a side bend or a twist (KIMORE's were counted on a hip angle)
REGION_EXTRA = {"trunk": ["trunk_side", "trunk_rot", "trunk_fwd"], "whole": ["trunk_side", "trunk_rot", "trunk_fwd"]}
COUNT_EXTRA = ["trunk_side", "trunk_rot", "trunk_fwd"]
COUNT_FLOOR = 2.5          # degrees: the counting signal is a unit-weight combination of joint angles
COUNT_FLOOR_FRAC = 0.10    # live counter: minimum swing as a share of the doctor's movement (scripts/m8_custom_eval.py)
MOVING_DEG = 15.0          # a joint "moves" in the exercise when its range in the average repetition exceeds this
STILL_DEG = 10.0           # ... and "should stay still" below this
MIN_REPS = 5
CALIBRATION = os.path.join(os.path.dirname(os.path.abspath(__file__)), "custom_calibration.json")

# plain-language names (canonical: for one-sided exercises 'r' = the exercising side, 'l' = the other side)
_PART = {"elbow": "elbow", "shoulder": "arm", "hip": "hip", "knee": "knee"}


def part_name(angle: str, sided: bool) -> str:
    """'r_knee' -> 'knee' (one-sided, exercising side) / 'right knee' (two-sided); 'hip_abd_l' -> 'other leg'..."""
    if angle == "trunk_lean":
        return "upper body"
    if angle in ("trunk_side", "trunk_rot", "trunk_fwd"):
        return {"trunk_side": "upper body (sideways bend)", "trunk_rot": "upper body (twist)",
                "trunk_fwd": "upper body (forward bend)"}[angle]
    if angle == "thigh_spread":
        return "legs"
    if angle.startswith("hip_abd_"):
        s = angle[-1]
        return ("leg" if s == "r" else "other leg") if sided else ("left leg" if s == "l" else "right leg")
    s, base = angle[:1], angle[2:]
    word = _PART.get(base, base.replace("_", " "))
    if sided:
        return word if s == "r" else f"other {word}"
    return ("left " if s == "l" else "right ") + word


def placeholder(angle: str, sided: bool) -> str:
    """Canonical angle name -> the S_/O_ form used by exercises.resolve for one-sided exercises."""
    if not sided:
        return angle
    if angle.startswith("r_"):
        return "S_" + angle[2:]
    if angle.startswith("l_"):
        return "O_" + angle[2:]
    if angle.endswith("_r"):
        return angle[:-1] + "S"
    if angle.endswith("_l"):
        return angle[:-1] + "O"
    return angle


def canonical_signals(S: np.ndarray, side: str | None, sided: bool) -> np.ndarray:
    S = np.asarray(S, float)
    return mirror_signals(S) if sided and side == "l" else S


# ------------------------------------------------------------------ counting signal
def _fill_angles(S, width=NA):
    S = np.asarray(S, float)
    if S.shape[1] < width:
        S = np.hstack([S, np.full((S.shape[0], width - S.shape[1]), np.nan)])
    A = np.array(S[:, :width], float)
    mu = np.nanmedian(A, 0)
    mu = np.where(np.isfinite(mu), mu, 0.0)
    return np.where(np.isfinite(A), A, mu), mu


def _count(A, mu, w, floor_frac=COUNT_FLOOR_FRAC):
    w = np.asarray(w, float)
    w = w / (np.linalg.norm(w) + 1e-12)
    if w[np.argmax(np.abs(w))] < 0:
        w = -w
    x = (A - mu) @ w
    xs = smooth(x, LIVE_TAU)
    k = min(len(xs), 10)
    p5, p95 = np.percentile(xs, [5, 95])
    start = np.median(xs[:k])                 # the doctor starts at the rest position
    rest, peak = (p5, p95) if abs(start - p5) <= abs(start - p95) else (p95, p5)
    rc = live_counter(RepThresholds(float(rest), float(peak)), floor=COUNT_FLOOR, floor_frac=floor_frac)
    for v in x:
        rc.update(v)
    return dict(w=w, x=x, rest=float(rest), peak=float(peak), reps=list(rc.reps), th=rc.th)


def _mean_curve(A, reps, n=20):
    curves = []
    for r in reps:
        seg = A[max(0, r.start): r.end + 1]
        if len(seg) >= 4:
            t0, t1 = np.linspace(0, 1, len(seg)), np.linspace(0, 1, n)
            curves.append(np.stack([np.interp(t1, t0, seg[:, j]) for j in range(A.shape[1])], 1))
    return np.mean(curves, 0) if curves else None


def region_angles(region: str, seen=None) -> list[str]:
    """Signals of the body region that may count the exercise (joint angles; for the trunk also the sideways bend,
    twist and forward bend); with seen (names the camera saw, canonical side), only those. MediaPipe still guesses
    joints outside the picture, and the guesses wobble: counted, the wobble looks like repetitions (a doctor sitting
    close to the laptop "did" 8 squats)."""
    names = list(REGION_ANGLES.get(region, ANGLE_NAMES)) + REGION_EXTRA.get(region, [])
    return [n for n in names if seen is None or n in seen]


def _width(region: str) -> int:
    """Columns the counting weights cover: joint angles only, or also the posture signals."""
    return len(SIGNAL_NAMES) if REGION_EXTRA.get(region) else NA


def find_counting_signal(S: np.ndarray, n_stated: int, region: str, seen=None) -> dict:
    """Weights over the first _width(region) SIGNAL_NAMES (+ centre) of the counting signal for this recording; see
    the module docstring."""
    W = _width(region)
    A, mu = _fill_angles(S, W)
    allowed = [SIGNAL_NAMES.index(n) for n in (region_angles(region, seen) or region_angles(region))]
    mask = np.zeros(W)
    mask[allowed] = 1.0
    seeds = []
    for j in allowed:
        e = np.zeros(W)
        e[j] = 1.0
        seeds.append(_count(A, mu, e))
    X = (A - A.mean(0)) * mask
    if np.ptp(X) > 0:
        for k in range(2):
            seeds.append(_count(A, mu, np.linalg.svd(X, full_matrices=False)[2][k] * mask))

    def err(o):
        return abs(len(o["reps"]) - n_stated)
    # the joint that moves most: how many repetitions it shows (to tell the doctor when the stated number had to
    # be matched with a smaller movement - a mistyped number otherwise silently picks another joint)
    single = seeds[: len(allowed)]
    big = max(range(len(single)), key=lambda i: abs(single[i]["peak"] - single[i]["rest"]))
    largest = dict(name=SIGNAL_NAMES[allowed[big]], n=len(single[big]["reps"]))
    best_err = min(err(o) for o in seeds)
    first = max([o for o in seeds if err(o) == best_err], key=lambda o: abs(o["peak"] - o["rest"]))
    out = first
    M = _mean_curve(A, first["reps"])
    if M is not None:
        Mc = (M - M.mean(0)) * mask
        if np.ptp(Mc) > 0:
            cand = _count(A, mu, np.linalg.svd(Mc, full_matrices=False)[2][0] * mask)
            if err(cand) <= err(first):
                out = cand
    out["center"] = mu
    out["n_found"] = len(out["reps"])
    out["largest"] = largest
    return out


# ------------------------------------------------------------------ analysis of a recording
def analyse(S: np.ndarray, n_stated: int, region: str, sided: bool, side: str | None, seen=None) -> dict:
    """Analyse the doctor's recording (10 Hz rows, SIGNAL_NAMES columns, as recorded - not yet mirrored).
    Returns the counting signal (canonical side), the repetitions found, per-repetition details and the gates."""
    side = side if sided else None
    C = canonical_signals(S, side, sided)
    cs = find_counting_signal(C, n_stated, region, seen)
    x, th0 = cs["x"], RepThresholds(cs["rest"], cs["peak"], tau=LIVE_TAU)
    reps = []
    for r in cs["reps"]:
        a, b = trim_rep(x, r, th0)
        reps.append(dict(start=int(a), end=int(b), peak=int(r.peak), duration=round((b - a + 1) / 10.0, 1),
                         amplitude=round(float(r.amplitude), 1)))
    # shape outliers: DTW distance of each repetition's counting signal to the most typical one
    out_flags = _outliers([x[r["start"]: r["end"] + 1] for r in reps])
    for r, o in zip(reps, out_flags):
        r["outlier"] = bool(o)
    jitter = float(1.4826 * np.median(np.abs(np.diff(np.diff(x)))) / 2) if len(x) > 3 else 0.0
    amp = abs(cs["peak"] - cs["rest"])
    gates = []
    if cs["n_found"] != n_stated:
        gates.append(dict(ok=False, code="count", text=f"Found {cs['n_found']} repetitions, you said {n_stated}. "
                          "Record again with a short pause at the start position between repetitions, or check the number."))
    good = [r for r in reps if not r["outlier"] and 0.8 <= r["duration"] <= 15]
    if len(good) < MIN_REPS:
        gates.append(dict(ok=False, code="few", text=f"Only {len(good)} usable repetitions - at least {MIN_REPS} are needed."))
    if amp < 15:
        gates.append(dict(ok=False, code="small", text="The movement is very small for the camera to measure reliably "
                          f"({amp:.0f} deg) - make it bigger or film closer."))
    if jitter > 0 and amp / jitter < 15:
        gates.append(dict(ok=False, code="noisy", text="The body landmarks were unsteady - check the light and that your whole body is in view."))
    big = cs.get("largest")
    w0 = cs["w"]
    top = SIGNAL_NAMES[int(np.argmax(np.abs(w0)))]
    kind = lambda n: n[2:] if n[:2] in ("l_", "r_") else (n[:-2] if n[-2:] in ("_l", "_r") else n)
    # only clear cases: one joint alone is often a repetition off, and the left and right knee are the same movement
    if (big and abs(big["n"] - n_stated) >= 2 and kind(big["name"]) != kind(top) and big["n"] >= MIN_REPS
            and cs["n_found"] == n_stated):
        gates.append(dict(ok=False, code="steer", suggest=big["n"], text=(
            f"Your biggest movement ({part_name(big['name'], sided)}) shows {big['n']} repetitions; to match the {n_stated} "
            f"you said, a smaller movement ({part_name(top, sided)}) is counted. If you did {big['n']}, change the number.")))
    if any(r["outlier"] for r in reps):
        gates.append(dict(ok=True, code="outlier", text="Some repetitions differ from the others and were unticked - check them."))
    for r in reps:
        if not 0.8 <= r["duration"] <= 15:
            r["outlier"] = True
    w = cs["w"]
    main = [SIGNAL_NAMES[i] for i in np.argsort(-np.abs(w))[:2] if abs(w[i]) >= 0.5 * np.abs(w).max()]
    return dict(weights=w.tolist(), center=cs["center"].tolist(), rest=cs["rest"], peak=cs["peak"], n_found=cs["n_found"],
                n_stated=n_stated, reps=reps, gates=gates, ok=all(g["ok"] for g in gates), main=main,
                trace=np.round(x, 1).tolist(), region=region, sided=sided, side=side, amplitude=round(float(amp), 1))


def _outliers(segs):
    from dtaidistance import dtw
    n = len(segs)
    if n < 4:
        return [False] * n
    x = [np.asarray(s - np.median(s), np.double) for s in segs]
    D = np.array([[dtw.distance_fast(a, b) / np.sqrt(len(a) + len(b)) if i != j else 0.0 for j, b in enumerate(x)]
                  for i, a in enumerate(x)])
    d = D[int(np.argmin(D.sum(1)))]
    mad = max(np.median(np.abs(d - np.median(d))), 0.03 * max(np.median([np.ptp(s) for s in segs]), 1.0))
    return list(d > np.median(d) + 3 * mad)


# ------------------------------------------------------------------ exercise definition
def make_exercise(key: str, name: str, instructions: str, region: str, sided: bool, weights, center,
                  rep_signals: list, view: str = "front") -> Exercise:
    """Exercise definition from the canonical repetitions (list of (T, SIGNAL_NAMES) arrays)."""
    M = _mean_curve_signals(rep_signals)
    rom = np.ptp(M[:, :NA], 0)
    w = np.asarray(weights, float)
    order = np.argsort(-np.abs(w))
    main = [SIGNAL_NAMES[i] for i in order[:2] if abs(w[i]) >= 0.5 * np.abs(w).max()]
    moving = [ANGLE_NAMES[i] for i in np.argsort(-rom) if rom[i] > MOVING_DEG and ANGLE_NAMES[i] != "trunk_lean"][:5]
    # the v1 references compare joint angles: a posture signal that counts the exercise is not one of them
    key_angles = list(dict.fromkeys([a for a in main if a in ANGLE_NAMES] + moving + ["trunk_lean"]))
    region_still = [a for a in REGION_ANGLES["whole"] if a not in key_angles and rom[ANGLE_NAMES.index(a)] < STILL_DEG
                    and a not in ("thigh_spread",)]
    stability = ["trunk_lean"] + [a for a in region_still if a != "trunk_lean"][:3]
    pairs = []
    if not sided:
        for a in moving:
            b = _swap(a)
            if b != a and b in moving and (b, a) not in pairs and rom[ANGLE_NAMES.index(b)] > MOVING_DEG:
                pairs.append((a, b))
    cues = {placeholder(a, sided): part_name(a, sided) for a in set(key_angles + stability)}
    cue = _side_cue(rep_signals) if sided else None
    return Exercise(key, name, key_angles=[placeholder(a, sided) for a in key_angles],
                    count_angle=[placeholder(a, sided) for a in main],
                    stability_angles=[placeholder(a, sided) for a in stability], symmetric_pairs=[
                        (placeholder(a, sided), placeholder(b, sided)) for a, b in pairs], sided=sided,
                    instructions=instructions, cues=cues, count_weights=list(map(float, w)),
                    count_center=list(map(float, center)), side_cue=cue, region=region, custom=True, view=view)


def _mean_curve_signals(reps, n=20):
    curves = []
    for A in reps:
        A = np.asarray(A, float)
        t0, t1 = np.linspace(0, 1, len(A)), np.linspace(0, 1, n)
        cols = []
        for j in range(A.shape[1]):
            v = A[:, j]
            ok = np.isfinite(v)
            cols.append(np.interp(t1, t0[ok], v[ok]) if ok.sum() >= 2 else np.zeros(n))
        curves.append(np.stack(cols, 1))
    return np.mean(curves, 0)


def _side_cue(reps):
    """(signal with {s}, statistic) that best tells the exercising side ('r' canonical) from the other one: the
    largest, most consistent left-right difference over the doctor's repetitions."""
    best, best_v = None, 0.0
    for n in SIGNAL_NAMES:
        if not n.startswith("r_"):
            continue
        a, b = SIGNAL_NAMES.index(n), SIGNAL_NAMES.index("l_" + n[2:])
        for stat in ("range", "mean"):
            f = (lambda v: np.nanmax(v) - np.nanmin(v)) if stat == "range" else np.nanmean
            d = np.array([f(R[:, a]) - f(R[:, b]) for R in reps], float)
            d = d[np.isfinite(d)]
            if len(d) < 3:
                continue
            v = d.mean() / (d.std() + 0.1 * abs(d.mean()) + 1e-6)
            if v > best_v:
                best, best_v = ("{s}_" + n[2:], stat), v
    return best


# ------------------------------------------------------------------ form checks (scoring without labels)
def _check_values(A, main, still, pairs):
    """Per-repetition values of the form checks (canonical side). A: (T, SIGNAL_NAMES)."""
    A = np.asarray(A, float)
    col = {n: i for i, n in enumerate(SIGNAL_NAMES)}

    def rng(n):
        v = A[:, col[n]]
        v = v[np.isfinite(v)]
        return float(np.percentile(v, 95) - np.percentile(v, 5)) if len(v) > 2 else np.nan

    def hi(n):
        v = A[:, col[n]]
        v = v[np.isfinite(v)]
        return float(np.percentile(v, 95)) if len(v) else np.nan
    # range as log(degrees): people differ in proportion (60 % vs 100 % of the demonstration), not by fixed degrees
    out = dict(range=float(np.log(max(np.nanmean([rng(a) for a in main]), 1.0))), trunk_fwd=hi("trunk_fwd"), trunk_side=rng("trunk_side"),
               trunk_lean=hi("trunk_lean"), pelvis_tilt=rng("pelvis_tilt"), shoulder_tilt=rng("shoulder_tilt"),
               tempo=float(np.log(max(len(A), 2) / 10.0)))
    for a in still:
        out[f"still:{a}"] = rng(a)
    if pairs:
        out["symmetry"] = float(np.nanmean([np.nanmean(np.abs(A[:, col[a]] - A[:, col[b]])) for a, b in pairs]))
    return out


MISTAKE_Z, MISTAKE_TOP, MISTAKE_PROJ, MISTAKE_COS = 1.5, 6, 0.6, 0.6


def _feature_floor(names):
    """Smallest spread assumed for a posture feature (one person's repetitions can be very alike)."""
    out = []
    for n, stat in names:
        if stat == "duration":
            out.append(0.3)
        elif stat == "sym" or n in ANGLE_NAMES or n.endswith("arm_plane"):
            out.append(3.0)
        elif n in ("trunk_fwd", "trunk_side", "pelvis_tilt", "shoulder_tilt"):
            out.append(1.5)
        else:
            out.append(0.02)
    return np.array(out)


# check -> (kind, bad direction): +1 too large is wrong, -1 too small, 0 both
CHECKS = {"range": ("range", 0), "trunk_fwd": ("trunk", 1), "trunk_side": ("trunk", 1), "trunk_lean": ("trunk", 1),
          "pelvis_tilt": ("trunk", 1), "shoulder_tilt": ("trunk", 1), "tempo": ("tempo", 0), "symmetry": ("symmetry", 1),
          "path": ("path", -1), "still": ("still", 1)}
# defaults, replaced by the calibration learned on REHAB24-6 (scripts/m8_custom_eval.py -> custom_calibration.json):
# s0 = typical person-to-person spread of the check among correct repetitions, limit = z beyond which a correct
# repetition of a new person is rare
DEFAULT_CAL = {"s0": {"range": 0.2, "trunk": 3.0, "tempo": 0.25, "symmetry": 5.0, "path": 12.0, "still": 6.0},
               "limit": {"range": 3.0, "trunk": 3.0, "tempo": 3.0, "symmetry": 3.0, "path": 3.0, "still": 3.0}}
STRICTNESS = {"lenient": 1.3, "normal": 1.0, "strict": 0.8}
# the kinds of form check a doctor can switch off for an exercise (e.g. upper-body lean when patients may squat in
# their own style: one demonstration otherwise defines "correct" narrowly - Milestone 14, KIMORE squats)
CHECK_KINDS = ("range", "trunk", "still", "tempo", "symmetry", "path")


def load_calibration() -> dict:
    if os.path.exists(CALIBRATION):
        return json.load(open(CALIBRATION))
    return DEFAULT_CAL


@dataclass
class CustomQuality:
    """Form checks of a doctor-created exercise, relative to the doctor's repetitions (canonical side 'r').
    Same interface as quality.QualityModel (assess -> score, flagged, feedback)."""
    exercise: str
    sided: bool
    main: list                                   # main joints (canonical names)
    main_dir: dict                               # main joint -> +1 if it increases from rest to peak
    still: list
    pairs: list
    mu: dict = field(default_factory=dict)       # check -> mean over the doctor's repetitions
    sd: dict = field(default_factory=dict)
    cal: dict = field(default_factory=dict)
    strictness: str = "normal"
    mistakes: list = field(default_factory=list)  # [{'text', 'center': {check: z}}]
    ref_duration: float = 2.0
    n_ref: int = 0
    personal: dict = field(default_factory=dict)  # patient baseline: check -> the patient's approved mean
    off: list = field(default_factory=list)      # kinds of check switched off by the doctor (CHECK_KINDS)
    ref_rng: dict = field(default_factory=dict)  # how far each joint moves in the doctor's repetitions (match_features)
    fx: object = None                            # posture feature extractor (quality.QualityModel.extractor)
    mu_f: np.ndarray = None                      # features of the doctor's repetitions: mean and spread
    sd_f: np.ndarray = None

    @classmethod
    def build(cls, exercise: str, sided: bool, main, reps, still, pairs, v1_ref_scores=None, cal=None,
              strictness="normal"):
        cal = cal or load_calibration()
        M = _mean_curve_signals(reps)
        main_dir = {}
        for a in main:   # +1 if the joint angle increases from the start position to the peak of the movement
            d = M[:, SIGNAL_NAMES.index(a)] - M[0, SIGNAL_NAMES.index(a)]
            main_dir[a] = float(np.sign(d[int(np.argmax(np.abs(d)))]) or 1.0)
        q = cls(exercise, sided, list(main), main_dir, list(still), [tuple(p) for p in pairs], cal=cal, strictness=strictness)
        V = [_check_values(A, q.main, q.still, q.pairs) for A in reps]
        for k in V[0]:
            v = np.array([x[k] for x in V], float)
            v = v[np.isfinite(v)]
            q.mu[k], q.sd[k] = (float(v.mean()), float(v.std())) if len(v) else (np.nan, 0.0)
        if v1_ref_scores is not None and len(v1_ref_scores):
            q.mu["path"], q.sd["path"] = float(np.mean(v1_ref_scores)), float(np.std(v1_ref_scores))
        q.ref_duration = float(np.exp(q.mu["tempo"]) if np.isfinite(q.mu.get("tempo", np.nan)) else 2.0)
        rr = [_ranges(A) for A in reps]
        q.ref_rng = {n: float(np.nanmean([x[n] for x in rr])) for n in MATCH_SIGNALS}
        q.n_ref = len(reps)
        try:
            from .quality import QualityModel
            q.fx = QualityModel.extractor(exercise, reps)
            F = np.array([q.fx.features(A, None) for A in reps])
            # spread = the doctor's own + the typical person-to-person spread of that feature among correct
            # repetitions (learned on REHAB24-6, scripts/m8_custom_eval.py), so a new person's normal differences
            # from the demonstration do not look like a mistake
            s0f = cal.get("s0_feat", {})
            s0 = np.array([s0f.get(f"{n}|{st}", fl) for (n, st), fl in zip(q.fx.feat_names, _feature_floor(q.fx.feat_names))])
            q.mu_f, q.sd_f = F.mean(0), np.sqrt(F.std(0) ** 2 + s0 ** 2)
        except Exception:      # exercise not registered (unit use): mistake templates unavailable
            q.fx = None
        return q

    # ---------------------------------------------------------------- deviations
    def zs(self, A, side, v1_score=None) -> dict:
        """Signed deviation of each check from the doctor's repetitions, in person-to-person spread units."""
        C = canonical_signals(A, side, self.sided)
        vals = _check_values(C, self.main, self.still, self.pairs)
        if v1_score is not None and "path" in self.mu:
            vals["path"] = float(v1_score)
        out = {}
        off = set(getattr(self, "off", None) or ())
        for k, v in vals.items():
            kind = CHECKS["still" if k.startswith("still:") else k][0]
            if kind in off:
                continue
            mu, sd = self.mu.get(k, np.nan), self.sd.get(k, 0.0)
            if not (np.isfinite(v) and np.isfinite(mu)):
                continue
            s0 = self.cal["s0"][kind]
            p = (getattr(self, "personal", None) or {}).get(k)
            if p is not None:
                # personal baseline: anywhere between the patient's approved value and the demonstration is fine;
                # a deviation is measured from the nearer of the two (as quality.QualityModel.personalise)
                if min(mu, p) <= v <= max(mu, p):
                    v = mu
                elif (v - p) * (p - mu) > 0:
                    v = v - (p - mu)
            out[k] = (v - mu) / np.sqrt(sd ** 2 + s0 ** 2)
        return out

    def personalise(self, reps, side, mode: str = "count", shrink: float = 2.0) -> "CustomQuality":
        """Per-patient copy for a personal baseline (app/server/baseline.py): the size of the movement and the tempo
        follow the patient's approved repetitions; posture checks stay relative to the demonstration."""
        import copy
        m = copy.copy(self)
        V = [_check_values(canonical_signals(A, side, self.sided), self.main, self.still, self.pairs) for A in reps if len(A) >= 3]
        if not V:
            return m
        n = len(V)
        m.personal = {}
        for k in ("range", "tempo"):
            v = np.array([x[k] for x in V], float)
            v = v[np.isfinite(v)]
            if len(v):
                m.personal[k] = float(self.mu[k] + n / (n + shrink) * (v.mean() - self.mu[k]))
        return m

    def exceedance(self, z: dict):
        """Per check: how far beyond its limit (> 1 = needs a correction), in its bad direction."""
        f = STRICTNESS.get(self.strictness, 1.0)
        out = {}
        for k, v in z.items():
            kind, direction = CHECKS["still" if k.startswith("still:") else k]
            lim = self.cal["limit"][kind]
            lo, hi = (lim if isinstance(lim, (list, tuple)) else (lim, lim))   # (too small, too large) limits
            lo, hi = lo * f, hi * f
            if direction == 1:
                e = max(v, 0) / hi
            elif direction == -1:
                e = max(-v, 0) / lo
            else:
                e = max(v, 0) / hi if v > 0 else -v / lo
            out[k] = float(e)
        return out

    def message(self, k: str, z: float, A, side) -> str:
        if k == "range":
            C = canonical_signals(A, side, self.sided)
            got = float(np.nanmean([np.nanpercentile(C[:, SIGNAL_NAMES.index(a)], 95) - np.nanpercentile(C[:, SIGNAL_NAMES.index(a)], 5) for a in self.main]))
            want = float(np.exp(self.mu["range"]))
            if z < 0:
                return f"{self._bigger()} (moved {got:.0f}°, aim for about {want:.0f}°)."
            return f"Control the movement - you moved further than in the demonstration ({got:.0f}°, about {want:.0f}° is enough)."
        if k in ("trunk_fwd", "trunk_lean"):
            return "Keep your upper body upright - don't lean forward."
        if k == "trunk_side":
            return "Keep your upper body upright - don't lean to the side."
        if k == "pelvis_tilt":
            return "Keep your hips level - don't hitch or drop one hip."
        if k == "shoulder_tilt":
            return "Keep your shoulders level - don't shrug or tilt."
        if k == "tempo":
            d = self.ref_duration
            return (f"Slow down - follow the pace of the demonstration (about {d:.1f} s per repetition)." if z < 0 else
                    f"A little quicker - about {d:.1f} s per repetition, as in the demonstration.")
        if k == "symmetry":
            return "Move both sides evenly - one side is doing more than the other."
        if k == "path":
            return "Follow the movement in the demonstration more closely."
        if k.startswith("still:"):
            return f"Keep your {part_name(k[6:], self.sided)} still."
        return "Watch your form - compare with the demonstration."

    def _bigger(self):
        a = self.main[0]
        part, inc = part_name(a, self.sided), self.main_dir.get(a, 1.0) > 0
        both = len(self.main) > 1 and _swap(self.main[0]) == self.main[1]
        base = a[2:] if a[:2] in ("l_", "r_") else a
        noun = part.replace("left ", "").replace("right ", "")
        if both:
            noun = {"knee": "knees", "elbow": "elbows", "arm": "arms", "hip": "hips"}.get(noun, noun)
        if base == "shoulder":
            return f"Raise your {noun} higher" if inc else f"Lower your {noun} further"
        if base in ("elbow", "knee"):
            return f"Bend your {noun} more" if not inc else f"Straighten your {noun} more"
        if base == "hip":
            return f"Bend more at the {noun}" if not inc else f"Stretch your {noun} further"
        if a.startswith("hip_abd") or a == "thigh_spread":
            return "Lift your leg further out to the side"
        if a == "trunk_lean":
            return "Bend your upper body further" if inc else "Straighten up further"
        if a == "trunk_side":
            return "Bend further to the side"
        if a == "trunk_rot":
            return "Turn your upper body further"
        if a == "trunk_fwd":
            return "Bend forward further"
        return f"Move your {noun} through a bigger range"

    # ---------------------------------------------------------------- doctor's typical mistakes
    def _zf(self, A, side):
        C = canonical_signals(A, side, self.sided)
        return (self.fx.features(C, None) - self.mu_f) / self.sd_f

    def add_mistake(self, reps, side, text: str) -> bool:
        """A recorded 'typical mistake': the mean posture-feature pattern of its repetitions relative to the doctor's
        correct ones, and the correction the patient should hear. False if it cannot be told apart from them."""
        if self.fx is None or not len(reps):
            return False
        Z = np.array([self._zf(A, side) for A in reps])
        c = Z.mean(0)
        # the features that define the mistake: clearly beyond person-to-person variation (|z| >= MISTAKE_Z) and
        # consistent over its repetitions; at most the MISTAKE_TOP strongest
        keep = (np.abs(c) >= MISTAKE_Z) & (np.abs(c) > Z.std(0))
        if keep.sum() == 0:
            return False
        top = np.argsort(-np.abs(np.where(keep, c, 0)))[:MISTAKE_TOP]
        center = np.zeros_like(c)
        center[top] = c[top]
        center[~keep] = 0.0
        self.mistakes.append(dict(text=text, center=center, n=len(reps)))
        return True

    def mistake_match(self, A, side):
        """[(how far along each recorded mistake (1 = as demonstrated), cosine similarity, text)]."""
        if self.fx is None or not self.mistakes:
            return []
        x = self._zf(A, side)
        out = []
        for m in self.mistakes:
            c = np.asarray(m["center"])
            sel = c != 0
            xs, cs = x[sel], c[sel]
            out.append((float(xs @ cs / (cs @ cs + 1e-9)), float(xs @ cs / (np.linalg.norm(xs) * np.linalg.norm(cs) + 1e-9)), m["text"]))
        return out

    def _mistake(self, A, side):
        """The recorded mistake this repetition matches (thresholds learned in scripts/m8_custom_eval.py so that a
        template fires on few correct repetitions of new people), or None."""
        pt = self.cal.get("mistake_proj", MISTAKE_PROJ)
        ct = self.cal.get("mistake_cos", MISTAKE_COS)
        best = None
        for proj, cos, text in self.mistake_match(A, side):
            if proj >= pt and cos >= ct and (best is None or proj > best[0]):
                best = (proj, text)
        return best

    # ---------------------------------------------------------------- inference
    def kind_features(self, z: dict) -> dict:
        """Per kind of check, the largest deviation in its bad direction (as scripts/m8_custom_eval.py)."""
        F = {}
        for k, v in z.items():
            kind, d = CHECKS["still" if k.startswith("still:") else k]
            parts = [(f"{kind}_lo", max(-v, 0.0)), (f"{kind}_hi", max(v, 0.0))] if d == 0 else [(kind, max(d * v, 0.0))]
            for name, x in parts:
                F[name] = max(F.get(name, 0.0), min(x, 10.0))
        return F

    def assess(self, A, side, v1_score: float | None = None) -> dict:
        """Decision (validated leave-one-exercise-out on REHAB24-6): a weighted sum of the checks' deviations,
        weights learned from physiotherapist labels of other exercises (only deviations that count against a
        repetition), threshold so that ~75 % of correct repetitions of new people pass; a check far beyond its
        limit (> gross) or a recorded typical mistake triggers its correction in any case."""
        z = self.zs(A, side, v1_score)
        e = self.exceedance(z)
        cal = self.cal
        F = self.kind_features(z)
        emax = max(e.values(), default=0.0)
        gross = cal.get("gross", 1.0)
        if "weights" in cal:
            x = sum(F.get(k, 0.0) * w for k, w in cal["weights"].items()) + cal["intercept"]
            p = float(1 / (1 + np.exp(-x)))
            t = cal["p_threshold"] * (STRICTNESS_P.get(self.strictness, 1.0))
            m = max(cal["p_ok_median"], t + 1e-3)
            score = 90 + 10 * (p - m) / max(1 - m, 1e-6) if p >= m else (60 + 30 * (p - t) / (m - t) if p >= t else 60 * p / max(t, 1e-6))
            flagged = p < t or emax > gross
            contrib = {k: -cal["weights"].get(_kind_feature(k, z[k]), 0.0) * abs(z[k]) for k in z}
        else:                                    # calibration without learned weights: the worst check decides
            p = float(np.clip(1 - emax / 2, 0, 1))
            score = 100.0 - 40.0 * emax if emax <= 1.0 else 60.0 / emax
            flagged = emax > 1.0
            contrib = {}
        if emax > gross:
            score = min(score, 59.0 * gross / emax)
        msgs = []
        if flagged:
            # a recorded typical mistake NAMES the problem (the doctor's own words); it never flags a repetition by
            # itself - on REHAB24-6 a template alone also fired on correct repetitions of new people
            mk = self._mistake(A, side)
            if mk is not None:
                msgs.append(dict(code="mistake", severity=2, text=mk[1]))
            # which check to name: those beyond their limit (worst first), else the biggest weighted contribution
            order = [k for k, v in sorted(e.items(), key=lambda kv: -kv[1]) if v > 1.0]
            order += [k for k, v in sorted(contrib.items(), key=lambda kv: -kv[1]) if v > 0 and k not in order]
            for k in order:
                if len(msgs) >= 2:
                    break
                text = self.message(k, z[k], A, side)
                if all(m_["text"] != text for m_ in msgs):
                    msgs.append(dict(code=f"check:{k}", severity=2 if e.get(k, 0) > gross else 1, text=text))
            if not msgs:
                msgs.append(dict(code="check", severity=1, text="Watch your form - compare with the demonstration."))
        return dict(p_correct=p, blend=p, score=float(np.clip(score, 0, 100)), flagged=bool(flagged), guarded=emax > gross,
                    feedback=msgs[:2], checks={k: round(v, 2) for k, v in e.items()})


STRICTNESS_P = {"lenient": 0.85, "normal": 1.0, "strict": 1.12}

# ------------------------------------------------------------------ is it the same exercise? (Milestone 14)
MATCH_SIGNALS = list(ANGLE_NAMES) + COUNT_EXTRA


def _ranges(A) -> dict:
    """How far each joint angle / trunk signal moves in a repetition (95th - 5th percentile, degrees)."""
    A = np.asarray(A, float)
    out = {}
    for n in MATCH_SIGNALS:
        j = SIGNAL_NAMES.index(n)
        v = A[:, j] if j < A.shape[1] else np.array([])
        v = v[np.isfinite(v)]
        out[n] = float(np.percentile(v, 95) - np.percentile(v, 5)) if len(v) > 2 else np.nan
    return out


def match_features(q, A, side) -> dict:
    """A counted repetition against the doctor's: the joint that moved most beyond the doctor's (among those the
    doctor kept nearly still), and how alike the two movement profiles are. A different exercise moves other joints
    (squats bend the knees; an arm raise does not)."""
    q = getattr(q, "checks", q)
    ref = getattr(q, "ref_rng", None) or {}
    if not ref:
        return {}
    r = _ranges(canonical_signals(A, side, q.sided))
    still = [n for n in MATCH_SIGNALS if np.isfinite(ref[n]) and ref[n] < STILL_DEG and np.isfinite(r[n])]
    extra = {n: r[n] - ref[n] for n in still}
    worst = max(extra, key=extra.get) if extra else None
    names = [n for n in MATCH_SIGNALS if np.isfinite(ref[n]) and np.isfinite(r[n])]
    a, b = np.array([r[n] for n in names]), np.array([ref[n] for n in names])
    main = [m for m in q.main if np.isfinite(r.get(m, np.nan)) and ref.get(m)]
    return dict(unexpected=float(extra[worst]) if worst else 0.0, unexpected_at=worst or "",
                profile_cos=float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9)),
                main_ratio=float(np.mean([r[m] / max(ref[m], 1.0) for m in main])) if main else np.nan)


def _kind_feature(k, z):
    kind, d = CHECKS["still" if k.startswith("still:") else k]
    return (f"{kind}_lo" if z < 0 else f"{kind}_hi") if d == 0 else kind


# ------------------------------------------------------------------ models for the live engine
# The v1 reference rows (movement path, shape, range of motion...) score a repetition against the spread of the
# references' own leave-one-out values: 100 at their median, 50 at their 95th percentile, 0 at twice that. One
# doctor's repetitions are so alike that this spread is 10-60 x narrower than for the built-in exercises (references
# from many people), so anyone else scored 0 on them. Minimum spread of a doctor-created exercise: what makes the
# median CORRECT repetition of another person score 75 (scripts/m14_reference_spread_eval.py, REHAB24-6, median over
# the 6 exercises: path 1.70, shape 0.60, range 0.46), and at least the smallest span among the built-in exercises.
MIN_SPAN = {"posture": 1.70, "similarity": 0.60, "rom": 0.52, "stability": 4.0, "tempo": 0.27, "symmetry": 6.5}


def widen_reference(model):
    """Idempotent: model.spread_display = the spread of each v1 factor, floored at MIN_SPAN (applied when built and
    when loaded). Only the rows shown to people use it: the form check's input (the v1 score) keeps model.spread,
    with which its calibration was learned."""
    from .scoring import LOWER_IS_BETTER
    wide = {}
    for k, (q50, edge) in getattr(model, "spread", {}).items():
        span = max(abs(edge - q50), MIN_SPAN.get(k, 0.0))
        wide[k] = (q50, q50 + span if LOWER_IS_BETTER[k] else q50 - span)
    model.spread_display = wide
    return model


def display_subs(model, factors) -> dict:
    """The v1 rows (movement path, shape, range...) as shown for a doctor-created exercise: model.subscore with the
    widened spread."""
    import copy
    wide = getattr(model, "spread_display", None)
    if not wide:
        return None
    m = copy.copy(model)
    m.spread = wide
    from .scoring import WEIGHTS
    return {k: m.subscore(k, factors.get(k)) for k in WEIGHTS}


def build_models(ex: Exercise, reps: list, mistakes=(), strictness: str = "normal", cal=None, checks_off=()) -> dict:
    """Counter thresholds, v1 references (both sides for one-sided exercises) and the form checks, from the
    doctor's canonical repetitions (list of (T, SIGNAL_NAMES)). mistakes: [(reps, text)] (canonical).
    Returns the dict the live engine loads (app/server/engine.py custom_models)."""
    from .exercises import count_series, register_custom, resolve
    from .scoring import ReferenceModel
    register_custom(ex)
    reps = [np.asarray(R, float) for R in reps]
    th = thresholds_from_reps([count_series(ex, R, "r") for R in reps], tau=LIVE_TAU)
    counter = dict(floor=COUNT_FLOOR, floor_frac=COUNT_FLOOR_FRAC)
    refs = {}
    sides = ("l", "r") if ex.sided else ("both",)
    for sd in sides:
        src = [mirror_signals(R) for R in reps] if sd == "l" else reps
        model = widen_reference(ReferenceModel.build(ex, None if sd == "both" else sd, [R[:, :NA] for R in src], max_refs=80))
        refs[sd] = dict(model=model, thresholds=th, counter=counter)
    m = refs["r" if ex.sided else "both"]["model"]
    v1_loo = [m.score(R[:, :NA], exclude=i)["score"] for i, R in enumerate(m.reps)] if len(m.reps) >= 3 else None
    main = [resolve(a, "r") for a in ex.count_angle]
    still = [resolve(a, "r") for a in ex.stability_angles if resolve(a, "r") != "trunk_lean"]
    pairs = [(resolve(a, "r"), resolve(b, "r")) for a, b in ex.symmetric_pairs]
    q = CustomQuality.build(ex.key, ex.sided, main, reps, still, pairs, v1_ref_scores=v1_loo, cal=cal, strictness=strictness)
    q.off = [k for k in checks_off if k in CHECK_KINDS]
    for mreps, text in mistakes:
        q.add_mistake(mreps, "r" if ex.sided else None, text)
    return dict(refs=refs, quality=q, thresholds=th, counter=counter, n_reps=len(reps), version=1)


class CombinedQuality:
    """Learning stage: the v2 model trained on the doctor's labels decides; a gross failure of a form check
    (beyond 1.5 x its limit) or a recorded typical mistake still triggers its correction."""

    def __init__(self, learned, checks: CustomQuality):
        self.learned, self.checks = learned, checks
        self.exercise = checks.exercise

    def assess(self, A, side, v1_score=None) -> dict:
        o = self.learned.assess(A, side, v1_score)
        c = self.checks.assess(A, side, v1_score)
        gross = c["flagged"] and max(c["checks"].values(), default=0.0) > self.checks.cal.get("gross", 1.5)
        if gross and not o["flagged"]:
            return dict(o, score=min(o["score"], c["score"]), flagged=True, feedback=c["feedback"])
        if o["flagged"]:
            named = self.checks._mistake(A, side)
            if named is not None:
                o["feedback"] = [dict(code="mistake", severity=2, text=named[1])] + [m for m in o["feedback"] if m["text"] != named[1]][:1]
            elif not o["feedback"]:
                o["feedback"] = c["feedback"]
        return o

    def personalise(self, reps, side, mode: str = "count", shrink: float = 2.0):
        import copy
        m = copy.copy(self)
        m.learned = self.learned.personalise(reps, side, mode=mode, shrink=shrink)
        m.checks = self.checks.personalise(reps, side, mode=mode, shrink=shrink)
        return m
