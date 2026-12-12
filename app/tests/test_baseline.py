r"""Personal baseline with scoring v2 (Milestone 9). Run: .venv\Scripts\python -m pytest app/tests -q

A REHAB24-6 squat recording with every repetition scaled to half its range stands in for a patient with a limited
range of motion: repetitions 1-5 are the supervised baseline session, repetitions 6-17 a later session.
"""
import json
import os
import sys

import numpy as np
import pandas as pd
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.tests.test_api import client, login, make_doctor  # noqa: E402  (same throw-away database)

SQUAT = os.path.join(ROOT, "data", "mp_rehab24", "full_every3", "Ex6", "PM_008_c17.npz")
SEG = os.path.join(ROOT, "data", "rehab24_6", "Segmentation.csv")
needs_data = pytest.mark.skipif(not (os.path.exists(SQUAT) and os.path.exists(SEG)), reason="REHAB24-6 data not available")
BASELINE_PART = (0, 1400)       # 30 fps frame numbers: repetitions 1-5 (front view, all correct)
LATER_PART = (1400, 3400)       # repetitions 6-17


def frames(r=1.0, lean=0.0, part=None):
    """(t_ms, world) of PM_008 with each annotated repetition scaled to r of its range, optionally leaning the upper
    body forwards by up to `lean` degrees within each repetition."""
    z = np.load(SQUAT)
    seg = pd.read_csv(SEG, sep=";").query("video_id == 'PM_008'")
    F, W = z["frame"], z["world"].astype(float).copy()
    for a, b in zip(seg.first_frame, seg.last_frame):
        idx = np.where((F >= a) & (F <= b))[0]
        k = max(1, len(idx) // 10)
        rest = np.nanmedian(np.concatenate([W[idx[:k]], W[idx[-k:]]]), 0)
        W[idx] = rest + r * (W[idx] - rest)
        for j, i in enumerate(idx if lean else []):
            th = np.deg2rad(lean) * np.sin(np.pi * j / max(len(idx) - 1, 1))
            c = W[i, [23, 24]].mean(0)
            up = W[i, :23] - c
            W[i, :23, 1] = c[1] + up[:, 1] * np.cos(th)
            W[i, :23, 2] = c[2] + up[:, 2] * np.cos(th) + up[:, 1] * np.sin(th)
    keep = (F >= part[0]) & (F < part[1]) if part else np.ones(len(F), bool)
    return [(float(f) * 1000 / 30, None if np.isnan(w).all() else w.tolist()) for f, w in zip(F[keep], W[keep])]


def session(fr, **kw):
    from app.server.engine import LiveSession
    live = LiveSession("squat", None, 50, **kw)
    for t, w in fr:
        live.add_frame(t, w)
    return live.finish()


def personal(data):
    from app.server.baseline import model_from_baseline, personal_thresholds, quality_from_baseline
    return dict(personal_model=model_from_baseline("squat", None, data), thresholds=personal_thresholds("squat", None, data),
                personal_quality=quality_from_baseline("squat", None, data))


def flagged(res):
    return np.mean([r["score"] < 60 for r in res["reps"]])


def told_bigger(res):
    return np.mean([any(w in m["text"] for m in r["feedback"] for w in ("deeper", "aim for")) for r in res["reps"]])


@pytest.fixture(scope="module")
def half_range_baseline():
    from app.server.baseline import baseline_from_session, is_full
    res = session(frames(0.5, part=BASELINE_PART))
    data = baseline_from_session(res, "squat", None)
    assert data is not None and len(data["reps"]) >= 5, "a limited-range session must be usable as a baseline"
    assert is_full(data)
    return data


@needs_data
def test_limited_range_is_accepted_after_a_baseline(half_range_baseline):
    later = frames(0.5, part=LATER_PART)
    without, with_bl = session(later), session(later, **personal(half_range_baseline))
    assert len(with_bl["reps"]) >= len(without["reps"]) - 1
    assert flagged(without) >= 0.4                                 # the general model asks for a deeper squat
    assert flagged(with_bl) <= 0.2
    assert told_bigger(with_bl) < told_bigger(without)
    assert np.mean([r["score"] for r in with_bl["reps"]]) >= np.mean([r["score"] for r in without["reps"]]) + 10


@needs_data
def test_posture_mistake_still_flagged_with_a_baseline(half_range_baseline):
    res = session(frames(0.5, lean=30.0, part=LATER_PART), **personal(half_range_baseline))
    assert flagged(res) >= 0.8


@needs_data
def test_progress_beyond_the_baseline_is_not_penalised(half_range_baseline):
    full = frames(1.0, part=LATER_PART)        # the patient now moves through the full range
    assert flagged(session(full, **personal(half_range_baseline))) <= flagged(session(full)) + 0.1


def test_outlier_repetitions_are_left_out_by_default():
    from app.server.baseline import select_baseline_reps
    from rehabnet.core.angles import ANGLE_NAMES
    k = [ANGLE_NAMES.index("l_knee"), ANGLE_NAMES.index("r_knee")]

    def rep(n, depth):
        a = np.full((n, len(ANGLE_NAMES)), 170.0)
        a[:, k] = (170 - depth * np.sin(np.linspace(0, np.pi, n)))[:, None]
        return a
    segs = [rep(30 + i, 40 + i) for i in range(6)] + [rep(8, 6)]      # the last: a short twitch, not a squat
    assert select_baseline_reps(segs, "squat", None) == list(range(6))


@needs_data
def test_baseline_api_review_set_and_clear():
    make_doctor("doc_bl")
    doc = login("doc_bl", "doctor-pass-123")
    r = client.post("/api/patients", json=dict(full_name="Baseline Patient", username="blpat"), headers=doc).json()
    pid, pw = r["patient"]["id"], r["temporary_password"]
    aid = client.post(f"/api/patients/{pid}/assignments", json=dict(exercise="squat", sets=1, reps=5), headers=doc).json()["id"]
    tok = client.post("/api/auth/login", json=dict(username="blpat", password=pw)).json()["token"]

    def run_ws():
        with client.websocket_connect("/ws/session") as ws:
            ws.send_text(json.dumps(dict(type="start", token=tok, assignment_id=aid, source="video")))
            ready = json.loads(ws.receive_text())
            for t, w in frames(0.5, part=BASELINE_PART):
                ws.send_text(json.dumps(dict(type="frame", t=t, w=w, view="front")))
            ws.send_text(json.dumps(dict(type="end")))
            while (e := json.loads(ws.receive_text()))["type"] != "summary":
                pass
        return ready, e

    ready, summ = run_ws()
    assert ready["personal"] is False and summ["reps"] >= 5
    sid = summ["session_id"]
    assert "segments" not in client.get(f"/api/sessions/{sid}", headers=doc).json()["data"]
    sug = client.get(f"/api/patients/{pid}/baseline/{sid}/suggest", headers=doc).json()
    assert len(sug["reps"]) >= 5
    assert client.post(f"/api/patients/{pid}/baseline/{sid}", json=dict(reps=sug["reps"][:3]), headers=doc).status_code == 400
    ok = client.post(f"/api/patients/{pid}/baseline/{sid}", json=dict(reps=sug["reps"]), headers=doc)
    assert ok.status_code == 200, ok.text
    b = client.get(f"/api/patients/{pid}", headers=doc).json()["baselines"]
    assert len(b) == 1 and b[0]["reps"] == len(sug["reps"]) and b[0]["personalises_form"] and b[0]["session_id"] == sid
    assert b[0]["count_rom"] and b[0]["count_rom"] < 40                       # half of a ~60-70 deg squat
    ready, summ = run_ws()
    assert ready["personal"] is True
    prog = client.get(f"/api/patients/{pid}/progress", headers=doc).json()["exercises"][0]
    assert prog["baseline"]["count_rom"] == b[0]["count_rom"] and prog["rom_last_avg"] is not None
    pdf = client.get(f"/api/patients/{pid}/report.pdf", headers=doc)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    # a patient cannot set their own baseline; the doctor can clear it
    pat = {"Authorization": "Bearer " + tok}
    assert client.post(f"/api/patients/{pid}/baseline/{sid}", headers=pat).status_code == 403
    assert client.delete(f"/api/patients/{pid}/baseline/squat", headers=doc).json()["removed"] == 1
    assert client.get(f"/api/patients/{pid}", headers=doc).json()["baselines"] == []
