"""Database tables (SQLAlchemy). SQLite by default; any SQLAlchemy URL (e.g. PostgreSQL) via REHABNET_DB_URL.

Personal health data of a session (per-repetition scores, feedback, angle traces) is stored encrypted in
`Session.data_enc`; only the summary numbers needed for lists and charts are stored in plain columns.
"""
from __future__ import annotations

import datetime as dt
import os

from sqlalchemy import (Boolean, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text, create_engine, inspect,
                        text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from .config import DATA_DIR, DB_URL

os.makedirs(DATA_DIR, exist_ok=True)
engine = create_engine(DB_URL, connect_args={"check_same_thread": False} if DB_URL.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role: Mapped[str] = mapped_column(String(10))                 # 'doctor' | 'patient'
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120))
    pw_hash: Mapped[str] = mapped_column(String(100))
    must_change_pw: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # patient profile
    condition: Mapped[str | None] = mapped_column(String(200), nullable=True)
    birth_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # security (audit fixes, docs/security_audit.md)
    temp_pw_expires: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)   # temporary password expiry
    totp_pending: Mapped[str | None] = mapped_column(String(64), nullable=True)            # secret being set up
    totp_last_step: Mapped[int] = mapped_column(Integer, default=0)                         # last code used (no replay)
    mfa_failed: Mapped[int] = mapped_column(Integer, default=0)                             # wrong codes in a row
    mfa_locked_until: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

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
    notes: Mapped[str] = mapped_column(Text, default="")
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
    mean_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    consistency: Mapped[float | None] = mapped_column(Float, nullable=True)
    rom_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    stability_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    weakest: Mapped[str | None] = mapped_column(String(20), nullable=True)
    camera_view: Mapped[str | None] = mapped_column(String(20), nullable=True)
    source: Mapped[str] = mapped_column(String(10), default="camera")   # 'camera' | 'video' (demo / upload)
    data_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)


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
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    action: Mapped[str] = mapped_column(String(60))
    detail: Mapped[str] = mapped_column(Text, default="")
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(200), nullable=True)


def _migrate():
    """Add columns introduced after a database was created (SQLite / PostgreSQL): new nullable columns or ones with a
    simple default. Tables that are new are made by create_all."""
    insp = inspect(engine)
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


def init_db():
    Base.metadata.create_all(engine)
    _migrate()
