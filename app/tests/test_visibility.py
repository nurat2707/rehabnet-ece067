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


def _recording(hidden=()):
    """[t_ms, world, vis] of repetitions 1-8 of the same squat recording (the doctor's recording of an exercise)."""
    import pandas as pd
    seg = pd.read_csv(os.path.join(ROOT, "data", "rehab24_6", "Segmentation.csv"), sep=";")
    seg = seg.query("video_id == 'PM_022'").sort_values("repetition_number")
    lo, hi = (seg.first_frame.iloc[0] - 45) * 1000 / 30, (seg.last_frame.iloc[7] + 45) * 1000 / 30
    return [[t, w, v] for t, w, v in frames(hidden) if lo <= t <= hi]


@needs_data
def test_doctor_recording_needs_the_joints_in_view():
    """A doctor recording an exercise while sitting close to the laptop: the guessed legs wobbled and were taken as
    the moving joints (8 "squats" found). Now the recording is refused and nothing is saved; the same recording
    with the legs in view is analysed as before, and building (which re-analyses the stored recording) agrees."""
    make_doctor("doc_vis_rec")
    doc = login("doc_vis_rec", "doctor-pass-123")
    cx = client.post("/api/custom_exercises", json=dict(name="Sitting test squat", instructions="Squat.", region="legs",
                                                         sided=False, view="front"), headers=doc).json()
    url = f"/api/custom_exercises/{cx['id']}/recordings"
    legs = list(range(23, 33))
    r = client.post(url, headers=doc, json=dict(kind="correct", n_reps=8, view="front", frames=_recording(hidden=legs)))
    assert r.status_code == 400 and "couldn't see your legs" in r.text, r.text
    assert client.get(f"/api/custom_exercises/{cx['id']}", headers=doc).json()["recordings"] == []
    # an older browser without visibility: analysed as before
    old = [[t, w] for t, w, v in _recording()]
    from app.server.custom import pack_frames, seen_angles, unpack_vis
    assert unpack_vis(pack_frames([(t, w) for t, w in old])) is None and seen_angles(None) is None
    r = client.post(url, headers=doc, json=dict(kind="correct", n_reps=8, view="front", frames=_recording()))
    assert r.status_code == 200, r.text
    an = r.json()["analysis"]
    assert an["n_found"] == 8 and an["ok"], an["gates"]
    b = client.post(f"/api/custom_exercises/{cx['id']}/build", headers=doc)
    assert b.status_code == 200 and b.json()["report"]["counted"] == 8, b.text
    # a mistake recording whose counted joints are out of view is refused too
    m = client.post(url, headers=doc, json=dict(kind="mistake", n_reps=0, text="Keep your back straight",
                                                view="front", frames=_recording(hidden=legs)))
    assert m.status_code == 400 and "couldn't see" in m.text, m.text


ARM = os.path.join(ROOT, "data", "mp_rehab24", "full_every3", "Ex1", "PM_001_c17.npz")


@pytest.mark.skipif(not os.path.exists(ARM), reason="REHAB24-6 data not available")
def test_wrong_arm_is_pointed_out():
    """Arm abduction prescribed for one arm: a patient raising the other arm saw nothing counted and no reason. Now
    they are told which arm counts; with the prescribed arm nothing changes (PM_001 raises the right arm)."""
    from app.server.engine import LiveSession
    z = np.load(ARM)
    hw = z["hw"].astype(float)
    fr = []
    for f, w, im in zip(z["frame"], z["world"].astype(float), z["img"].astype(float)):
        if np.isfinite(w).all():
            x, y = im[:, 0] / hw[1], im[:, 1] / hw[0]
            inside = (x >= -0.01) & (x <= 1.01) & (y >= -0.01) & (y <= 1.01)
            fr.append((float(f) * 1000 / 30, w.tolist(), np.where(inside, im[:, 3], 0.0).tolist()))

    def go(side):
        live = LiveSession("arm_abduction", side, 100)
        return [e for t, w, v in fr for e in live.add_frame(t, w, v)]
    right, wrong = go("r"), go("l")
    assert sum(e["type"] == "rep_counted" for e in right) >= 8 and not any(e["type"] == "wrong_side" for e in right)
    hints = [e for e in wrong if e["type"] == "wrong_side"]
    assert not any(e["type"] == "rep_counted" for e in wrong) and hints
    assert hints[0]["side"] == "l" and hints[0]["limb"] == "arm"
    ts = [i for i, e in enumerate(wrong) if e["type"] == "wrong_side"]
    assert len(ts) <= 1 + (fr[-1][0] - fr[0][0]) / 6000          # not more often than every 6 s
