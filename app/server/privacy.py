"""Data protection (DPDP Act 2023, DPDP Rules 2025): consent, the patient's rights ("My data"), the administrator's
work on requests and breach notices, and erasure after the retention period. docs/DATA_PROTECTION.md maps each rule
to the code.

Three states stop a patient's data from being used:
  consent withdrawn  the patient can still sign in (My data, agree again); no sessions, and their doctor cannot open
                     the record. Erased RETENTION_DAYS later unless the patient agrees again.
  account closed     an erasure request the administrator approved: no sign-in, hidden from the doctor, erased
                     RETENTION_DAYS later.
  session deleted    hidden everywhere at once (app/server/db.py filters it out of every query), erased
                     RETENTION_DAYS later.
Why not at once: rule 8(3) requires personal data, traffic data and logs to be kept for at least one year.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
import secrets
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import security as sec
from .config import MIN_AGE, RETENTION_DAYS, privacy_contact
from .db import (Assignment, AuditLog, AuthSession, Baseline, Breach, BreachRecipient, ConsentEvent, DataRequest, RepLabel,
                 SessionLocal, User, now)
from .db import Session as ExSession
from .privacy_notice import NOTICE_VERSION, NOTICES, notice
from .ratelimit import limiter

ANSWER_DAYS = 90              # rule 14(3): requests and complaints are answered within 90 days
KINDS = ("correction", "erasure", "complaint")
FIELD_TEXT = {"full_name": "Name", "birth_year": "Year of birth", "condition": "Condition"}
log = logging.getLogger("rehabnet.privacy")


def iso(t: dt.datetime | None) -> str | None:
    return t.isoformat() + "Z" if t else None


# ------------------------------------------------------------------ consent state
def consent_state(u: User) -> str | None:
    """'given' | 'needed' (never asked, or the notice changed) | 'withdrawn'; None for doctors and administrators."""
    if u.role != "patient":
        return None
    if u.consent_withdrawn:
        return "withdrawn"
    return "given" if u.consent_version == NOTICE_VERSION else "needed"


def age_problem(birth_year: int | None) -> str | None:
    """Why this year of birth cannot be accepted, or None. Only the year is stored, so somebody who turns 18 later this
    year passes here: the patient also declares being 18 or older when they consent."""
    if birth_year is None:
        return None
    if not 1900 <= birth_year <= now().year:
        return "Enter a valid year of birth."
    if now().year - birth_year < MIN_AGE:
        return f"RehabNet is only for adults ({MIN_AGE} years or older)."
    return None


def data_open(u: User) -> bool:
    """May this patient's health data be used and shown to their doctor?"""
    return u.closed_at is None and u.consent_withdrawn is None


# ------------------------------------------------------------------ erasure
def close_account(s, u: User):
    """An approved erasure request: no sign-in and hidden from the doctor from now on, erased after RETENTION_DAYS."""
    u.closed_at = now()
    u.erase_on = u.closed_at + dt.timedelta(days=RETENTION_DAYS)
    s.query(AuthSession).filter(AuthSession.user_id == u.id).update({"revoked": True}, synchronize_session=False)


def _erase_session_rows(s, ids: list[int]):
    if ids:
        s.query(RepLabel).filter(RepLabel.session_id.in_(ids)).delete(synchronize_session=False)
        s.query(ExSession).filter(ExSession.id.in_(ids)).delete(synchronize_session=False)


