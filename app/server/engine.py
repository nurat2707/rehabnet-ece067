"""Live exercise session: turns streamed pose landmarks into repetitions, scores and feedback.

The browser runs MediaPipe and sends the 33 world landmarks (+ visibility) of each frame. Here they are
resampled to 10 Hz, smoothed (One-Euro), converted to joint angles, and fed to the validated Milestone 2 repetition
counter. A counted repetition is scored once its end is known, i.e. when the next repetition starts or after 1.5 s
of rest, and the feedback messages are sent back.

Scoring (Milestone 6): the v1 engine (DTW/NCC/factors vs reference repetitions) gives the factor breakdown; the v2
quality model (rehabnet/core/quality.py: joint angles + body-frame posture signals, trained on physiotherapist
labels) decides whether the repetition needs a correction, which one, and the shown score. If the v2 model file is
missing the v1 score and rule feedback are used as before.
"""
from __future__ import annotations

import os
import pickle
import time
from dataclasses import dataclass, field

import numpy as np

from rehabnet.core.angles import ANGLE_NAMES, angle_matrix, to_common
from rehabnet.core.custom import _ranges, canonical_signals, display_subs, match_features
from rehabnet.core.exercises import count_value, get_exercise, resolve, side_cue
from rehabnet.core.feedback import feedback, session_summary
from rehabnet.core.geometry import SIGNAL_NAMES, extra_signals
from rehabnet.core.normalize import OneEuro
from rehabnet.core.quality import QualityModel
from rehabnet.core.reps import live_counter, trim_rep
from rehabnet.core.scoring import RATE, ReferenceModel

from .config import CUSTOM_DIR, REF_DIR

_CACHE: dict[str, dict] = {}
_QCACHE: dict[str, QualityModel | None] = {}
NA = len(ANGLE_NAMES)   # the first NA columns of a sample row are the joint angles, then the posture signals


def custom_models(key: str) -> dict:
    """Built models of a doctor-created exercise (app/server/custom.py writes them): {'refs': {side: {model,
    thresholds, counter}}, 'quality': ...}."""
    ck = "custom:" + key
    if ck not in _CACHE:
        m = pickle.load(open(os.path.join(CUSTOM_DIR, key + ".pkl"), "rb"))
        from rehabnet.core.custom import widen_reference
        for r in m.get("refs", {}).values():          # models built before Milestone 14 too
            widen_reference(r["model"])
        _CACHE[ck] = m
    return _CACHE[ck]


def forget_custom(key: str) -> None:
    """Drop cached models of a custom exercise after it was rebuilt."""
    _CACHE.pop("custom:" + key, None)
    _QCACHE.pop(key, None)


def reference(exercise: str, side: str | None) -> dict:
    ex = get_exercise(exercise)
    sd = (side or "r") if ex.sided else "both"
    if ex.custom:
        return custom_models(exercise)["refs"][sd]
    key = f"{exercise}_{sd}"
    if key not in _CACHE:
        _CACHE[key] = pickle.load(open(os.path.join(REF_DIR, key + ".pkl"), "rb"))
    return _CACHE[key]


def quality_model(exercise: str):
    if exercise not in _QCACHE:
        if get_exercise(exercise).custom:
            _QCACHE[exercise] = custom_models(exercise).get("quality")
        else:
            path = os.path.join(REF_DIR, f"quality_{exercise}.pkl")
            _QCACHE[exercise] = pickle.load(open(path, "rb")) if os.path.exists(path) else None
    return _QCACHE[exercise]


