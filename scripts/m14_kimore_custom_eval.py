"""Milestone 14: KIMORE RGB videos as doctor-created exercises (no training on KIMORE).

Six correct KIMORE videos (experts with the top clinical score) are uploaded exactly as a doctor's recording made
from a video file: the API analyses them, the exercise is built (self-check: the doctor's own recording replayed
through the live engine), published and prescribed. Then another expert's video of the same exercise is played
into a patient's live session over the WebSocket, and every patient video is also replayed through every new
exercise (wrong exercises should count little). Rep counts were read by hand from the movement plots (KIMORE does
not annotate repetitions); a lateral tilt counts each tilt (5 to each side = 10). Poses: scripts/m14_kimore_sample.py. Throw-away database (the tests' one).
Run: .venv\\Scripts\\python scripts\\m14_kimore_custom_eval.py results\\m14"""
import json, os, sys
import numpy as np, pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app.tests.test_api import activate_patient, client, login, make_doctor  # noqa: E402  (throw-away database)
from scripts.m14_kimore_sample import DOCTOR, PATIENT, npz  # noqa: E402

NAME = {"Es1": "Lifting of the arms", "Es2": "Lateral tilt of the trunk", "Es3": "Trunk rotation",
        "Es4": "Pelvis rotation", "Es5": "Squat"}
REGION = {"Es1": "arms", "Es2": "trunk", "Es3": "trunk", "Es4": "trunk", "Es5": "legs"}
TRUE = {("Es1", "E_ID11"): 6, ("Es1", "E_ID12"): 5, ("Es2", "E_ID12"): 10, ("Es3", "E_ID12"): 7, ("Es4", "E_ID1"): 10,
        ("Es5", "E_ID1"): 6, ("Es1", "E_ID7"): 6, ("Es2", "E_ID7"): 10, ("Es3", "E_ID9"): 5, ("Es4", "E_ID2"): 11,
        ("Es5", "E_ID5"): 6}
UNSURE = {("Es3", "E_ID9"), ("Es4", "E_ID1"), ("Es4", "E_ID2")}        # hard to count from the plots (+-1)


def frames(es, sid):
    z = np.load(npz(es, sid))
    out = []
    for t, w, v in zip(z["t"], z["world"], z["vis"]):
        ok = np.isfinite(w).all()
        out.append([float(t), np.round(w, 4).tolist() if ok else None, np.round(v, 2).tolist() if ok else None])
    return out


def live(key, fr):
    from app.server.engine import LiveSession
    s = LiveSession(key, None, 100)
    ev = [e for t, w, v in fr for e in s.add_frame(t, w, v)]
    res = s.finish()
    sc = [r["score"] for r in res["reps"]]
    return dict(counted=len(res["reps"]), mean_score=round(float(np.mean(sc)), 1) if sc else None,
                paused=sum(e["type"] == "not_visible" for e in ev))


