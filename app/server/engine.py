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
        _CACHE[ck] = pickle.load(open(os.path.join(CUSTOM_DIR, key + ".pkl"), "rb"))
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
        self.count_signal: list = []                       # the 10 Hz counting signal (for trimming repetitions)
        self.quality = self.personal_quality or quality_model(self.exercise)
        self._filter = OneEuro(fps=RATE, min_cutoff=1.5, beta=0.01)
        self._t0 = time.time()

    # -------------------------------------------------------------- input: add_frame (FrameResampler) -> _sample
    def _sample(self, w: np.ndarray) -> list[dict]:
        row = signal_row(self._filter, w)
        self.angles.append(row)
        a = row[:NA]
        if self._sides is None:
            x = count_value(self.exercise, a, self.side)
        else:   # whichever side is further into the movement (the counter's direction: up or down towards the peak)
            xs = [count_value(self.exercise, a, s) for s in self._sides]
            x = max(xs) if self.counter.th.sign > 0 else min(xs)
        self.count_signal.append(x)
        events = []
        rep = self.counter.update(x)
        if rep is not None and self._sides is not None and self._side_reps < 5:
            events += self._decide_side(rep)
        if rep is not None:
            self._waiting.append(rep)
            events.append(dict(type="rep_counted", count=self.counter.count, target=self.target_reps,
                               progress=float(np.clip(rep.peak_progress, 0, 1.5))))
        t = len(self.angles) - 1
        done = [r for r in self._waiting if self.counter._pending is not r or t - r.end >= 15]
        for r in done:
            self._waiting.remove(r)
            events.append(self._score(r))
        # live progress of the current movement (0 = rest, 1 = reference peak), for the on-screen gauge
        events.append(dict(type="tick", count=self.counter.count,
                           progress=float(np.clip(self.counter.th.progress(self.counter._ema if self.counter._ema is not None else x), -0.2, 1.5))))
        return events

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
        f = out["factors"]
        self.segments.append(np.round(seg, 3).tolist())   # joint angles + posture signals (baseline, Milestone 9)
        sub = dict(out["sub"])
        if self.quality is not None:
            sub = {"form": score, **sub}     # the v2 posture check: what the repetition score is based on
        res = dict(n=len(self.results) + 1, score=round(score, 1),
                   sub={k: (None if v is None else round(v, 1)) for k, v in sub.items()},
                   feedback=msgs, duration=round(len(seg) / RATE, 2),
                   rom={k: round(float(v), 1) for k, v in f.get("_rom", {}).items()},
                   ref_rom={k: round(float(v), 1) for k, v in f.get("_ref_rom", {}).items()},
                   start=a, end=b)
        self.results.append(res)
        return dict(type="rep_scored", **res)

    # -------------------------------------------------------------- end
    def finish(self) -> dict:
        for r in list(self._waiting):
            self._score(r)
        self._waiting.clear()
        full = [dict(score=r["score"], sub=r["sub"]) for r in self.results]
        summ = session_summary(full, [r["duration"] for r in self.results]) if self.results else dict(reps=0)
        A = np.array(self.angles) if self.angles else np.zeros((0, len(ANGLE_NAMES)))
        ex = get_exercise(self.exercise)
        keys = [resolve(k, self.side) for k in ex.key_angles]
        trace = {k: np.round(A[::2, ANGLE_NAMES.index(k)], 1).tolist() for k in keys} if len(A) else {}
        return dict(summary=summ, reps=self.results, trace=trace, trace_rate=RATE / 2, segments=self.segments,
                    angle_names=ANGLE_NAMES, signal_names=SIGNAL_NAMES,
                    duration_s=round(len(self.angles) / RATE, 1))
