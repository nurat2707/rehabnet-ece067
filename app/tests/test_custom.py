r"""Doctor-created exercises (Milestone 8). Run: .venv\Scripts\python -m pytest app/tests -q

The "doctor" records 8 correct squats (REHAB24-6 person 2, front camera); the exercise is built from that alone and
a patient then does squats (REHAB24-6 person 1). Uses the throw-away database of test_api.
"""
import json
import os
import sys

import numpy as np
import pandas as pd
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.tests.test_api import activate_patient, client, login, make_doctor  # noqa: E402

MP = os.path.join(ROOT, "data", "mp_rehab24", "full_every3", "Ex6")
SEG = os.path.join(ROOT, "data", "rehab24_6", "Segmentation.csv")
needs_data = pytest.mark.skipif(not (os.path.exists(os.path.join(MP, "PM_022_c17.npz")) and os.path.exists(SEG)),
                                reason="REHAB24-6 data not available")


def frames(video, first_rep=None, last_rep=None, lean=0.0):
    """[t_ms, world] of a REHAB24-6 squat recording (optionally only repetitions first..last, +-1.5 s)."""
    z = np.load(os.path.join(MP, f"{video}_c17.npz"))
    seg = pd.read_csv(SEG, sep=";").query("video_id == @video").sort_values("repetition_number")
    F, W = z["frame"], z["world"].astype(float).copy()
    if lean:
        from scripts.m8_custom_eval import inject_world
        for a, b in zip(seg.first_frame, seg.last_frame):
            idx = np.where((F >= a) & (F <= b))[0]
            if len(idx) > 2:
                W = inject_world(W, idx, "lean_fwd")
    keep = np.ones(len(F), bool)
    if first_rep is not None:
        lo = seg.first_frame.iloc[first_rep - 1] - 45
        hi = seg.last_frame.iloc[last_rep - 1] + 45
        keep = (F >= lo) & (F <= hi)
    return [[float(f) * 1000 / 30, None if np.isnan(w).all() else np.round(w, 4).tolist()] for f, w in zip(F[keep], W[keep])]


@pytest.fixture(scope="module")
def setup():
    make_doctor("doc_cx")
    make_doctor("doc_other")
    doc, other = login("doc_cx", "doctor-pass-123"), login("doc_other", "doctor-pass-123")
    cx = client.post("/api/custom_exercises", json=dict(name="My squat", instructions="Squat down and stand up.",
                                                         region="legs", sided=False, view="front"), headers=doc)
    assert cx.status_code == 200, cx.text
    return dict(doc=doc, other=other, cx=cx.json())


@needs_data
def test_record_analyse_build_publish(setup):
    doc, cid = setup["doc"], setup["cx"]["id"]
    # assigning or publishing before anything was recorded is refused
    assert client.post(f"/api/custom_exercises/{cid}/publish", headers=doc).status_code == 400
    r = client.post(f"/api/custom_exercises/{cid}/recordings", headers=doc,
                    json=dict(kind="correct", n_reps=8, view="front", frames=frames("PM_022", 1, 8)))
    assert r.status_code == 200, r.text
    an = r.json()["analysis"]
    assert an["n_found"] == 8 and an["ok"], an["gates"]
    assert any("knee" in t or "hip" in t for t in an["main_text"])
    # recording time of every graph sample and repetition, on the same clock as the frames (= the doctor's video)
    t = an["trace_t"]
    sent = frames("PM_022", 1, 8)
    assert len(t) == len(an["trace"]) and t == sorted(t) and sent[0][0] <= t[0] and t[-1] <= sent[-1][0]
    assert all(t[r["start"]] == r["t_start"] < r["t_end"] for r in an["reps"])
    # one recording per exercise: an extra camera view is refused (it only made the form check more lenient)
    again = client.post(f"/api/custom_exercises/{cid}/recordings", headers=doc,
                        json=dict(kind="correct", n_reps=8, view="front", frames=sent))
    assert again.status_code == 400 and "already has its recording" in again.text
    b = client.post(f"/api/custom_exercises/{cid}/build", headers=doc)
    assert b.status_code == 200, b.text
    rep = b.json()["report"]
    assert rep["count_ok"] and rep["counted"] == 8
    assert rep["own_good"] >= 6                         # the doctor's own repetitions score as good
    p = client.post(f"/api/custom_exercises/{cid}/publish", headers=doc)
    assert p.status_code == 200 and p.json()["status"] == "published"


