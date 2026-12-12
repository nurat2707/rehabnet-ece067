r"""Tests for the live repetition counter (run: .venv\Scripts\python -m pytest app/tests -q)."""
import os
import sys

import numpy as np
import pandas as pd
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from rehabnet.core.reps import RepCounter, RepThresholds, live_counter  # noqa: E402

SQUAT = os.path.join(ROOT, "data", "mp_rehab24", "full_every3", "Ex6", "PM_008_c17.npz")
SEG = os.path.join(ROOT, "data", "rehab24_6", "Segmentation.csv")
TH = RepThresholds(rest=160.0, peak=100.0)          # reference squat: knees 160 deg -> 100 deg


def squats(n, depth, period_s, rate=10.0, noise=0.0, seed=0):
    t = np.arange(int((n + 1) * period_s * rate)) / rate
    x = TH.rest - depth * 0.5 * (1 - np.cos(2 * np.pi * np.clip(t - period_s / 2, 0, n * period_s) / period_s))
    return x + np.random.default_rng(seed).normal(0, noise, len(x))


def count(counter, x):
    for v in x:
        counter.update(v)
    return counter.count


def test_counts_full_reference_reps():
    assert count(live_counter(TH), squats(8, 60, 2.5)) == 8


@pytest.mark.parametrize("depth,period", [(25, 2.5), (60, 1.2), (30, 1.4)])
def test_counts_small_or_fast_reps_that_the_fixed_counter_missed(depth, period):
    x = squats(8, depth, period, noise=0.5)
    assert count(live_counter(TH), x) == 8
    assert count(RepCounter(TH), x) < 8          # the counter before Milestone 7


def test_standing_still_counts_nothing():
    x = np.full(600, 158.0) + np.random.default_rng(1).normal(0, 1.0, 600)   # 1 min, ~1 deg jitter
    assert count(live_counter(TH), x) == 0


def test_small_wobble_between_reps_not_counted():
    x = np.r_[squats(4, 60, 2.5), 160 - 5 * np.sin(np.linspace(0, 2 * np.pi, 15)), squats(4, 60, 2.5)]
    assert count(live_counter(TH), x) == 8


@pytest.mark.skipif(not (os.path.exists(SQUAT) and os.path.exists(SEG)), reason="REHAB24-6 data not available")
@pytest.mark.parametrize("fps", [10, 3, 1.5])
def test_live_engine_counts_on_a_slow_device(fps):
    """A slow laptop delivers few poses per second: the engine interpolates, so the reps are still counted."""
    from app.server.engine import LiveSession
    z = np.load(SQUAT)
    gt = (pd.read_csv(SEG, sep=";").query("video_id == 'PM_008'")).shape[0]
    t = z["frame"] * 1000.0 / 30
    keep = np.unique(np.searchsorted(t, np.arange(t[0], t[-1], 1000.0 / fps)))
    live = LiveSession("squat", None, 30)
    for i in keep:
        w = z["world"][i]
        live.add_frame(float(t[i]), None if np.isnan(w).all() else w.tolist())
    assert abs(live.counter.count - gt) <= max(1, round(0.08 * gt))
