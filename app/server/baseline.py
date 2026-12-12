"""Personal baseline (Milestone 4, reworked in Milestone 9 for scoring v2).

A doctor marks a supervised session as the patient's baseline for an exercise and approves its repetitions (all of
them by default, minus obvious outliers; the doctor can untick any). The doctor's approval decides which
repetitions are kept, not the score: the baseline exists for patients whose movement differs from the references
(e.g. a limited range of motion), and those are exactly the repetitions the general score rates low.

In later sessions of that exercise the approved repetitions
  * join the v1 references (each PERSONAL_WEIGHT times, combined with the general references: Milestone 2 showed that
    five personal repetitions alone were not a stable reference; scripts/m4_baseline_eval.py),
  * re-centre the v2 quality model on the patient's own movement (QualityModel.personalise): an approved, smaller
    range is no longer reported as a mistake, a repetition that differs from the patient's OWN approved movement
    still is (scripts/m9_baseline_eval.py),
  * adapt the repetition counter when the patient's range is clearly smaller than the reference.
"""
from __future__ import annotations

import numpy as np

from rehabnet.core.angles import ANGLE_NAMES
from rehabnet.core.exercises import count_series
from rehabnet.core.geometry import SIGNAL_NAMES
from rehabnet.core.quality import QualityModel
from rehabnet.core.reps import LIVE_TAU, RepThresholds, thresholds_from_reps
from rehabnet.core.scoring import ReferenceModel

from .engine import quality_model, reference

MIN_REPS = 5
MAX_REPS = 15
PERSONAL_WEIGHT = 3      # each personal repetition is included this many times among the v1 references
PERSONAL_MODE = "count"  # v2 features that follow the baseline: the counting movement + duration (scripts/m9_baseline_eval.py)
NA = len(ANGLE_NAMES)


def _count_signal(seg, exercise, side):
    """The counting signal of a stored repetition; None for sessions saved before its angle existed (Milestone 7)."""
    a = np.asarray(seg, float)
    if a.ndim != 2 or a.shape[1] < len(ANGLE_NAMES):
        return None
    return count_series(exercise, a, side)


def select_baseline_reps(segs, exercise: str, side) -> list[int]:
    """Default choice of baseline repetitions (indices into segs): all of them except outliers - a repetition much
    shorter/longer or much smaller/larger than the patient's typical one, or with an unusual shape (DTW distance to
    the most typical repetition beyond median + 3 MAD). At most MAX_REPS, the most typical first."""
    from dtaidistance import dtw
    sig = [_count_signal(s, exercise, side) for s in segs]
    n = len(sig)
    if n < 3 or any(x is None or len(x) < 2 for x in sig):
        return list(range(min(n, MAX_REPS)))
    dur = np.array([len(x) for x in sig], float)
    rom = np.array([np.nanmax(x) - np.nanmin(x) for x in sig], float)
    ok = (dur >= 0.5 * np.median(dur)) & (dur <= 2 * np.median(dur)) & (rom >= 0.5 * np.median(rom)) & (rom <= 2 * np.median(rom))
    x = [np.nan_to_num(s - np.nanmedian(s)).astype(np.double) for s in sig]
    D = np.array([[dtw.distance_fast(a, b) / np.sqrt(len(a) + len(b)) if i != j else 0.0
                   for j, b in enumerate(x)] for i, a in enumerate(x)])
    medoid = int(np.argmin(D.sum(1)))
    d = D[medoid]
    mad = max(np.median(np.abs(d - np.median(d))), 0.05 * max(np.median(rom), 1.0))
    ok &= d <= np.median(d) + 3 * mad
    keep = [i for i in np.argsort(d) if ok[i]][:MAX_REPS]
    return sorted(int(i) for i in keep)


def baseline_from_session(data: dict, exercise: str, side, keep: list[int] | None = None) -> dict | None:
    """keep: the repetition numbers (rep['n']) the doctor approved; None = the default choice (outliers removed)."""
    if not data:
        return None
    pairs = list(zip(data.get("reps", []), data.get("segments", [])))
    if keep is not None:
        chosen = [p for p in pairs if p[0]["n"] in set(keep)]
    else:
        chosen = [pairs[i] for i in select_baseline_reps([s for _, s in pairs], exercise, side)]
    chosen = chosen[:MAX_REPS]
    if len(chosen) < MIN_REPS:
        return None
    segs = [s for _, s in chosen]
    names = data.get("signal_names") or data.get("angle_names") or ANGLE_NAMES
    sigs = [c for c in (_count_signal(s, exercise, side) for s in segs) if c is not None and len(c)]
    rom = float(np.median([np.nanmax(c) - np.nanmin(c) for c in sigs])) if sigs else None
    return dict(exercise=exercise, side=side, reps=segs, rep_numbers=[r["n"] for r, _ in chosen],
                signal_names=list(names), count_rom=None if rom is None else round(rom, 1),
                mean_score=round(float(np.mean([r["score"] for r, _ in chosen])), 1))


def _reps(data):
    return [np.array(r, float) for r in data["reps"]]


def model_from_baseline(exercise: str, side, data: dict) -> ReferenceModel:
    ref = reference(exercise, side)
    personal = [r[:, :NA] for r in _reps(data)]
    return ReferenceModel.build(exercise, side, list(ref["model"].reps) + personal * PERSONAL_WEIGHT, max_refs=10_000)


def quality_from_baseline(exercise: str, side, data: dict) -> QualityModel | None:
    """The v2 model re-centred on the patient's approved repetitions. Baselines saved before Milestone 9 hold joint
    angles only (no posture signals): they cannot personalise v2 (None; the doctor can set the baseline again)."""
    q = quality_model(exercise)
    reps = _reps(data)
    if q is None or not reps or reps[0].shape[1] != len(SIGNAL_NAMES):
        return None
    return q.personalise(reps, side, mode=PERSONAL_MODE)


def personal_thresholds(exercise: str, side, data: dict) -> RepThresholds | None:
    """Use the patient's own counter thresholds only when their movement range is clearly smaller than the
    reference (< 70 %): on healthy volunteers personal thresholds counted slightly worse (scripts/m4_baseline_eval.py),
    but a patient with a limited range would otherwise have repetitions missed. Learned with the live counter's
    smoothing (LIVE_TAU), like the reference thresholds, so the two are comparable."""
    reps = _reps(data)
    if reps[0].shape[1] < len(ANGLE_NAMES):
        return None   # baseline recorded before the counting angle existed (Milestone 7): use the reference counter
    pth = thresholds_from_reps([count_series(exercise, r, side) for r in reps], tau=LIVE_TAU)
    ref = reference(exercise, side)["thresholds"]
    return pth if abs(pth.peak - pth.rest) < 0.7 * abs(ref.peak - ref.rest) else None


def session_count_rom(data: dict, exercise: str, side) -> float | None:
    """Median range (degrees) of the counting signal over a session's repetitions - the patient's range of motion,
    comparable with the baseline's count_rom."""
    sigs = [c for c in (_count_signal(s, exercise, side) for s in (data or {}).get("segments", [])) if c is not None and len(c)]
    return round(float(np.median([np.nanmax(c) - np.nanmin(c) for c in sigs])), 1) if sigs else None


def is_full(data: dict) -> bool:
    """Saved with the posture signals (Milestone 9) - i.e. it also personalises the v2 score."""
    reps = data.get("reps") or []
    return bool(reps) and len(reps[0][0]) == len(SIGNAL_NAMES)