@needs_data
def test_patient_session_counts_and_scores(setup):
    doc, cx = setup["doc"], setup["cx"]
    r = client.post("/api/patients", json=dict(full_name="Custom Patient", username="cxpat"), headers=doc).json()
    pid, pw = r["patient"]["id"], r["temporary_password"]
    a = client.post(f"/api/patients/{pid}/assignments", json=dict(exercise=cx["key"], sets=1, reps=10), headers=doc)
    assert a.status_code == 200, a.text
    assert a.json()["name"] == "My squat" and a.json()["custom"] is True
    pat, _ = activate_patient("cxpat", pw)
    exs = client.get("/api/exercises", headers=pat).json()
    mine = [e for e in exs if e["key"] == cx["key"]]
    assert mine and mine[0]["demo_figure"]
    demo = client.get(mine[0]["demo_figure"], headers=pat).json()
    assert len(demo["frames"]) >= 5 and len(demo["frames"][0]) == 33
    tok = pat["Authorization"][7:]
    events = []
    with client.websocket_connect("/ws/session") as ws:
        ws.send_text(json.dumps(dict(type="start", token=tok, assignment_id=a.json()["id"], source="video")))
        assert json.loads(ws.receive_text())["type"] == "ready"
        for t, w in frames("PM_008", 1, 12):              # another person: 12 correct squats
            ws.send_text(json.dumps(dict(type="frame", t=t, w=w, view="front")))
        ws.send_text(json.dumps(dict(type="end")))
        while (e := json.loads(ws.receive_text()))["type"] != "summary":
            events.append(e)
    counted = [e for e in events if e["type"] == "rep_counted"]
    scored = [e for e in events if e["type"] == "rep_scored"]
    assert 11 <= len(counted) <= 12, len(counted)
    assert all(0 <= e["score"] <= 100 and e["feedback"] for e in scored)
    # the session shows up for the doctor with the exercise's name; the doctor can label repetitions
    sid = e["session_id"]
    d = client.get(f"/api/sessions/{sid}", headers=doc).json()
    assert d["name"] == "My squat" and d["custom"] is True
    lab = client.put(f"/api/sessions/{sid}/labels", json=dict(labels={"1": 1, "2": 0}), headers=doc)
    assert lab.status_code == 200 and lab.json()["labels"] == {"1": 1, "2": 0}
    st = client.get(f"/api/custom_exercises/{cx['id']}/learning", headers=doc).json()
    assert st["labelled"] == 2 and st["incorrect"] == 1 and not st["ready"]
    assert client.post(f"/api/custom_exercises/{cx['id']}/train", headers=doc).status_code == 400


@needs_data
def test_recorded_mistake_is_recognised(setup):
    doc, cid = setup["doc"], setup["cx"]["id"]
    text = "Keep your chest up - don't lean forward."
    r = client.post(f"/api/custom_exercises/{cid}/recordings", headers=doc,
                    json=dict(kind="mistake", n_reps=6, text=text, frames=frames("PM_022", 9, 14, lean=25.0)))
    assert r.status_code == 200, r.text
    rep = client.post(f"/api/custom_exercises/{cid}/build", headers=doc).json()["report"]
    m = rep["mistakes"][0]
    assert m["flagged"] >= 0.8 * m["reps"]
    assert rep["count_ok"]


@needs_data
def test_permissions_and_lifecycle(setup):
    doc, other, cx = setup["doc"], setup["other"], setup["cx"]
    # another doctor: not visible, cannot be prescribed, cannot be changed
    assert client.get(f"/api/custom_exercises/{cx['id']}", headers=other).status_code == 404
    assert all(e["key"] != cx["key"] for e in client.get("/api/exercises", headers=other).json())
    r = client.post("/api/patients", json=dict(full_name="Other Patient", username="cxpat2"), headers=other).json()
    assert client.post(f"/api/patients/{r['patient']['id']}/assignments", json=dict(exercise=cx["key"]), headers=other).status_code == 400
    assert client.patch(f"/api/custom_exercises/{cx['id']}", json=dict(name="Hijack"), headers=other).status_code == 404
    # ... until it is shared
    assert client.patch(f"/api/custom_exercises/{cx['id']}", json=dict(shared=True), headers=doc).status_code == 200
    assert client.get(f"/api/custom_exercises/{cx['id']}", headers=other).status_code == 200
    # a patient cannot create exercises
    pat = login("cxpat2", r["temporary_password"])
    assert client.post("/api/custom_exercises", json=dict(name="x", region="legs"), headers=pat).status_code == 403
    # a draft cannot be prescribed
    d2 = client.post("/api/custom_exercises", json=dict(name="Draft one", region="arms"), headers=doc).json()
    pid = client.get("/api/patients", headers=doc).json()[0]["id"]
    assert client.post(f"/api/patients/{pid}/assignments", json=dict(exercise=d2["key"]), headers=doc).status_code == 400
    # one-sided exercises need the side the doctor uses
    assert client.post("/api/custom_exercises", json=dict(name="One arm", region="arms", sided=True), headers=doc).status_code == 400
    # an unused draft can be deleted
    assert client.delete(f"/api/custom_exercises/{d2['id']}", headers=doc).status_code == 200
    assert client.get(f"/api/custom_exercises/{d2['id']}", headers=doc).status_code == 404


