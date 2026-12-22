"""RehabNet web server (FastAPI).

Local demo:  .\\run_app.ps1   (development mode)   - or by hand, from the project root:
    $env:REHABNET_ENV="development"; .venv\\Scripts\\python -m uvicorn app.server.main:app --port 8000 --no-server-header
Then open http://localhost:8000. Without REHABNET_ENV=development the server runs in production mode and needs its keys
from the environment - see docs/OPERATIONS.md. Security design and audit: docs/security_audit.md.
"""
from __future__ import annotations

import asyncio
import contextvars
import datetime as dt
import json
import logging
import math
import os
import sys
import time

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from rehabnet.core.exercises import EXERCISES, exercise_name, get_exercise, is_known  # noqa: E402

from . import security as sec  # noqa: E402
from .config import (DATA_DIR, MAX_BODY_BYTES, MAX_UPLOAD_BYTES, SESSION_HOURS, SESSION_IDLE_MINUTES,  # noqa: E402
                     TEMP_PASSWORD_HOURS, WEB_DIR, WS_MAX_FPS, WS_MAX_FRAMES, WS_MAX_MESSAGE_BYTES, WS_MAX_MINUTES,
                     WS_MAX_PER_USER,
                     production, require_doctor_mfa)
from .db import Assignment, AuditLog, AuthSession, Baseline, RepLabel, SessionLocal, User, init_db, now  # noqa: E402
from .db import Session as ExSession  # noqa: E402
from .engine import LiveSession  # noqa: E402
from .privacy import age_problem, consent_state, data_open  # noqa: E402
from .ratelimit import limiter  # noqa: E402

_PROD = production()
# the interactive API documentation is a map of every endpoint: development only
app = FastAPI(title="RehabNet", version="1.0", docs_url=None if _PROD else "/docs", redoc_url=None if _PROD else "/redoc",
              openapi_url=None if _PROD else "/openapi.json")
init_db()

# security events: audit table + a JSON-lines log (stderr and data/security.log) for alerting (docs/OPERATIONS.md)
seclog = logging.getLogger("rehabnet.security")
if not seclog.handlers:
    seclog.setLevel(logging.INFO)
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(asctime)s SECURITY %(message)s"))
    seclog.addHandler(_h)
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        _f = logging.FileHandler(os.path.join(DATA_DIR, "security.log"), encoding="utf-8")
        _f.setFormatter(logging.Formatter("%(message)s"))
        seclog.addHandler(_f)
    except OSError:
        pass
ALERT = {"account_closed", "breach_notice_sent", "login_failed_burst", "mfa_locked", "mfa_disabled", "mfa_enabled", "password_changed", "patient_password_reset",
         "sessions_revoked", "csrf_blocked", "ws_origin_blocked", "temp_password_expired"}
COOKIE = "rn_session"


def _cleanup_unfinished():
    """Sessions left open by a server crash/stop (no repetitions saved) are removed at start-up."""
    s = SessionLocal()
    s.query(ExSession).filter(ExSession.ended.is_(None), ExSession.started < now() - dt.timedelta(minutes=30)).delete()
    s.commit()
    s.close()


_cleanup_unfinished()

RECOMMENDED_VIEW = {"arm_abduction": "front", "arm_vw": "front", "pushup_table": "side or 45°",
                    "leg_abduction": "front", "lunge": "45° or side", "squat": "front or 45°"}


# ------------------------------------------------------------------ helpers
def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


def client_ip(conn) -> str:
    """The client's address. Behind a reverse proxy uvicorn takes it from X-Forwarded-For - but only from the proxies
    listed in REHABNET_TRUSTED_PROXIES / --forwarded-allow-ips (never from anyone)."""
    return conn.client.host if conn.client else "unknown"


def user_agent(conn) -> str:
    return (conn.headers.get("user-agent") or "")[:200]


_CLIENT = contextvars.ContextVar("client", default=(None, None))      # (address, device) of the request being answered


