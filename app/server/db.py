"""Database tables (SQLAlchemy). SQLite by default; any SQLAlchemy URL (e.g. PostgreSQL) via REHABNET_DB_URL.

Personal health data is encrypted: a session's measurements in `Session.data_enc`, and every name, condition, year of
birth, score, note, two-factor secret and request in columns of type `Encrypted` (they read and write like normal
columns in Python, but cannot be searched or sorted in SQL). Readable in the database: usernames, dates, which exercise,
sides, repetition counts and who belongs to which doctor - what the queries need.

Deleted sessions are only marked (`Session.deleted_at`) and hidden from every query by _hide_deleted; app/server/privacy.py
erases them after the retention period. Add .execution_options(include_deleted=True) to a query to see them.
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import os
import sqlite3
import tarfile
import tempfile

from sqlalchemy import (Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text, create_engine, event, inspect,
                        text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker, with_loader_criteria
from sqlalchemy.types import TypeDecorator

from . import security as sec
from .config import DATA_DIR, DB_URL

os.makedirs(DATA_DIR, exist_ok=True)
engine = create_engine(DB_URL, connect_args={"check_same_thread": False} if DB_URL.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Encrypted(TypeDecorator):
    """A value stored as Fernet ciphertext (key: REHABNET_DATA_KEY) and used as a plain str, int or float in Python."""
    impl = Text
    cache_ok = True

    def __init__(self, kind: str = "str"):
        super().__init__()
        self.kind = kind

    def process_bind_param(self, value, dialect):
        return None if value is None else sec.encrypt_text(str(value))

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        t = sec.decrypt_text(value)
        return int(t) if self.kind == "int" else float(t) if self.kind == "float" else t


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role: Mapped[str] = mapped_column(String(10))                 # 'doctor' | 'patient' | 'admin'
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(Encrypted())
    pw_hash: Mapped[str] = mapped_column(String(100))
    must_change_pw: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_secret: Mapped[str | None] = mapped_column(Encrypted(), nullable=True)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # patient profile
    condition: Mapped[str | None] = mapped_column(Encrypted(), nullable=True)
    birth_year: Mapped[int | None] = mapped_column(Encrypted("int"), nullable=True)
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # security (audit fixes, docs/security_audit.md)
    temp_pw_expires: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)   # temporary password expiry
    totp_pending: Mapped[str | None] = mapped_column(Encrypted(), nullable=True)            # secret being set up
    totp_last_step: Mapped[int] = mapped_column(Integer, default=0)                         # last code used (no replay)
    mfa_failed: Mapped[int] = mapped_column(Integer, default=0)                             # wrong codes in a row
    mfa_locked_until: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # data protection (app/server/privacy.py)
    consent_version: Mapped[str | None] = mapped_column(String(20), nullable=True)          # notice agreed to
    consent_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    consent_withdrawn: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    nominee: Mapped[str | None] = mapped_column(Encrypted(), nullable=True)                 # JSON: name, relationship, contact
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)          # erasure approved: no sign-in
    erase_on: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)           # erase the record from this day
    erased_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    assignments = relationship("Assignment", back_populates="patient", foreign_keys="Assignment.patient_id")


class Assignment(Base):
    """An exercise prescribed by a doctor to a patient."""
    __tablename__ = "assignments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    exercise: Mapped[str] = mapped_column(String(40))
    side: Mapped[str | None] = mapped_column(String(1), nullable=True)
    sets: Mapped[int] = mapped_column(Integer, default=2)
    reps: Mapped[int] = mapped_column(Integer, default=10)
    per_week: Mapped[int] = mapped_column(Integer, default=5)
    notes: Mapped[str] = mapped_column(Encrypted(), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    patient = relationship("User", back_populates="assignments", foreign_keys=[patient_id])


class Session(Base):
    """One exercise session performed by a patient."""
    __tablename__ = "sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    assignment_id: Mapped[int | None] = mapped_column(ForeignKey("assignments.id"), nullable=True)
    exercise: Mapped[str] = mapped_column(String(40))
    side: Mapped[str | None] = mapped_column(String(1), nullable=True)
    started: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    ended: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    target_reps: Mapped[int] = mapped_column(Integer, default=0)
    reps: Mapped[int] = mapped_column(Integer, default=0)
    mean_score: Mapped[float | None] = mapped_column(Encrypted("float"), nullable=True)
    consistency: Mapped[float | None] = mapped_column(Encrypted("float"), nullable=True)
    rom_score: Mapped[float | None] = mapped_column(Encrypted("float"), nullable=True)
    stability_score: Mapped[float | None] = mapped_column(Encrypted("float"), nullable=True)
    weakest: Mapped[str | None] = mapped_column(Encrypted(), nullable=True)
    camera_view: Mapped[str | None] = mapped_column(String(20), nullable=True)
    source: Mapped[str] = mapped_column(String(10), default="camera")   # 'camera' | 'video' (demo / upload)
    data_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)     # hidden, erased a year later


@event.listens_for(SessionLocal, "do_orm_execute")
def _hide_deleted(st):
    """Leave deleted sessions out of every SELECT, wherever it is written, so that no page can forget to."""
    if st.is_select and not st.is_column_load and not st.is_relationship_load and not st.execution_options.get("include_deleted"):
        st.statement = st.statement.options(with_loader_criteria(Session, Session.deleted_at.is_(None), include_aliases=True))


class Baseline(Base):
    """Per-patient, per-exercise personal baseline (Milestone 4): the patient's own reference repetitions."""
    __tablename__ = "baselines"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    exercise: Mapped[str] = mapped_column(String(40))
    side: Mapped[str | None] = mapped_column(String(1), nullable=True)
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    data_enc: Mapped[bytes] = mapped_column(LargeBinary)