@needs_data
def test_archive_restore_and_delete_a_used_exercise(setup):
    """Archive pauses the prescriptions and Restore resumes them; the main recording of a published or archived
    exercise cannot be deleted (it once left a "published" exercise with no recording); deleting an exercise
    patients already did is possible: prescriptions, baselines, recordings and models go, their sessions stay
    with its name."""
    from app.server.db import Baseline, SessionLocal
    doc, cx = setup["doc"], setup["cx"]
    cid, key = cx["id"], cx["key"]
    a = [x for x in client.get("/api/patients", headers=doc).json() if x["username"] == "cxpat"][0]
    pid = a["id"]
    prog = lambda: {x["exercise"]: x["active"] for x in client.get(f"/api/patients/{pid}", headers=doc).json()["assignments"]}
    assert prog()[key] is True
    main = client.get(f"/api/custom_exercises/{cid}", headers=doc).json()["recordings"][0]["id"]
    assert client.delete(f"/api/custom_exercises/{cid}/recordings/{main}", headers=doc).status_code == 400
    assert client.post(f"/api/custom_exercises/{cid}/archive", headers=doc).json()["status"] == "archived"
    assert prog()[key] is False
    assert client.delete(f"/api/custom_exercises/{cid}/recordings/{main}", headers=doc).status_code == 400
    # a paused prescription of an archived exercise cannot be resumed by hand, and patients do not see it
    aid = [x for x in client.get(f"/api/patients/{pid}", headers=doc).json()["assignments"] if x["exercise"] == key][0]["id"]
    assert client.patch(f"/api/assignments/{aid}", json=dict(active=True), headers=doc).status_code == 400
    r = client.post(f"/api/custom_exercises/{cid}/unarchive", headers=doc).json()
    assert r["status"] == "published" and r["assignments"] == 1 and prog()[key] is True
    # a baseline of this exercise, then delete the exercise although a patient did a session with it
    sid = [x for x in client.get(f"/api/patients/{pid}", headers=doc).json()["sessions"] if x["exercise"] == key][0]["id"]
    with SessionLocal() as s:
        s.add(Baseline(patient_id=pid, exercise=key, side=None, data_enc=b"x"))
        s.commit()
    d = client.delete(f"/api/custom_exercises/{cid}", headers=doc)
    assert d.status_code == 200 and d.json()["prescriptions"] == 1 and d.json()["sessions"] >= 1
    assert client.get(f"/api/custom_exercises/{cid}", headers=doc).status_code == 404
    assert all(e["key"] != key for e in client.get("/api/exercises", headers=doc).json())
    assert all(e["id"] != cid for e in client.get("/api/custom_exercises", headers=doc).json())
    assert key not in prog()
    with SessionLocal() as s:
        assert s.query(Baseline).filter(Baseline.exercise == key).count() == 0
    x = client.get(f"/api/sessions/{sid}", headers=doc).json()
    assert x["name"] == "My squat"                                  # the history keeps the name
    assert client.post(f"/api/patients/{pid}/baseline/{sid}", headers=doc).status_code == 400
    assert client.post(f"/api/patients/{pid}/assignments", json=dict(exercise=key), headers=doc).status_code == 400
    from app.server.custom import can_use
    from app.server.db import CustomExercise, User
    with SessionLocal() as s:
        assert not can_use(s, s.get(User, pid), key)
        assert s.query(CustomExercise).filter(CustomExercise.key == key).one().status == "deleted"


def test_broken_published_exercise_is_repaired():
    """A published exercise without its main recording (archive, delete recording, restore - possible before) is
    turned back into a draft at server start."""
    from app.server.custom import load_registry
    from app.server.db import CustomExercise, SessionLocal, User
    with SessionLocal() as s:
        d = s.query(User).filter(User.role == "doctor").first()
        cx = CustomExercise(key="tmp_broken", doctor_id=d.id, name="Broken", region="legs", status="published", definition=None)
        s.add(cx)
        s.commit()
        load_registry(s)
        s.refresh(cx)
        assert cx.status == "draft"
        s.delete(cx)
        s.commit()
