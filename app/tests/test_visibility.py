r"""Counting pauses while the joints an exercise is counted on are not in the picture.

A patient sitting close to a laptop shows only head and shoulders; MediaPipe still guesses the hidden legs and arms,
the guesses wobble, and the counter used to count the wobble as repetitions (2-6 "repetitions" in 28 s of sitting
still, every exercise). The browser now sends how well each landmark is seen (0 = outside the picture).
Run: .venv\Scripts\python -m pytest app/tests -q
"""
import json
import os
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.tests.test_api import activate_patient, client, login, make_doctor  # noqa: E402

SQUAT = os.path.join(ROOT, "data", "mp_rehab24", "full_every3", "Ex6", "PM_022_c17.npz")
needs_data = pytest.mark.skipif(not os.path.exists(SQUAT), reason="REHAB24-6 data not available")
UPPER = list(range(0, 23))          # face, shoulders, arms, hands: what a laptop camera sees of someone sitting close


def frames(hidden=()):
    """(t_ms, world, vis) of a real squat recording; landmarks in `hidden` are marked as outside the picture."""
    z = np.load(SQUAT)
    out = []
    for f, w, im in zip(z["frame"], z["world"].astype(float), z["img"].astype(float)):
        if not np.isfinite(w).all():
            continue
        vis = np.clip(im[:, 3], 0, 1)
        vis[list(hidden)] = 0.0
        out.append((float(f) * 1000 / 30, w.tolist(), np.round(vis, 2).tolist()))
    return out


def run(exercise, side, fr):
    from app.server.engine import LiveSession
    live = LiveSession(exercise, side, 100)
    ev = []
    for t, w, v in fr:
        ev += live.add_frame(t, w, v)
    return ev


@needs_data
def test_counts_normally_when_seen():
    ev = run("squat", None, frames())
    assert sum(e["type"] == "rep_counted" for e in ev) >= 8
    assert not any(e["type"] == "not_visible" for e in ev)


@needs_data
@pytest.mark.parametrize("exercise,side,part", [("squat", None, "legs"), ("lunge", "l", "legs"),
                                                ("leg_abduction", "l", "legs")])
def test_legs_out_of_the_picture_pause_counting(exercise, side, part):
    ev = run(exercise, side, frames(hidden=range(23, 33)))
    assert not any(e["type"] in ("rep_counted", "rep_scored") for e in ev)
    msgs = [e for e in ev if e["type"] == "not_visible"]
    assert msgs and msgs[0]["part"] == part
    fr = frames()
    assert len(msgs) <= 1 + (fr[-1][0] - fr[0][0]) / 3000      # repeated at most every 3 s, not every frame


def test_arm_exercise_counts_with_feet_cut_off():
    """An arm exercise only needs the arms and trunk: legs out of the picture must not pause it."""
    from app.server.engine import LiveSession
    live = LiveSession("arm_vw", None, 100)
    need = live._needed()[0]
    assert need & {13, 14, 15, 16} and not need & {25, 26, 27, 28}


@needs_data
def test_websocket_pauses_and_ignores_malformed_visibility():
    pw = make_doctor("visdoc")
    doc = login("visdoc", pw)
    r = client.post("/api/patients", json=dict(full_name="Vis Patient", username="vis1"), headers=doc).json()
    aid = client.post(f"/api/patients/{r['patient']['id']}/assignments", json=dict(exercise="squat", sets=1, reps=8),
                      headers=doc).json()["id"]
    _, tok = activate_patient("vis1", r["temporary_password"])

    def session(fr, bad_vis=False):
        ev = []
        with client.websocket_connect("/ws/session") as ws:
            ws.send_text(json.dumps(dict(type="start", token=tok, assignment_id=aid, source="video")))
            assert json.loads(ws.receive_text())["type"] == "ready"
            for t, w, v in fr:
                ws.send_text(json.dumps(dict(type="frame", t=t, w=w, v=[2] * 33 if bad_vis else v, view="front")))
            ws.send_text(json.dumps(dict(type="end")))
            while True:
                e = json.loads(ws.receive_text())
                ev.append(e)
                if e["type"] == "summary":
                    return ev
    sitting = session(frames(hidden=range(23, 33)))       # only the upper body in the picture
    assert not any(e["type"] == "rep_counted" for e in sitting)
    assert any(e["type"] == "not_visible" and e["part"] == "legs" for e in sitting)
    # malformed visibility is ignored (counted as before), never trusted
    ev = session(frames(hidden=range(23, 33)), bad_vis=True)
    assert sum(e["type"] == "rep_counted" for e in ev) >= 6