class ClientInfo:
    """Remembers who is asking for the duration of a request or live session, so that every audit entry has the address
    and device without each endpoint having to pass them on."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            ua = dict(scope.get("headers") or []).get(b"user-agent", b"").decode("latin-1")[:200]
            _CLIENT.set((scope["client"][0] if scope.get("client") else "unknown", ua))
        await self.app(scope, receive, send)


def audit(s, user_id, action, detail="", request=None, patient_id=None, long=False):
    """Commits s. patient_id: whose data it was about (the patient sees who opened their record under My data)."""
    ip, ua = (client_ip(request), user_agent(request)) if request is not None else _CLIENT.get()
    s.add(AuditLog(user_id=user_id, patient_id=patient_id, action=action, detail=detail if long else detail[:500], ip=ip, user_agent=ua))
    s.commit()
    if action in ALERT:
        seclog.warning(json.dumps(dict(event=action, user_id=user_id, detail=detail[:200], ip=ip, at=now().isoformat() + "Z")))


# ------------------------------------------------------------------ sign-in sessions
def start_session(s, u: User, request) -> str:
    """Create a server-side session for a successful sign-in; return its login token."""
    sid = sec.new_session_id()
    s.add(AuthSession(id=sid, user_id=u.id, expires=now() + dt.timedelta(hours=SESSION_HOURS),
                      ip=client_ip(request), user_agent=user_agent(request)))
    s.commit()
    return sec.make_token(u.id, u.role, sid=sid, hours=SESSION_HOURS)


def set_session_cookie(resp: Response, token: str, request: Request):
    """HttpOnly: scripts in the page cannot read the token. SameSite=Strict: other sites cannot send it."""
    resp.set_cookie(COOKIE, token, max_age=int(SESSION_HOURS * 3600), httponly=True, samesite="strict", path="/",
                    secure=request.url.scheme == "https")


def revoke_sessions(s, user_id: int, keep: str | None = None) -> int:
    q = s.query(AuthSession).filter(AuthSession.user_id == user_id, AuthSession.revoked.is_(False))
    if keep:
        q = q.filter(AuthSession.id != keep)
    n = q.update({"revoked": True}, synchronize_session=False)
    s.commit()
    return n


def token_of(conn) -> tuple[str, bool]:
    """(token, came_from_cookie). API clients may send 'Authorization: Bearer'; the web app uses the cookie."""
    auth = conn.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:], False
    return conn.cookies.get(COOKIE, ""), True


def session_user(s, token: str) -> tuple[User, AuthSession] | None:
    """Valid, unrevoked, not expired, not idle -> (user, session); updates last_seen."""
    data = sec.read_token(token) if token else None
    if not data or data.get("stage") != "full" or not data.get("sid"):
        return None
    a = s.get(AuthSession, data["sid"])
    t = now()
    if a is None or a.revoked or a.expires < t or a.last_seen < t - dt.timedelta(minutes=SESSION_IDLE_MINUTES):
        return None
    u = s.get(User, int(data["sub"]))
    if u is None or a.user_id != u.id or u.closed_at is not None:
        return None
    if (t - a.last_seen).total_seconds() > 60:
        a.last_seen = t
        s.commit()
    return u, a


# endpoints a user may still call before changing a temporary password / setting up compulsory two-factor
SETUP_PATHS = ("/api/me", "/api/me/password", "/api/me/mfa/setup", "/api/me/mfa/enable", "/api/auth/logout",
               "/api/me/sessions", "/api/me/sessions/revoke_others", "/api/me/activity")
# ... and what a patient may do without (or after withdrawing) consent: read the notice, agree, and use their rights
CONSENT_PATHS = SETUP_PATHS + ("/api/me/consent", "/api/me/consent/withdraw", "/api/me/data", "/api/me/data/export",
                               "/api/me/nominee", "/api/me/requests", "/api/me/notices", "/api/me/mfa/disable")
CONSENT_PREFIXES = ("/api/me/requests/", "/api/me/notices/")
STAFF = ("doctor", "admin")


def pending_requirement(u: User) -> dict | None:
    if u.must_change_pw:
        return dict(code="password_change_required", message="Choose your own password first (Settings).")
    if u.role in STAFF and require_doctor_mfa() and not u.mfa_enabled:
        return dict(code="mfa_setup_required", message="Doctors and administrators must turn on two-factor sign-in first (Settings).")
    if u.role == "patient" and consent_state(u) != "given":
        return dict(code="consent_required", message="Read the privacy notice and agree to it first.")
    return None


def allowed_before(code: str, path: str) -> bool:
    """May this path be used while the requirement `code` is still open?"""
    if code == "consent_required":
        return path in CONSENT_PATHS or path.startswith(CONSENT_PREFIXES)
    return path in SETUP_PATHS


def current_user(request: Request, s=Depends(db)) -> User:
    tok, _ = token_of(request)
    found = session_user(s, tok)
    if found is None:
        raise HTTPException(401, "Please sign in")
    u, a = found
    request.state.sid = a.id
    req = pending_requirement(u)
    if req and not allowed_before(req["code"], request.url.path):
        raise HTTPException(403, req)
    return u


def doctor_only(u: User = Depends(current_user)) -> User:
    if u.role != "doctor":
        raise HTTPException(403, "Doctors only")
    return u


def patient_of(s, doctor: User, pid: int, account_only: bool = False) -> User:
    """The doctor's own patient, or 404. A patient who withdrew their consent: 403, except for what concerns only their
    account (account_only: a new password, without which they could not sign in and agree again)."""
    p = s.get(User, pid)
    if not p or p.role != "patient" or p.doctor_id != doctor.id or p.closed_at is not None:
        raise HTTPException(404, "Patient not found")
    if not account_only and not data_open(p):
        raise HTTPException(403, dict(code="consent_withdrawn", name=p.full_name, since=p.consent_withdrawn.isoformat() + "Z",
                                      message=f"{p.full_name} withdrew their consent, so their record is closed."))
    return p


def user_json(u: User):
    req = pending_requirement(u)
    return dict(id=u.id, role=u.role, username=u.username, full_name=u.full_name, mfa_enabled=u.mfa_enabled,
                must_change_pw=u.must_change_pw, condition=u.condition, birth_year=u.birth_year,
                requirement=req["code"] if req else None, mfa_required=u.role in STAFF and require_doctor_mfa(),
                consent=consent_state(u), consent_at=u.consent_at.isoformat() + "Z" if u.consent_at else None)


def assignment_json(a: Assignment):
    return dict(id=a.id, exercise=a.exercise, name=exercise_name(a.exercise), custom=a.exercise not in EXERCISES, side=a.side, sets=a.sets, reps=a.reps,
                per_week=a.per_week, notes=a.notes, active=a.active, created=a.created.isoformat())


def session_json(x: ExSession, detail=False):
    d = dict(id=x.id, patient_id=x.patient_id, exercise=x.exercise, name=exercise_name(x.exercise), side=x.side,
             started=x.started.isoformat() + "Z", ended=x.ended.isoformat() + "Z" if x.ended else None,
             reps=x.reps, target_reps=x.target_reps, mean_score=x.mean_score, consistency=x.consistency,
             rom_score=x.rom_score, stability_score=x.stability_score, weakest=x.weakest,
             camera_view=x.camera_view, source=x.source, assignment_id=x.assignment_id)
    if detail:
        data = sec.decrypt_json(x.data_enc) or {}
        d["data"] = {k: v for k, v in data.items() if k != "segments"}   # raw signal rows: only for baselines
        from .custom import session_labels
        s = SessionLocal()
        try:
            d["labels"] = session_labels(s, x.id)
        finally:
            s.close()
        d["custom"] = x.exercise not in EXERCISES
    return d


def baseline_json(b: Baseline, s=None):
    """s (a database session): also work out whether an update is suggested (Milestone 12)."""
    from .baseline import is_full
    data = sec.decrypt_json(b.data_enc) or {}
    out = dict(id=b.id, exercise=b.exercise, name=exercise_name(b.exercise), side=b.side,
               created=b.created.isoformat() + "Z", reps=len(data.get("reps", [])), session_id=data.get("session_id"),
               session_ids=data.get("session_ids"), count_rom=data.get("count_rom"), mean_score=data.get("mean_score"),
               personalises_form=is_full(data), updated_from=data.get("updated_from"))
    if s is not None:
        up = baseline_update(s, b, data)
        out["update"] = None if up is None else {k: v for k, v in up.items() if not k.startswith("_")}
    return out


def baseline_update(s, b: Baseline, data: dict | None = None) -> dict | None:
    """The update suggestion for a baseline, or None: the patient's last UPDATE_SESSIONS usable sessions of that
    exercise and side since the baseline (and since the doctor last dismissed a suggestion) all moved clearly more
    (app/server/baseline.py: update_due). Usable: at least MIN_REPS repetitions and a measurable range."""
    from .baseline import MIN_REPS, UPDATE_SESSIONS, session_count_rom, update_due
    data = data if data is not None else (sec.decrypt_json(b.data_enc) or {})
    base = data.get("count_rom")
    if base is None or not is_full_baseline(data):
        return None
    q = (s.query(ExSession).filter(ExSession.patient_id == b.patient_id, ExSession.exercise == b.exercise,
                                   ExSession.side == b.side, ExSession.ended.isnot(None), ExSession.started >= b.created,
                                   ExSession.id > int(data.get("update_dismissed_through") or 0),
                                   ExSession.reps >= MIN_REPS)
         .order_by(ExSession.started.desc()))
    used = []                       # newest first: only the newest UPDATE_SESSIONS usable sessions decide
    for x in q.limit(4 * UPDATE_SESSIONS):
        d = sec.decrypt_json(x.data_enc) or {}
        r = session_count_rom(d, x.exercise, x.side)
        if r is not None:
            used.append((x, r, d))
        if len(used) == UPDATE_SESSIONS:
            break
    used.reverse()
    if not update_due(base, [r for _, r, _ in used]):
        return None
    rom = round(sum(r for _, r, _ in used) / len(used), 1)
    return dict(sessions=[x.id for x, _, _ in used], count_rom=base, recent_rom=rom, gain=round(rom - base, 1),
                _data=[(x.id, d) for x, _, d in used])


def is_full_baseline(data: dict) -> bool:
    from .baseline import is_full
    return is_full(data)


# ------------------------------------------------------------------ auth
class LoginIn(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=200)


class CodeIn(BaseModel):
    code: str = Field(max_length=12)
    mfa_token: str | None = Field(None, max_length=2000)


LOGIN_FAIL = "Wrong username or password."
LOGIN_LOCK = "Too many attempts. Try again in {minutes} minute(s)."


def _login_keys(ip: str, uname: str):
    # failures per address+account (an attacker cannot lock the real user out from elsewhere), per address (password
    # spraying), per account from anywhere (distributed guessing)
    return [(f"login:{ip}:{uname}", 5, 900), (f"login-ip:{ip}", 20, 600), (f"login-acct:{uname}", 50, 3600)]


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, response: Response, s=Depends(db)):
    ip, uname = client_ip(request), body.username.strip().lower()[:64]
    keys = _login_keys(ip, uname)
    limiter.blocked(keys, LOGIN_LOCK)
    u = s.query(User).filter(User.username == uname).first()
    ok = sec.check_password(body.password, u.pw_hash if u else sec.DUMMY_HASH) and u is not None   # same time either way
    if not ok:
        for k, _, _ in keys:
            limiter.add(k)
        if u is not None:
            audit(s, u.id, "login_failed", request=request)
            if limiter.retry_after(keys[2][0], keys[2][1], keys[2][2]):
                audit(s, u.id, "login_failed_burst", "50 failed sign-ins within an hour", request=request)
        raise HTTPException(401, LOGIN_FAIL)
    if u.must_change_pw and u.temp_pw_expires and u.temp_pw_expires < now():
        audit(s, u.id, "temp_password_expired", request=request)
        raise HTTPException(401, "This temporary password has expired - ask your doctor for a new one.")
    if u.closed_at is not None:                      # only said to somebody who knows the password
        raise HTTPException(403, "This account was closed at the patient's request.")
    if u.mfa_enabled:
        return dict(mfa_required=True, mfa_token=sec.make_token(u.id, u.role, stage="mfa"))
    token = start_session(s, u, request)
    set_session_cookie(response, token, request)
    audit(s, u.id, "login", request=request)
    return dict(token=token, user=user_json(u))


@app.post("/api/auth/mfa/verify")
def mfa_verify(body: CodeIn, request: Request, response: Response, s=Depends(db)):
    data = sec.read_token(body.mfa_token or "")
    if not data or data.get("stage") != "mfa":
        raise HTTPException(401, "Sign-in expired, start again")
    u = s.get(User, int(data["sub"]))
    if u is None or not u.mfa_enabled or u.closed_at is not None:
        raise HTTPException(401, "Sign-in expired, start again")
    if u.mfa_locked_until and u.mfa_locked_until > now():
        minutes = max(1, math.ceil((u.mfa_locked_until - now()).total_seconds() / 60))
        raise HTTPException(429, f"Too many wrong codes. Try again in {minutes} minute(s).")
    step = sec.totp_step(u.totp_secret, body.code, u.totp_last_step or 0)
    if step is None:
        u.mfa_failed = (u.mfa_failed or 0) + 1
        if u.mfa_failed >= 5:                       # 5 wrong codes -> 15 minutes, for every sign-in token
            u.mfa_failed, u.mfa_locked_until = 0, now() + dt.timedelta(minutes=15)
            s.commit()
            audit(s, u.id, "mfa_locked", "5 wrong two-factor codes", request=request)
        else:
            s.commit()
            audit(s, u.id, "mfa_failed", request=request)
        raise HTTPException(401, "Wrong code")
    u.totp_last_step, u.mfa_failed, u.mfa_locked_until = step, 0, None
    s.commit()
    token = start_session(s, u, request)
    set_session_cookie(response, token, request)
    audit(s, u.id, "login_mfa", request=request)
    return dict(token=token, user=user_json(u))


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, u: User = Depends(current_user), s=Depends(db)):
    a = s.get(AuthSession, request.state.sid)
    if a is not None:
        a.revoked = True
        s.commit()
    response.delete_cookie(COOKIE, path="/")
    audit(s, u.id, "logout", request=request)
    return dict(ok=True)


@app.get("/api/me")
def me(u: User = Depends(current_user)):
    return user_json(u)


class PwIn(BaseModel):
    old_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


def _check_own_password(s, u: User, pw: str, request: Request):
    """Re-authentication for sensitive changes, throttled like sign-in."""
    limiter.blocked([(f"reauth:{u.id}", 5, 900)], LOGIN_LOCK)
    if not sec.check_password(pw or "", u.pw_hash):
        limiter.add(f"reauth:{u.id}")
        audit(s, u.id, "reauth_failed", request=request)
        raise HTTPException(400, "Current password is wrong")


@app.post("/api/me/password")
def change_password(body: PwIn, request: Request, u: User = Depends(current_user), s=Depends(db)):
    u = s.get(User, u.id)
    _check_own_password(s, u, body.old_password, request)
    problem = sec.password_problem(body.new_password, u.username)
    if problem:
        raise HTTPException(400, problem)
    if sec.check_password(body.new_password, u.pw_hash):
        raise HTTPException(400, "Choose a password different from the current one.")
    u.pw_hash = sec.hash_password(body.new_password)
    u.must_change_pw, u.temp_pw_expires = False, None
    s.commit()
    n = revoke_sessions(s, u.id, keep=request.state.sid)      # sign out every other device
    audit(s, u.id, "password_changed", f"{n} other session(s) signed out", request=request)
    return dict(ok=True, other_sessions_signed_out=n)


class PasswordIn(BaseModel):
    password: str = Field(max_length=200)


class DisableMfaIn(BaseModel):
    password: str = Field(max_length=200)
    code: str = Field(max_length=12)


@app.post("/api/me/mfa/setup")
def mfa_setup(body: PasswordIn, request: Request, u: User = Depends(current_user), s=Depends(db)):
    """Start setting up (or replacing) the authenticator. Needs the password; two-factor stays as it was until the
    new code is confirmed (/api/me/mfa/enable)."""
    u = s.get(User, u.id)
    _check_own_password(s, u, body.password, request)
    u.totp_pending = sec.new_totp_secret()
    s.commit()
    uri = sec.totp_uri(u.totp_pending, u.username)
    return dict(secret=u.totp_pending, uri=uri, qr_png_b64=sec.totp_qr_png_b64(uri))


@app.post("/api/me/mfa/enable")
def mfa_enable(body: CodeIn, request: Request, u: User = Depends(current_user), s=Depends(db)):
    u = s.get(User, u.id)
    limiter.check(f"mfa-enable:{u.id}", 10, 900, "Too many attempts - wait a few minutes.")
    step = sec.totp_step(u.totp_pending, body.code, 0) if u.totp_pending else None
    if step is None:
        raise HTTPException(400, "Wrong code - check the time on your phone and try again")
    u.totp_secret, u.totp_pending, u.totp_last_step, u.mfa_enabled = u.totp_pending, None, step, True
    s.commit()
    n = revoke_sessions(s, u.id, keep=request.state.sid)
    audit(s, u.id, "mfa_enabled", f"{n} other session(s) signed out", request=request)
    return dict(ok=True)


@app.post("/api/me/mfa/disable")
def mfa_disable(body: DisableMfaIn, request: Request, u: User = Depends(current_user), s=Depends(db)):
    """Needs the password AND a current code. Doctors cannot turn it off where it is compulsory."""
    u = s.get(User, u.id)
    if u.role in STAFF and require_doctor_mfa():
        raise HTTPException(403, "Two-factor sign-in is compulsory for doctors and administrators.")
    _check_own_password(s, u, body.password, request)
    if u.mfa_enabled:
        step = sec.totp_step(u.totp_secret, body.code, u.totp_last_step or 0)
        if step is None:
            raise HTTPException(400, "Wrong code")
        u.totp_last_step = step
    u.mfa_enabled, u.totp_secret, u.totp_pending = False, None, None
    s.commit()
    audit(s, u.id, "mfa_disabled", request=request)
    return dict(ok=True)


@app.get("/api/me/sessions")
def my_sessions_list(request: Request, u: User = Depends(current_user), s=Depends(db)):
    t = now()
    rows = (s.query(AuthSession).filter(AuthSession.user_id == u.id, AuthSession.revoked.is_(False), AuthSession.expires > t)
            .order_by(AuthSession.last_seen.desc()).all())
    rows = [a for a in rows if a.last_seen >= t - dt.timedelta(minutes=SESSION_IDLE_MINUTES)]
    return [dict(current=a.id == request.state.sid, created=a.created.isoformat() + "Z", last_seen=a.last_seen.isoformat() + "Z",
                 ip=a.ip, device=a.user_agent) for a in rows]


@app.post("/api/me/sessions/revoke_others")
def revoke_other_sessions(request: Request, u: User = Depends(current_user), s=Depends(db)):
    n = revoke_sessions(s, u.id, keep=request.state.sid)
    audit(s, u.id, "sessions_revoked", f"{n} other session(s)", request=request)
    return dict(ok=True, signed_out=n)


SHOWN_EVENTS = {"login", "login_mfa", "login_failed", "login_failed_burst", "mfa_failed", "mfa_locked", "mfa_enabled",
                "mfa_disabled", "password_changed", "sessions_revoked", "logout", "reauth_failed", "temp_password_expired",
                "consent_given", "consent_withdrawn", "data_exported"}


@app.get("/api/me/activity")
def my_activity(u: User = Depends(current_user), s=Depends(db)):
    """The account's recent security events - lets the user notice sign-ins that were not theirs."""
    rows = (s.query(AuditLog).filter(AuditLog.user_id == u.id, AuditLog.action.in_(SHOWN_EVENTS))
            .order_by(AuditLog.at.desc()).limit(25).all())
    return [dict(at=r.at.isoformat() + "Z", event=r.action, ip=r.ip, device=r.user_agent) for r in rows]


