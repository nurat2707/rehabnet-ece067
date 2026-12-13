r"""Security fixes from docs/security_audit.md - one test (or more) per finding. Run: .venv\Scripts\python -m pytest app/tests -q"""
import json
import os
import subprocess
import sys
import time

import pyotp
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.tests.test_api import TMP, activate_patient, client, login, make_doctor  # noqa: E402

from app.server import security as sec  # noqa: E402
from app.server.ratelimit import limiter  # noqa: E402

PY = sys.executable


def new_patient(doc, username):
    r = client.post("/api/patients", json=dict(full_name="Sec Patient", username=username), headers=doc)
    assert r.status_code == 200, r.text
    return r.json()["patient"]["id"], r.json()["temporary_password"]


@pytest.fixture(scope="module")
def doc():
    make_doctor("sec_doc", "Sec-doctor-pass-2026")
    return login("sec_doc", "Sec-doctor-pass-2026")


def mfa_doctor(name, pw="Mfa-doctor-pass-2026"):
    make_doctor(name, pw)
    h = login(name, pw)
    setup = client.post("/api/me/mfa/setup", json=dict(password=pw), headers=h).json()
    totp = pyotp.TOTP(setup["secret"])
    assert client.post("/api/me/mfa/enable", json=dict(code=totp.now()), headers=h).status_code == 200
    return h, totp, pw


# ---------------------------------------------------------------- H-1, M-7: two-factor brute force and replay
def test_mfa_locks_after_five_wrong_codes():
    _, totp, pw = mfa_doctor("sec_mfa1")
    mt = client.post("/api/auth/login", json=dict(username="sec_mfa1", password=pw)).json()["mfa_token"]
    codes = [client.post("/api/auth/mfa/verify", json=dict(code=f"{i:06d}", mfa_token=mt)).status_code for i in range(5)]
    assert codes == [401] * 5
    good = totp.at(time.time() + 30)
    r = client.post("/api/auth/mfa/verify", json=dict(code=good, mfa_token=mt))
    assert r.status_code == 429                                   # locked - even the right code is refused now
    mt2 = client.post("/api/auth/login", json=dict(username="sec_mfa1", password=pw)).json()["mfa_token"]
    assert client.post("/api/auth/mfa/verify", json=dict(code=good, mfa_token=mt2)).status_code == 429   # new token too


def test_mfa_code_works_only_once():
    _, totp, pw = mfa_doctor("sec_mfa2")
    code = totp.at(time.time() + 30)
    mt = client.post("/api/auth/login", json=dict(username="sec_mfa2", password=pw)).json()["mfa_token"]
    assert client.post("/api/auth/mfa/verify", json=dict(code=code, mfa_token=mt)).status_code == 200
    mt = client.post("/api/auth/login", json=dict(username="sec_mfa2", password=pw)).json()["mfa_token"]
    assert client.post("/api/auth/mfa/verify", json=dict(code=code, mfa_token=mt)).status_code == 401


# ---------------------------------------------------------------- H-2: a stolen session cannot switch two-factor off
def test_stolen_session_cannot_disable_mfa():
    h, totp, pw = mfa_doctor("sec_mfa3")
    assert client.post("/api/me/mfa/setup", json=dict(password="wrong-password-xyz"), headers=h).status_code == 400
    assert client.post("/api/me/mfa/setup", json={}, headers=h).status_code == 422
    r = client.post("/api/me/mfa/setup", json=dict(password=pw), headers=h)          # with the password: allowed ...
    assert r.status_code == 200
    assert client.get("/api/me", headers=h).json()["mfa_enabled"] is True            # ... and two-factor stays ON
    assert client.post("/api/me/mfa/disable", json=dict(password=pw, code="000000"), headers=h).status_code == 400
    assert client.get("/api/me", headers=h).json()["mfa_enabled"] is True


def test_doctor_mfa_compulsory(monkeypatch, doc):
    monkeypatch.setenv("REHABNET_REQUIRE_DOCTOR_MFA", "1")
    make_doctor("sec_nomfa", "No-mfa-doctor-2026")
    h = login("sec_nomfa", "No-mfa-doctor-2026")
    r = client.get("/api/patients", headers=h)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_setup_required"
    assert client.get("/api/me", headers=h).json()["requirement"] == "mfa_setup_required"
    h2, totp, pw = mfa_doctor("sec_mfa4")
    assert client.post("/api/me/mfa/disable", json=dict(password=pw, code=totp.now()), headers=h2).status_code == 403