class CustomExercise(Base):
    """An exercise a doctor created by recording it (Milestone 8). The definition (counting weights, joints,
    side) is not personal data; the recordings are (CustomRecording, encrypted)."""
    __tablename__ = "custom_exercises"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    instructions: Mapped[str] = mapped_column(Text, default="")
    region: Mapped[str] = mapped_column(String(10), default="whole")      # arms | legs | trunk | whole
    sided: Mapped[bool] = mapped_column(Boolean, default=False)
    side: Mapped[str | None] = mapped_column(String(1), nullable=True)    # side the doctor used (one-sided)
    view: Mapped[str] = mapped_column(String(20), default="front")        # front | 45 deg
    status: Mapped[str] = mapped_column(String(10), default="draft")      # draft | published | archived | deleted
    shared: Mapped[bool] = mapped_column(Boolean, default=False)          # visible to the other doctors
    strictness: Mapped[str] = mapped_column(String(10), default="normal")
    definition: Mapped[str | None] = mapped_column(Text, nullable=True)   # JSON of the built Exercise
    report: Mapped[str | None] = mapped_column(Text, nullable=True)       # JSON: self-check of the last build
    paused: Mapped[str | None] = mapped_column(Text, nullable=True)       # JSON: prescriptions paused by archiving
    checks_off: Mapped[str | None] = mapped_column(Text, nullable=True)   # JSON: form checks the doctor switched off
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class CustomRecording(Base):
    """A recording of a doctor-created exercise: the doctor's correct repetitions, or a typical mistake."""
    __tablename__ = "custom_recordings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exercise_id: Mapped[int] = mapped_column(ForeignKey("custom_exercises.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="correct")      # correct | mistake
    text: Mapped[str] = mapped_column(Text, default="")                   # correction text of a mistake
    n_stated: Mapped[int] = mapped_column(Integer, default=0)
    view: Mapped[str | None] = mapped_column(String(20), nullable=True)
    analysis: Mapped[str | None] = mapped_column(Text, nullable=True)     # JSON: repetitions found, gates, trace
    included: Mapped[str | None] = mapped_column(Text, nullable=True)     # JSON list of repetition indices
    data_enc: Mapped[bytes] = mapped_column(LargeBinary)                  # encrypted npz: times + landmarks
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class RepLabel(Base):
    """A doctor's correct / incorrect judgement of one repetition of a session (learning stage, Milestone 8)."""
    __tablename__ = "rep_labels"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("sessions.id"), index=True)
    rep_n: Mapped[int] = mapped_column(Integer)
    label: Mapped[int] = mapped_column(Integer)                            # 1 correct, 0 incorrect
    doctor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class AuthSession(Base):
    """A sign-in on one device. The login token names it; signing out, a password change or reset revokes it."""
    __tablename__ = "auth_sessions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)          # random, in the token as 'sid'
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    last_seen: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    expires: Mapped[dt.datetime] = mapped_column(DateTime)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(200), nullable=True)