# ------------------------------------------------------------------ exercise library
@app.get("/api/exercises")
def exercises(u: User = Depends(current_user), s=Depends(db)):
    """Built-in exercises + the doctor-created ones this user may see (Milestone 8)."""
    media = os.path.join(WEB_DIR, "media")
    out = []
    for k, e in EXERCISES.items():
        clip = next((f"/media/{f}" for f in (f"{k}.webm", f"{k}.gif", f"{k}.mp4") if os.path.exists(os.path.join(media, f))), None)
        out.append(dict(key=k, name=e.name, instructions=e.instructions, sided=e.sided, demo=clip,
                        view=RECOMMENDED_VIEW.get(k, "front"), custom=False))
    from .custom import custom_listing
    return out + custom_listing(s, u)


@app.get("/api/samples")
def samples():
    """Demo videos (REHAB24-6 recordings, CC BY-NC 4.0) that can replace the camera for demonstrations."""
    f = os.path.join(WEB_DIR, "media", "samples", "samples.json")
    if not os.path.exists(f):
        return []
    # the videos themselves are not in git (large): list only those present, so no demo button leads nowhere
    return [dict(url=f"/media/samples/{x['file']}", exercise=x["exercise"], side=x.get("side"), label=x["label"])
            for x in json.load(open(f)) if os.path.exists(os.path.join(os.path.dirname(f), x["file"]))]


