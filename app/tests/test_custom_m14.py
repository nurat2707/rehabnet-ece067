r"""Milestone 14: correcting the stated count, switching form checks off, trunk side bends and twists, and
repetitions of another exercise not counted. Run: .venv\Scripts\python -m pytest app/tests -q"""
import glob
import json
import os
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.tests.test_api import activate_patient, client, login, make_doctor  # noqa: E402
from app.tests.test_custom import frames, needs_data  # noqa: E402

ARM = glob.glob(os.path.join(ROOT, "data", "mp_rehab24", "full_every3", "Ex*", "PM_115_c17.npz"))
ARM = ARM[0] if ARM else ""
KIM = os.path.join(ROOT, "data", "mp_kimore_rgb", "Expert__E_ID12__Es3.npz")


@pytest.fixture(scope="module")
def doc():
    pw = make_doctor("doc_m14")
    return login("doc_m14", pw)


def _new(doc, name, region="legs"):
    r = client.post("/api/custom_exercises", json=dict(name=name, instructions="x", region=region, sided=False, view="front"), headers=doc)
    assert r.status_code == 200, r.text
    return r.json()


@needs_data
def test_correct_the_stated_count(doc):
    cx = _new(doc, "Count test")
    r = client.post(f"/api/custom_exercises/{cx['id']}/recordings", headers=doc,
                    json=dict(kind="correct", n_reps=5, view="front", frames=frames("PM_022", 1, 8))).json()
    assert r["analysis"]["n_stated"] == 5 and any(g["code"] == "count" for g in r["analysis"]["gates"])
    c = client.post(f"/api/custom_exercises/{cx['id']}/recordings/{r['id']}/count", json=dict(n_reps=8), headers=doc)
    assert c.status_code == 200, c.text
    an = c.json()["analysis"]
    assert an["n_found"] == 8 and an["ok"]
    rec = client.get(f"/api/custom_exercises/{cx['id']}", headers=doc).json()["recordings"][0]
    assert rec["n_stated"] == 8 and rec["analysis"]["n_found"] == 8
    assert client.post(f"/api/custom_exercises/{cx['id']}/recordings/{r['id']}/count", json=dict(n_reps=0), headers=doc).status_code == 422
    # once published, the main recording stays as it is
    assert client.post(f"/api/custom_exercises/{cx['id']}/build", headers=doc).status_code == 200
    assert client.post(f"/api/custom_exercises/{cx['id']}/publish", headers=doc).status_code == 200
    assert client.post(f"/api/custom_exercises/{cx['id']}/recordings/{r['id']}/count", json=dict(n_reps=7), headers=doc).status_code == 400


@needs_data
def test_switch_form_checks_off(doc):
    from app.server.engine import custom_models, forget_custom
    cx = _new(doc, "Checks test")
    client.post(f"/api/custom_exercises/{cx['id']}/recordings", headers=doc,
                json=dict(kind="correct", n_reps=8, view="front", frames=frames("PM_022", 1, 8)))
    assert client.post(f"/api/custom_exercises/{cx['id']}/build", headers=doc).status_code == 200
    p = client.patch(f"/api/custom_exercises/{cx['id']}", json=dict(checks_off=["trunk", "still"]), headers=doc)
    assert p.status_code == 200 and p.json()["checks_off"] == ["still", "trunk"]
    forget_custom(cx["key"])
    q = custom_models(cx["key"])["quality"]
    assert set(q.off) == {"trunk", "still"}
    # a deep forward lean is no longer a mistake; with the check on it is
    lean = frames("PM_022", 9, 11, lean=25.0)
    from app.server.engine import LiveSession
    def flags(key):
        live = LiveSession(key, None, 50)
        for t, w in lean:
            live.add_frame(t, w)
        return [m["text"] for r in live.finish()["reps"] for m in r["feedback"]]
    assert not any("upright" in t for t in flags(cx["key"]))
    assert client.patch(f"/api/custom_exercises/{cx['id']}", json=dict(checks_off=[]), headers=doc).status_code == 200
    forget_custom(cx["key"])
    assert any("upright" in t for t in flags(cx["key"]))
    assert client.patch(f"/api/custom_exercises/{cx['id']}", json=dict(checks_off=["nonsense"]), headers=doc).status_code == 400
    every = ["range", "trunk", "still", "tempo", "symmetry", "path"]
    assert client.patch(f"/api/custom_exercises/{cx['id']}", json=dict(checks_off=every), headers=doc).status_code == 400