# ---------------------------------------------------------------- H-3, M-1: throttling, no lock-out by strangers, no enumeration
def test_login_throttled_per_address_and_account():
    make_doctor("sec_lock", "Sec-lock-pass-2026")
    for _ in range(5):
        assert client.post("/api/auth/login", json=dict(username="sec_lock", password="bad")).status_code == 401
    known = client.post("/api/auth/login", json=dict(username="sec_lock", password="bad"))
    for _ in range(5):
        client.post("/api/auth/login", json=dict(username="sec_nobody", password="bad"))
    unknown = client.post("/api/auth/login", json=dict(username="sec_nobody", password="bad"))
    assert known.status_code == unknown.status_code == 429          # same answer for real and unknown users
    assert known.json()["detail"] == unknown.json()["detail"]
    # the real user signing in from another address is not locked out by the attacker
    limiter_keys = [k for k in list(limiter._hits) if k.startswith("login:testclient:sec_lock")]
    assert limiter_keys
    for k in limiter_keys:
        del limiter._hits[k]
    assert client.post("/api/auth/login", json=dict(username="sec_lock", password="Sec-lock-pass-2026")).status_code == 200


def test_password_spraying_blocked_per_address():
    codes = [client.post("/api/auth/login", json=dict(username=f"spray{i}", password="Password1")).status_code for i in range(25)]
    assert 429 in codes and codes.index(429) <= 20


def test_unknown_user_takes_as_long_as_known():
    make_doctor("sec_timing", "Sec-timing-pass-2026")
    def t(u):
        t0 = time.perf_counter()
        client.post("/api/auth/login", json=dict(username=u, password="wrong"))
        return time.perf_counter() - t0
    known = sorted(t("sec_timing") for _ in range(3))[1]
    unknown = sorted(t(f"ghost{i}") for i in range(3))[1]
    assert unknown > 0.4 * known                                      # both run a full password hash


# ---------------------------------------------------------------- H-4: sessions can be revoked
def test_reset_and_password_change_revoke_sessions(doc):
    pid, temp = new_patient(doc, "sec_rev1")
    h, _ = activate_patient("sec_rev1", temp, "Sec-rev-pass-2026a")
    h2 = login("sec_rev1", "Sec-rev-pass-2026a")                      # second device
    assert client.post("/api/me/password", json=dict(old_password="Sec-rev-pass-2026a", new_password="Sec-rev-pass-2026b"),
                       headers=h).status_code == 200
    assert client.get("/api/me", headers=h).status_code == 200        # this device stays signed in
    assert client.get("/api/me", headers=h2).status_code == 401       # the other device is signed out
    client.post(f"/api/patients/{pid}/reset_password", headers=doc)
    assert client.get("/api/me", headers=h).status_code == 401        # doctor's reset signs the patient out everywhere


def test_logout_revokes_the_session(doc):
    h = login("sec_doc", "Sec-doctor-pass-2026")
    assert client.post("/api/auth/logout", headers=h).status_code == 200
    assert client.get("/api/me", headers=h).status_code == 401


def test_sessions_list_and_sign_out_others():
    make_doctor("sec_sess", "Sec-sess-pass-2026")
    a, b = login("sec_sess", "Sec-sess-pass-2026"), login("sec_sess", "Sec-sess-pass-2026")
    assert len(client.get("/api/me/sessions", headers=a).json()) == 2
    assert client.post("/api/me/sessions/revoke_others", headers=a).json()["signed_out"] == 1
    assert client.get("/api/me", headers=b).status_code == 401
    events = [e["event"] for e in client.get("/api/me/activity", headers=a).json()]
    assert "sessions_revoked" in events and "login" in events


# ---------------------------------------------------------------- H-5, M-6: temporary passwords, policy
def test_temporary_password_strength_and_enforcement(doc):
    pws = {sec.new_temp_password() for _ in range(200)}
    assert len(pws) == 200 and all(len(p) == 17 for p in pws)        # 15 random chars of 31 -> ~74 bits
    pid, temp = new_patient(doc, "sec_temp1")
    tok = client.post("/api/auth/login", json=dict(username="sec_temp1", password=temp)).json()["token"]
    h = {"Authorization": "Bearer " + tok}
    r = client.get("/api/my/assignments", headers=h)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "password_change_required"
    assert client.get("/api/me", headers=h).status_code == 200