def erase_user(s, u: User):
    """Erase a patient's record for good. An empty, nameless row stays so that the access log still adds up."""
    uname = u.username
    ids = [i for (i,) in s.query(ExSession.id).filter(ExSession.patient_id == u.id).execution_options(include_deleted=True)]
    _erase_session_rows(s, ids)
    for model in (Baseline, Assignment):
        s.query(model).filter(model.patient_id == u.id).delete(synchronize_session=False)
    s.query(AuthSession).filter(AuthSession.user_id == u.id).delete(synchronize_session=False)
    for r in s.query(DataRequest).filter(DataRequest.user_id == u.id):      # that it was asked and answered stays
        r.message, r.changes, r.response = "", None, None
    s.query(ConsentEvent).filter(ConsentEvent.user_id == u.id).update({"ip": None, "user_agent": None}, synchronize_session=False)
    # entries that name the patient in the text are tied to the row, so that scrub_log can find them later
    for a in s.query(AuditLog).filter(AuditLog.patient_id.is_(None), AuditLog.detail.startswith(uname, autoescape=True)):
        if a.detail == uname or a.detail.startswith(uname + ":"):
            a.patient_id = u.id
    u.username, u.full_name = f"erased-{u.id}-{secrets.token_hex(4)}", "Erased account"
    u.condition = u.birth_year = u.nominee = u.totp_secret = u.totp_pending = u.doctor_id = None
    u.pw_hash, u.mfa_enabled = sec.hash_password(secrets.token_urlsafe(24)), False
    u.closed_at = u.closed_at or now()
    u.erase_on, u.erased_at = None, now()


def erase_due(s) -> dict:
    """Erase everything whose retention period is over. Safe to run at any time and as often as wanted."""
    t = now()
    cutoff = t - dt.timedelta(days=RETENTION_DAYS)
    ids = [i for (i,) in s.query(ExSession.id).filter(ExSession.deleted_at < cutoff).execution_options(include_deleted=True)]
    _erase_session_rows(s, ids)
    users = s.query(User).filter(User.erase_on <= t, User.erased_at.is_(None)).all()
    for u in users:
        erase_user(s, u)
    # the access log of an erased patient keeps who and when, but loses names and addresses once it is a year old
    erased = [i for (i,) in s.query(User.id).filter(User.erased_at.isnot(None))]
    if erased:
        s.query(AuditLog).filter((AuditLog.user_id.in_(erased)) | (AuditLog.patient_id.in_(erased)), AuditLog.at < cutoff).update(
            {"detail": "", "ip": None, "user_agent": None}, synchronize_session=False)
    if ids or users:
        s.add(AuditLog(user_id=None, action="retention_erased", detail=f"{len(ids)} deleted session(s), {len(users)} account(s)"))
    s.commit()
    return dict(sessions=len(ids), accounts=len(users))


def _retention_loop(every_hours: float = 12.0):
    while True:
        time.sleep(every_hours * 3600)
        run_retention()


def run_retention():
    s = SessionLocal()
    try:
        return erase_due(s)
    except Exception:                       # never take the server down; the next run tries again
        s.rollback()
        log.exception("erasure of expired data failed")
    finally:
        s.close()


def start_retention():
    run_retention()
    threading.Thread(target=_retention_loop, daemon=True, name="retention").start()


# ------------------------------------------------------------------ JSON views
def _finite(x):
    """NaN and infinity are not JSON: missing values become null in the export."""
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: _finite(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_finite(v) for v in x]
    return x


def request_json(r: DataRequest) -> dict:
    return dict(id=r.id, kind=r.kind, message=r.message or "", changes=json.loads(r.changes) if r.changes else [], status=r.status,
                created=iso(r.created), due=iso(r.due), closed=iso(r.closed), response=r.response or "",
                overdue=r.status == "open" and r.due < now())


def breach_json(b: Breach) -> dict:
    return dict(id=b.id, title=b.title, what=b.what, consequences=b.consequences, measures=b.measures, advice=b.advice,
                discovered=iso(b.discovered), sent=iso(b.created))


ACCESS_TEXT = {   # what a patient reads in "Who opened my record"
    "patient_viewed": "Opened your record", "progress_viewed": "Opened your record", "session_viewed": "Opened a session",
    "report_pdf": "Downloaded your report", "baseline_viewed": "Opened your record", "assignment_added": "Prescribed an exercise",
    "assignment_edited": "Changed a prescription", "assignment_removed": "Removed a prescription", "session_deleted": "Deleted a session",
    "session_labelled": "Marked repetitions as correct or incorrect", "baseline_set": "Set your personal baseline",
    "baseline_updated": "Updated your personal baseline", "baseline_update_dismissed": "Changed your personal baseline",
    "baseline_cleared": "Cleared your personal baseline", "patient_password_reset": "Reset your password",
    "patient_created": "Created your account", "request_answered": "Answered your request", "account_closed": "Closed your account",
}


