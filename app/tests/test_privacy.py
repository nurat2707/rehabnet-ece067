r"""Data protection (docs/DATA_PROTECTION.md): encryption, access log, consent, adults only, My data, retention, administrator.
Run: .venv\Scripts\python -m pytest app/tests/test_privacy.py -q
"""
import datetime as dt
import json
import os
import re
import sqlite3
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.tests.test_api import TMP, activate_patient, client, give_consent, login, make_doctor  # noqa: E402
from app.tests.test_manage import add_session  # noqa: E402
from app.tests.test_visibility import frames, needs_data  # noqa: E402
from app.server import privacy, security as sec  # noqa: E402
from app.server.db import (Assignment, AuditLog, Baseline, ConsentEvent, DataRequest, RepLabel, SessionLocal, User,  # noqa: E402
                           encrypted_columns, now)
from app.server.db import Session as ExSession  # noqa: E402
from app.server.privacy_notice import NOTICE_VERSION, NOTICES  # noqa: E402

PY = sys.executable
YEAR = now().year


def make_admin(username="pv_admin"):
    s = SessionLocal()
    if not s.query(User).filter(User.username == username).first():
        s.add(User(role="admin", username=username, full_name="Admin Person", pw_hash=sec.hash_password("admin-pass-12345")))
        s.commit()
    s.close()
    return login(username, "admin-pass-12345")


def make_patient(doc, username, consent=True, **kw):
    r = client.post("/api/patients", json=dict(dict(full_name="Priv " + username, username=username, condition="Knee pain secret"), **kw),
                    headers=doc)
    assert r.status_code == 200, r.text
    h, tok = activate_patient(username, r.json()["temporary_password"], consent=consent)
    client.cookies.clear()
    return r.json()["patient"]["id"], h, tok


@pytest.fixture(scope="module")
def doc():
    return login("pv_doc", make_doctor("pv_doc"))


def last_audit(action):
    s = SessionLocal()
    try:
        return s.query(AuditLog).filter(AuditLog.action == action).order_by(AuditLog.id.desc()).first()
    finally:
        s.close()


# ---------------------------------------------------------------- 3: encryption
def test_no_health_data_readable_in_the_database(doc):
    pid, h, _ = make_patient(doc, "pv_enc", full_name="Zebulon Quartzman", condition="Rare elbow thing", birth_year=1971)
    client.post(f"/api/patients/{pid}/assignments", json=dict(exercise="squat", notes="Private note zq"), headers=doc)
    add_session(pid, None)
    con = sqlite3.connect(os.path.join(TMP, "t.db"))
    for table, col in encrypted_columns():
        for (v,) in con.execute(f"select {col} from {table} where {col} is not null"):
            assert str(v).startswith("gAAAAA"), (table, col, v)
    con.close()
    raw = open(os.path.join(TMP, "t.db"), "rb").read()
    assert not any(w in raw for w in (b"Zebulon", b"Rare elbow", b"Private note zq"))
    p = client.get(f"/api/patients/{pid}", headers=doc).json()                  # and the app still reads all of it
    assert p["patient"]["full_name"] == "Zebulon Quartzman" and p["patient"]["birth_year"] == 1971 and p["assignments"][0]["notes"] == "Private note zq"
    assert p["sessions"][0]["mean_score"] == 80.0


def test_patients_sorted_by_name(doc):
    d = login("pv_sort", make_doctor("pv_sort"))
    for i, n in enumerate(("beta Two", "Alpha One", "Gamma Three")):
        client.post("/api/patients", json=dict(full_name=n, username=f"pv_sort{i}"), headers=d)
    assert [p["full_name"] for p in client.get("/api/patients", headers=d).json()] == ["Alpha One", "beta Two", "Gamma Three"]