# ------------------------------------------------------------------ doctor: patients and assignments
class PatientIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    condition: str | None = Field(None, max_length=200)
    birth_year: int | None = Field(None, ge=1900, le=2100)


def _shown(rows) -> str:
    """Audit text for a list: the patients on it, as ',3,7,12,' (searched by the administrator's access log)."""
    return "," + ",".join(str(p["id"]) for p in rows) + ","


@app.get("/api/patients")
def list_patients(d: User = Depends(doctor_only), s=Depends(db)):
    rows = patient_rows(s, d)
    if rows:
        audit(s, d.id, "patient_list_viewed", _shown(rows), long=True)
    return rows


def patient_rows(s, d: User) -> list[dict]:
    """The doctor's patients with this week's figures. One who withdrew their consent: name and account only."""
    out = []
    pats = s.query(User).filter(User.role == "patient", User.doctor_id == d.id, User.closed_at.is_(None)).all()
    for p in sorted(pats, key=lambda p: p.full_name.lower()):     # names are encrypted: sorted here, not in SQL
        if not data_open(p):
            out.append(dict(user_json(p), condition=None, birth_year=None, assignments=0, sessions=0, last_session=None, last_score=None,
                            recent_scores=[], score_trend=None, sessions_week=0, planned_week=0, adherence_week=None))
            continue
        ss = s.query(ExSession).filter(ExSession.patient_id == p.id, ExSession.ended.isnot(None)).order_by(ExSession.started.desc()).all()
        week = [x for x in ss if x.started > now() - dt.timedelta(days=7)]
        act = s.query(Assignment).filter(Assignment.patient_id == p.id, Assignment.active.is_(True)).all()
        planned = sum(a.per_week for a in act)
        recent = [x.mean_score for x in reversed(ss[:10]) if x.mean_score is not None]
        trend = None
        if len(recent) >= 4:
            h = len(recent) // 2
            trend = round(sum(recent[h:]) / len(recent[h:]) - sum(recent[:h]) / h, 1)
        out.append(dict(**user_json(p), assignments=len(act), sessions=len(ss),
                        last_session=ss[0].started.isoformat() + "Z" if ss else None,
                        last_score=ss[0].mean_score if ss else None, recent_scores=recent, score_trend=trend,
                        sessions_week=len(week), planned_week=planned,
                        adherence_week=(min(100, round(100 * len(week) / planned)) if planned else None)))
    return out


@app.get("/api/overview")
def overview(d: User = Depends(doctor_only), s=Depends(db)):
    """Doctor's home: this week's figures (vs last week), patients needing attention, recent sessions."""
    pats = patient_rows(s, d)
    if pats:
        audit(s, d.id, "overview_viewed", _shown(pats), long=True)
    ids = [p["id"] for p in pats if p["consent"] != "withdrawn"]
    t = now()
    ss = (s.query(ExSession).filter(ExSession.patient_id.in_(ids), ExSession.ended.isnot(None),
                                    ExSession.started > t - dt.timedelta(days=14)).order_by(ExSession.started.desc()).all()) if ids else []
    week = [x for x in ss if x.started > t - dt.timedelta(days=7)]
    prev = [x for x in ss if x.started <= t - dt.timedelta(days=7)]

    def avg(v):
        v = [x for x in v if x is not None]
        return round(sum(v) / len(v), 1) if v else None
    names = {p["id"]: p["full_name"] for p in pats}
    attention = []
    for p in pats:
        if not p["assignments"]:
            continue
        if p["last_session"] is None:
            attention.append(dict(id=p["id"], name=p["full_name"], level="warn", reason="Has not started the program yet"))
            continue
        last = dt.datetime.fromisoformat(p["last_session"].rstrip("Z"))
        if t - last > dt.timedelta(days=7):
            attention.append(dict(id=p["id"], name=p["full_name"], level="bad", reason=f"No session for {(t - last).days} days"))
        elif p["adherence_week"] is not None and p["adherence_week"] < 50:
            attention.append(dict(id=p["id"], name=p["full_name"], level="warn", reason=f"Adherence {p['adherence_week']} % this week"))
        if p["score_trend"] is not None and p["score_trend"] <= -8:
            attention.append(dict(id=p["id"], name=p["full_name"], level="warn", reason=f"Scores falling ({p['score_trend']:+.0f})"))
    if ids:   # Milestone 12: a patient's range has grown clearly beyond their baseline
        latest = {}
        for b in s.query(Baseline).filter(Baseline.patient_id.in_(ids)).order_by(Baseline.created.desc()).all():
            latest.setdefault((b.patient_id, b.exercise, b.side), b)
        for b in latest.values():
            up = baseline_update(s, b)
            if up is not None:
                attention.append(dict(id=b.patient_id, name=names.get(b.patient_id, ""), level="accent", tab="bl",
                                      reason=f"{exercise_name(b.exercise)}: range +{up['gain']:.0f}\u00b0 over {len(up['sessions'])} sessions - update the baseline?"))
    adh = [p["adherence_week"] for p in pats if p["adherence_week"] is not None]
    return dict(patients=len(pats), active=sum(1 for p in pats if p["assignments"]),
                sessions_week=len(week), sessions_prev=len(prev),
                score_week=avg([x.mean_score for x in week]), score_prev=avg([x.mean_score for x in prev]),
                adherence=round(sum(adh) / len(adh)) if adh else None, attention=attention,
                recent=[dict(**session_json(x), patient_name=names.get(x.patient_id, "")) for x in ss[:8]])


@app.post("/api/patients")
def create_patient(body: PatientIn, request: Request, d: User = Depends(doctor_only), s=Depends(db)):
    limiter.check(f"create-patient:{d.id}", 30, 3600)
    uname = body.username.strip().lower()
    if age_problem(body.birth_year):
        raise HTTPException(400, age_problem(body.birth_year))
    if s.query(User).filter(User.username == uname).first():
        raise HTTPException(400, "That username is taken")
    pw = sec.new_temp_password()
    p = User(role="patient", username=uname, full_name=body.full_name.strip(), pw_hash=sec.hash_password(pw),
             must_change_pw=True, temp_pw_expires=now() + dt.timedelta(hours=TEMP_PASSWORD_HOURS), doctor_id=d.id,
             condition=body.condition, birth_year=body.birth_year)
    s.add(p)
    s.commit()
    audit(s, d.id, "patient_created", uname, request=request, patient_id=p.id)
    return dict(patient=user_json(p), temporary_password=pw)