def main(out):
    os.makedirs(out, exist_ok=True)
    pw = make_doctor("kimore_doc")
    doc = login("kimore_doc", pw)
    r = client.post("/api/patients", json=dict(full_name="KIMORE Patient", username="kimore_pat"), headers=doc).json()
    pid = r["patient"]["id"]
    pat, tok = activate_patient("kimore_pat", r["temporary_password"])
    rows, built = [], {}
    # the squat once more with the doctor's switch: upper-body posture and "joints kept still" may differ
    VARIANTS = {("Es5", "E_ID1 (posture free)"): ["trunk", "still"]}
    for es, sid in DOCTOR + list(VARIANTS):
        off = VARIANTS.get((es, sid), [])
        sid0 = sid.split(" ")[0]
        nm = f"{NAME[es]} ({sid})"
        cx = client.post("/api/custom_exercises", headers=doc, json=dict(name=nm, instructions=NAME[es], region=REGION[es],
                                                                         sided=False, view="front")).json()
        if off:
            client.patch(f"/api/custom_exercises/{cx['id']}", json=dict(checks_off=off), headers=doc)
        rec = client.post(f"/api/custom_exercises/{cx['id']}/recordings", headers=doc,
                          json=dict(kind="correct", n_reps=TRUE[(es, sid0)], view="front", frames=frames(es, sid0)))
        row = dict(exercise=es, doctor=sid, stated=TRUE[(es, sid0)], upload=rec.status_code)
        if rec.status_code != 200:
            row["error"] = rec.json().get("detail")
            rows.append(row)
            continue
        an = rec.json()["analysis"]
        row.update(found=an["n_found"], usable=an["ok"], counted_on=" + ".join(an["main_text"]),
                   warnings="; ".join(g["text"] for g in an["gates"] if not g["ok"]))
        b = client.post(f"/api/custom_exercises/{cx['id']}/build", headers=doc)
        if b.status_code == 200:
            rep = b.json()["report"]
            row.update(self_check_counted=rep["counted"], self_check_ok=rep["count_ok"], own_good=rep["own_good"],
                       own_mean=rep["own_mean_score"], moving=", ".join(rep["joints"]["moving"]),
                       still=", ".join(rep["joints"]["still"]))
            pub = client.post(f"/api/custom_exercises/{cx['id']}/publish", headers=doc)
            row["published"] = pub.status_code == 200
            if pub.status_code != 200:
                row["publish_error"] = pub.json().get("detail")
            built[(es, sid)] = cx["key"]
        else:
            row["build_error"] = b.json().get("detail")
        rows.append(row)
    R = pd.DataFrame(rows)
    R.to_csv(os.path.join(out, "kimore_doctor_recordings.csv"), index=False)
    print(R.drop(columns=[c for c in ("moving", "still") if c in R]).to_string(index=False))

    # a patient session over the WebSocket, as the app runs it: another expert, same exercise
    ws_rows = []
    for (es, sid), key in built.items():
        if not R[(R.exercise == es) & (R.doctor == sid)].published.iloc[0]:
            continue                       # not published (its self-check failed): cannot be prescribed
        for pes, psid in PATIENT:
            if pes != es:
                continue
            a = client.post(f"/api/patients/{pid}/assignments", json=dict(exercise=key, sets=1, reps=10), headers=doc).json()
            ev = []
            with client.websocket_connect("/ws/session") as ws:
                ws.send_text(json.dumps(dict(type="start", token=tok, assignment_id=a["id"], source="video")))
                assert json.loads(ws.receive_text())["type"] == "ready"
                for t, w, v in frames(pes, psid):
                    ws.send_text(json.dumps(dict(type="frame", t=t, w=w, v=v, view="front")))
                ws.send_text(json.dumps(dict(type="end")))
                while (e := json.loads(ws.receive_text()))["type"] != "summary":
                    ev.append(e)
            sc = [x for x in ev if x["type"] == "rep_scored"]
            fb = pd.Series([f["text"] for x in sc for f in x["feedback"]]).value_counts()
            ws_rows.append(dict(exercise=es, doctor=sid, patient=psid, true=TRUE[(pes, psid)], unsure=(pes, psid) in UNSURE,
                                counted=sum(x["type"] == "rep_counted" for x in ev), mean_score=round(np.mean([x["score"] for x in sc]), 1) if sc else None,
                                good=sum(x["score"] >= 60 for x in sc), top_feedback=" | ".join(f"{k} ({v})" for k, v in fb.head(3).items())))
    W = pd.DataFrame(ws_rows)
    W.to_csv(os.path.join(out, "kimore_patient_sessions.csv"), index=False)
    print(W.to_string(index=False))

    # every patient video through every new exercise (same live engine): wrong exercises should count little
    M = []
    for (es, sid), key in built.items():
        for pes, psid in PATIENT:
            M.append(dict(exercise=f"{es} ({sid})", patient_video=f"{pes} {psid}", same=pes == es, **live(key, frames(pes, psid))))
    M = pd.DataFrame(M)
    M.to_csv(os.path.join(out, "kimore_cross_exercise.csv"), index=False)
    print(M.pivot(index="exercise", columns="patient_video", values="counted").to_string())
    print(M.pivot(index="exercise", columns="patient_video", values="mean_score").to_string())


if __name__ == "__main__":
    main(sys.argv[1])