class FrameResampler:
    """Streamed poses -> 10 Hz samples. Shared by the live session and the doctor's exercise recording, so a
    recorded exercise is measured exactly like the patients who will do it. Subclasses implement _sample(w) and
    hold _next_t, _prev_w, _prev_t, _last_seen and max_gap_ms."""

    def add_frame(self, t_ms: float, world: list | None) -> list[dict]:
        """world: 33 x [x, y, z] MediaPipe world landmarks (or None if no person). Returns events for the client."""
        events = []
        if world is None:
            if self._last_seen and t_ms - self._last_seen > 2000:
                events.append(dict(type="no_person"))
                self._last_seen = t_ms
            return events
        self._last_seen = t_ms
        if self._next_t is None:
            self._next_t = t_ms
        w = np.asarray(world, float)
        if t_ms < self._next_t - 1000:          # time went backwards (video restarted): resync
            self._next_t, self._prev_w = t_ms, None
        if t_ms < self._next_t:
            self._prev_w, self._prev_t = w, t_ms
            return events
        if t_ms - self._next_t > self.max_gap_ms or self._prev_w is None:
            # very long gap (person left the picture, tab hidden): do not invent movement
            self._next_t, self._prev_w = t_ms, None
        # 10 Hz sampling. A slow device delivers only a few poses per second: the samples between two received poses
        # are interpolated, so the movement keeps its true timing and size for the counter.
        while self._next_t <= t_ms:
            if self._prev_w is not None and t_ms > self._prev_t:
                a = min(1.0, max(0.0, (self._next_t - self._prev_t) / (t_ms - self._prev_t)))
                ws = self._prev_w + a * (w - self._prev_w)
            else:
                ws = w
            self._next_t += 1000.0 / RATE
            events += self._sample(ws)
        self._prev_w, self._prev_t = w, t_ms
        return events


# ---- which body landmarks a signal needs (MediaPipe indices, left / right) - to pause counting while they are not seen
_LM = dict(shoulder=(11, 12), elbow=(13, 14), wrist=(15, 16), hip=(23, 24), knee=(25, 26), ankle=(27, 28),
           heel=(29, 30), foot=(31, 32))
_TRUNK = {11, 12, 23, 24}
_PARTS = {  # signal (without its side) -> the joints it is measured from
    "elbow": ("shoulder", "elbow", "wrist"), "shoulder": ("hip", "shoulder", "elbow"), "hip": ("shoulder", "hip", "knee"),
    "knee": ("hip", "knee", "ankle"), "wrist_out": ("shoulder", "elbow", "wrist"), "wrist_fwd": ("shoulder", "elbow", "wrist"),
    "wrist_up": ("shoulder", "elbow", "wrist"), "elbow_out": ("shoulder", "elbow"), "elbow_fwd": ("shoulder", "elbow"),
    "elbow_up": ("shoulder", "elbow"), "arm_plane": ("shoulder", "elbow", "wrist"), "knee_out": ("hip", "knee"),
    "knee_fwd": ("hip", "knee"), "ankle_out": ("knee", "ankle"), "ankle_fwd": ("knee", "ankle"),
    "knee_over_toe": ("knee", "ankle", "foot"), "heel_lift": ("ankle", "heel", "foot"), "foot_up": ("ankle", "foot"),
}


def landmarks_needed(name: str) -> set[int]:
    """MediaPipe landmarks a joint angle / posture signal (side resolved, e.g. 'l_knee', 'hip_abd_r') is measured from."""
    if name in ("trunk_lean", "trunk_fwd", "trunk_side", "pelvis_tilt", "shoulder_tilt"):
        return set(_TRUNK)
    if name == "head_fwd":
        return {0, 11, 12}
    if name == "thigh_spread":
        return {23, 24, 25, 26}
    if name == "knee_width_ratio":
        return {23, 24, 25, 26, 27, 28}
    if name.startswith("hip_abd_"):
        return {23, 24, _LM["knee"][name.endswith("_r")]}
    if name[:2] in ("l_", "r_") and name[2:] in _PARTS:
        k = name[0] == "r"
        return {_LM[p][k] for p in _PARTS[name[2:]]}
    return set(_TRUNK)