@app.get("/api/patients/{pid}")
def get_patient(pid: int, d: User = Depends(doctor_only), s=Depends(db)):
    p = patient_of(s, d, pid)
    audit(s, d.id, "patient_viewed", p.username, patient_id=p.id)
    asg = s.query(Assignment).filter(Assignment.patient_id == p.id).order_by(Assignment.created.desc()).all()
    ss = s.query(ExSession).filter(ExSession.patient_id == p.id, ExSession.ended.isnot(None)).order_by(ExSession.started.desc()).all()
    bl = s.query(Baseline).filter(Baseline.patient_id == p.id).order_by(Baseline.created.desc()).all()
    latest = {}
    for b in bl:   # the newest baseline per exercise and side is the one in use
        latest.setdefault((b.exercise, b.side), b)
    return dict(patient=user_json(p), assignments=[assignment_json(a) for a in asg], sessions=[session_json(x) for x in ss],
                baselines=[baseline_json(b, s) for b in latest.values()])


@app.post("/api/patients/{pid}/reset_password")
def reset_password(pid: int, request: Request, d: User = Depends(doctor_only), s=Depends(db)):
    """New temporary password (expires, must be changed at first sign-in); every device of the patient is signed out.
    Two-factor is reset too - this is the recovery path for a patient who lost their phone."""
    limiter.check(f"reset:{d.id}", 20, 3600)
    p = patient_of(s, d, pid, account_only=True)
    pw = sec.new_temp_password()
    p.pw_hash, p.must_change_pw, p.mfa_enabled, p.totp_secret = sec.hash_password(pw), True, False, None
    p.temp_pw_expires, p.totp_pending, p.mfa_failed, p.mfa_locked_until = now() + dt.timedelta(hours=TEMP_PASSWORD_HOURS), None, 0, None
    s.commit()
    n = revoke_sessions(s, p.id)
    audit(s, d.id, "patient_password_reset", f"{p.username}: {n} session(s) signed out", request=request, patient_id=p.id)
    audit(s, p.id, "sessions_revoked", "password reset by the doctor", request=request)
    return dict(temporary_password=pw, expires_hours=TEMP_PASSWORD_HOURS)


class AssignIn(BaseModel):
    exercise: str
    side: str | None = None
    sets: int = Field(2, ge=1, le=10)
    reps: int = Field(10, ge=1, le=50)
    per_week: int = Field(5, ge=1, le=14)
    notes: str = Field("", max_length=1000)


@app.post("/api/patients/{pid}/assignments")
def add_assignment(pid: int, body: AssignIn, d: User = Depends(doctor_only), s=Depends(db)):
    p = patient_of(s, d, pid)
    if body.exercise not in EXERCISES:
        from .custom import custom_of, visible
        cx = custom_of(s, body.exercise)
        if cx is None or not visible(cx, d):
            raise HTTPException(400, "Unknown exercise")
        if cx.status != "published" or not is_known(cx.key):
            raise HTTPException(400, "Publish this exercise before prescribing it")
    ex = get_exercise(body.exercise)
    side = body.side if ex.sided and body.side in ("l", "r") else None
    if ex.sided and side is None:
        side = "r"
    a = Assignment(patient_id=p.id, doctor_id=d.id, exercise=body.exercise, side=side, sets=body.sets, reps=body.reps,
                   per_week=body.per_week, notes=body.notes[:1000])
    s.add(a)
    s.commit()
    audit(s, d.id, "assignment_added", f"{p.username}:{body.exercise}", patient_id=p.id)
    return assignment_json(a)


class AssignPatch(BaseModel):
    sets: int | None = Field(None, ge=1, le=10)
    reps: int | None = Field(None, ge=1, le=50)
    per_week: int | None = Field(None, ge=1, le=14)
    notes: str | None = Field(None, max_length=1000)
    active: bool | None = None
    side: str | None = Field(None, pattern="^(l|r)$")


@app.patch("/api/assignments/{aid}")
def edit_assignment(aid: int, body: AssignPatch, d: User = Depends(doctor_only), s=Depends(db)):
    a = s.get(Assignment, aid)
    if not a or a.doctor_id != d.id:
        raise HTTPException(404, "Not found")
    p = patient_of(s, d, a.patient_id)
    if body.active and not a.active and not available(s, a.exercise):
        raise HTTPException(400, "This exercise is not published right now - publish (or restore) it first")
    ch = body.model_dump(exclude_none=True)
    if "side" in ch and not get_exercise(a.exercise).sided:
        ch.pop("side")                       # a two-sided exercise has no side
    before = dict(sets=a.sets, reps=a.reps, per_week=a.per_week, side=a.side, notes=a.notes, active=a.active)
    for k, v in ch.items():
        setattr(a, k, v.strip() if isinstance(v, str) else v)
    s.commit()
    changed = [f"{k}:{before[k]}->{getattr(a, k)}" for k in ch if k != "notes" and before.get(k) != getattr(a, k)]
    if "notes" in ch and before["notes"] != a.notes:
        changed.append("notes")
    if changed:
        audit(s, d.id, "assignment_edited", f"{p.username}:{a.exercise}:{','.join(changed)}"[:300], patient_id=p.id)
    return assignment_json(a)


def available(s, key: str) -> bool:
    """Can patients do this exercise now? Built-in: yes; doctor-created: published, with its models."""
    if key in EXERCISES:
        return True
    from .custom import custom_of, usable
    cx = custom_of(s, key)
    return cx is not None and cx.status == "published" and usable(cx)


@app.delete("/api/assignments/{aid}")
def remove_assignment(aid: int, d: User = Depends(doctor_only), s=Depends(db)):
    """Remove an exercise from the patient's program. Sessions already done stay in the patient's history."""
    a = s.get(Assignment, aid)
    if not a or a.doctor_id != d.id:
        raise HTTPException(404, "Not found")
    p = patient_of(s, d, a.patient_id)
    s.query(ExSession).filter(ExSession.assignment_id == a.id).update({ExSession.assignment_id: None})
    s.delete(a)
    s.commit()
    audit(s, d.id, "assignment_removed", f"{p.username}:{a.exercise}", patient_id=p.id)
    return dict(ok=True)


PATIENT_DELETE_HOURS = 24      # a patient may delete (redo) their own session this long after it; doctors any time


@app.delete("/api/sessions/{sid}")
def delete_session(sid: int, u: User = Depends(current_user), s=Depends(db)):
    """Delete a session: the patient's own within PATIENT_DELETE_HOURS (to redo a failed one), or any session of a
    doctor's patient. It disappears everywhere at once and is erased for good after the retention period
    (app/server/privacy.py). Logged in the audit log."""
    x = s.get(ExSession, sid)
    if not x:
        raise HTTPException(404, "Not found")
    owner = s.get(User, x.patient_id)
    is_doctor = u.role == "doctor" and owner.doctor_id == u.id
    if not (is_doctor or u.id == x.patient_id):
        raise HTTPException(404, "Not found")
    if is_doctor:
        patient_of(s, u, owner.id)
    if not is_doctor and (x.ended or x.started) < now() - dt.timedelta(hours=PATIENT_DELETE_HOURS):
        raise HTTPException(403, f"You can delete a session for {PATIENT_DELETE_HOURS} hours after it - ask your doctor to delete an older one.")
    x.deleted_at = now()
    audit(s, u.id, "session_deleted", f"{owner.username}:{x.exercise}:{sid}:{x.reps} reps", patient_id=owner.id)
    return dict(ok=True)


@app.get("/api/sessions/{sid}")
def get_session(sid: int, u: User = Depends(current_user), s=Depends(db)):
    x = s.get(ExSession, sid)
    if not x:
        raise HTTPException(404, "Not found")
    if u.id != x.patient_id:                     # not one's own: only the patient's doctor
        if u.role != "doctor":
            raise HTTPException(404, "Not found")
        audit(s, u.id, "session_viewed", str(sid), patient_id=patient_of(s, u, x.patient_id).id)
    return session_json(x, detail=True)