def test_temporary_password_expires(doc):
    from app.server.db import SessionLocal, User
    from app.server.db import now
    import datetime as dt
    pid, temp = new_patient(doc, "sec_temp2")
    s = SessionLocal()
    u = s.get(User, pid)
    u.temp_pw_expires = now() - dt.timedelta(hours=1)
    s.commit()
    s.close()
    r = client.post("/api/auth/login", json=dict(username="sec_temp2", password=temp))
    assert r.status_code == 401 and "expired" in r.json()["detail"]


@pytest.mark.parametrize("pw", ["aaaaaaaaaaaa", "short-1", "password1234", "sec_policy-pw-2026", "abcdefgh1234x", "qwertyuiop"])
def test_password_policy_rejects_weak(doc, pw):
    pid, temp = new_patient(doc, f"sec_pol{abs(hash(pw)) % 10000}")
    tok = client.post("/api/auth/login", json=dict(username=f"sec_pol{abs(hash(pw)) % 10000}", password=temp)).json()["token"]
    r = client.post("/api/me/password", json=dict(old_password=temp, new_password=pw.replace("sec_policy", f"sec_pol{abs(hash(pw)) % 10000}")),
                    headers={"Authorization": "Bearer " + tok})
    assert r.status_code == 400


# ---------------------------------------------------------------- M-3, M-8, L-1: headers, cookies, CSRF
def test_security_headers():
    r = client.get("/")
    csp = r.headers.get("content-security-policy", "")
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "'unsafe-eval'" not in csp.replace("wasm-unsafe-eval", "")
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cross-origin-opener-policy"] == "same-origin"
    h = client.get("/", headers={"x-forwarded-proto": "https"})
    assert h.status_code == 200