def visible_enough(vis, need: set[int]) -> bool:
    """vis: 33 scores from the browser (MediaPipe visibility, 0 when the landmark is outside the picture).
    Every needed landmark must be in the picture and, on average, clearly seen. MediaPipe still 'guesses' joints
    outside the picture (e.g. the legs of someone sitting close to a laptop): those guesses wobble, and the counter
    would count the wobble as repetitions."""
    s = [vis[i] for i in need]
    return min(s) > 0.0 and float(np.mean(s)) >= 0.5


def part_text(need: set[int]) -> str:
    legs, arms = bool(need & {25, 26, 27, 28, 29, 30, 31, 32}), bool(need & {13, 14, 15, 16})
    return "legs" if legs and not arms else "arms" if arms and not legs else "whole body" if legs else "upper body"


# ---- half repetitions: much smaller than the patient's own recent full repetitions (scripts/m11_half_rep_eval.py)
HALF_REP_FRACTION = 0.6     # < 60 % of the usual movement is a half repetition (results/m11/half_rep_summary.csv)
# Range of motion against the demonstration / the reference (Milestone 14: a patient moving a fifth of the doctor's
# range heard "Good repetition"). Below half: a doctor-created exercise scores it as a mistake (fewer than 1 in 12
# repetitions of other people doing it fall there, scripts/m14_wrong_exercise_eval.py); a built-in exercise caps the
# score at 79 and says so, without calling it wrong (10 % of physiotherapist-CORRECT REHAB24-6 repetitions fall there).
# Below three quarters: a "next time" tip. Never with a personal baseline: the doctor approved the patient's range.
RANGE_BAD, RANGE_TIP, RANGE_CAP_BUILTIN = 0.5, 0.75, 79.0
PRAISE = ["Good repetition - keep it up!", "Well done - smooth and controlled.", "That's it - same again.",
          "Nice work - keep that rhythm.", "Good one - steady and even."]
HALF_REP_FRACTION_BY = {"leg_abduction": 0.5}   # people vary their leg lift more from one repetition to the next


def half_rep_fraction(exercise: str) -> float:
    return HALF_REP_FRACTION_BY.get(exercise, HALF_REP_FRACTION)


HALF_REP_MIN_PREV = 3       # the patient's usual movement is known after 3 full repetitions
# a doctor-created exercise: a repetition is unlike it when a joint the doctor kept still moves > 50 deg more, or the
# movement profile has cosine < 0.6; 3 in a row are not counted (scripts/m14_wrong_exercise_eval.py: 0 of 898 real
# repetitions of other people taken back, 43 % of other exercises' repetitions)
MISMATCH_DEG, MISMATCH_COS, MISMATCH_RUN = 50.0, 0.6, 3
BIGGER = {"arm_abduction": "Raise your arm higher", "leg_abduction": "Lift your leg further out to the side",
          "squat": "Squat deeper", "lunge": "Sink lower into the lunge",
          "pushup_table": "Bend your elbows more to bring your chest closer", "arm_vw": "Pull your elbows further down into the W"}


def signal_row(filt: OneEuro, w: np.ndarray) -> np.ndarray:
    """One 10 Hz pose -> joint angles + body-frame posture signals (SIGNAL_NAMES order)."""
    sm = filt(w)
    a = angle_matrix(to_common(sm[None], "mediapipe"), up=np.array([0.0, -1.0, 0.0]))[0]
    return np.concatenate([a, extra_signals(sm[None])[0]]).astype(np.float32)


@dataclass
class SignalRecorder(FrameResampler):
    """Records the 10 Hz signal rows of a stream of poses without counting or scoring (doctor's recording)."""
    rows: list = field(default_factory=list)
    times: list = field(default_factory=list)            # time (ms, recording clock) of each 10 Hz row
    _next_t: float | None = None
    _prev_w: np.ndarray | None = None
    _prev_t: float = 0.0
    _last_seen: float = 0.0
    max_gap_ms: float = 1500.0
    _filter: OneEuro | None = None

    def __post_init__(self):
        self._filter = OneEuro(fps=RATE, min_cutoff=1.5, beta=0.01)

    def _sample(self, w):
        self.rows.append(signal_row(self._filter, w))
        self.times.append(self._next_t - 1000.0 / RATE)  # add_frame advanced _next_t just before this call
        return []

    def signals(self) -> np.ndarray:
        return np.array(self.rows, float) if self.rows else np.zeros((0, len(SIGNAL_NAMES)))


