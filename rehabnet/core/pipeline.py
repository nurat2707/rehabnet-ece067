"""Shared helpers so that reference building, evaluation and the live app cut repetitions the same way."""
from __future__ import annotations

import numpy as np

from .exercises import count_series
from .reps import RepThresholds, count_reps, live_counter, trim_rep


def segment_stream(angles: np.ndarray, exercise, side, th: RepThresholds, live: bool = True, counter_kw: dict | None = None):
    """Count repetitions in a 10 Hz angle stream and return [(start, end, rep)] trimmed to the movement.
    live=True uses the app's live counter (adaptive, Milestone 7), so references and models are built from the same
    repetition boundaries the app produces; live=False the original fixed counter."""
    sig = count_series(exercise, angles, side)
    out = []
    if live:
        rc = live_counter(th, **(counter_kw or {}))
        for x in sig:
            rc.update(x)
        th, reps = rc.th, rc.reps
    else:
        reps = count_reps(sig, th)
    for r in reps:
        a, b = trim_rep(sig, r, th)
        if b - a >= 4:
            out.append((a, b, r))
    return out


def label_segments(segs, gt_reps, gt_labels):
    """Give each counted repetition the label of the annotated repetition that contains its peak (None if none)."""
    labels = []
    for a, b, r in segs:
        lab = None
        for (ga, gb), gl in zip(gt_reps, gt_labels):
            if ga <= r.peak <= gb:
                lab = gl
                break
        labels.append(lab)
    return labels