@app.get("/api/patients/{pid}/progress")
def progress(pid: int, u: User = Depends(current_user), s=Depends(db)):
    if u.role == "doctor":
        audit(s, u.id, "progress_viewed", patient_id=patient_of(s, u, pid).id)
    elif u.id != pid:
        raise HTTPException(404, "Not found")
    from .progress import progress_report
    return progress_report(s, pid)


@app.get("/api/patients/{pid}/report.pdf")
def report_pdf(pid: int, request: Request, u: User = Depends(current_user), s=Depends(db)):
    limiter.check(f"report:{u.id}", 20, 60)
    if u.role == "doctor":
        p = patient_of(s, u, pid)
    elif u.id == pid and u.role == "patient":
        p = s.get(User, pid)
    else:
        raise HTTPException(404, "Not found")
    from .reports import patient_pdf
    pdf = patient_pdf(s, p)
    audit(s, u.id, "report_pdf", p.username, patient_id=p.id)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="rehabnet_{p.username}.pdf"'})


# ------------------------------------------------------------------ patient
@app.get("/api/my/assignments")
def my_assignments(u: User = Depends(current_user), s=Depends(db)):
    asg = s.query(Assignment).filter(Assignment.patient_id == u.id, Assignment.active.is_(True)).all()
    out = []
    for a in asg:
        if not available(s, a.exercise):      # e.g. a doctor-created exercise being recorded again
            continue
        done = s.query(ExSession).filter(ExSession.assignment_id == a.id, ExSession.ended.isnot(None),
                                         ExSession.started > now() - dt.timedelta(days=7)).count()
        today = s.query(ExSession).filter(ExSession.assignment_id == a.id, ExSession.ended.isnot(None),
                                          ExSession.started > now().replace(hour=0, minute=0, second=0)).count()
        out.append(dict(**assignment_json(a), done_this_week=done, done_today=today))
    return out


@app.get("/api/my/sessions")
def my_sessions(u: User = Depends(current_user), s=Depends(db)):
    ss = s.query(ExSession).filter(ExSession.patient_id == u.id, ExSession.ended.isnot(None)).order_by(ExSession.started.desc()).limit(100)
    return [session_json(x) for x in ss]


# ------------------------------------------------------------------ live session (WebSocket)
_WS_ACTIVE: dict[int, int] = {}          # user id -> open live sessions
_SOURCES = {"camera", "video", "sample", "file"}
_VIEWS = {"front", "45°", "side", "profile", "half-profile"}


def _origin_ok(ws: WebSocket) -> bool:
    """Only the app's own pages may open a live session (cross-site WebSocket hijacking)."""
    origin = ws.headers.get("origin")
    if not origin:
        return True                                  # non-browser clients send no Origin
    allowed = {x.strip().rstrip("/") for x in os.environ.get("REHABNET_ALLOWED_ORIGINS", "").split(",") if x.strip()}
    host = ws.headers.get("host", "")
    return origin.rstrip("/") in allowed or origin.split("://", 1)[-1].rstrip("/") == host


def _vis_ok(v) -> bool:
    """33 visibility scores, numbers in 0..1."""
    return isinstance(v, list) and len(v) == 33 and all(
        isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and 0 <= x <= 1 for x in v)


def _frame_ok(w) -> bool:
    """33 landmarks x [x, y, z] in metres, finite and within +-10 m (or None: no person)."""
    if w is None:
        return True
    if not isinstance(w, list) or len(w) != 33:
        return False
    for p in w:
        if not isinstance(p, list) or len(p) != 3:
            return False
        for v in p:
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or abs(v) > 10:
                return False
    return True


@app.websocket("/ws/session")
async def ws_session(ws: WebSocket):
    """Protocol (JSON text frames). Sign-in: the session cookie, or "token" in the start message (API clients).
    client -> {"type":"start", "assignment_id":.. | "exercise":..,"side":..,"target":.., "source":"camera"|"video"}
    client -> {"type":"frame","t":ms,"w":[[x,y,z]*33] | null,"v":[33 x 0..1] | null,"view":"front"|...}
              (MediaPipe world landmarks; v = how well each is seen, 0 = outside the picture: counting pauses while
              the joints the exercise is counted on are not seen)
    client -> {"type":"end"}
    server -> {"type":"ready",...} / {"type":"tick"|"rep_counted"|"rep_scored"|"no_person",...} / {"type":"summary",...}
    Limits: own origin only, messages <= 64 KB, <= WS_MAX_FPS messages/s (faster senders wait), <= WS_MAX_FRAMES frames
    and WS_MAX_MINUTES per session, <= WS_MAX_PER_USER sessions at once.
    """
    if not _origin_ok(ws):
        await ws.close(code=1008)
        seclog.warning(json.dumps(dict(event="ws_origin_blocked", origin=ws.headers.get("origin"), ip=client_ip(ws))))
        return
    await ws.accept()
    s = SessionLocal()
    live = rec = None
    discard = False
    uid = None
    views = {}

    async def fail(message):
        await ws.send_text(json.dumps(dict(type="error", message=message)))

    try:
        raw = await ws.receive_text()
        if len(raw) > WS_MAX_MESSAGE_BYTES:
            await fail("Message too large")
            return
        msg = json.loads(raw)
        tok, _ = token_of(ws)
        found = session_user(s, msg.get("token") or tok) if msg.get("type") == "start" else None
        if found is None:
            await fail("Please sign in again")
            return
        u, _a = found
        if pending_requirement(u):
            await fail(pending_requirement(u)["message"])
            return
        if u.role == "admin":
            await fail("Administrators cannot record sessions.")
            return
        if limiter.hit(f"ws-start:{u.id}", 10, 60):
            await fail("Too many sessions started - wait a minute.")
            return
        if _WS_ACTIVE.get(u.id, 0) >= WS_MAX_PER_USER:
            await fail("You already have a live session open - close it first.")
            return
        uid = u.id
        _WS_ACTIVE[uid] = _WS_ACTIVE.get(uid, 0) + 1
        a = None
        if msg.get("assignment_id"):
            try:
                a = s.get(Assignment, int(msg["assignment_id"]))
            except (TypeError, ValueError):
                a = None
            if not a or a.patient_id != u.id:
                await fail("Exercise not found")
                return
            exn, side, target = a.exercise, a.side, a.reps * a.sets
        else:
            exn, side = msg.get("exercise"), msg.get("side")
            try:
                target = int(msg.get("target", 10))
            except (TypeError, ValueError):
                target = 10
            target = min(max(target, 1), 500)
            if side not in ("l", "r", None):
                side = None
        from .custom import can_use
        if not isinstance(exn, str) or not is_known(exn) or not can_use(s, u, exn, a):
            await fail("Unknown exercise")
            return
        personal = pth = pq = None
        b = s.query(Baseline).filter(Baseline.patient_id == u.id, Baseline.exercise == exn, Baseline.side == side).order_by(Baseline.created.desc()).first()
        if b is not None:
            from .baseline import model_from_baseline, personal_thresholds, quality_from_baseline
            bdata = sec.decrypt_json(b.data_enc)
            personal, pth = model_from_baseline(exn, side, bdata), personal_thresholds(exn, side, bdata)
            pq = quality_from_baseline(exn, side, bdata)
        live = LiveSession(exn, side, target, personal_model=personal, thresholds=pth, personal_quality=pq)
        source = msg.get("source") if msg.get("source") in _SOURCES else "camera"
        rec = ExSession(patient_id=u.id, assignment_id=a.id if a else None, exercise=exn, side=live.side,
                        target_reps=target, source=source)
        s.add(rec)
        s.commit()
        await ws.send_text(json.dumps(dict(type="ready", session_id=rec.id, exercise=exn, name=exercise_name(exn),
                                           side=live.side, target=target, personal=personal is not None,
                                           max_minutes=WS_MAX_MINUTES)))
        last_tick = 0.0
        started = time.monotonic()
        window, window_start, frames = 0, time.monotonic(), 0
        while True:
            raw = await ws.receive_text()
            if len(raw) > WS_MAX_MESSAGE_BYTES:
                await fail("Message too large")
                break
            if time.monotonic() - started > WS_MAX_MINUTES * 60:
                await fail(f"Sessions end after {WS_MAX_MINUTES} minutes - your repetitions are saved.")
                break
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(m, dict):
                continue
            if m.get("type") == "frame":
                t0 = time.monotonic()
                if t0 - window_start >= 1.0:
                    window, window_start = 0, t0
                window += 1
                if window > WS_MAX_FPS:              # flood guard: slow the sender down instead of losing frames
                    await asyncio.sleep(max(0.0, 1.0 - (t0 - window_start)))
                    window, window_start = 1, time.monotonic()
                frames += 1
                if frames > WS_MAX_FRAMES:
                    await fail("This session is too long - your repetitions are saved.")
                    break
                t, w = m.get("t", 0), m.get("w")
                if not isinstance(t, (int, float)) or isinstance(t, bool) or not math.isfinite(t) or not _frame_ok(w):
                    continue
                v = m.get("view")
                if isinstance(v, str) and v in _VIEWS:
                    views[v] = views.get(v, 0) + 1
                vis = m.get("v")
                if not _vis_ok(vis):
                    vis = None
                evs = live.add_frame(float(t), w, vis)
                out = [e for e in evs if e["type"] != "tick"]
                ticks = [e for e in evs if e["type"] == "tick"]
                if ticks and float(t) - last_tick >= 100:
                    out.append(ticks[-1])
                    last_tick = float(t)
                for e in out:
                    await ws.send_text(json.dumps(e))
            elif m.get("type") == "end":
                break
            elif m.get("type") == "discard":          # "Start over": nothing of this session is kept
                discard = True
                break
    except (WebSocketDisconnect, ValueError):
        pass
    finally:
        if uid is not None:
            _WS_ACTIVE[uid] = max(0, _WS_ACTIVE.get(uid, 1) - 1)
        if rec is not None and not discard:           # consent withdrawn (or account closed) during the session: keep nothing
            withdrawn, closed = s.query(User.consent_withdrawn, User.closed_at).filter(User.id == uid).one()
            discard = withdrawn is not None or closed is not None
        if discard and rec is not None:
            s.delete(rec)
            s.commit()
            audit(s, uid, "session_discarded", patient_id=uid if u.role == "patient" else None, detail=f"{rec.exercise}:{len(live.results) if live else 0} reps")
            try:
                await ws.send_text(json.dumps(dict(type="summary", session_id=None, reps=0, discarded=True)))
                await ws.close()
            except Exception:
                pass
        elif live is not None and rec is not None:
            n_before = len(live.results)
            res = live.finish()
            sm = res["summary"]
            rec.ended = now()
            rec.reps = sm.get("reps", 0)
            rec.mean_score = round(sm["mean_score"], 1) if sm.get("reps") else None
            rec.consistency = round(sm["consistency"], 1) if sm.get("reps") else None
            f = sm.get("factors", {})
            rec.rom_score = round(f["rom"], 1) if f.get("rom") is not None else None
            rec.stability_score = round(f["stability"], 1) if f.get("stability") is not None else None
            rec.weakest = sm.get("weakest")
            rec.camera_view = max(views, key=views.get) if views else None
            rec.side = live.side
            rec.data_enc = sec.encrypt_json(res)
            if rec.reps == 0:
                s.delete(rec)
            s.commit()
            try:
                for r in [r for r in live.results[n_before:] if not r.get("not_counted")]:   # scored only at the end
                    await ws.send_text(json.dumps(dict(type="rep_scored", **r)))
                await ws.send_text(json.dumps(dict(type="summary", session_id=rec.id if rec.reps else None, **sm)))
                await ws.close()
            except Exception:
                pass
        s.close()