def access_history(s, u: User, limit: int | None = 30) -> list[dict]:
    """Who else opened or changed this patient's record, newest first. Opening one page makes several entries: the same
    person doing the same thing within 10 minutes is shown once."""
    q = (s.query(AuditLog).filter(AuditLog.patient_id == u.id, AuditLog.user_id.isnot(None), AuditLog.user_id != u.id,
                                  AuditLog.action.in_(ACCESS_TEXT)).order_by(AuditLog.at.desc(), AuditLog.id.desc()))
    people, out, last = {}, [], {}
    for a in q.limit(2000):
        if a.user_id not in people:
            w = s.get(User, a.user_id)
            people[a.user_id] = (w.full_name, w.role) if w else ("Unknown", "")
        key = (a.user_id, ACCESS_TEXT[a.action])
        if key in last and last[key] - a.at < dt.timedelta(minutes=10):
            last[key] = a.at
            continue
        last[key] = a.at
        out.append(dict(at=iso(a.at), who=people[a.user_id][0], role=people[a.user_id][1], what=ACCESS_TEXT[a.action]))
        if limit and len(out) == limit:
            break
    return out


def export_data(s, u: User) -> dict:
    """Everything stored about the patient, readable (Act s.11), sessions they deleted included until they are erased."""
    from rehabnet.core.exercises import exercise_name
    doctor = s.get(User, u.doctor_id) if u.doctor_id else None
    sessions = []
    for x in (s.query(ExSession).filter(ExSession.patient_id == u.id, ExSession.ended.isnot(None)).order_by(ExSession.started)
              .execution_options(include_deleted=True)):
        sessions.append(dict(id=x.id, exercise=exercise_name(x.exercise), side=x.side, started=iso(x.started), ended=iso(x.ended),
                             deleted=iso(x.deleted_at), repetitions=x.reps, target=x.target_reps, score=x.mean_score,
                             consistency=x.consistency, range_of_motion_score=x.rom_score, stability_score=x.stability_score,
                             weakest=x.weakest, camera_view=x.camera_view, source=x.source,
                             doctor_judgements={str(lb.rep_n): ("correct" if lb.label else "incorrect") for lb in
                                                s.query(RepLabel).filter(RepLabel.session_id == x.id)},
                             measurements=sec.decrypt_json(x.data_enc)))
    return _finite(dict(
        about="Everything RehabNet stores about you, in a format other software can read.", exported=iso(now()),
        profile=dict(name=u.full_name, username=u.username, year_of_birth=u.birth_year, condition=u.condition, doctor=doctor.full_name if doctor else None,
                     account_created=iso(u.created), two_factor_sign_in=u.mfa_enabled),
        nominee=json.loads(u.nominee) if u.nominee else None,
        consent=[dict(at=iso(c.at), action=c.action, notice_version=c.version, language=c.language, ip=c.ip, device=c.user_agent) for c in
                 s.query(ConsentEvent).filter(ConsentEvent.user_id == u.id).order_by(ConsentEvent.id)],
        prescriptions=[dict(exercise=exercise_name(a.exercise), side=a.side, sets=a.sets, repetitions=a.reps, per_week=a.per_week, notes=a.notes,
                            active=a.active, created=iso(a.created)) for a in s.query(Assignment).filter(Assignment.patient_id == u.id)],
        baselines=[dict(exercise=exercise_name(b.exercise), side=b.side, created=iso(b.created), data=sec.decrypt_json(b.data_enc)) for b in
                   s.query(Baseline).filter(Baseline.patient_id == u.id)],
        sessions=sessions,
        requests=[request_json(r) for r in s.query(DataRequest).filter(DataRequest.user_id == u.id).order_by(DataRequest.id)],
        who_opened_my_record=access_history(s, u, None),
        account_activity=[dict(at=iso(a.at), event=a.action, ip=a.ip, device=a.user_agent) for a in
                          s.query(AuditLog).filter(AuditLog.user_id == u.id).order_by(AuditLog.id)]))


