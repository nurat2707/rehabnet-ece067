r"""Half repetitions are scored low and corrected (scripts/m11_half_rep_eval.py).

Before, a half repetition scored like a full one (the general model rated them even higher, median 91 vs 82). Now
each repetition is also compared with the patient's own recent full repetitions in the same session.
Run: .venv\Scripts\python -m pytest app/tests -q
"""
import os
import sys

import numpy as np
import pandas as pd
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
os.environ.setdefault("REHABNET_ENV", "development")

MP = os.path.join(ROOT, "data", "mp_rehab24", "full_every3", "Ex6", "PM_022_c17.npz")
SEG = os.path.join(ROOT, "data", "rehab24_6", "Segmentation.csv")
pytestmark = pytest.mark.skipif(not (os.path.exists(MP) and os.path.exists(SEG)), reason="REHAB24-6 data not available")
HALF = (4, 6)                     # 0-based: the 5th and 7th squat are done to half depth


def session(half=()):
    from app.server.engine import LiveSession
    from scripts.m8_custom_eval import inject_world
    z = np.load(MP)
    F, W = z["frame"], z["world"].astype(float)
    seg = pd.read_csv(SEG, sep=";").query("video_id == 'PM_022'").sort_values("repetition_number")
    for k, (a, b) in enumerate(zip(seg.first_frame, seg.last_frame)):
        if k in half:
            W = inject_world(W, np.where((F >= a) & (F <= b))[0], "range_half")
    live = LiveSession("squat", None, 100)
    ev = []
    for f, w in zip(F, W):
        ev += live.add_frame(float(f) * 1000 / 30, None if not np.isfinite(w).all() else w.tolist())
    res = live.finish()["reps"]
    return res, len(seg)


def test_half_repetitions_are_flagged():
    """A half repetition is either not counted at all (it did not reach the counter's limit) or counted and flagged;
    a full repetition is never flagged as half."""
    res, n = session(HALF)
    not_counted = n - len(res)
    assert 0 <= not_counted <= len(HALF)
    flagged = [r for r in res if r["feedback"][0]["code"] == "half_rep"]
    assert len(flagged) == len(HALF) - not_counted and flagged
    for r in flagged:
        assert r["score"] < 60 and "Squat deeper" in r["feedback"][0]["text"] and "your others about" in r["feedback"][0]["text"]


def test_full_session_not_flagged():
    res, n = session()
    assert len(res) == n and not any(r["feedback"][0]["code"] == "half_rep" for r in res)