def test_old_readable_database_is_encrypted_once_with_a_backup(tmp_path):
    """A database written by the previous version: same values afterwards, a backup, and a second start changes nothing."""
    code = r'''
import sqlite3, sys, os
from app.server import db as D, security as sec
path = D.engine.url.database
D.Base.metadata.create_all(D.engine)
con = sqlite3.connect(path)
for t, cols in dict(users=["consent_version", "consent_at", "consent_withdrawn", "nominee", "closed_at", "erase_on", "erased_at"],
                    sessions=["deleted_at"]).items():
    for c in cols: con.execute(f"alter table {t} drop column {c}")
con.execute("drop index ix_audit_patient_id"); con.execute("alter table audit drop column patient_id")
con.execute("insert into users(id,role,username,full_name,pw_hash,must_change_pw,mfa_enabled,failed_logins,created,totp_secret,condition,birth_year,mfa_failed,totp_last_step) values (1,'patient','old1','Old Name','x',0,0,0,'2026-01-01 00:00:00','ABCDEF','Old condition',1960,0,0)")
con.execute("insert into sessions(id,patient_id,exercise,started,ended,target_reps,reps,mean_score,weakest,source) values (5,1,'squat','2026-01-01 00:00:00','2026-01-01 00:01:00',8,8,77.5,'rom','camera')")
con.execute("insert into audit(at,user_id,action,detail) values ('2026-01-01 00:00:00',9,'session_viewed','5'),('2026-01-01 00:00:00',9,'report_pdf','old1'),('2026-01-01 00:00:00',9,'login','')")
con.commit(); con.close()
D.init_db()
s = D.SessionLocal(); u = s.get(D.User, 1); x = s.get(D.Session, 5)
assert (u.full_name, u.condition, u.birth_year, u.totp_secret) == ("Old Name", "Old condition", 1960, "ABCDEF")
assert (x.mean_score, x.weakest) == (77.5, "rom")
assert [a.patient_id for a in s.query(D.AuditLog).order_by(D.AuditLog.id)] == [1, 1, None]
s.close()
get = lambda: sqlite3.connect(path).execute("select full_name, birth_year from users").fetchall()
one = get(); assert one[0][0].startswith("gAAAAA") and b"Old condition" not in open(path, "rb").read()
D.init_db(); assert get() == one
b = os.listdir(os.path.join(os.path.dirname(path), "backups")); assert len(b) == 1
assert b"Old Name" not in open(os.path.join(os.path.dirname(path), "backups", b[0]), "rb").read()
print("ok")
'''
    env = dict(os.environ, REHABNET_DATA_DIR=str(tmp_path), REHABNET_DB_URL="sqlite:///" + str(tmp_path / "o.db").replace("\\", "/"))
    r = subprocess.run([PY, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stderr


def test_rotate_key_covers_every_encrypted_value(tmp_path):
    from cryptography.fernet import Fernet
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    env = dict(os.environ, REHABNET_DATA_DIR=str(tmp_path), REHABNET_DB_URL="sqlite:///" + str(tmp_path / "r.db").replace("\\", "/"),
               REHABNET_JWT_SECRET="x" * 48)
    make = ("from app.server import db as D, security as sec\nD.init_db(); s=D.SessionLocal()\n"
            "s.add(D.User(id=1,role='patient',username='r1',full_name='Rot Name',pw_hash='x',birth_year=1950)); s.commit()\n"
            "s.add(D.Session(patient_id=1,exercise='squat',mean_score=61.5,data_enc=sec.encrypt_json({'a':1}),deleted_at=D.now())); s.commit()")
    read = ("from app.server import db as D, security as sec\ns=D.SessionLocal(); u=s.get(D.User,1)\n"
            "x=s.query(D.Session).execution_options(include_deleted=True).one()\nprint(u.full_name,u.birth_year,x.mean_score,sec.decrypt_json(x.data_enc))")

    def run(args, key):
        return subprocess.run([PY, *args], cwd=ROOT, env=dict(env, REHABNET_DATA_KEY=key), capture_output=True, text=True)
    r = run(["-c", make], old)
    assert r.returncode == 0, r.stderr
    r = run(["-P", "tools/rotate_key.py"], f"{new},{old}")
    assert r.returncode == 0, r.stderr
    r = run(["-c", read], new)                                                 # the old key is gone
    assert r.stdout.strip() == "Rot Name 1950 61.5 {'a': 1}", r.stderr


# ---------------------------------------------------------------- 4: every view is logged
def test_every_view_of_a_patient_is_logged_with_address_and_device(doc):
    pid, h, _ = make_patient(doc, "pv_log")
    sid = add_session(pid, None)
    ua = dict(doc, **{"User-Agent": "viewer-agent"})
    for url, action in ((f"/api/patients/{pid}", "patient_viewed"), (f"/api/patients/{pid}/progress", "progress_viewed"),
                        (f"/api/sessions/{sid}", "session_viewed"), (f"/api/patients/{pid}/report.pdf", "report_pdf")):
        assert client.get(url, headers=ua).status_code == 200
        a = last_audit(action)
        assert (a.patient_id, a.ip, a.user_agent) == (pid, "testclient", "viewer-agent"), action
    for url, action in (("/api/patients", "patient_list_viewed"), ("/api/overview", "overview_viewed")):
        assert client.get(url, headers=ua).status_code == 200
        assert f",{pid}," in last_audit(action).detail
    seen = client.get("/api/me/data", headers=h).json()["access"]
    assert {"Opened your record", "Opened a session", "Downloaded your report"} <= {a["what"] for a in seen}
    assert all(a["who"] == "Dr pv_doc" for a in seen)


# ---------------------------------------------------------------- 1 + 6: consent, adults only
def test_notice_is_complete_in_every_language():
    en = NOTICES["en"]
    n = client.get("/api/privacy_notice").json()                               # public
    assert n["version"] == NOTICE_VERSION and set(n["languages"]) == set(NOTICES) >= {"en", "hi", "ta"}
    for k, v in n["languages"].items():
        assert set(v) == set(en), k
        assert [len(x["items"]) for x in v["sections"]] == [len(x["items"]) for x in en["sections"]], k
        assert "{contact}" not in json.dumps(v)


def test_nothing_works_before_consent(doc):
    pid, h, tok = make_patient(doc, "pv_con", consent=False)
    for url in ("/api/my/assignments", "/api/my/sessions", f"/api/patients/{pid}/progress", f"/api/patients/{pid}/report.pdf"):
        r = client.get(url, headers=h)
        assert r.status_code == 403 and r.json()["detail"]["code"] == "consent_required", url
    with client.websocket_connect("/ws/session") as ws:
        ws.send_text(json.dumps(dict(type="start", token=tok, exercise="squat")))
        assert json.loads(ws.receive_text())["type"] == "error"
    assert client.get("/api/me/data", headers=h).status_code == 200            # their rights work without consent
    v = dict(version=NOTICE_VERSION, language="ta", agree=True, adult=True, birth_year=1990)
    for bad, code in ((dict(agree=False), 400), (dict(adult=False), 400), (dict(birth_year=None), 400), (dict(birth_year=YEAR - 17), 400),
                      (dict(birth_year=1800), 400), (dict(version="0.1"), 409), (dict(language="xx"), 400)):
        assert client.post("/api/me/consent", json=dict(v, **bad), headers=h).status_code == code, bad
    assert client.get("/api/my/assignments", headers=h).status_code == 403
    u = client.post("/api/me/consent", json=v, headers=h).json()
    assert u["consent"] == "given" and u["birth_year"] == 1990 and u["requirement"] is None
    assert client.get("/api/my/assignments", headers=h).status_code == 200
    s = SessionLocal()
    e = s.query(ConsentEvent).filter(ConsentEvent.user_id == pid).one()
    assert (e.action, e.version, e.language, e.ip) == ("given", NOTICE_VERSION, "ta", "testclient")
    s.close()


def test_new_notice_version_asks_again(doc):
    pid, h, _ = make_patient(doc, "pv_ver")
    s = SessionLocal()
    s.get(User, pid).consent_version = "0.9"
    s.commit(); s.close()
    assert client.get("/api/my/assignments", headers=h).status_code == 403
    assert client.get("/api/me", headers=h).json()["consent"] == "needed"
    assert client.get(f"/api/patients/{pid}", headers=doc).status_code == 200  # the doctor's work goes on meanwhile
    give_consent(h)
    assert client.get("/api/my/assignments", headers=h).status_code == 200


def test_minors_cannot_be_registered(doc):
    for y, ok in ((YEAR - 17, False), (YEAR, False), (1890, False), (YEAR + 1, False), (YEAR - 18, True)):
        r = client.post("/api/patients", json=dict(full_name="Young", username=f"pv_age{y}", birth_year=y), headers=doc)
        assert (r.status_code == 200) == ok, (y, r.text)


def test_withdrawing_consent_closes_the_record_until_given_again(doc):
    pid, h, tok = make_patient(doc, "pv_wd")
    aid = client.post(f"/api/patients/{pid}/assignments", json=dict(exercise="squat"), headers=doc).json()["id"]
    sid = add_session(pid, aid)
    assert client.post("/api/me/consent/withdraw", headers=h).json()["consent"] == "withdrawn"
    assert client.post("/api/me/consent/withdraw", headers=h).status_code == 409
    for r in (client.get(f"/api/patients/{pid}", headers=doc), client.get(f"/api/sessions/{sid}", headers=doc),
              client.get(f"/api/patients/{pid}/progress", headers=doc), client.get(f"/api/patients/{pid}/report.pdf", headers=doc),
              client.delete(f"/api/sessions/{sid}", headers=doc), client.delete(f"/api/assignments/{aid}", headers=doc),
              client.post(f"/api/patients/{pid}/assignments", json=dict(exercise="squat"), headers=doc),
              client.post(f"/api/patients/{pid}/baseline/{sid}", json=dict(reps=[1]), headers=doc),
              client.get(f"/api/patients/{pid}/baseline/{sid}/suggest", headers=doc)):
        assert r.status_code == 403 and r.json()["detail"]["code"] == "consent_withdrawn", (r.request.url, r.status_code)
    row = [p for p in client.get("/api/patients", headers=doc).json() if p["id"] == pid][0]
    assert row["consent"] == "withdrawn" and row["condition"] is None and row["sessions"] == 0
    assert "Knee pain" not in client.get("/api/patients", headers=doc).text.split('"pv_wd"')[1][:300]
    assert "Priv pv_wd" not in client.get("/api/overview", headers=doc).text
    assert client.get("/api/my/sessions", headers=h).status_code == 403
    assert client.get("/api/me/data/export", headers=h).status_code == 200
    assert client.get("/api/me/data", headers=h).json()["consent"]["erase_on"]
    give_consent(h)
    assert client.get(f"/api/sessions/{sid}", headers=doc).status_code == 200  # nothing was lost
    s = SessionLocal()
    assert s.get(User, pid).erase_on is None
    s.close()


@needs_data
@pytest.mark.parametrize("withdraw", [False, True])
def test_withdrawing_during_a_live_session_saves_nothing(doc, withdraw):
    pid, h, tok = make_patient(doc, f"pv_live{int(withdraw)}")
    aid = client.post(f"/api/patients/{pid}/assignments", json=dict(exercise="squat", sets=1, reps=8), headers=doc).json()["id"]
    with client.websocket_connect("/ws/session") as ws:
        ws.send_text(json.dumps(dict(type="start", token=tok, assignment_id=aid, source="video")))
        assert json.loads(ws.receive_text())["type"] == "ready"
        for t, w, v in frames():
            ws.send_text(json.dumps(dict(type="frame", t=t, w=w, v=v, view="front")))
        while json.loads(ws.receive_text())["type"] != "rep_counted":
            pass
        if withdraw:
            assert client.post("/api/me/consent/withdraw", headers=h).status_code == 200
        ws.send_text(json.dumps(dict(type="end")))
        while json.loads(ws.receive_text())["type"] != "summary":
            pass
    s = SessionLocal()
    assert s.query(ExSession).filter(ExSession.patient_id == pid).execution_options(include_deleted=True).count() == int(not withdraw)
    s.close()


# ---------------------------------------------------------------- 2: My data
def test_export_holds_everything_and_only_ones_own(doc):
    pid, h, _ = make_patient(doc, "pv_exp")
    pid2, _, _ = make_patient(doc, "pv_exp2", full_name="Somebody Else")
    client.post(f"/api/patients/{pid}/assignments", json=dict(exercise="squat", notes="slowly"), headers=doc)
    sid, gone = add_session(pid, None), add_session(pid, None)
    s = SessionLocal()
    s.get(ExSession, sid).data_enc = sec.encrypt_json(dict(reps=[dict(score=float("nan"))]))
    s.commit(); s.close()
    client.delete(f"/api/sessions/{gone}", headers=h)
    client.put("/api/me/nominee", json=dict(name="Next Kin", relationship="Sister", contact="98765 43210"), headers=h)
    r = client.get("/api/me/data/export", headers=h)
    assert "attachment" in r.headers["content-disposition"]
    assert "NaN" not in r.text
    d = json.loads(r.text)
    assert d["profile"]["condition"] == "Knee pain secret" and d["nominee"]["name"] == "Next Kin"
    assert d["prescriptions"][0]["notes"] == "slowly" and len(d["sessions"]) == 2 and sum(x["deleted"] is not None for x in d["sessions"]) == 1
    assert d["consent"][0]["action"] == "given" and "Somebody Else" not in r.text and "pw_hash" not in r.text
    assert client.get("/api/me/data/export", headers=doc).status_code == 403


def test_nominee(doc):
    _, h, _ = make_patient(doc, "pv_nom")
    assert client.put("/api/me/nominee", json=dict(name="   ", relationship="xx", contact="     "), headers=h).status_code == 400
    assert client.put("/api/me/nominee", json=dict(name="Kin", relationship="Son", contact="kin@example.org"), headers=h).status_code == 200
    assert client.get("/api/me/data", headers=h).json()["nominee"]["relationship"] == "Son"
    assert client.delete("/api/me/nominee", headers=h).status_code == 200
    assert client.get("/api/me/data", headers=h).json()["nominee"] is None


def test_correction_request_is_applied_only_when_accepted(doc):
    admin = make_admin()
    pid, h, _ = make_patient(doc, "pv_cor", birth_year=1980)
    post = lambda **kw: client.post("/api/me/requests", json=dict(kind="correction", **kw), headers=h)
    assert post(full_name="Priv pv_cor").status_code == 400                    # nothing changed
    assert post(birth_year=YEAR - 10).status_code == 400
    r = post(full_name="New Name", condition="", birth_year=1980, message="Married").json()
    assert [c["field"] for c in r["changes"]] == ["full_name", "condition"]
    assert post(full_name="Other Name").status_code == 409                     # one at a time
    assert client.get("/api/me", headers=h).json()["full_name"] == "Priv pv_cor"
    assert client.get("/api/me/notices", headers=admin).json()["open_requests"] >= 1
    assert client.post(f"/api/admin/requests/{r['id']}/answer", json=dict(accept=False), headers=admin).status_code == 400   # say why
    assert client.post(f"/api/admin/requests/{r['id']}/answer", json=dict(accept=True), headers=admin).status_code == 200
    assert client.post(f"/api/admin/requests/{r['id']}/answer", json=dict(accept=True), headers=admin).status_code == 409
    me = client.get("/api/me", headers=h).json()
    assert me["full_name"] == "New Name" and me["condition"] is None
    assert client.get("/api/me/notices", headers=h).json()["replies"] == 1
    assert client.get("/api/me/data", headers=h).json()["requests"][0]["new"] is True
    assert client.get("/api/me/notices", headers=h).json()["replies"] == 0     # read now
    r = post(full_name="Third Name").json()
    client.post(f"/api/admin/requests/{r['id']}/answer", json=dict(accept=False, response="Send us an ID first."), headers=admin)
    assert client.get("/api/me", headers=h).json()["full_name"] == "New Name"
    assert client.get("/api/me/data", headers=h).json()["requests"][0]["status"] == "refused"


def test_complaints_need_an_answer_and_can_be_cancelled(doc):
    admin = make_admin()
    _, h, _ = make_patient(doc, "pv_cmp")
    _, h2, _ = make_patient(doc, "pv_cmp2")
    assert client.post("/api/me/requests", json=dict(kind="complaint", message=" "), headers=h).status_code == 400
    assert client.post("/api/me/requests", json=dict(kind="nonsense"), headers=h).status_code == 400
    r = client.post("/api/me/requests", json=dict(kind="complaint", message="My doctor saw too much"), headers=h).json()
    due = dt.datetime.fromisoformat(r["due"].rstrip("Z"))
    assert 89 <= (due - now()).days <= 90
    assert client.delete(f"/api/me/requests/{r['id']}", headers=h2).status_code == 404
    assert client.post(f"/api/admin/requests/{r['id']}/answer", json=dict(response=""), headers=admin).status_code == 400
    assert client.delete(f"/api/me/requests/{r['id']}", headers=h).json()["status"] == "cancelled"
    assert client.post(f"/api/admin/requests/{r['id']}/answer", json=dict(response="Sorry about that"), headers=admin).status_code == 409


# ---------------------------------------------------------------- 5: erasure and retention
def test_deleted_session_hidden_at_once_erased_after_a_year(doc):
    pid, h, _ = make_patient(doc, "pv_del")
    sid = add_session(pid, None)
    s = SessionLocal()
    s.add(RepLabel(session_id=sid, rep_n=1, label=1, doctor_id=1))
    s.commit()
    assert client.delete(f"/api/sessions/{sid}", headers=h).status_code == 200
    assert client.get(f"/api/sessions/{sid}", headers=doc).status_code == 404 and client.get("/api/my/sessions", headers=h).json() == []
    assert client.get(f"/api/patients/{pid}", headers=doc).json()["sessions"] == []
    assert client.delete(f"/api/sessions/{sid}", headers=h).status_code == 404
    every = lambda: s.query(ExSession).filter(ExSession.id == sid).execution_options(include_deleted=True).one_or_none()
    s.expire_all()
    every().deleted_at = now() - dt.timedelta(days=364)
    s.commit()
    privacy.run_retention(); s.expire_all()
    assert every() is not None
    every().deleted_at = now() - dt.timedelta(days=366)
    s.commit()
    assert privacy.run_retention()["sessions"] == 1
    s.expire_all()
    assert every() is None and s.query(RepLabel).filter(RepLabel.session_id == sid).count() == 0
    s.close()


def test_erasure_request_closes_the_account_then_erases_it(doc):
    admin = make_admin()
    pid, h, _ = make_patient(doc, "pv_era", full_name="Erin Vanish")
    aid = client.post(f"/api/patients/{pid}/assignments", json=dict(exercise="squat"), headers=doc).json()["id"]
    add_session(pid, aid)
    client.get(f"/api/patients/{pid}/report.pdf", headers=doc)
    r = client.post("/api/me/requests", json=dict(kind="erasure", message="Please"), headers=h).json()
    client.post(f"/api/admin/requests/{r['id']}/answer", json=dict(accept=True), headers=admin)
    assert client.get("/api/me", headers=h).status_code == 401
    r = client.post("/api/auth/login", json=dict(username="pv_era", password="Strong-new-pass-2026"))
    assert r.status_code == 403 and "closed" in r.json()["detail"]
    assert client.get(f"/api/patients/{pid}", headers=doc).status_code == 404
    assert client.post(f"/api/patients/{pid}/reset_password", headers=doc).status_code == 404
    assert pid not in [p["id"] for p in client.get("/api/patients", headers=doc).json()]
    s = SessionLocal()
    u = s.get(User, pid)
    assert u.full_name == "Erin Vanish" and 364 <= (u.erase_on - now()).days <= 365
    u.erase_on = now() - dt.timedelta(minutes=1)
    s.query(AuditLog).filter(AuditLog.patient_id == pid).update({"at": now() - dt.timedelta(days=400)})
    s.commit()
    assert privacy.run_retention()["accounts"] == 1
    assert privacy.run_retention()["accounts"] == 0
    s.expire_all()
    u = s.get(User, pid)
    assert u.full_name == "Erased account" and "pv_era" not in u.username and u.condition is None and u.erased_at
    for m, c in ((ExSession, ExSession.patient_id), (Assignment, Assignment.patient_id), (Baseline, Baseline.patient_id)):
        assert s.query(m).filter(c == pid).execution_options(include_deleted=True).count() == 0
    q = s.query(DataRequest).filter(DataRequest.user_id == pid).one()
    assert q.message == "" and q.status == "done"
    assert all(a.detail == "" and a.ip is None for a in s.query(AuditLog).filter(AuditLog.patient_id == pid, AuditLog.at < now() - dt.timedelta(days=365)))
    s.close()
    assert client.get("/api/admin/requests", headers=admin).status_code == 200


def test_withdrawn_consent_erased_after_a_year(doc):
    pid, h, _ = make_patient(doc, "pv_wde")
    client.post("/api/me/consent/withdraw", headers=h)
    s = SessionLocal()
    s.get(User, pid).erase_on = now() - dt.timedelta(days=1)
    s.commit()
    privacy.run_retention(); s.expire_all()
    assert s.get(User, pid).erased_at is not None
    s.close()
    assert client.get("/api/me", headers=h).status_code == 401


# ---------------------------------------------------------------- 7: the administrator
def test_admin_sees_no_health_data(doc):
    admin = make_admin()
    pid, h, _ = make_patient(doc, "pv_adm")
    sid = add_session(pid, None)
    for m, url in (("get", "/api/patients"), ("get", "/api/overview"), ("get", f"/api/patients/{pid}"), ("get", f"/api/sessions/{sid}"),
                   ("get", f"/api/patients/{pid}/progress"), ("get", f"/api/patients/{pid}/report.pdf"), ("get", "/api/custom_exercises"),
                   ("delete", f"/api/sessions/{sid}"), ("get", "/api/me/data")):
        r = getattr(client, m)(url, headers=admin)
        assert r.status_code in (403, 404), (url, r.status_code)
    assert client.get(f"/api/patients/{make_admin_id()}/report.pdf", headers=admin).status_code == 404
    tok = admin["Authorization"].split()[1]
    client.cookies.clear()
    with client.websocket_connect("/ws/session") as ws:
        ws.send_text(json.dumps(dict(type="start", token=tok, exercise="squat")))
        assert json.loads(ws.receive_text())["type"] == "error"
    assert "Knee pain" not in client.get("/api/admin/people", headers=admin).text
    for m, url in (("get", "/api/admin/summary"), ("get", "/api/admin/requests"), ("get", "/api/admin/people"), ("get", "/api/admin/audit"),
                   ("get", "/api/admin/breaches"), ("post", "/api/admin/breaches")):
        for who in (doc, h):
            assert getattr(client, m)(url, headers=who).status_code == 403, url
        client.cookies.clear()
        assert getattr(client, m)(url).status_code in (401, 403), url


def make_admin_id():
    s = SessionLocal()
    try:
        return s.query(User).filter(User.username == "pv_admin").one().id
    finally:
        s.close()


def test_breach_notice_reaches_the_chosen_people(doc):
    admin = make_admin()
    pid, h, _ = make_patient(doc, "pv_br1")
    pid2, h2, _ = make_patient(doc, "pv_br2", consent=False)
    pid3, h3, _ = make_patient(doc, "pv_br3")
    body = dict(title="Laptop stolen", discovered=(now() - dt.timedelta(hours=1)).isoformat() + "Z", what="A laptop with a copy of the data was stolen.",
                consequences="Somebody could read it.", measures="We changed the keys.", advice="Change your password.",
                affected="selected", user_ids=[pid, pid2, 999999])
    post = lambda **kw: client.post("/api/admin/breaches", json=dict(body, **kw), headers=admin)
    assert post(user_ids=[]).status_code == 400
    assert post(discovered=(now() + dt.timedelta(days=1)).isoformat() + "Z").status_code == 400
    assert post(what="    x          ").status_code == 400
    b = post().json()
    assert b["recipients"] == 2 and b["seen"] == 0
    for who in (h, h2):                                                       # also before consent
        assert [x["title"] for x in client.get("/api/me/notices", headers=who).json()["breaches"]] == ["Laptop stolen"]
    assert client.get("/api/me/notices", headers=h3).json()["breaches"] == []
    assert client.post(f"/api/me/notices/{b['id']}/seen", headers=h3).status_code == 404
    assert client.post(f"/api/me/notices/{b['id']}/seen", headers=h2).status_code == 200
    assert client.get("/api/me/notices", headers=h2).json()["breaches"] == []
    b = [x for x in client.get("/api/admin/breaches", headers=admin).json() if x["id"] == b["id"]][0]
    assert b["seen"] == 1
    hours = lambda k: (dt.datetime.fromisoformat(b[k].rstrip("Z")) - dt.datetime.fromisoformat(b["discovered"].rstrip("Z"))).total_seconds() / 3600
    assert hours("certin_due") == 6 and hours("report_due") == 72
    assert client.post(f"/api/admin/breaches/{b['id']}/step", json=dict(step="certin", done=True), headers=admin).json()["certin_at"]
    assert client.post(f"/api/admin/breaches/{b['id']}/step", json=dict(step="certin", done=False), headers=admin).json()["certin_at"] is None
    assert client.post(f"/api/admin/breaches/{b['id']}/step", json=dict(step="created", done=True), headers=admin).status_code == 422


def test_access_log_filters_and_pages(doc):
    admin = make_admin()
    pid, _, _ = make_patient(doc, "pv_al")
    client.get(f"/api/patients/{pid}", headers=doc)
    client.get("/api/patients", headers=doc)
    r = client.get(f"/api/admin/audit?patient_id={pid}", headers=admin).json()
    assert {"patient_created", "patient_viewed", "patient_list_viewed"} <= {x["event"] for x in r["rows"]}
    a = client.get("/api/admin/audit", headers=admin).json()
    assert len(a["rows"]) == 50 and a["more"]
    b = client.get(f"/api/admin/audit?before={a['rows'][-1]['id']}", headers=admin).json()
    assert b["rows"][0]["id"] < a["rows"][-1]["id"]
    assert last_audit("audit_viewed") is not None


def test_create_admin_tool():
    r = subprocess.run([PY, "-P", "tools/create_admin.py", "--username", "pv_newadmin", "--name", "New Admin"], cwd=ROOT,
                       env=dict(os.environ), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    temp = r.stdout.strip().split()[-1]
    u = client.post("/api/auth/login", json=dict(username="pv_newadmin", password=temp)).json()["user"]
    assert u["role"] == "admin" and u["must_change_pw"] and re.search("Administrator", r.stdout)