# ------------------------------------------------------------------ request bodies
class ConsentIn(BaseModel):
    version: str = Field(max_length=20)
    language: str = Field(max_length=5)
    agree: bool
    adult: bool
    birth_year: int | None = None


class NomineeIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    relationship: str = Field(min_length=2, max_length=60)
    contact: str = Field(min_length=5, max_length=120)


class RequestIn(BaseModel):
    kind: str
    message: str = Field("", max_length=2000)
    full_name: str | None = Field(None, max_length=120)
    birth_year: int | None = None
    condition: str | None = Field(None, max_length=200)


class AnswerIn(BaseModel):
    accept: bool = True
    response: str = Field("", max_length=2000)


class BreachIn(BaseModel):
    title: str = Field(min_length=3, max_length=150)
    discovered: dt.datetime
    what: str = Field(min_length=10, max_length=3000)
    consequences: str = Field(min_length=5, max_length=3000)
    measures: str = Field(min_length=5, max_length=3000)
    advice: str = Field(min_length=5, max_length=3000)
    affected: str = Field(pattern="^(everyone|patients|selected)$")
    user_ids: list[int] = Field(default_factory=list, max_length=20000)


class StepIn(BaseModel):
    step: str = Field(pattern="^(certin|board|report)$")
    done: bool