def signals_from_frames(frames) -> np.ndarray:
    """[(t_ms, world | None)] -> (T, SIGNAL_NAMES) at 10 Hz, exactly as the live engine measures it."""
    return signals_and_times(frames)[0]


def signals_and_times(frames) -> tuple[np.ndarray, list[int]]:
    """As signals_from_frames, plus the recording time (ms) of every row - gaps (person out of view) are skipped,
    so row i is not simply i * 100 ms. Used to line the doctor's video up with the counting signal."""
    rec = SignalRecorder()
    for t, w in frames:
        rec.add_frame(float(t), w)
    return rec.signals(), [int(round(t)) for t in rec.times]


@dataclass
class LiveSession(FrameResampler):
    exercise: str
    side: str | None = None
    target_reps: int = 10
    personal_model: ReferenceModel | None = None
    thresholds: object | None = None                     # personal counter thresholds (baseline), else reference
    personal_quality: QualityModel | None = None         # v2 model re-centred on the patient's baseline
    angles: list = field(default_factory=list)          # 10 Hz rows: joint angles, then body-frame posture signals
    results: list = field(default_factory=list)          # scored repetitions
    segments: list = field(default_factory=list)         # signal rows of each scored repetition (for baselines)
    _next_t: float | None = None
    _filter: OneEuro | None = None
    _waiting: list = field(default_factory=list)          # counted, not yet scored
    _last_seen: float = 0.0
    _t0: float = 0.0
    _prev_w: np.ndarray | None = None                     # last received pose and its time (for interpolation)
    _prev_t: float = 0.0
    max_gap_ms: float = 1500.0                            # fill gaps up to this long by interpolation
    hidden_frames: int = 0                                # frames skipped: the counted joints were not in the picture
    full_roms: list = field(default_factory=list)         # movement size of this session's full repetitions
    _hidden_msg_t: float = -1e12
    wrong_side_hints: int = 0                             # times the patient was told to use the prescribed side
    not_counted: int = 0                                  # repetitions taken back: not the recorded exercise
    _matches: list = field(default_factory=list)          # per scored repetition: unlike the recorded exercise?

    def __post_init__(self):
        ex = get_exercise(self.exercise)
        # one-sided exercise without a prescribed side ("Try it"): count on a side-neutral signal (the more moved side)
        # and decide which side is exercising from the first repetitions - only the scoring depends on the side
        self.auto_side = ex.sided and self.side not in ("l", "r") and self.personal_model is None and self.thresholds is None
        if not ex.sided:
            self.side = None
        elif self.side not in ("l", "r"):
            self.side = "r"
        ref = reference(self.exercise, self.side)
        self.model: ReferenceModel = self.personal_model or ref["model"]
        self.counter = live_counter(self.thresholds or ref["thresholds"], **ref.get("counter", {}))
        self._sides = ("l", "r") if self.auto_side else None
        self._side_evidence, self._side_reps = 0.0, 0
        # a prescribed side: a second counter watches the other side, so a patient exercising the wrong arm or leg
        # is told so instead of seeing nothing counted (the prescription says which side counts)
        self._other, self._other_seen, self._other_pending, self._last_main_end, self._wrong_t = None, True, [], -1000, -1000
        self._other_unmatched = 0
        if ex.sided and not self.auto_side:
            o = "l" if self.side == "r" else "r"
            try:
                ro = reference(self.exercise, o)
                self._other = (o, live_counter(ro["thresholds"], **ro.get("counter", {})))
            except (KeyError, OSError):
                self._other = None
        self.count_signal: list = []                       # the 10 Hz counting signal (for trimming repetitions)
        self.quality = self.personal_quality or quality_model(self.exercise)
        self._filter = OneEuro(fps=RATE, min_cutoff=1.5, beta=0.01)
        self._t0 = time.time()

    # -------------------------------------------------------------- input: add_frame (FrameResampler) -> _sample
    def _needed(self) -> list[set[int]]:
        """Landmark sets that must be visible to count (either side when the exercising side is not known yet)."""
        ex = get_exercise(self.exercise)
        sides = ("l", "r") if self.auto_side else (self.side,)
        return [set().union(*(landmarks_needed(resolve(a, sd)) for a in ex.count_angle)) for sd in sides]

    def add_frame(self, t_ms: float, world: list | None, vis: list | None = None) -> list[dict]:
        """As FrameResampler.add_frame. vis (optional, 33 scores): while the joints this exercise is counted on are
        not in the picture the frame is skipped - nothing is counted or scored - and the patient is told why."""
        if world is not None and vis is not None:
            if self._other is not None:        # the other side's guessed joints must not trigger the wrong-side hint
                self._other_seen = all(visible_enough(vis, landmarks_needed(resolve(a, self._other[0])))
                                       for a in get_exercise(self.exercise).count_angle)
            need = self._needed()
            if not any(visible_enough(vis, n) for n in need):
                self.hidden_frames += 1
                if t_ms - self._hidden_msg_t >= 3000:
                    self._hidden_msg_t = t_ms
                    return [dict(type="not_visible", part=part_text(need[0]))]
                return []
        return super().add_frame(t_ms, world)

    def _sample(self, w: np.ndarray) -> list[dict]:
        row = signal_row(self._filter, w)
        self.angles.append(row)
        a = row[:NA]
        if self._sides is None:
            x = count_value(self.exercise, row, self.side)
        else:   # whichever side is further into the movement (the counter's direction: up or down towards the peak)
            xs = [count_value(self.exercise, row, s) for s in self._sides]
            x = max(xs) if self.counter.th.sign > 0 else min(xs)
        self.count_signal.append(x)
        events = []
        rep = self.counter.update(x)
        if rep is not None and self._sides is not None and self._side_reps < 5:
            events += self._decide_side(rep)
        if rep is not None:
            self._last_main_end, self._other_unmatched = rep.end, 0
        if self._other is not None:
            events += self._watch_other_side(row, len(self.angles) - 1)
        if rep is not None:
            self._waiting.append(rep)
            events.append(dict(type="rep_counted", count=self.counter.count - self.not_counted, target=self.target_reps,
                               progress=float(np.clip(rep.peak_progress, 0, 1.5))))
        t = len(self.angles) - 1
        done = [r for r in self._waiting if self.counter._pending is not r or t - r.end >= 15]
        for r in done:
            self._waiting.remove(r)
            events.append(self._score(r))
            events += self._check_exercise()
        # live progress of the current movement (0 = rest, 1 = reference peak), for the on-screen gauge
        events.append(dict(type="tick", count=self.counter.count - self.not_counted,
                           progress=float(np.clip(self.counter.th.progress(self.counter._ema if self.counter._ema is not None else x), -0.2, 1.5))))
        return events

    def _watch_other_side(self, a, t: int) -> list[dict]:
        """Two repetitions in a row by the other side with none by the prescribed side (each judged 1.5 s later, as the
        two sides can finish a repetition a moment apart): tell the patient, every 6 s at most. One unmatched
        repetition is not enough: in side-on videos the hidden far arm's guessed angles sometimes look like one
        (app/README: Milestone 13)."""
        o, oc = self._other
        orep = oc.update(count_value(self.exercise, a, o))
        if orep is not None and self._other_seen:
            self._other_pending.append(orep)
        due = [r for r in self._other_pending if t - r.end >= 15]
        if not due:
            return []
        self._other_pending = [r for r in self._other_pending if t - r.end < 15]
        for r in due:      # two of the other side's repetitions in a row with none of the prescribed side
            self._other_unmatched = 0 if self._last_main_end >= r.start - 5 else self._other_unmatched + 1
        if self._other_unmatched < 2 or t - self._wrong_t < 60:
            return []
        self._wrong_t, self._other_unmatched = t, 0
        self.wrong_side_hints += 1
        part = part_text(landmarks_needed(resolve(get_exercise(self.exercise).count_angle[0], self.side)))
        return [dict(type="wrong_side", side=self.side, limb={"arms": "arm", "legs": "leg"}.get(part, "side"))]

    def _decide_side(self, rep) -> list[dict]:
        """Accumulate side evidence over the first 5 repetitions (cue from exercises.SIDE_CUE: the moving shoulder,
        the lifted foot, the front foot); switch the scoring side if the evidence points to the other side."""
        cue = side_cue(self.exercise)
        A = np.array(self.angles)[max(0, rep.start): rep.end + 1]
        if not cue or len(A) < 2:
            return []
        name, stat = cue
        f = (lambda v: np.nanmax(v) - np.nanmin(v)) if stat == "range" else np.nanmean
        self._side_evidence += float(f(A[:, SIGNAL_NAMES.index(name.format(s="l"))]) - f(A[:, SIGNAL_NAMES.index(name.format(s="r"))]))
        self._side_reps += 1
        side = "l" if self._side_evidence > 0 else "r"
        if side == self.side:
            return [dict(type="side", side=side)] if self._side_reps == 1 else []
        self.side = side
        self.model = reference(self.exercise, side)["model"]
        return [dict(type="side", side=side)]

    def _smaller_than_usual(self, a: int, b: int):
        """A repetition much smaller than the patient's own recent full repetitions (a half repetition). The general
        score cannot tell: people's normal range differs too much (scripts/m11_half_rep_eval.py), and the v2 model
        even rated half repetitions higher than full ones. Returns (rom, usual) if too small, else None; remembers
        the size of full repetitions (the last 8 not flagged) as the patient's usual movement."""
        x = np.asarray(self.count_signal[a: b + 1], float)
        x = x[np.isfinite(x)]
        if len(x) < 3:
            return None
        rom = float(np.percentile(x, 95) - np.percentile(x, 5))
        usual = float(np.median(self.full_roms[-8:])) if len(self.full_roms) >= HALF_REP_MIN_PREV else None
        if usual and rom < half_rep_fraction(self.exercise) * usual:
            return rom, usual
        self.full_roms.append(rom)
        return None

    def _score(self, rep) -> dict:
        A = np.array(self.angles)
        a, b = trim_rep(np.asarray(self.count_signal, float), rep, self.counter.th)
        seg = A[a: b + 1]
        if len(seg) < 5:
            seg = A[max(0, rep.start - 2): rep.end + 3]
        out = self.model.score(seg[:, :NA])
        msgs = feedback(out, self.exercise, self.side)
        score = out["score"]
        if self.quality is not None:
            q = self.quality.assess(seg, self.side, v1_score=out["score"])
            score = q["score"]
            if q["flagged"]:
                msgs = q["feedback"] or [m for m in msgs if m["code"] != "good"] or [
                    dict(code="posture", severity=1, text="Watch your form - compare with the demonstration video.")]
            else:
                # good form; keep a size-of-movement tip from the v1 rules as a gentle hint - not with a personal
                # baseline: then the doctor has approved this patient's range (moving less than at baseline is flagged)
                # A doctor-created exercise: its calibrated range check decides (the v1 tip compares with the doctor's
                # own range only, without the person-to-person spread)
                skip = self.personal_quality is not None or get_exercise(self.exercise).custom
                tip = None if skip else next((m for m in msgs if m["code"] == "rom"), None)
                msgs = [dict(tip, severity=0, text=tip["text"] if tip["text"].startswith("Good form") else
                             "Good form. Next time: " + tip["text"][0].lower() + tip["text"][1:])] if tip else                     [dict(code="good", severity=0, text="Good repetition - keep it up!")]
        flagged = self.quality is not None and q["flagged"]
        rng = self._range(seg, out["factors"])
        if rng is not None and not flagged:
            got, want, ratio, bigger = rng
            hint = f"{bigger} (moved {got:.0f}\u00b0, aim for about {want:.0f}\u00b0)."
            if ratio < RANGE_BAD and get_exercise(self.exercise).custom:
                score = min(score, 59.0 * ratio / RANGE_BAD)
                msgs = [dict(code="range", severity=2, text=hint)]
            elif ratio < RANGE_BAD:
                score = min(score, RANGE_CAP_BUILTIN)
                msgs = [dict(code="range", severity=1, text=hint)]
            elif ratio < RANGE_TIP and all(m["code"] == "good" for m in msgs):
                score = min(score, 85.0)
                msgs = [dict(code="range", severity=0, text="Good form. Next time: " + hint[0].lower() + hint[1:])]
        if all(m["code"] == "good" for m in msgs):
            msgs = [dict(code="good", severity=0, text=self._praise(seg, rng))]
        small = self._smaller_than_usual(a, b)
        if small is not None:
            rom, usual = small
            score = min(score, 59.0 * rom / (half_rep_fraction(self.exercise) * usual))
            text = f"{BIGGER.get(self.exercise, 'Make the movement as big as in your other repetitions')} - this one moved {rom:.0f}\u00b0, your others about {usual:.0f}\u00b0."
            msgs = [dict(code="half_rep", severity=2, text=text)] + [m for m in msgs if m.get("severity", 0) > 0 and m["text"] != text][:1]
        f = out["factors"]
        self.segments.append(np.round(seg, 3).tolist())   # joint angles + posture signals (baseline, Milestone 9)
        # a doctor-created exercise: the rows are shown against a spread that allows for other people (Milestone 14)
        sub = dict(display_subs(self.model, f) or out["sub"]) if get_exercise(self.exercise).custom else dict(out["sub"])
        if self.quality is not None:
            sub = {"form": score, **sub}     # the v2 posture check: what the repetition score is based on
        res = dict(n=len(self.results) - self.not_counted + 1, score=round(score, 1),
                   sub={k: (None if v is None else round(v, 1)) for k, v in sub.items()},
                   feedback=msgs, duration=round(len(seg) / RATE, 2),
                   rom={k: round(float(v), 1) for k, v in f.get("_rom", {}).items()},
                   ref_rom={k: round(float(v), 1) for k, v in f.get("_ref_rom", {}).items()},
                   start=a, end=b)
        self.results.append(res)
        self._matches.append(self._is_other_exercise(seg))
        return dict(type="rep_scored", **res)

    # -------------------------------------------------------------- range of motion and praise (Milestone 14)
    def _range(self, seg, f):
        """(moved, wanted, ratio, what to say) of the main movement against the doctor's demonstration (doctor-created)
        or the reference (built-in); None with a personal baseline or when it cannot be measured."""
        if self.personal_quality is not None or self.personal_model is not None:
            return None
        ex = get_exercise(self.exercise)
        if ex.custom:
            q = getattr(self.quality, "checks", self.quality)
            ref = getattr(q, "ref_rng", None) or {}
            main = [m for m in getattr(q, "main", []) if ref.get(m)]
            if not main:
                return None
            r = _ranges(canonical_signals(seg, self.side, q.sided))
            got = [r[m] for m in main if np.isfinite(r.get(m, np.nan))]
            if not got:
                return None
            got, want = float(np.mean(got)), float(np.mean([ref[m] for m in main]))
            bigger = q._bigger()
        else:
            main = [resolve(a, self.side or "r") for a in ex.count_angle]
            rom, ref = f.get("_rom", {}), f.get("_ref_rom", {})
            main = [m for m in main if m in rom and ref.get(m)]
            if not main:
                return None
            got, want = float(np.mean([rom[m] for m in main])), float(np.mean([ref[m] for m in main]))
            bigger = BIGGER.get(self.exercise, "Make the movement bigger")
        if want < 10:
            return None
        return got, want, got / want, bigger

    def _praise(self, seg, rng) -> str:
        """Feedback for a good repetition that says something about it, and not the same words twice in a row."""
        opts = []
        n = self.counter.count - self.not_counted
        left = self.target_reps - n
        if 0 < left <= 3:
            opts.append(f"Good - {left} more to go!" if left > 1 else "Good - just one more!")
        elif self.target_reps >= 8 and n == self.target_reps // 2:
            opts.append("Halfway there - keep going!")
        if rng is not None and rng[2] >= 0.9:
            opts.append(f"Full range - {rng[0]:.0f}\u00b0. Well done!")
        ref_dur = getattr(self.model, "ref_dur", None)
        dur = len(seg) / RATE
        if ref_dur and abs(np.log(max(dur, 0.1) / ref_dur)) < 0.2:
            opts.append(f"Good steady pace - {dur:.1f} s.")
        opts += PRAISE[(n + len(self.results)) % len(PRAISE):] + PRAISE[:(n + len(self.results)) % len(PRAISE)]
        last = getattr(self, "_last_praise", None)
        pick = next((o for o in opts if o != last), opts[0])
        self._last_praise = pick
        return pick

    # -------------------------------------------------------------- a doctor-created exercise: is it the same one?
    def _is_other_exercise(self, seg) -> bool:
        """The repetition moved a joint the doctor kept still far more (> MISMATCH_DEG) or its movement profile is
        unlike the doctor's (< MISMATCH_COS) - scripts/m14_wrong_exercise_eval.py. Built-in exercises: never."""
        if not get_exercise(self.exercise).custom or self.quality is None:
            return False
        f = match_features(self.quality, seg, self.side)
        return bool(f) and (f["unexpected"] > MISMATCH_DEG or f["profile_cos"] < MISMATCH_COS)

    def _check_exercise(self) -> list[dict]:
        """MISMATCH_RUN repetitions in a row unlike the recorded exercise (and any that follow): not counted, and
        the patient is told. One alone never: real repetitions of other people sometimes are."""
        run = []                                           # the latest repetitions unlike the exercise, newest first
        for r, m in zip(reversed(self.results), reversed(self._matches)):
            if not m:
                break
            run.append(r)
        drop = [r for r in reversed(run) if not r.get("not_counted")] if len(run) >= MISMATCH_RUN else []
        if not drop:
            return []
        for r in drop:
            r["not_counted"] = True
        self.not_counted += len(drop)
        return [dict(type="not_this_exercise", count=self.counter.count - self.not_counted, removed=[r["n"] for r in drop],
                     name=get_exercise(self.exercise).name)]

    # -------------------------------------------------------------- end
    def finish(self) -> dict:
        for r in list(self._waiting):
            self._score(r)
            self._check_exercise()
        self._waiting.clear()
        kept = [i for i, r in enumerate(self.results) if not r.get("not_counted")]
        results = [self.results[i] for i in kept]
        segments = [self.segments[i] for i in kept if i < len(self.segments)]
        full = [dict(score=r["score"], sub=r["sub"]) for r in results]
        summ = session_summary(full, [r["duration"] for r in results]) if results else dict(reps=0)
        if self.not_counted:
            summ["not_counted"] = self.not_counted
        A = np.array(self.angles) if self.angles else np.zeros((0, len(ANGLE_NAMES)))
        ex = get_exercise(self.exercise)
        keys = [resolve(k, self.side) for k in ex.key_angles]
        trace = {k: np.round(A[::2, ANGLE_NAMES.index(k)], 1).tolist() for k in keys} if len(A) else {}
        return dict(summary=summ, reps=results, trace=trace, trace_rate=RATE / 2, segments=segments,
                    angle_names=ANGLE_NAMES, signal_names=SIGNAL_NAMES,
                    duration_s=round(len(self.angles) / RATE, 1))