class AuditLog(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)                 # who did it
    patient_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)   # whose data
    action: Mapped[str] = mapped_column(String(60))
    detail: Mapped[str] = mapped_column(Text, default="")
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(200), nullable=True)


# ------------------------------------------------------------------ data protection (app/server/privacy.py)
class ConsentEvent(Base):
    """Proof of every consent given and withdrawn: which notice, in which language, when and from where."""
    __tablename__ = "consents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    action: Mapped[str] = mapped_column(String(10))                        # given | withdrawn
    version: Mapped[str] = mapped_column(String(20))
    language: Mapped[str | None] = mapped_column(String(5), nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(200), nullable=True)


class DataRequest(Base):
    """A patient's request to correct or erase their data, or a complaint; answered by the administrator."""
    __tablename__ = "data_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12))                          # correction | erasure | complaint
    message: Mapped[str] = mapped_column(Encrypted(), default="")
    changes: Mapped[str | None] = mapped_column(Encrypted(), nullable=True)   # JSON (correction): field, before, after
    status: Mapped[str] = mapped_column(String(10), default="open")        # open | done | refused | cancelled
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    due: Mapped[dt.datetime] = mapped_column(DateTime)
    closed: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    response: Mapped[str | None] = mapped_column(Encrypted(), nullable=True)
    seen: Mapped[bool] = mapped_column(Boolean, default=False)             # the patient has read the answer


class Breach(Base):
    """A personal data breach: the notice sent to the affected people, and when the authorities were told."""
    __tablename__ = "breaches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    discovered: Mapped[dt.datetime] = mapped_column(DateTime)
    title: Mapped[str] = mapped_column(String(150))
    what: Mapped[str] = mapped_column(Text)
    consequences: Mapped[str] = mapped_column(Text)
    measures: Mapped[str] = mapped_column(Text)
    advice: Mapped[str] = mapped_column(Text)
    certin_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    board_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    report_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)