# ------------------------------------------------------------------ API
def install(app):
    from .main import audit, client_ip, current_user, db, user_agent, user_json
    router = APIRouter()

    def patient_only(u: User = Depends(current_user)) -> User:
        if u.role != "patient":
            raise HTTPException(403, "Patients only")
        return u

    def admin_only(u: User = Depends(current_user)) -> User:
        if u.role != "admin":
            raise HTTPException(403, "Administrators only")
        return u

    # ---------------------------------------------------- the notice and consent
    @router.get("/api/privacy_notice")
    def get_notice():
        """Public: anyone may read it before signing in."""
        return notice()

    @router.post("/api/me/consent")
    def give_consent(body: ConsentIn, request: Request, u: User = Depends(patient_only), s=Depends(db)):
        u = s.get(User, u.id)
        if body.version != NOTICE_VERSION:
            raise HTTPException(409, "The privacy notice has changed - please read it again.")
        if body.language not in NOTICES:
            raise HTTPException(400, "Unknown language")
        if not body.agree:
            raise HTTPException(400, "Tick the box to agree, or sign out.")
        if not body.adult:
            raise HTTPException(400, f"RehabNet is only for adults ({MIN_AGE} years or older).")
        year = u.birth_year if u.birth_year is not None else body.birth_year
        if year is None:
            raise HTTPException(400, "Enter your year of birth.")
        problem = age_problem(year)
        if problem:
            audit(s, u.id, "consent_refused_age", patient_id=u.id)
            raise HTTPException(400, problem)
        u.birth_year = year
        u.consent_version, u.consent_at, u.consent_withdrawn, u.erase_on = NOTICE_VERSION, now(), None, None
        s.add(ConsentEvent(user_id=u.id, action="given", version=NOTICE_VERSION, language=body.language, ip=client_ip(request),
                           user_agent=user_agent(request)))
        audit(s, u.id, "consent_given", f"notice {NOTICE_VERSION} ({body.language})", patient_id=u.id)
        return user_json(u)

    @router.post("/api/me/consent/withdraw")
    def withdraw_consent(request: Request, u: User = Depends(patient_only), s=Depends(db)):
        u = s.get(User, u.id)
        if u.consent_version is None or u.consent_withdrawn is not None:
            raise HTTPException(409, "There is no consent to withdraw.")
        u.consent_withdrawn = now()
        u.erase_on = u.consent_withdrawn + dt.timedelta(days=RETENTION_DAYS)
        s.add(ConsentEvent(user_id=u.id, action="withdrawn", version=u.consent_version, language=None, ip=client_ip(request),
                           user_agent=user_agent(request)))
        audit(s, u.id, "consent_withdrawn", patient_id=u.id)
        return user_json(u)

    # ---------------------------------------------------- My data
    @router.get("/api/me/data")
    def my_data(u: User = Depends(patient_only), s=Depends(db)):
        u = s.get(User, u.id)
        doctor = s.get(User, u.doctor_id) if u.doctor_id else None
        last = s.query(ConsentEvent).filter(ConsentEvent.user_id == u.id, ConsentEvent.action == "given").order_by(ConsentEvent.id.desc()).first()
        done = s.query(ExSession).filter(ExSession.patient_id == u.id, ExSession.ended.isnot(None))
        reqs = s.query(DataRequest).filter(DataRequest.user_id == u.id).order_by(DataRequest.id.desc()).all()
        out = dict(
            profile=dict(full_name=u.full_name, username=u.username, birth_year=u.birth_year, condition=u.condition,
                         doctor=doctor.full_name if doctor else None, created=iso(u.created)),
            holds=dict(prescriptions=s.query(Assignment).filter(Assignment.patient_id == u.id).count(), sessions=done.count(),
                       deleted_sessions=s.query(ExSession).filter(ExSession.patient_id == u.id, ExSession.deleted_at.isnot(None))
                       .execution_options(include_deleted=True).count(),
                       baselines=s.query(Baseline).filter(Baseline.patient_id == u.id).count()),
            consent=dict(state=consent_state(u), at=iso(u.consent_at), version=u.consent_version, withdrawn=iso(u.consent_withdrawn),
                         erase_on=iso(u.erase_on), language=NOTICES[last.language]["name"] if last and last.language in NOTICES else None),
            nominee=json.loads(u.nominee) if u.nominee else None,
            requests=[dict(request_json(r), new=r.status in ("done", "refused") and not r.seen) for r in reqs],
            access=access_history(s, u), contact=privacy_contact() or NOTICES["en"]["contact_default"], retention_days=RETENTION_DAYS, answer_days=ANSWER_DAYS)
        for r in reqs:                                  # the answers are on the screen now
            if r.status in ("done", "refused") and not r.seen:
                r.seen = True
        s.commit()
        return out

    @router.get("/api/me/data/export")
    def my_export(u: User = Depends(patient_only), s=Depends(db)):
        limiter.check(f"export:{u.id}", 10, 3600, "You have downloaded your data several times - try again in an hour.")
        u = s.get(User, u.id)
        audit(s, u.id, "data_exported", patient_id=u.id)
        return Response(json.dumps(export_data(s, u), ensure_ascii=False), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="rehabnet-my-data-{u.username}.json"'})

    @router.put("/api/me/nominee")
    def set_nominee(body: NomineeIn, u: User = Depends(patient_only), s=Depends(db)):
        """Somebody who may use the patient's rights after their death or if they cannot act themselves (Act s.14)."""
        u = s.get(User, u.id)
        val = {k: v.strip() for k, v in body.model_dump().items()}
        if len(val["name"]) < 2 or len(val["relationship"]) < 2 or len(val["contact"]) < 5:
            raise HTTPException(400, "Fill in the name, relationship and contact.")
        u.nominee = json.dumps(val)
        audit(s, u.id, "nominee_set", patient_id=u.id)
        return val

    @router.delete("/api/me/nominee")
    def clear_nominee(u: User = Depends(patient_only), s=Depends(db)):
        u = s.get(User, u.id)
        u.nominee = None
        audit(s, u.id, "nominee_removed", patient_id=u.id)
        return dict(ok=True)

    @router.post("/api/me/requests")
    def make_request(body: RequestIn, u: User = Depends(patient_only), s=Depends(db)):
        if body.kind not in KINDS:
            raise HTTPException(400, "Unknown kind of request")
        limiter.check(f"requests:{u.id}", 20, 86400, "You have sent many requests today - try again tomorrow.")
        u = s.get(User, u.id)
        n_open = s.query(DataRequest).filter(DataRequest.user_id == u.id, DataRequest.kind == body.kind, DataRequest.status == "open").count()
        if n_open and body.kind != "complaint":
            raise HTTPException(409, f"Your last {body.kind} request is still open - cancel it first to send a new one.")
        if n_open >= 5:
            raise HTTPException(409, "You have five open complaints - please wait for an answer.")
        message, changes = body.message.strip(), []
        if body.kind == "complaint" and len(message) < 5:
            raise HTTPException(400, "Describe what went wrong.")
        if body.kind == "correction":
            new = dict(full_name=body.full_name.strip() if body.full_name is not None else None, birth_year=body.birth_year,
                       condition=body.condition.strip() if body.condition is not None else None)
            if new["full_name"] is not None and len(new["full_name"]) < 2:
                raise HTTPException(400, "Enter your full name.")
            problem = age_problem(new["birth_year"])
            if problem:
                raise HTTPException(400, problem)
            changes = [dict(field=k, label=FIELD_TEXT[k], before=getattr(u, k), after=v) for k, v in new.items()
                       if v is not None and (v or None) != (getattr(u, k) or None)]
            if not changes:
                raise HTTPException(400, "Change at least one of the details first.")
        r = DataRequest(user_id=u.id, kind=body.kind, message=message, changes=json.dumps(changes) if changes else None,
                        due=now() + dt.timedelta(days=ANSWER_DAYS))
        s.add(r)
        audit(s, u.id, "request_made", body.kind, patient_id=u.id)
        return request_json(r)

    @router.delete("/api/me/requests/{rid}")
    def cancel_request(rid: int, u: User = Depends(patient_only), s=Depends(db)):
        r = s.get(DataRequest, rid)
        if not r or r.user_id != u.id:
            raise HTTPException(404, "Not found")
        if r.status != "open":
            raise HTTPException(409, "This request has already been answered.")
        r.status, r.closed, r.seen = "cancelled", now(), True
        audit(s, u.id, "request_cancelled", r.kind, patient_id=u.id)
        return request_json(r)

    # ---------------------------------------------------- what the shell shows on every page
    @router.get("/api/me/notices")
    def my_notices(u: User = Depends(current_user), s=Depends(db)):
        """Breach notices not yet confirmed, answers not yet read, and the administrator's open requests."""
        rows = (s.query(Breach).join(BreachRecipient, BreachRecipient.breach_id == Breach.id)
                .filter(BreachRecipient.user_id == u.id, BreachRecipient.seen_at.is_(None)).order_by(Breach.id.desc()).all())
        return dict(breaches=[breach_json(b) for b in rows], contact=privacy_contact() or NOTICES["en"]["contact_default"],
                    replies=s.query(DataRequest).filter(DataRequest.user_id == u.id, DataRequest.seen.is_(False),
                                                        DataRequest.status.in_(("done", "refused"))).count(),
                    open_requests=s.query(DataRequest).filter(DataRequest.status == "open").count() if u.role == "admin" else 0)

    @router.post("/api/me/notices/{bid}/seen")
    def notice_seen(bid: int, u: User = Depends(current_user), s=Depends(db)):
        r = s.query(BreachRecipient).filter(BreachRecipient.breach_id == bid, BreachRecipient.user_id == u.id).first()
        if not r:
            raise HTTPException(404, "Not found")
        if r.seen_at is None:
            r.seen_at = now()
            audit(s, u.id, "breach_notice_seen", str(bid))
        return dict(ok=True)

    # ---------------------------------------------------- administrator: requests
    @router.get("/api/admin/summary")
    def summary(a: User = Depends(admin_only), s=Depends(db)):
        t, op = now(), s.query(DataRequest).filter(DataRequest.status == "open")
        pats = s.query(User).filter(User.role == "patient", User.erased_at.is_(None)).all()
        return dict(open=op.count(), overdue=op.filter(DataRequest.due < t).count(),
                    due_soon=op.filter(DataRequest.due >= t, DataRequest.due < t + dt.timedelta(days=14)).count(),
                    patients=sum(p.closed_at is None for p in pats),
                    consent={k: sum(p.closed_at is None and consent_state(p) == k for p in pats) for k in ("given", "needed", "withdrawn")},
                    waiting_accounts=sum(p.erase_on is not None for p in pats),
                    waiting_sessions=s.query(ExSession).filter(ExSession.deleted_at.isnot(None)).execution_options(include_deleted=True).count(),
                    breaches=s.query(Breach).count())

    @router.get("/api/admin/requests")
    def admin_requests(a: User = Depends(admin_only), s=Depends(db)):
        """Open requests first (the oldest deadline on top), then the 200 most recently answered."""
        op = s.query(DataRequest).filter(DataRequest.status == "open").order_by(DataRequest.due).all()
        cl = s.query(DataRequest).filter(DataRequest.status != "open").order_by(DataRequest.closed.desc()).limit(200).all()
        out = []
        for r in op + cl:
            p = s.get(User, r.user_id)
            d = s.get(User, p.doctor_id) if p.doctor_id else None
            by = s.get(User, r.closed_by) if r.closed_by else None
            out.append(dict(request_json(r), patient=dict(id=p.id, full_name=p.full_name, username=None if p.erased_at else p.username),
                            doctor=d.full_name if d else None, answered_by=by.full_name if by else None))
        if out:
            audit(s, a.id, "requests_viewed", "," + ",".join(str(i) for i in sorted({r["patient"]["id"] for r in out})) + ",", long=True)
        return out

    @router.post("/api/admin/requests/{rid}/answer")
    def answer(rid: int, body: AnswerIn, a: User = Depends(admin_only), s=Depends(db)):
        r = s.get(DataRequest, rid)
        if not r:
            raise HTTPException(404, "Not found")
        if r.status != "open":
            raise HTTPException(409, "This request has already been answered or was cancelled.")
        text = body.response.strip()
        if len(text) < 5 and (r.kind == "complaint" or not body.accept):
            raise HTTPException(400, "Write an answer for the patient." if r.kind == "complaint" else "Tell the patient why you refuse.")
        p = s.get(User, r.user_id)
        if body.accept and r.kind == "correction":
            for c in json.loads(r.changes or "[]"):
                setattr(p, c["field"], c["after"] if c["after"] != "" else None)
        elif body.accept and r.kind == "erasure":
            close_account(s, p)
        r.status, r.response, r.closed, r.closed_by = "done" if body.accept or r.kind == "complaint" else "refused", text or None, now(), a.id
        audit(s, a.id, "request_answered", f"{r.kind}:{r.status}", patient_id=p.id)
        if body.accept and r.kind == "erasure":
            audit(s, a.id, "account_closed", f"erased on {p.erase_on:%Y-%m-%d}", patient_id=p.id)
        return request_json(r)

    # ---------------------------------------------------- administrator: breach notices
    def full_breach(s, b: Breach) -> dict:
        rec = s.query(BreachRecipient, User).join(User, User.id == BreachRecipient.user_id).filter(BreachRecipient.breach_id == b.id).all()
        by = s.get(User, b.created_by)
        return dict(breach_json(b), sent_by=by.full_name if by else None, recipients=len(rec), seen=sum(r.seen_at is not None for r, _ in rec),
                    # they cannot sign in to read it: tell them another way (names only, the contact details are with the doctor)
                    unreachable=[u.full_name for r, u in rec if u.closed_at is not None and u.erased_at is None and r.seen_at is None],
                    certin_at=iso(b.certin_at), certin_due=iso(b.discovered + dt.timedelta(hours=6)), board_at=iso(b.board_at),
                    report_at=iso(b.report_at), report_due=iso(b.discovered + dt.timedelta(hours=72)))

    @router.get("/api/admin/people")
    def people(a: User = Depends(admin_only), s=Depends(db)):
        """Names to choose from (breach notices, access log). No health data."""
        us = s.query(User).filter(User.erased_at.is_(None)).all()
        audit(s, a.id, "people_viewed", str(len(us)))
        return sorted((dict(id=u.id, role=u.role, full_name=u.full_name, username=u.username, closed=u.closed_at is not None) for u in us),
                      key=lambda x: (x["role"], x["full_name"].lower()))

    @router.get("/api/admin/breaches")
    def breaches(a: User = Depends(admin_only), s=Depends(db)):
        return [full_breach(s, b) for b in s.query(Breach).order_by(Breach.id.desc()).all()]

    @router.post("/api/admin/breaches")
    def send_breach(body: BreachIn, a: User = Depends(admin_only), s=Depends(db)):
        """Tell the affected people (rule 7(1)). Each of them sees the notice on every page until they confirm it."""
        limiter.check(f"breach:{a.id}", 20, 3600)
        when = body.discovered
        when = when.astimezone(dt.timezone.utc).replace(tzinfo=None) if when.tzinfo else when
        if when > now() + dt.timedelta(minutes=5):
            raise HTTPException(400, "The time you found out cannot be in the future.")
        texts = {k: getattr(body, k).strip() for k in ("title", "what", "consequences", "measures", "advice")}
        if any(len(v) < 3 for v in texts.values()):
            raise HTTPException(400, "Fill in every field.")
        q = s.query(User).filter(User.erased_at.is_(None), User.id != a.id)
        if body.affected == "patients":
            q = q.filter(User.role == "patient")
        ids = [u.id for u in q]
        if body.affected == "selected":
            want = set(body.user_ids)
            ids = [i for i in ids if i in want]
        if not ids:
            raise HTTPException(400, "Choose at least one affected person.")
        b = Breach(created_by=a.id, discovered=when, **texts)
        s.add(b)
        s.flush()
        s.add_all([BreachRecipient(breach_id=b.id, user_id=i) for i in ids])
        audit(s, a.id, "breach_notice_sent", f"{b.id}: {len(ids)} people")
        return full_breach(s, b)

    @router.post("/api/admin/breaches/{bid}/step")
    def breach_step(bid: int, body: StepIn, a: User = Depends(admin_only), s=Depends(db)):
        """The reports to CERT-In and the Board are made outside the app; this records when."""
        b = s.get(Breach, bid)
        if not b:
            raise HTTPException(404, "Not found")
        setattr(b, body.step + "_at", now() if body.done else None)
        audit(s, a.id, "breach_step", f"{bid}:{body.step}:{'done' if body.done else 'not done'}")
        return full_breach(s, b)

    # ---------------------------------------------------- administrator: access log
    @router.get("/api/admin/audit")
    def audit_log(user_id: int | None = None, patient_id: int | None = None, before: int | None = None, a: User = Depends(admin_only), s=Depends(db)):
        """Who did what, newest first, 50 at a time. patient_id also finds the patient lists that showed the patient."""
        size = 50
        q = s.query(AuditLog)
        if user_id is not None:
            q = q.filter(AuditLog.user_id == user_id)
        if patient_id is not None:
            lists = AuditLog.action.in_(("patient_list_viewed", "overview_viewed", "requests_viewed")) & AuditLog.detail.contains(f",{patient_id},")
            q = q.filter((AuditLog.patient_id == patient_id) | lists)
        if before is not None:
            q = q.filter(AuditLog.id < before)
        rows = q.order_by(AuditLog.id.desc()).limit(size + 1).all()
        ids = {i for r in rows for i in (r.user_id, r.patient_id) if i is not None}
        names = {u.id: (u.full_name, u.role) for u in s.query(User).filter(User.id.in_(ids))} if ids else {}

        def who(i):
            return None if i is None else dict(id=i, name=names.get(i, ("Unknown", ""))[0], role=names.get(i, ("", ""))[1])
        out = dict(rows=[dict(id=r.id, at=iso(r.at), event=r.action, who=who(r.user_id), patient=who(r.patient_id), detail=r.detail, ip=r.ip,
                              device=r.user_agent) for r in rows[:size]], more=len(rows) > size)
        if before is None:
            audit(s, a.id, "audit_viewed", "" if user_id is None and patient_id is None else f"user {user_id or '-'}, patient {patient_id or '-'}")
        return out

    app.include_router(router)
