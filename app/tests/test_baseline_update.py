r"""Baseline update suggestion (Milestone 12). Run: .venv\Scripts\python -m pytest app/tests -q

A REHAB24-6 squat recording with every repetition scaled to half its range is the supervised baseline session of a
patient with a limited range; the same recording at full range stands in for later sessions after they improved.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.tests.test_api import activate_patient, client, login, make_doctor  # noqa: E402  (sets up the test env first)
from app.server import security as sec  # noqa: E402
from app.server.db import AuditLog, Baseline, RepLabel, SessionLocal  # noqa: E402
from app.tests.test_baseline import BASELINE_PART, LATER_PART, frames, needs_data  # noqa: E402


def test_update_due_rule():
    from app.server.baseline import update_due
    assert not update_due(40.0, [60.0, 61.0])                      # too few sessions
    assert update_due(40.0, [60.0, 61.0, 58.0])
    assert not update_due(40.0, [60.0, 45.0, 61.0])                # one session not clearly beyond
    assert not update_due(40.0, [47.0, 47.5, 47.9])                # +7.9 deg: below the 8 deg minimum
    assert not update_due(100.0, [125.0, 128.0, 129.0])            # +29 %: below the 30 % margin
    assert update_due(100.0, [131.0, 135.0, 140.0])
    assert not update_due(60.0, [30.0, 31.0, 29.0])                # a smaller range is never adopted automatically
    assert update_due(40.0, [41.0, 60.0, 61.0, 58.0])              # only the last three decide
    assert not update_due(None, [60.0, 61.0, 58.0])


def test_pooled_baseline_leaves_out_marked_and_half_reps():
    import numpy as np
    from app.server.baseline import baseline_from_sessions
    from rehabnet.core.angles import ANGLE_NAMES
    from rehabnet.core.geometry import SIGNAL_NAMES
    k = [ANGLE_NAMES.index("l_knee"), ANGLE_NAMES.index("r_knee")]

    def rep(n, depth):
        a = np.full((n, len(SIGNAL_NAMES)), 170.0)
        a[:, k] = (170 - depth * np.sin(np.linspace(0, np.pi, n)))[:, None]
        return a.tolist()

    def data(depths, half=()):
        return dict(reps=[dict(n=i + 1, score=85.0, feedback=[dict(code="half_rep")] if i + 1 in half else [])
                          for i in range(len(depths))], segments=[rep(30, d) for d in depths], signal_names=SIGNAL_NAMES)
    out = baseline_from_sessions([(11, data([60, 62, 61, 63], half={3})), (12, data([63, 59, 60, 62]))], "squat", None,
                                 drop={(12, 2)})
    assert out is not None and len(out["reps"]) == 6
    assert sorted(map(tuple, out["rep_numbers"])) == [(11, 1), (11, 2), (11, 4), (12, 1), (12, 3), (12, 4)]
    assert baseline_from_sessions([(11, data([60, 62]))], "squat", None) is None    # fewer than MIN_REPS


@needs_data
def test_update_suggested_dismissed_and_accepted():
    make_doctor("doc_bu")
    doc = login("doc_bu", "doctor-pass-123")
    r = client.post("/api/patients", json=dict(full_name="Improving Patient", username="bupat"), headers=doc).json()
    pid, pw = r["patient"]["id"], r["temporary_password"]
    aid = client.post(f"/api/patients/{pid}/assignments", json=dict(exercise="squat", sets=1, reps=12), headers=doc).json()["id"]
    _, tok = activate_patient("bupat", pw)
    client.cookies.clear()

    def run(r, part):
        with client.websocket_connect("/ws/session") as ws:
            ws.send_text(json.dumps(dict(type="start", token=tok, assignment_id=aid, source="video")))
            json.loads(ws.receive_text())
            for t, w in frames(r, part=part):
                ws.send_text(json.dumps(dict(type="frame", t=t, w=w, view="front")))
            ws.send_text(json.dumps(dict(type="end")))
            while (e := json.loads(ws.receive_text()))["type"] != "summary":
                pass
        return e["session_id"]

    def baseline():
        return client.get(f"/api/patients/{pid}", headers=doc).json()["baselines"][0]

    sid = run(0.5, BASELINE_PART)
    assert client.post(f"/api/patients/{pid}/baseline/{sid}", headers=doc).status_code == 200
    b0 = baseline()
    assert b0["update"] is None
    run(0.5, LATER_PART)                                   # same range as the baseline: nothing to suggest
    run(1.0, LATER_PART)
    run(1.0, LATER_PART)
    assert baseline()["update"] is None                    # only two sessions beyond the baseline so far
    s3 = run(1.0, LATER_PART)
    up = baseline()["update"]
    assert up is not None and up["sessions"][-1] == s3 and len(up["sessions"]) == 3
    assert up["gain"] >= 8 and up["recent_rom"] > b0["count_rom"]
    att = client.get("/api/overview", headers=doc).json()["attention"]
    assert any(a["id"] == pid and a.get("tab") == "bl" and "update the baseline" in a["reason"] for a in att)
    # another doctor cannot see or act on it; a patient cannot either
    other = login("doc_bu2", make_doctor("doc_bu2"))
    assert client.post(f"/api/patients/{pid}/baselines/{b0['id']}/update", headers=other).status_code == 404
    assert client.post(f"/api/patients/{pid}/baselines/{b0['id']}/update", headers={"Authorization": "Bearer " + tok}).status_code == 403
    # not now: hidden until three newer sessions are again clearly beyond the baseline
    assert client.post(f"/api/patients/{pid}/baselines/{b0['id']}/dismiss", headers=doc).status_code == 200
    assert baseline()["update"] is None
    assert client.post(f"/api/patients/{pid}/baselines/{b0['id']}/update", headers=doc).status_code == 409
    news = [run(1.0, LATER_PART) for _ in range(3)]
    up = baseline()["update"]
    assert up is not None and up["sessions"] == news
    # the doctor marked one repetition incorrect: it is left out of the new baseline
    s = SessionLocal()
    s.add(RepLabel(session_id=news[0], rep_n=2, label=0, doctor_id=1))
    s.commit()
    s.close()
    pv = client.get(f"/api/patients/{pid}/baselines/{b0['id']}/update", headers=doc).json()   # shown before accepting
    assert pv["sessions"] == news and pv["old_count_rom"] == b0["count_rom"] and pv["reps"] >= 5
    ok = client.post(f"/api/patients/{pid}/baselines/{b0['id']}/update", headers=doc)
    assert ok.status_code == 200, ok.text
    b1 = baseline()
    assert b1["count_rom"] == pv["count_rom"] and b1["reps"] == pv["reps"]     # exactly what the preview showed
    assert b1["count_rom"] >= b0["count_rom"] + 8
    assert b1["updated_from"]["count_rom"] == b0["count_rom"] and b1["session_ids"] == news and b1["session_id"] == news[-1]
    assert b1["update"] is None                            # the sessions it was built from do not count again
    s = SessionLocal()
    data = sec.decrypt_json(s.get(Baseline, b1["id"]).data_enc)
    assert [news[0], 2] not in data["rep_numbers"] and all(x[0] in news for x in data["rep_numbers"])
    assert {x[0] for x in data["rep_numbers"]} == set(news)              # every session contributes
    assert s.query(Baseline).filter(Baseline.patient_id == pid).count() == 1
    assert s.query(AuditLog).filter(AuditLog.action == "baseline_updated").count() >= 1
    s.close()
    run(1.0, LATER_PART)                                   # later sessions are now judged against the new baseline
    assert baseline()["update"] is None