class BreachRecipient(Base):
    __tablename__ = "breach_recipients"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    breach_id: Mapped[int] = mapped_column(ForeignKey("breaches.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    seen_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)


# ------------------------------------------------------------------ bringing older databases up to date
def encrypted_columns():
    """(table name, column name) of every Encrypted column - also used by tools/rotate_key.py."""
    return [(t.name, c.name) for t in Base.metadata.sorted_tables for c in t.columns if isinstance(c.type, Encrypted)]


def _backup_before_encryption(path: str) -> str:
    """An encrypted copy (data key) of the SQLite file as it was; tools/restore.py can put it back."""
    folder = os.path.join(DATA_DIR, "backups")
    os.makedirs(folder, exist_ok=True)
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmp:
        snap = os.path.join(tmp, "rehabnet.db")
        src, dst = sqlite3.connect(path), sqlite3.connect(snap)
        with dst:
            src.backup(dst)
        src.close(); dst.close()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            tar.add(snap, arcname="rehabnet.db")
    out = os.path.join(folder, f"before-encryption-{dt.datetime.now():%Y%m%d-%H%M%S}.rnbak")
    with open(out + ".part", "wb") as fh:
        fh.write(sec.encrypt_bytes(buf.getvalue()))
    os.replace(out + ".part", out)
    return out


def _encrypt_existing():
    """Encrypt what an older version stored readable. All or nothing (one transaction), after a backup. Fernet tokens
    start with 'gAAAAA', so values already encrypted are left alone and running it again changes nothing."""
    todo = {}
    with engine.connect() as con:
        for table, col in encrypted_columns():
            rows = con.execute(text(f"SELECT id, {col} FROM {table} WHERE {col} IS NOT NULL AND CAST({col} AS TEXT) NOT LIKE 'gAAAAA%'")).all()
            if rows:
                todo[(table, col)] = rows
    if not todo:
        return
    path = engine.url.database if engine.dialect.name == "sqlite" else None
    kept = _backup_before_encryption(path) if path and os.path.exists(path) else None
    with engine.begin() as con:
        for (table, col), rows in todo.items():
            con.execute(text(f"UPDATE {table} SET {col} = :v WHERE id = :i"), [dict(v=sec.encrypt_text(str(v)), i=i) for i, v in rows])
    if path:                        # SQLite keeps old values in free pages until the file is rebuilt
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as con:
            con.execute(text("VACUUM"))
    logging.getLogger("rehabnet.db").warning("encrypted %d stored values%s", sum(map(len, todo.values())),
                                             f"; encrypted copy of the old database: {kept}" if kept else "")


def _tie_audit_to_patients():
    """Older audit entries name the patient only in their text ('username' or 'username:...', or a session number)."""
    s = SessionLocal()
    try:
        pats = {u.username: u.id for u in s.query(User).filter(User.role == "patient")}
        owner = dict(s.query(Session.id, Session.patient_id).filter(Session.patient_id.in_(list(pats.values()))).all())
        for a in s.query(AuditLog).filter(AuditLog.patient_id.is_(None), AuditLog.detail != ""):
            if a.action == "session_viewed" and a.detail.isdigit():
                a.patient_id = owner.get(int(a.detail))
            elif a.action in ("patient_created", "report_pdf", "session_deleted") or a.action.startswith(("assignment_", "baseline_", "patient_")):
                a.patient_id = pats.get(a.detail.split(":")[0])
        s.commit()
    finally:
        s.close()


def _migrate():
    """Add columns introduced after a database was created (SQLite / PostgreSQL): new nullable columns or ones with a
    simple default, and their indexes; encrypt columns that used to be readable. Tables that are new are made by
    create_all."""
    insp = inspect(engine)
    new_audit = "patient_id" not in {c["name"] for c in insp.get_columns("audit")}
    with engine.begin() as con:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                typ = col.type.compile(engine.dialect)
                default = col.default.arg if col.default is not None and not callable(col.default.arg) else None
                if isinstance(default, bool):
                    default = "1" if default else "0"
                sql = f'ALTER TABLE {table.name} ADD COLUMN {col.name} {typ}' + (f" DEFAULT {default}" if default is not None else "")
                con.execute(text(sql))
            if engine.dialect.name == "postgresql":     # there a column cannot hold ciphertext before its type is text
                for c in insp.get_columns(table.name):
                    if (table.name, c["name"]) in encrypted_columns() and not isinstance(c["type"], Text):
                        con.execute(text(f"ALTER TABLE {table.name} ALTER COLUMN {c['name']} TYPE TEXT USING {c['name']}::text"))
            for ix in table.indexes:
                if ix.name not in {i["name"] for i in insp.get_indexes(table.name)}:
                    ix.create(con)
    _encrypt_existing()
    if new_audit:
        _tie_audit_to_patients()


def init_db():
    Base.metadata.create_all(engine)
    _migrate()