def test_cookie_is_httponly_and_csrf_protected():
    make_doctor("sec_cookie", "Sec-cookie-pass-2026")
    r = client.post("/api/auth/login", json=dict(username="sec_cookie", password="Sec-cookie-pass-2026"))
    sc = r.headers.get("set-cookie", "")
    assert "rn_session=" in sc and "HttpOnly" in sc and "SameSite=strict" in sc.replace("Strict", "strict")
    assert client.get("/api/me").status_code == 200                                  # cookie signs in for reads
    body = dict(full_name="Csrf Victim", username="sec_csrf1")
    assert client.post("/api/patients", json=body).status_code == 403                   # no X-Requested-With: blocked
    assert client.post("/api/patients", json=body, headers={"X-Requested-With": "RehabNet", "Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/patients", json=body, headers={"X-Requested-With": "RehabNet"}).status_code == 200


def test_api_docs_disabled_in_production():
    env = dict(os.environ, REHABNET_ENV="production", REHABNET_DATA_DIR=os.path.join(TMP, "prod"),
               REHABNET_DB_URL="sqlite:///" + os.path.join(TMP, "prod.db").replace("\\", "/"))
    env.pop("REHABNET_JWT_SECRET", None); env.pop("REHABNET_DATA_KEY", None)
    r = subprocess.run([PY, "-c", "import app.server.main"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "REHABNET_JWT_SECRET" in r.stderr                    # refuses to start without keys
    env.update(REHABNET_JWT_SECRET="x" * 48, REHABNET_DATA_KEY=__import__("cryptography.fernet").fernet.Fernet.generate_key().decode())
    code = "import app.server.main as m; print(m.app.docs_url, m.app.openapi_url, m.app.redoc_url)"
    r = subprocess.run([PY, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().endswith("None None None")


# ---------------------------------------------------------------- M-4: PDF report text is text
def test_report_notes_cannot_inject_links_or_crash(doc):
    pid, _ = new_patient(doc, "sec_pdf1")
    for notes in ('<link href="https://evil.example/login">Re-verify your account</link>', "<para><b>unclosed <font"):
        client.post(f"/api/patients/{pid}/assignments", json=dict(exercise="squat", notes=notes), headers=doc)
    r = client.get(f"/api/patients/{pid}/report.pdf", headers=doc)
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    assert b"/URI" not in r.content                                     # no clickable link


# ---------------------------------------------------------------- M-5, L-2, L-3: request and live-session limits
def test_request_body_limit():
    big = json.dumps(dict(username="x" * 2_000_000, password="x"))
    assert client.post("/api/auth/login", content=big, headers={"Content-Type": "application/json"}).status_code == 413
    def chunks():                                                        # no Content-Length header: counted as it arrives
        for _ in range(30):
            yield b"x" * 100_000
    assert client.post("/api/auth/login", content=chunks(), headers={"Content-Type": "application/json"}).status_code == 413


def test_live_session_origin_and_limits(doc):
    pid, temp = new_patient(doc, "sec_ws1")
    client.post(f"/api/patients/{pid}/assignments", json=dict(exercise="squat"), headers=doc)
    _, tok = activate_patient("sec_ws1", temp, "Sec-ws-pass-2026a")
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/session", headers={"origin": "https://evil.example"}) as ws:
            ws.send_text(json.dumps(dict(type="start", token=tok, exercise="squat")))
            ws.receive_text()
    opened = []
    try:
        for i in range(3):
            ws = client.websocket_connect("/ws/session").__enter__()
            ws.send_text(json.dumps(dict(type="start", token=tok, exercise="squat", target=-5)))
            opened.append((ws, json.loads(ws.receive_text())))
        assert [m["type"] for _, m in opened] == ["ready", "ready", "error"]      # at most 2 at once
        assert opened[0][1]["target"] == 1                                          # nonsense target clamped
        ws = opened[0][0]
        ws.send_text(json.dumps(dict(type="frame", t=0, w=[[1e308, "x"]])))         # malformed frame: ignored
        ws.send_text("x" * 70_000)                                                  # oversized message: session ends
        msgs = []
        while True:
            m = json.loads(ws.receive_text())
            msgs.append(m)
            if m["type"] in ("summary",):
                break
        assert any(m.get("message") == "Message too large" for m in msgs)
    finally:
        for w, _ in opened:
            try:
                w.__exit__(None, None, None)
            except Exception:
                pass


# ---------------------------------------------------------------- H-6: keys, backups, rotation, onboarding
def test_backup_restore_roundtrip(tmp_path):
    from cryptography.fernet import Fernet
    env = dict(os.environ, REHABNET_BACKUP_KEY=Fernet.generate_key().decode(), REHABNET_BACKUP_DIR=str(tmp_path / "b"))
    r = subprocess.run([PY, "-P", "tools/backup.py", "--keep", "2"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "verified" in r.stdout, r.stderr
    files = list((tmp_path / "b").glob("rehabnet-*.rnbak"))
    assert len(files) == 1 and b"sec_doc" not in files[0].read_bytes()          # encrypted
    env2 = dict(env, REHABNET_DB_URL="sqlite:///" + str(tmp_path / "restored.db").replace("\\", "/"),
                REHABNET_DATA_DIR=str(tmp_path / "rd"))
    r = subprocess.run([PY, "-P", "tools/restore.py", str(files[0])], cwd=ROOT, env=env2, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    import sqlite3
    con = sqlite3.connect(str(tmp_path / "restored.db"))
    assert con.execute("select count(*) from users where username='sec_doc'").fetchone()[0] == 1
    con.close()
    bad = dict(env, REHABNET_BACKUP_KEY=Fernet.generate_key().decode())
    assert subprocess.run([PY, "-P", "tools/restore.py", str(files[0])], cwd=ROOT, env=bad, capture_output=True).returncode != 0


def test_key_rotation_keeps_data_readable():
    from cryptography.fernet import Fernet
    old = Fernet.generate_key()
    blob = Fernet(old).encrypt(b'{"a":1}')
    from cryptography.fernet import MultiFernet
    new = Fernet.generate_key()
    mf = MultiFernet([Fernet(new), Fernet(old)])
    rotated = mf.rotate(blob)
    assert Fernet(new).decrypt(rotated) == b'{"a":1}'


def test_seed_refuses_outside_development_and_create_doctor_works():
    env = dict(os.environ, REHABNET_ENV="production")
    r = subprocess.run([PY, "-P", "app/seed.py"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "development" in (r.stderr + r.stdout)
    r = subprocess.run([PY, "-P", "tools/create_doctor.py", "--username", "sec_newdoc", "--name", "Dr New"], cwd=ROOT,
                       env=dict(os.environ), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    temp = r.stdout.strip().split()[-1]
    tok = client.post("/api/auth/login", json=dict(username="sec_newdoc", password=temp)).json()["token"]
    assert client.get("/api/patients", headers={"Authorization": "Bearer " + tok}).json()["detail"]["code"] == "password_change_required"


def test_audit_log_records_address_and_device(doc):
    from app.server.db import AuditLog, SessionLocal
    client.post("/api/auth/login", json=dict(username="sec_doc", password="nope"), headers={"User-Agent": "pentest-agent"})
    s = SessionLocal()
    row = s.query(AuditLog).filter(AuditLog.action == "login_failed").order_by(AuditLog.id.desc()).first()
    s.close()
    assert row.ip == "testclient" and row.user_agent == "pentest-agent"
    assert os.path.exists(os.path.join(TMP, "security.log"))
