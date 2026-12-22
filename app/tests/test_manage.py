r"""Removing an exercise from a patient's program, deleting a session, starting a live session over.
Run: .venv\Scripts\python -m pytest app/tests -q
"""
import datetime as dt
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.tests.test_api import activate_patient, client, login, make_doctor  # noqa: E402  (sets up the test env first)
from app.server.db import Assignment, AuditLog, RepLabel, Session as ExSession, SessionLocal, now  # noqa: E402


def setup_patient(doc_name, pat_name):
    pw = make_doctor(doc_name)
    doc = login(doc_name, pw)
    r = client.post("/api/patients", json=dict(full_name="P " + pat_name, username=pat_name), headers=doc).json()
    pid = r["patient"]["id"]
    aid = client.post(f"/api/patients/{pid}/assignments", json=dict(exercise="squat", sets=1, reps=8), headers=doc).json()["id"]
    pat, tok = activate_patient(pat_name, r["temporary_password"])
    client.cookies.clear()
    return doc, pat, tok, pid, aid


def add_session(pid, aid, hours_ago=0.0, reps=8):
    s = SessionLocal()
    t = now() - dt.timedelta(hours=hours_ago)
    x = ExSession(patient_id=pid, assignment_id=aid, exercise="squat", started=t - dt.timedelta(minutes=2), ended=t,
                  target_reps=8, reps=reps, mean_score=80.0)
    s.add(x)
    s.commit()
    sid = x.id
    s.close()
    return sid


def exists(sid):
    s = SessionLocal()
    try:
        return s.get(ExSession, sid) is not None
    finally:
        s.close()


def test_doctor_removes_exercise_from_program_history_stays():
    doc, pat, _, pid, aid = setup_patient("mg_doc1", "mg_pat1")
    sid = add_session(pid, aid)
    other = login("mg_doc2", make_doctor("mg_doc2"))
    assert client.delete(f"/api/assignments/{aid}", headers=other).status_code == 404     # not their patient
    assert client.delete(f"/api/assignments/{aid}", headers=pat).status_code == 403       # patients cannot
    assert client.delete(f"/api/assignments/{aid}", headers=doc).status_code == 200
    assert client.get("/api/my/assignments", headers=pat).json() == []
    s = SessionLocal()
    x = s.get(ExSession, sid)
    assert x is not None and x.assignment_id is None                                     # the session is kept
    assert s.query(AuditLog).filter(AuditLog.action == "assignment_removed").count() >= 1
    s.close()


def test_patient_deletes_own_recent_session_only():
    doc, pat, _, pid, aid = setup_patient("mg_doc3", "mg_pat3")
    _, pat_b, _, pid_b, aid_b = setup_patient("mg_doc4", "mg_pat4")
    recent, old, others = add_session(pid, aid, 1), add_session(pid, aid, 30), add_session(pid_b, aid_b, 1)
    s = SessionLocal()
    s.add(RepLabel(session_id=recent, rep_n=1, label=1, doctor_id=s.get(Assignment, aid).doctor_id))
    s.commit()
    s.close()
    assert client.delete(f"/api/sessions/{others}", headers=pat).status_code == 404       # someone else's
    assert client.delete(f"/api/sessions/{old}", headers=pat).status_code == 403          # older than 24 h
    assert client.delete(f"/api/sessions/{recent}", headers=pat).status_code == 200
    assert not exists(recent) and exists(old) and exists(others)
    # the doctor may delete an older one; a doctor of another patient may not
    assert client.delete(f"/api/sessions/{others}", headers=doc).status_code == 404
    assert client.delete(f"/api/sessions/{old}", headers=doc).status_code == 200
    assert not exists(old)
    s = SessionLocal()
    kept = s.query(ExSession).filter(ExSession.id == recent).execution_options(include_deleted=True).one()
    assert kept.deleted_at is not None                      # hidden now, erased a year later (test_privacy.py)
    assert s.query(AuditLog).filter(AuditLog.action == "session_deleted").count() >= 2
    s.close()


def test_start_over_saves_nothing():
    _, pat, tok, pid, aid = setup_patient("mg_doc5", "mg_pat5")
    with client.websocket_connect("/ws/session") as ws:
        ws.send_text(json.dumps(dict(type="start", token=tok, assignment_id=aid, source="video")))
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_text(json.dumps(dict(type="discard")))
        e = json.loads(ws.receive_text())
    assert e["type"] == "summary" and e["discarded"] and e["session_id"] is None
    s = SessionLocal()
    assert s.query(ExSession).filter(ExSession.patient_id == pid).count() == 0
    s.close()