@needs_data
@pytest.mark.skipif(not os.path.exists(ARM), reason="REHAB24-6 data not available")
def test_another_exercise_is_not_counted(doc):
    """A squat exercise; the patient does another REHAB24-6 exercise instead (PM_115): its movements reach the squat
    counter, but after 3 unlike the squat they are taken back and the patient is told. Another person's squats
    (test_custom) are all still counted."""
    cx = _new(doc, "Squat for arms test")
    client.post(f"/api/custom_exercises/{cx['id']}/recordings", headers=doc,
                json=dict(kind="correct", n_reps=8, view="front", frames=frames("PM_022", 1, 8)))
    assert client.post(f"/api/custom_exercises/{cx['id']}/build", headers=doc).status_code == 200
    assert client.post(f"/api/custom_exercises/{cx['id']}/publish", headers=doc).status_code == 200
    r = client.post("/api/patients", json=dict(full_name="M14 Patient", username="m14pat"), headers=doc).json()
    a = client.post(f"/api/patients/{r['patient']['id']}/assignments", json=dict(exercise=cx["key"], sets=1, reps=10), headers=doc).json()
    _, tok = activate_patient("m14pat", r["temporary_password"])
    z = np.load(ARM)
    ev = []
    with client.websocket_connect("/ws/session") as ws:
        ws.send_text(json.dumps(dict(type="start", token=tok, assignment_id=a["id"], source="video")))
        assert json.loads(ws.receive_text())["type"] == "ready"
        for f, w in zip(z["frame"], z["world"].astype(float)):
            if np.isfinite(w).all():
                ws.send_text(json.dumps(dict(type="frame", t=float(f) * 1000 / 30, w=np.round(w, 4).tolist(), view="front")))
        ws.send_text(json.dumps(dict(type="end")))
        while (e := json.loads(ws.receive_text()))["type"] != "summary":
            ev.append(e)
    taken = [x for x in ev if x["type"] == "not_this_exercise"]
    counted = [x for x in ev if x["type"] == "rep_counted"]
    assert len(counted) >= 3 and taken and taken[0]["name"] == "Squat for arms test"
    assert len(taken[0]["removed"]) >= 3 and all(t["count"] >= 0 for t in taken)
    assert e["reps"] < len(counted) and e.get("not_counted", 0) == len(counted) - e["reps"]


def test_trunk_rotation_signal_mirrors():
    from rehabnet.core.geometry import M9_WIDTH, SIGNAL_NAMES, extra_signals, mirror_signals, pad_signals
    i = SIGNAL_NAMES.index("trunk_rot")
    assert i == len(SIGNAL_NAMES) - 1 and M9_WIDTH == len(SIGNAL_NAMES) - 1
    rng = np.random.default_rng(1)
    w = rng.normal(size=(1, 33, 3)) * 0.05
    w[0, 23], w[0, 24], w[0, 11], w[0, 12], w[0, 0] = [0.1, 0, 0], [-0.1, 0, 0], [0.15, -0.5, 0.05], [-0.15, -0.5, -0.05], [0, -0.6, -0.1]
    rot = extra_signals(w)[0, -1]
    assert 10 < abs(rot) < 30                       # shoulders turned about 18 degrees against the hips
    S = rng.normal(size=(3, len(SIGNAL_NAMES)))
    assert np.allclose(mirror_signals(mirror_signals(S)), S) and np.allclose(mirror_signals(S)[:, i], -S[:, i])
    old = S[:, :M9_WIDTH]
    assert pad_signals(old).shape == S.shape and np.isnan(pad_signals(old)[:, i]).all()


@pytest.mark.skipif(not os.path.exists(KIM), reason="KIMORE poses not extracted (scripts/m14_kimore_sample.py)")
def test_trunk_rotation_is_counted_on_the_twist(doc):
    z = np.load(KIM)
    fr = [[float(t), np.round(w, 4).tolist(), np.round(v, 2).tolist()] if np.isfinite(w).all() else [float(t), None, None]
          for t, w, v in zip(z["t"], z["world"], z["vis"])]
    cx = _new(doc, "Trunk rotation test", region="trunk")
    r = client.post(f"/api/custom_exercises/{cx['id']}/recordings", headers=doc,
                    json=dict(kind="correct", n_reps=7, view="front", frames=fr))
    assert r.status_code == 200, r.text
    an = r.json()["analysis"]
    assert "trunk_rot" in an["main"] and an["n_found"] == 7
