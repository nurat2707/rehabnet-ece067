r"""Tests for the v2 repetition-quality model (run: .venv\Scripts\python -m pytest app/tests -q)."""
import glob
import os
import pickle
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from rehabnet.core.exercises import EXERCISES  # noqa: E402
from rehabnet.core.geometry import SIGNAL_NAMES, extra_signals, mirror_signals  # noqa: E402

REF = os.path.join(ROOT, "app", "data", "references")
SQUAT = os.path.join(ROOT, "data", "mp_rehab24", "full_every3", "Ex6", "PM_008_c17.npz")


def test_mirror_is_an_involution():
    S = np.random.default_rng(0).normal(size=(7, len(SIGNAL_NAMES)))
    assert np.allclose(mirror_signals(mirror_signals(S)), S)


def test_geometry_is_camera_independent():
    """Rotating the whole body about the vertical axis (camera moved around the person) leaves the body-frame
    signals unchanged, apart from the gravity-based lean/tilt ones which use the same vertical."""
    rng = np.random.default_rng(1)
    w = rng.normal(scale=0.3, size=(5, 33, 3))
    w[:, 0] += [0, -0.6, -0.2]                          # nose above and in front
    w[:, 11] += [0.2, -0.5, 0]; w[:, 12] += [-0.2, -0.5, 0]
    w[:, 23] += [0.1, 0, 0]; w[:, 24] += [-0.1, 0, 0]
    a = np.radians(50)
    R = np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]])
    assert np.allclose(extra_signals(w), extra_signals(w @ R.T), atol=1e-4)


@pytest.mark.parametrize("exercise", list(EXERCISES))
def test_quality_models_present_and_calibrated(exercise):
    m = pickle.load(open(os.path.join(REF, f"quality_{exercise}.pkl"), "rb"))
    assert m.exercise == exercise and m.coef.shape == m.mu.shape
    assert 0 < m.threshold < m.ok_median < 1
    assert m.score(m.threshold) == pytest.approx(60, abs=0.5) and m.score(m.ok_median) == pytest.approx(90, abs=0.5)
    assert set(m.guard_lim) == {"movement", "trunk_fwd", "trunk_side", "trunk_lean"}


@pytest.mark.skipif(not os.path.exists(SQUAT), reason="REHAB24-6 MediaPipe data not extracted")
def test_live_engine_scores_with_form_check():
    from app.server.engine import LiveSession
    z = np.load(SQUAT)
    live = LiveSession("squat", None, 30)
    for f, w in zip(z["frame"], z["world"]):
        live.add_frame(float(f) * 1000 / 30, None if np.isnan(w).all() else w.tolist())
    out = live.finish()
    assert out["summary"]["reps"] >= 20
    for r in out["reps"]:
        assert 0 <= r["score"] <= 100 and "form" in r["sub"] and r["feedback"]
    assert out["summary"]["weakest"] != "form"
    # the recording ends with incorrect repetitions (REHAB24-6 labels): they should score lower on average
    sc = [r["score"] for r in out["reps"]]
    assert np.mean(sc[-5:]) < np.mean(sc[:-5])