# ------------------------------------------------------------------ baseline (Milestone 4, reworked in Milestone 9)
class BaselineIn(BaseModel):
    reps: list[int] | None = None     # repetition numbers the doctor approved; None = all except outliers


@app.get("/api/patients/{pid}/baseline/{sid}/suggest")
def suggest_baseline(pid: int, sid: int, d: User = Depends(doctor_only), s=Depends(db)):
    """The repetitions of a session that would be used by default (all except outliers), for the doctor to review."""
    p = patient_of(s, d, pid)
    x = s.get(ExSession, sid)
    if not x or x.patient_id != p.id:
        raise HTTPException(404, "Session not found")
    audit(s, d.id, "baseline_viewed", str(sid), patient_id=p.id)
    from .baseline import select_baseline_reps
    data = sec.decrypt_json(x.data_enc) or {}
    reps, segs = data.get("reps", []), data.get("segments", [])
    keep = select_baseline_reps(segs, x.exercise, x.side) if len(segs) == len(reps) else list(range(len(reps)))
    return dict(reps=[reps[i]["n"] for i in keep], total=len(reps))


@app.post("/api/patients/{pid}/baseline/{sid}")
def set_baseline(pid: int, sid: int, body: BaselineIn | None = None, d: User = Depends(doctor_only), s=Depends(db)):
    """Doctor marks a supervised session as the patient's personal reference for that exercise and approves its
    repetitions. Replaces any earlier baseline of that exercise and side."""
    p = patient_of(s, d, pid)
    x = s.get(ExSession, sid)
    if not x or x.patient_id != p.id:
        raise HTTPException(404, "Session not found")
    from .custom import custom_of, usable
    cx = custom_of(s, x.exercise)
    if cx is not None and not usable(cx):
        raise HTTPException(400, "This exercise was deleted or is being recorded again - it cannot be a baseline now")
    from .baseline import MIN_REPS, baseline_from_session
    data = baseline_from_session(sec.decrypt_json(x.data_enc), x.exercise, x.side, keep=body.reps if body else None)
    if data is None:
        raise HTTPException(400, f"A baseline needs at least {MIN_REPS} approved repetitions from this session")
    data["session_id"] = sid
    s.query(Baseline).filter(Baseline.patient_id == p.id, Baseline.exercise == x.exercise, Baseline.side == x.side).delete()
    b = Baseline(patient_id=p.id, exercise=x.exercise, side=x.side, data_enc=sec.encrypt_json(data))
    s.add(b)
    s.commit()
    audit(s, d.id, "baseline_set", f"{p.username}:{x.exercise}:{sid}:{len(data['reps'])}", patient_id=p.id)
    return dict(ok=True, reps=len(data["reps"]), baseline=baseline_json(b))


def _baseline_of(s, p: User, bid: int) -> Baseline:
    b = s.get(Baseline, bid)
    if not b or b.patient_id != p.id:
        raise HTTPException(404, "Baseline not found")
    return b


def _proposed_baseline(s, b: Baseline):
    """(suggestion, new baseline data) - the repetitions of the sessions that triggered the suggestion, except
    outliers, repetitions the doctor marked incorrect and half repetitions (app/server/baseline.py)."""
    from .baseline import MIN_REPS, baseline_from_sessions
    up = baseline_update(s, b)
    if up is None:
        raise HTTPException(409, "No update is suggested for this baseline any more")
    drop = {(lb.session_id, lb.rep_n) for lb in s.query(RepLabel).filter(RepLabel.session_id.in_(up["sessions"]),
                                                                         RepLabel.label == 0).all()}
    data = baseline_from_sessions(up["_data"], b.exercise, b.side, drop=drop)
    if data is None:
        raise HTTPException(400, f"Those sessions have fewer than {MIN_REPS} usable repetitions - set the baseline from one session instead")
    return up, data


@app.get("/api/patients/{pid}/baselines/{bid}/update")
def preview_baseline_update(pid: int, bid: int, d: User = Depends(doctor_only), s=Depends(db)):
    """What accepting the suggestion would save - shown to the doctor before they accept it."""
    p = patient_of(s, d, pid)
    b = _baseline_of(s, p, bid)
    up, data = _proposed_baseline(s, b)
    audit(s, d.id, "baseline_viewed", b.exercise, patient_id=p.id)
    old = sec.decrypt_json(b.data_enc) or {}
    return dict(sessions=up["sessions"], reps=len(data["reps"]), count_rom=data["count_rom"],
                old_count_rom=old.get("count_rom"), recent_rom=up["recent_rom"])


@app.post("/api/patients/{pid}/baselines/{bid}/update")
def accept_baseline_update(pid: int, bid: int, d: User = Depends(doctor_only), s=Depends(db)):
    """The doctor accepts the suggested update (Milestone 12): a new baseline from the repetitions of the sessions
    that triggered it. Replaces the old one, which is remembered as updated_from."""
    p = patient_of(s, d, pid)
    b = _baseline_of(s, p, bid)
    up, data = _proposed_baseline(s, b)
    old = sec.decrypt_json(b.data_enc) or {}
    data.update(session_id=up["sessions"][-1], session_ids=up["sessions"],
                updated_from=dict(created=b.created.isoformat() + "Z", count_rom=old.get("count_rom"),
                                  session_id=old.get("session_id")))
    s.query(Baseline).filter(Baseline.patient_id == p.id, Baseline.exercise == b.exercise, Baseline.side == b.side).delete()
    nb = Baseline(patient_id=p.id, exercise=b.exercise, side=b.side, data_enc=sec.encrypt_json(data))
    s.add(nb)
    s.commit()
    audit(s, d.id, "baseline_updated", f"{p.username}:{b.exercise}:{','.join(map(str, up['sessions']))}:{len(data['reps'])}", patient_id=p.id)
    return dict(ok=True, reps=len(data["reps"]), baseline=baseline_json(nb))


@app.post("/api/patients/{pid}/baselines/{bid}/dismiss")
def dismiss_baseline_update(pid: int, bid: int, d: User = Depends(doctor_only), s=Depends(db)):
    """Not now: the suggestion comes back only after UPDATE_SESSIONS newer sessions are again clearly beyond it."""
    p = patient_of(s, d, pid)
    b = _baseline_of(s, p, bid)
    data = sec.decrypt_json(b.data_enc) or {}
    up = baseline_update(s, b, data)
    if up is None:
        return dict(ok=True)
    data["update_dismissed_through"] = max(up["sessions"])
    b.data_enc = sec.encrypt_json(data)
    s.commit()
    audit(s, d.id, "baseline_update_dismissed", f"{p.username}:{b.exercise}:{max(up['sessions'])}", patient_id=p.id)
    return dict(ok=True)


@app.delete("/api/patients/{pid}/baseline/{exercise}")
def clear_baseline(pid: int, exercise: str, d: User = Depends(doctor_only), s=Depends(db)):
    p = patient_of(s, d, pid)
    n = s.query(Baseline).filter(Baseline.patient_id == p.id, Baseline.exercise == exercise).delete()
    s.commit()
    audit(s, d.id, "baseline_cleared", f"{p.username}:{exercise}", patient_id=p.id)
    return dict(ok=True, removed=n)


# ------------------------------------------------------------------ static web app
@app.get("/api/health")
def health():
    return dict(ok=True, time=now().isoformat())


# ------------------------------------------------------------------ request pipeline: limits, CSRF, HTTPS, headers
CSP = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self' ws: wss:; worker-src 'self' blob:; "
       "font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
_UPLOAD_PATHS = ("/recordings",)
_LOCAL = {"localhost", "127.0.0.1", "::1", "testserver"}


class BodyLimit:
    """Reject request bodies over the limit while they arrive (also without a Content-Length header): 1 MB, 12 MB for
    exercise recordings. Pure ASGI so large bodies are never buffered."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = MAX_UPLOAD_BYTES if scope["path"].endswith(_UPLOAD_PATHS) else MAX_BODY_BYTES
        cl = dict(scope.get("headers") or []).get(b"content-length")
        if cl is not None and cl.isdigit() and int(cl) > limit:
            return await self._too_large(send)
        seen, over, sent = 0, False, False

        async def capped():
            nonlocal seen, over
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit:
                    over = True
                    raise _TooLarge()
            return msg

        async def guarded_send(message):
            # the framework may turn the interrupted read into its own error response: answer 413 instead
            nonlocal sent
            if over:
                if message["type"] == "http.response.start" and not sent:
                    sent = True
                    await self._too_large(send)
                return
            await send(message)
        try:
            await self.app(scope, capped, guarded_send)
        except _TooLarge:
            if not sent:
                await self._too_large(send)

    @staticmethod
    async def _too_large(send):
        body = b'{"detail":"Request too large"}'
        await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json"),
                                                                              (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


class _TooLarge(Exception):
    pass


@app.middleware("http")
async def security_pipeline(request: Request, call_next):
    path = request.url.path
    host = (request.url.hostname or "").lower()
    # HTTPS only in production (the proxy terminates TLS and sets X-Forwarded-Proto); localhost stays usable
    if _PROD and request.url.scheme == "http" and host not in _LOCAL:
        return RedirectResponse(str(request.url.replace(scheme="https")), status_code=308)
    if path.startswith("/api/"):
        ra = limiter.hit(f"api-ip:{client_ip(request)}", 1200, 60)          # flood guard per address
        if ra:
            return JSONResponse({"detail": "Too many requests - please wait a moment."}, status_code=429,
                                headers={"Retry-After": str(int(ra) + 1)})
        # CSRF: a request authenticated by the cookie must come from the app itself (custom header + same origin)
        if (request.method not in ("GET", "HEAD", "OPTIONS") and not request.headers.get("authorization") and request.cookies.get(COOKIE)
                and path not in ("/api/auth/login", "/api/auth/mfa/verify")):        # these two do not use the cookie
            origin = request.headers.get("origin")
            same = origin is None or origin.split("://", 1)[-1].rstrip("/") == request.headers.get("host", "")
            if request.headers.get("x-requested-with") != "RehabNet" or not same:
                seclog.warning(json.dumps(dict(event="csrf_blocked", path=path, origin=origin, ip=client_ip(request))))
                return JSONResponse({"detail": "Request blocked"}, status_code=403)
    resp = await call_next(request)
    h = resp.headers
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "no-referrer"
    h["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=(), payment=()"
    h["Cross-Origin-Opener-Policy"] = "same-origin"
    h["Cross-Origin-Resource-Policy"] = "same-origin"
    if not path.startswith(("/docs", "/redoc")):
        h["Content-Security-Policy"] = CSP
    if request.url.scheme == "https":
        h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if path.startswith("/api/"):
        h["Cache-Control"] = "no-store"
    elif path.startswith("/static/"):
        h["Cache-Control"] = "no-cache"   # always revalidate app code so updates reach users
    return resp


app.add_middleware(BodyLimit)
app.add_middleware(ClientInfo)


@app.exception_handler(HTTPException)
async def http_err(request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content=dict(detail=exc.detail), headers=getattr(exc, "headers", None))


# doctor-created exercises (Milestone 8): routes + the exercises built so far
from . import custom as _custom  # noqa: E402

_custom.install(app)
_s0 = SessionLocal()
_custom.load_registry(_s0)
_s0.close()

# data protection: consent, My data, the administrator's pages; erases what is past its retention period
from . import privacy as _privacy  # noqa: E402

_privacy.install(app)
_privacy.start_retention()

app.mount("/vendor", StaticFiles(directory=os.path.join(WEB_DIR, "vendor")), name="vendor")
app.mount("/media", StaticFiles(directory=os.path.join(WEB_DIR, "media")), name="media")
app.mount("/static", StaticFiles(directory=os.path.join(WEB_DIR, "static")), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(WEB_DIR, "index.html"), headers={"Cache-Control": "no-cache"})
