"""Doctor-created exercises (Milestone 8): API, storage and building of the models.

Flow (doctor): create a draft (name, instructions, body region, one side or both, camera view) -> record the
exercise in the browser (only landmarks are uploaded, as for patients) -> review the repetitions found (untick any)
-> optionally add "typical mistake" recordings with the correction the patient should hear. One correct recording per
exercise: a second camera view pooled into the references only made the form check more lenient
(scripts/m10_multiview_eval.py), so extra views are no longer accepted, and any left from before are ignored
-> build (models + self-check: the doctor's own recording replayed through the live engine) -> test live -> publish.
Published exercises can be prescribed like the built-in ones. Learning stage: the doctor labels repetitions of
patients' sessions correct / incorrect; with enough labels the supervised v2 model is trained for the exercise.
Analysis and validation: docs/custom_exercises_design.md, scripts/m8_custom_eval.py.
"""
from __future__ import annotations

import io
import json
import os
import pickle

import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from rehabnet.core import custom as cc
from rehabnet.core.angles import ANGLE_NAMES
from rehabnet.core.exercises import Exercise, _swap, get_exercise, register_custom, resolve, unregister_custom
from rehabnet.core.pipeline import segment_stream

from . import security as sec
from .config import CUSTOM_DIR
from .db import Assignment, CustomExercise, CustomRecording, RepLabel, User, now
from .db import Session as ExSession
from .engine import LiveSession, forget_custom, landmarks_needed, part_text, signals_and_times, signals_from_frames
from .ratelimit import limiter

router = APIRouter()
NA = len(ANGLE_NAMES)
MAX_FRAMES = 6000            # ~6 min at 16 poses/s
MAX_RECORDINGS = 8
LEARN_MIN = dict(reps=40, incorrect=10, patients=2)
REGIONS = tuple(cc.REGION_ANGLES)
SEEN_FRAC = 0.8              # a joint counts as "in the picture" when inside it in >= 80 % of the recording's poses


# ------------------------------------------------------------------ helpers shared with main.py
def deps():
    from .main import current_user, db, doctor_only
    return current_user, db, doctor_only


def definition_of(ex: Exercise) -> dict:
    d = {k: getattr(ex, k) for k in ("key", "name", "key_angles", "count_angle", "stability_angles", "symmetric_pairs",
                                     "sided", "instructions", "cues", "count_weights", "count_center", "side_cue",
                                     "region", "custom", "view")}
    d["symmetric_pairs"] = [list(p) for p in ex.symmetric_pairs]
    d["side_cue"] = list(ex.side_cue) if ex.side_cue else None
    return d


def exercise_from_definition(d: dict) -> Exercise:
    d = dict(d)
    d["symmetric_pairs"] = [tuple(p) for p in d.get("symmetric_pairs", [])]
    d["side_cue"] = tuple(d["side_cue"]) if d.get("side_cue") else None
    return Exercise(**d)


def load_registry(s) -> int:
    """Register every built custom exercise (at server start); archived and deleted ones too, so old sessions keep
    their name. An exercise left published or archived without its main recording (possible before Milestone 13:
    archive, delete the recording, unarchive) is turned back into a draft that must be recorded again."""
    n = 0
    for cx in s.query(CustomExercise).filter(CustomExercise.status.in_(("published", "archived"))).all():
        if _primary(s, cx) is None:
            _unbuild(cx)
            cx.status = "draft"
    s.commit()
    for cx in s.query(CustomExercise).filter(CustomExercise.definition.isnot(None)).all():
        try:
            register_custom(exercise_from_definition(json.loads(cx.definition)))
            n += 1
        except Exception:
            continue
    return n


LIVE = ("draft", "published", "archived")     # "deleted": kept only so patients' past sessions keep the name


def visible(cx: CustomExercise, u: User) -> bool:
    return cx.status in LIVE and (cx.doctor_id == u.id or (cx.shared and cx.status == "published"))


def usable(cx: CustomExercise) -> bool:
    """Built, with its models on disk (a session can be run)."""
    return cx.definition is not None and cx.status in ("draft", "published") and os.path.exists(models_path(cx.key))


def _unbuild(cx: CustomExercise) -> None:
    """Forget the models built from the main recording (it was deleted). The definition stays registered for the
    names of sessions already done; the exercise cannot be used until it is recorded and built again."""
    for p in (models_path(cx.key), _learned_path(cx.key)):
        if os.path.exists(p):
            os.remove(p)
    forget_custom(cx.key)
    cx.report = None


def custom_listing(s, u: User) -> list[dict]:
    """Custom exercises for GET /api/exercises: a doctor sees their own (not archived) and shared published ones,
    a patient the ones prescribed to them."""
    q = s.query(CustomExercise).filter(CustomExercise.definition.isnot(None), CustomExercise.status.in_(("draft", "published")))
    if u.role == "doctor":
        items = [cx for cx in q.all() if visible(cx, u)]
    else:
        keys = {a.exercise for a in s.query(Assignment).filter(Assignment.patient_id == u.id, Assignment.active.is_(True))}
        items = [cx for cx in q.all() if cx.key in keys and cx.status == "published"]
    items = [cx for cx in items if usable(cx)]
    return [dict(key=cx.key, name=cx.name, instructions=cx.instructions, sided=cx.sided, demo=None,
                 demo_figure=f"/api/custom_exercises/{cx.id}/demo", view=cx.view, custom=True, status=cx.status, side_rec=cx.side,
                 mine=cx.doctor_id == u.id, id=cx.id) for cx in items]


def can_use(s, u: User, key: str, assignment=None) -> bool:
    """May this user start a live session of exercise `key`? Built-in: yes. Custom: the patient through their
    assignment; a doctor for their own (also drafts that were built, to test them) or shared published ones."""
    cx = s.query(CustomExercise).filter(CustomExercise.key == key).first()
    if cx is None:
        return True
    if not usable(cx):
        return False
    if assignment is not None:
        return assignment.patient_id == u.id and cx.status == "published"
    return u.role == "doctor" and visible(cx, u)


def models_path(key: str) -> str:
    return os.path.join(CUSTOM_DIR, key + ".pkl")


# ------------------------------------------------------------------ recordings (encrypted landmark frames)
def pack_frames(frames, vis=None) -> bytes:
    """frames: [(t_ms, world | None)]; vis (optional): per frame the 33 visibility scores sent by the browser, or None."""
    t = np.array([f[0] for f in frames], float)
    W = np.full((len(frames), 33, 3), np.nan, np.float32)
    for i, (_, w) in enumerate(frames):
        if w is not None:
            W[i] = np.asarray(w, np.float32)
    arrays = dict(t=t, w=W)
    if vis is not None:
        V = np.full((len(frames), 33), np.nan, np.float32)
        for i, v in enumerate(vis):
            if v is not None and frames[i][1] is not None:
                V[i] = np.asarray(v, np.float32)
        arrays["v"] = V
    buf = io.BytesIO()
    np.savez_compressed(buf, **arrays)
    return sec.encrypt_bytes(buf.getvalue())


def unpack_vis(blob: bytes):
    """Per-frame visibility of a stored recording ([33 scores] or None per frame); None for recordings made before
    the browser sent visibility (they are analysed as before)."""
    z = np.load(io.BytesIO(sec.decrypt_bytes(blob)))
    if "v" not in z.files:
        return None
    return [None if np.isnan(v).any() else v.tolist() for v in z["v"]]


def seen_angles(vis) -> set[str] | None:
    """Joint angles (as recorded) whose landmarks were all inside the picture in >= SEEN_FRAC of the poses; None when
    the recording has no visibility. Only "outside the picture" excludes a joint: in a side-on recording the far arm
    is hidden behind the body (low visibility, but in the picture), and excluding it made counting slightly worse;
    with this rule all 130 REHAB24-6 recordings are analysed exactly as before (Milestone 13 in the README)."""
    if vis is None:
        return None
    rows = [v for v in vis if v is not None]
    if not rows:
        return set()
    return {n for n in ANGLE_NAMES + cc.COUNT_EXTRA
            if sum(min(v[i] for i in landmarks_needed(n)) > 0 for v in rows) >= SEEN_FRAC * len(rows)}


def _canonical_seen(cx, seen):
    return seen if seen is None or not (cx.sided and cx.side == "l") else {_swap(n) for n in seen}


def _not_seen_text(what: str) -> str:
    return (f"I couldn't see your {what} for most of this recording - they were outside the picture or hidden. "
            "Move back so the camera sees your whole body, including your feet, then record again.")


def _analyse_primary(cx, prim):
    """(S0, analysis) of the exercise's main recording, as at upload (same joints in view)."""
    S0 = signals_from_frames(unpack_frames(prim.data_enc))
    seen = _canonical_seen(cx, seen_angles(unpack_vis(prim.data_enc)))
    return S0, cc.analyse(S0, prim.n_stated, cx.region, cx.sided, cx.side, seen=seen)


def unpack_frames(blob: bytes):
    z = np.load(io.BytesIO(sec.decrypt_bytes(blob)))
    return [(float(t), None if np.isnan(w).all() else w) for t, w in zip(z["t"], z["w"])]


def _rep_json(reps):
    return [dict(i=i, **r) for i, r in enumerate(reps)]


def _segment(S, ex: Exercise, models_or_th, side, counter_kw):
    """Repetitions of an extra / mistake recording, cut by the exercise's own counter (canonical side)."""
    C = cc.canonical_signals(S, side, ex.sided)
    segs = segment_stream(C, ex.key, "r" if ex.sided else None, models_or_th, counter_kw=counter_kw)
    reps = [dict(start=int(a), end=int(b), peak=int(r.peak), duration=round((b - a + 1) / 10.0, 1),
                 amplitude=round(float(r.amplitude), 1), outlier=False) for a, b, r in segs]
    flags = cc._outliers([C[r["start"]: r["end"] + 1, :NA].mean(1) for r in reps]) if len(reps) >= 4 else [False] * len(reps)
    for r, f in zip(reps, flags):
        r["outlier"] = bool(f) or not 0.8 <= r["duration"] <= 15
    return C, reps


def _primary(s, cx):
    return (s.query(CustomRecording).filter(CustomRecording.exercise_id == cx.id, CustomRecording.kind == "correct")
            .order_by(CustomRecording.id).first())


def _provisional(cx, an, C) -> tuple[Exercise, object, dict]:
    """Exercise + counter thresholds from the primary recording's analysis (for cutting further recordings)."""
    from rehabnet.core.reps import LIVE_TAU, thresholds_from_reps
    from rehabnet.core.exercises import count_series
    segs = [C[r["start"]: r["end"] + 1] for r in an["reps"] if not r["outlier"]]
    ex = cc.make_exercise(cx.key, cx.name, cx.instructions, cx.region, cx.sided, an["weights"], an["center"], segs, view=cx.view)
    register_custom(ex)
    th = thresholds_from_reps([count_series(ex, R, "r") for R in segs], tau=LIVE_TAU)
    return ex, th, dict(floor=cc.COUNT_FLOOR, floor_frac=cc.COUNT_FLOOR_FRAC)


def analyse_recording(s, cx: CustomExercise, frames, kind: str, n_stated: int, vis=None, as_primary=None) -> dict:
    """as_primary: re-analysing a stored recording (True: it is the main one), else decided by what exists."""
    S, times = signals_and_times(frames)
    if len(S) < 30:
        raise HTTPException(400, "The recording is too short or no person was seen - record again with your whole body in view.")
    seen = _canonical_seen(cx, seen_angles(vis))
    prim = _primary(s, cx)
    if as_primary or (as_primary is None and kind == "correct" and prim is None):
        if seen is not None and not cc.region_angles(cx.region, seen):
            raise HTTPException(400, _not_seen_text(cc.REGION_TEXT.get(cx.region, "body")))
        an = cc.analyse(S, n_stated, cx.region, cx.sided, cx.side, seen=seen)
        an["primary"] = True
    else:
        if prim is None:
            raise HTTPException(400, "Record the correct exercise first.")
        S0, an0 = _analyse_primary(cx, prim)
        if seen is not None and not set(an0["main"]) <= seen:
            raise HTTPException(400, _not_seen_text(part_text(set().union(*(landmarks_needed(a) for a in an0["main"])))))
        ex, th, ckw = _provisional(cx, an0, cc.canonical_signals(S0, cx.side, cx.sided))
        C, reps = _segment(S, ex, th, cx.side, ckw)
        from rehabnet.core.exercises import count_series
        x = count_series(ex, C, "r")
        gates = []
        if n_stated and len(reps) != n_stated:
            gates.append(dict(ok=False, code="count", text=f"Found {len(reps)} repetitions, you said {n_stated}."))
        if len([r for r in reps if not r["outlier"]]) < (3 if kind == "mistake" else cc.MIN_REPS):
            gates.append(dict(ok=False, code="few", text="Too few usable repetitions in this recording."))
        an = dict(reps=reps, gates=gates, ok=all(g["ok"] for g in gates), n_found=len(reps), n_stated=n_stated,
                  trace=np.round(x, 1).tolist(), main=ex.count_angle, primary=False)
    an["main_text"] = [cc.part_name(resolve(a, "r") if cx.sided else a, cx.sided) for a in an["main"]]
    an["reps"] = _rep_json(an["reps"])
    # recording time of each graph sample and repetition, to play the repetitions in the doctor's video
    an["trace_t"] = times
    for r in an["reps"]:
        r["t_start"], r["t_end"] = times[r["start"]], times[min(r["end"], len(times) - 1)]
    an["seconds"] = round((frames[-1][0] - frames[0][0]) / 1000.0, 1) if frames else 0
    for k in ("weights", "center"):
        an.pop(k, None)
    return an


# ------------------------------------------------------------------ build
def build(s, cx: CustomExercise) -> dict:
    """(Re)build definition + models from the recordings; returns the self-check report."""
    recs = s.query(CustomRecording).filter(CustomRecording.exercise_id == cx.id).order_by(CustomRecording.id).all()
    correct = [r for r in recs if r.kind == "correct"]
    if not correct:
        raise HTTPException(400, "Record the exercise first.")
    prim = correct[0]
    S0, an0 = _analyse_primary(cx, prim)
    C0 = cc.canonical_signals(S0, cx.side, cx.sided)
    inc = _included(prim, an0["reps"])
    if len(inc) < cc.MIN_REPS:
        raise HTTPException(400, f"At least {cc.MIN_REPS} repetitions must be included - record again or tick more.")
    segs = [C0[an0["reps"][i]["start"]: an0["reps"][i]["end"] + 1] for i in inc]
    ex = cc.make_exercise(cx.key, cx.name, cx.instructions, cx.region, cx.sided, an0["weights"], an0["center"], segs, view=cx.view)
    register_custom(ex)
    from rehabnet.core.exercises import count_series
    from rehabnet.core.reps import LIVE_TAU, thresholds_from_reps
    th = thresholds_from_reps([count_series(ex, R, "r") for R in segs], tau=LIVE_TAU)
    ckw = dict(floor=cc.COUNT_FLOOR, floor_frac=cc.COUNT_FLOOR_FRAC)
    mistakes = []
    for r in recs:
        if r.kind == "correct":       # the main recording only (older extra camera views are ignored)
            continue
        C, reps = _segment(signals_from_frames(unpack_frames(r.data_enc)), ex, th, cx.side, ckw)
        sel = [C[reps[i]["start"]: reps[i]["end"] + 1] for i in _included(r, reps)]
        if sel:
            mistakes.append((sel, r.text or "Watch your form - compare with the demonstration."))
    models = cc.build_models(ex, segs, mistakes, strictness=cx.strictness, checks_off=json.loads(cx.checks_off or "[]"))
    learned = _load_learned(cx.key)
    if learned is not None:
        models["quality"] = cc.CombinedQuality(learned, models["quality"])
        models["learned"] = True
    os.makedirs(CUSTOM_DIR, exist_ok=True)
    pickle.dump(models, open(models_path(cx.key), "wb"))
    forget_custom(cx.key)
    cx.definition = json.dumps(definition_of(ex))
    cx.updated = now()
    report = self_check(cx, prim, an0, recs, models)
    report.update(n_reps=len(segs), n_mistakes=len(mistakes),
                  mistakes_kept=len(getattr(models["quality"], "checks", models["quality"]).mistakes),
                  joints=dict(main=[cx_part(cx, a) for a in ex.count_angle], moving=[cx_part(cx, a) for a in ex.key_angles if a != "trunk_lean"],
                              still=[cx_part(cx, a) for a in ex.stability_angles]),
                  learned=learned is not None)
    cx.report = json.dumps(report)
    s.commit()
    return report


def cx_part(cx, a):
    return cc.part_name(resolve(a, "r") if cx.sided else a, cx.sided)


def _included(rec, reps):
    if rec.included:
        inc = json.loads(rec.included)
        return [i for i in inc if 0 <= i < len(reps)]
    return [i for i, r in enumerate(reps) if not r["outlier"]]


def self_check(cx, prim, an0, recs, models) -> dict:
    """Replay the doctor's own recordings through the live engine with the built models: the stated repetitions
    must be counted, the doctor's correct repetitions should score as good, the recorded mistakes should be flagged."""
    side = cx.side if cx.sided else None

    def replay(rec):
        live = LiveSession(cx.key, side, 100)
        vis = unpack_vis(rec.data_enc)
        for i, (t, w) in enumerate(unpack_frames(rec.data_enc)):
            live.add_frame(t, None if w is None else np.asarray(w).tolist(), None if vis is None else vis[i])
        return live.finish()
    res = replay(prim)
    reps = res["reps"]
    out = dict(counted=len(reps), stated=prim.n_stated, count_ok=abs(len(reps) - prim.n_stated) <= 0,
               own_mean_score=round(float(np.mean([r["score"] for r in reps])), 1) if reps else None,
               own_good=sum(r["score"] >= 60 for r in reps))
    mk = []
    for r in recs:
        if r.kind != "mistake":
            continue
        m = replay(r)["reps"]
        mk.append(dict(text=r.text, reps=len(m), flagged=sum(x["score"] < 60 for x in m),
                       with_text=sum(any(f["text"] == r.text for f in x["feedback"]) for x in m)))
    out["mistakes"] = mk
    return out


# ------------------------------------------------------------------ learning stage
def _learned_path(key):
    return os.path.join(CUSTOM_DIR, key + "_learned.pkl")


def _load_learned(key):
    p = _learned_path(key)
    return pickle.load(open(p, "rb")) if os.path.exists(p) else None


def _usable_labels(s, cx) -> list[RepLabel]:
    """Judged repetitions of this exercise - not of deleted sessions, nor of patients who withdrew their consent or
    closed their account."""
    return (s.query(RepLabel).join(ExSession, RepLabel.session_id == ExSession.id).join(User, User.id == ExSession.patient_id)
            .filter(ExSession.exercise == cx.key, User.consent_withdrawn.is_(None), User.closed_at.is_(None)).all())


def labelled_reps(s, cx):
    """(signals, side, label, patient, v1 score) of every labelled repetition of sessions of this exercise."""
    from .engine import reference
    out = []
    labels = _usable_labels(s, cx)
    by_session = {}
    for lb in labels:
        by_session.setdefault(lb.session_id, {})[lb.rep_n] = lb.label
    for sid, labs in by_session.items():
        x = s.get(ExSession, sid)
        data = sec.decrypt_json(x.data_enc) or {}
        for r, seg in zip(data.get("reps", []), data.get("segments", [])):
            if r["n"] in labs:
                A = np.asarray(seg, float)
                if A.shape[1] < len(cc.SIGNAL_NAMES):
                    continue
                v1 = reference(cx.key, x.side)["model"].score(A[:, :NA])["score"]
                out.append((A, x.side, int(labs[r["n"]]), x.patient_id, v1))
    return out


def learning_status(s, cx) -> dict:
    labels = _usable_labels(s, cx)
    pats = {s.get(ExSession, lb.session_id).patient_id for lb in labels}
    n_bad = sum(lb.label == 0 for lb in labels)
    ready = len(labels) >= LEARN_MIN["reps"] and n_bad >= LEARN_MIN["incorrect"] and len(pats) >= LEARN_MIN["patients"]
    return dict(labelled=len(labels), incorrect=n_bad, patients=len(pats), ready=ready, needed=LEARN_MIN,
                trained=os.path.exists(_learned_path(cx.key)))


def train(s, cx) -> dict:
    from rehabnet.core.quality import QualityModel
    st = learning_status(s, cx)
    if not st["ready"]:
        raise HTTPException(400, f"Not enough labelled repetitions yet: need {LEARN_MIN['reps']} incl. "
                            f"{LEARN_MIN['incorrect']} incorrect from {LEARN_MIN['patients']} patients.")
    reps = labelled_reps(s, cx)
    m = QualityModel.fit(cx.key, reps)
    pickle.dump(m, open(_learned_path(cx.key), "wb"))
    report = build(s, cx)
    return dict(trained=True, reps=len(reps), threshold=round(m.threshold, 3), report=report)


# ------------------------------------------------------------------ API
current_user, db, doctor_only = None, None, None


def _own(s, cid: int, d: User) -> CustomExercise:
    cx = s.get(CustomExercise, cid)
    if not cx or cx.doctor_id != d.id or cx.status not in LIVE:
        raise HTTPException(404, "Exercise not found")
    return cx


def cx_json(s, cx, detail=False):
    n_asg = s.query(Assignment).filter(Assignment.exercise == cx.key, Assignment.active.is_(True)).count()
    d = dict(id=cx.id, key=cx.key, name=cx.name, instructions=cx.instructions, region=cx.region, sided=cx.sided,
             side=cx.side, view=cx.view, status=cx.status, shared=cx.shared, strictness=cx.strictness,
             checks_off=json.loads(cx.checks_off or "[]"),
             built=usable(cx) or (cx.status == "archived" and cx.definition is not None), created=cx.created.isoformat() + "Z", updated=cx.updated.isoformat() + "Z",
             assignments=n_asg, report=json.loads(cx.report) if cx.report else None,
             sessions=s.query(ExSession).filter(ExSession.exercise == cx.key).count())
    if detail:
        recs = s.query(CustomRecording).filter(CustomRecording.exercise_id == cx.id).order_by(CustomRecording.id).all()
        d["recordings"] = [dict(id=r.id, kind=r.kind, text=r.text, n_stated=r.n_stated, view=r.view,
                                created=r.created.isoformat() + "Z", analysis=json.loads(r.analysis) if r.analysis else None,
                                included=json.loads(r.included) if r.included else None) for r in recs]
        d["learning"] = learning_status(s, cx)
    return d


class CustomIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    instructions: str = Field("", max_length=2000)
    region: str = Field(pattern="^(arms|legs|trunk|whole)$")
    sided: bool = False
    side: str | None = Field(None, pattern="^(l|r)$")
    view: str = Field("front", max_length=20)


class CustomPatch(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=80)
    instructions: str | None = Field(None, max_length=2000)
    strictness: str | None = Field(None, pattern="^(lenient|normal|strict)$")
    shared: bool | None = None
    checks_off: list[str] | None = Field(None, max_length=6)


class RecordingIn(BaseModel):
    kind: str = Field("correct", pattern="^(correct|mistake)$")
    n_reps: int = Field(ge=0, le=60)
    text: str = Field("", max_length=300)
    view: str | None = Field(None, max_length=20)
    frames: list = Field(max_length=MAX_FRAMES)


class IncludedIn(BaseModel):
    included: list[int]


class CountIn(BaseModel):
    n_reps: int = Field(ge=1, le=60)


class LabelsIn(BaseModel):
    labels: dict[str, int | None]       # repetition number -> 1 correct, 0 incorrect, None = remove


def install(app):
    """Register the routes (needs main.py's dependencies, so it is called from there)."""
    global current_user, db, doctor_only
    current_user, db, doctor_only = deps()

    @router.get("/api/custom_exercises")
    def list_custom(d: User = Depends(doctor_only), s=Depends(db)):
        items = s.query(CustomExercise).order_by(CustomExercise.updated.desc()).all()
        return [dict(cx_json(s, cx), mine=cx.doctor_id == d.id) for cx in items if visible(cx, d)]

    @router.post("/api/custom_exercises")
    def create(body: CustomIn, d: User = Depends(doctor_only), s=Depends(db)):
        limiter.check(f"create-exercise:{d.id}", 30, 3600)
        if body.sided and body.side is None:
            raise HTTPException(400, "Say which side you will demonstrate with")
        cx = CustomExercise(key="tmp", doctor_id=d.id, name=body.name.strip(), instructions=body.instructions.strip(),
                            region=body.region, sided=body.sided, side=body.side if body.sided else None, view=body.view)
        s.add(cx)
        s.flush()
        cx.key = f"c{cx.id}"
        s.commit()
        from .main import audit
        audit(s, d.id, "custom_exercise_created", cx.key)
        return cx_json(s, cx, detail=True)

    @router.get("/api/custom_exercises/{cid}")
    def get_one(cid: int, d: User = Depends(doctor_only), s=Depends(db)):
        cx = s.get(CustomExercise, cid)
        if not cx or not visible(cx, d):
            raise HTTPException(404, "Exercise not found")
        return dict(cx_json(s, cx, detail=cx.doctor_id == d.id), mine=cx.doctor_id == d.id)

    @router.patch("/api/custom_exercises/{cid}")
    def patch(cid: int, body: CustomPatch, d: User = Depends(doctor_only), s=Depends(db)):
        cx = _own(s, cid, d)
        ch = body.model_dump(exclude_none=True)
        if "checks_off" in ch:
            bad = set(ch["checks_off"]) - set(cc.CHECK_KINDS)
            if bad:
                raise HTTPException(400, f"Unknown check: {', '.join(sorted(bad))}")
            if len(set(ch["checks_off"])) >= len(cc.CHECK_KINDS):
                raise HTTPException(400, "Keep at least one form check on")
            ch["checks_off"] = json.dumps(sorted(set(ch["checks_off"])))
        for k, v in ch.items():
            setattr(cx, k, v.strip() if isinstance(v, str) else v)
        cx.updated = now()
        s.commit()
        if usable(cx) and ({"strictness", "name", "instructions", "checks_off"} & set(ch)):
            build(s, cx)
        return cx_json(s, cx, detail=True)

    @router.post("/api/custom_exercises/{cid}/recordings")
    def add_recording(cid: int, body: RecordingIn, d: User = Depends(doctor_only), s=Depends(db)):
        limiter.check(f"recording:{d.id}", 20, 3600, "Too many recordings in an hour - wait a little.")
        cx = _own(s, cid, d)
        if cx.status == "archived":
            raise HTTPException(400, "Archived exercises cannot be changed")
        if s.query(CustomRecording).filter(CustomRecording.exercise_id == cx.id).count() >= MAX_RECORDINGS:
            raise HTTPException(400, f"At most {MAX_RECORDINGS} recordings per exercise - delete one first")
        if body.kind == "correct" and _primary(s, cx) is not None:
            raise HTTPException(400, "This exercise already has its recording - delete it first to record it again")
        if body.kind == "correct" and body.n_reps < 1:
            raise HTTPException(400, "Say how many repetitions you did")
        if body.kind == "mistake" and not body.text.strip():
            raise HTTPException(400, "Write the correction the patient should hear for this mistake")
        frames, vis = [], []
        try:
            for f in body.frames:
                t, w = float(f[0]), f[1]
                v = f[2] if len(f) > 2 else None        # visibility of the 33 landmarks (browsers since Milestone 13)
                if w is not None:
                    w = np.asarray(w, float)
                    if w.shape != (33, 3) or not np.isfinite(w).all():
                        w = None
                if v is not None:
                    v = np.asarray(v, float)
                    v = np.clip(v, 0.0, 1.0).tolist() if v.shape == (33,) and np.isfinite(v).all() else None
                frames.append((t, w))
                vis.append(v if w is not None else None)
        except Exception:
            raise HTTPException(400, "Malformed recording")
        if not any(v is not None for v in vis):
            vis = None                                   # an older browser: analysed as before
        an = analyse_recording(s, cx, frames, body.kind, body.n_reps, vis)
        rec = CustomRecording(exercise_id=cx.id, kind=body.kind, text=body.text.strip(), n_stated=body.n_reps,
                              view=body.view, analysis=json.dumps(an), data_enc=pack_frames(frames, vis))
        s.add(rec)
        cx.updated = now()
        s.commit()
        from .main import audit
        audit(s, d.id, "custom_recording_added", f"{cx.key}:{body.kind}:{len(frames)}")
        return dict(id=rec.id, analysis=an)

    @router.patch("/api/custom_exercises/{cid}/recordings/{rid}")
    def set_included(cid: int, rid: int, body: IncludedIn, d: User = Depends(doctor_only), s=Depends(db)):
        cx = _own(s, cid, d)
        rec = s.get(CustomRecording, rid)
        if not rec or rec.exercise_id != cx.id:
            raise HTTPException(404, "Recording not found")
        n = len(json.loads(rec.analysis)["reps"]) if rec.analysis else 0
        rec.included = json.dumps(sorted({i for i in body.included if 0 <= i < n}))
        s.commit()
        return dict(ok=True, included=json.loads(rec.included))

    @router.post("/api/custom_exercises/{cid}/recordings/{rid}/count")
    def set_count(cid: int, rid: int, body: CountIn, d: User = Depends(doctor_only), s=Depends(db)):
        """Correct the number of repetitions the doctor did: the recording is analysed again with it (the counting
        movement is chosen to match the stated number, so a wrong number can pick the wrong joint)."""
        cx = _own(s, cid, d)
        rec = s.get(CustomRecording, rid)
        if not rec or rec.exercise_id != cx.id:
            raise HTTPException(404, "Recording not found")
        main = rec.kind == "correct" and _primary(s, cx).id == rec.id
        if main and cx.status != "draft":
            raise HTTPException(400, "The main recording of a published exercise cannot be changed")
        an = analyse_recording(s, cx, unpack_frames(rec.data_enc), rec.kind, body.n_reps, unpack_vis(rec.data_enc),
                               as_primary=main)
        rec.n_stated, rec.analysis, rec.included = body.n_reps, json.dumps(an), None
        if main:
            _unbuild(cx)                         # the repetitions changed: build again
        cx.updated = now()
        s.commit()
        return dict(ok=True, analysis=an)

    @router.delete("/api/custom_exercises/{cid}/recordings/{rid}")
    def delete_recording(cid: int, rid: int, d: User = Depends(doctor_only), s=Depends(db)):
        cx = _own(s, cid, d)
        rec = s.get(CustomRecording, rid)
        if not rec or rec.exercise_id != cx.id:
            raise HTTPException(404, "Recording not found")
        main = rec.kind == "correct" and _primary(s, cx).id == rec.id
        if main and cx.status in ("published", "archived"):
            raise HTTPException(400, "This is the main recording of a published exercise. To record it again, "
                                     "delete the exercise and create it again - patients' past sessions stay in their history.")
        s.delete(rec)
        if main:
            _unbuild(cx)
        cx.updated = now()
        s.commit()
        return dict(ok=True)

    @router.post("/api/custom_exercises/{cid}/build")
    def do_build(cid: int, d: User = Depends(doctor_only), s=Depends(db)):
        limiter.check(f"build:{d.id}", 10, 600, "Too many builds - wait a few minutes.")
        cx = _own(s, cid, d)
        report = build(s, cx)
        from .main import audit
        audit(s, d.id, "custom_exercise_built", cx.key)
        return dict(cx_json(s, cx, detail=True), report=report)

    @router.post("/api/custom_exercises/{cid}/publish")
    def publish(cid: int, d: User = Depends(doctor_only), s=Depends(db)):
        cx = _own(s, cid, d)
        if cx.definition is None or not os.path.exists(models_path(cx.key)):
            raise HTTPException(400, "Build and test the exercise before publishing it")
        rep = json.loads(cx.report or "{}")
        if not rep.get("count_ok"):
            raise HTTPException(400, "The self-check did not count your own recording correctly - record again before publishing")
        cx.status, cx.updated = "published", now()
        s.commit()
        from .main import audit
        audit(s, d.id, "custom_exercise_published", cx.key)
        return cx_json(s, cx, detail=True)

    @router.post("/api/custom_exercises/{cid}/archive")
    def archive(cid: int, d: User = Depends(doctor_only), s=Depends(db)):
        cx = _own(s, cid, d)
        if cx.status != "published":
            raise HTTPException(400, "Only a published exercise can be archived")
        act = s.query(Assignment).filter(Assignment.exercise == cx.key, Assignment.active.is_(True)).all()
        for a in act:
            a.active = False
        cx.status, cx.updated, cx.paused = "archived", now(), json.dumps([a.id for a in act])
        s.commit()
        from .main import audit
        audit(s, d.id, "custom_exercise_archived", cx.key)
        return cx_json(s, cx)

    @router.post("/api/custom_exercises/{cid}/unarchive")
    def unarchive(cid: int, d: User = Depends(doctor_only), s=Depends(db)):
        cx = _own(s, cid, d)
        if cx.status != "archived":
            raise HTTPException(400, "This exercise is not archived")
        if _primary(s, cx) is None or cx.definition is None or not os.path.exists(models_path(cx.key)):
            _unbuild(cx)
            cx.status = "draft"           # nothing to publish: record it again
        else:
            cx.status = "published"       # the prescriptions archiving paused are resumed
            ids = json.loads(cx.paused or "[]")
            if ids:
                s.query(Assignment).filter(Assignment.id.in_(ids)).update({"active": True}, synchronize_session=False)
        cx.paused, cx.updated = None, now()
        s.commit()
        return cx_json(s, cx)

    @router.delete("/api/custom_exercises/{cid}")
    def delete(cid: int, d: User = Depends(doctor_only), s=Depends(db)):
        cx = _own(s, cid, d)
        # removed with it: recordings, models, prescriptions, personal baselines. Sessions patients already did stay
        # in their history: then the exercise is only marked deleted, so those sessions keep its name.
        from .db import Baseline
        n_asg = s.query(Assignment).filter(Assignment.exercise == cx.key).delete()
        s.query(Baseline).filter(Baseline.exercise == cx.key).delete()
        s.query(CustomRecording).filter(CustomRecording.exercise_id == cx.id).delete()
        _unbuild(cx)
        n_ses = s.query(ExSession).filter(ExSession.exercise == cx.key).execution_options(include_deleted=True).count()
        if n_ses:
            cx.status, cx.shared, cx.paused, cx.updated = "deleted", False, None, now()
        else:
            unregister_custom(cx.key)
            s.delete(cx)
        s.commit()
        from .main import audit
        audit(s, d.id, "custom_exercise_deleted", f"{cx.key}:{n_asg} prescriptions removed, {n_ses} sessions kept")
        return dict(ok=True, prescriptions=n_asg, sessions=n_ses)

    @router.get("/api/custom_exercises/{cid}/demo")
    def demo(cid: int, u: User = Depends(current_user), s=Depends(db)):
        """A typical repetition of the doctor's recording as 2-D landmark frames (animated figure)."""
        cx = s.get(CustomExercise, cid)
        if not cx:
            raise HTTPException(404, "Not found")
        ok = (u.role == "doctor" and visible(cx, u)) or (u.role == "patient" and s.query(Assignment).filter(
            Assignment.patient_id == u.id, Assignment.exercise == cx.key).count() > 0)
        if not ok:
            raise HTTPException(404, "Not found")
        prim = _primary(s, cx)
        if prim is None or not prim.analysis:
            raise HTTPException(404, "No recording yet")
        an = json.loads(prim.analysis)
        inc = _included(prim, an["reps"])
        if not inc:
            raise HTTPException(404, "No repetition")
        # the doctor's whole set, from the first to the last repetition used as a reference, in real time (like a
        # video of the demonstration) - it used to loop one typical repetition
        frames = unpack_frames(prim.data_enc)
        t0 = next(t for t, w in frames if w is not None)
        reps = [an["reps"][i] for i in inc]
        a = min(r.get("t_start", t0 + r["start"] * 100.0) for r in reps) - 600.0
        b = max(r.get("t_end", t0 + r["end"] * 100.0) for r in reps) + 600.0
        fps, out, nxt = 12.0, [], -1e18
        for t, w in frames:
            if w is not None and a <= t <= b and t >= nxt:
                out.append(np.round(np.asarray(w)[:, :2], 3).tolist())
                nxt = t + 1000.0 / fps
        return dict(frames=out, fps=fps, reps=len(reps), sided=cx.sided, side=cx.side)

    @router.get("/api/custom_exercises/{cid}/learning")
    def learning(cid: int, d: User = Depends(doctor_only), s=Depends(db)):
        return learning_status(s, _own(s, cid, d))

    @router.post("/api/custom_exercises/{cid}/train")
    def do_train(cid: int, d: User = Depends(doctor_only), s=Depends(db)):
        limiter.check(f"train:{d.id}", 5, 3600, "Too many training runs - wait a while.")
        cx = _own(s, cid, d)
        out = train(s, cx)
        from .main import audit
        audit(s, d.id, "custom_exercise_trained", cx.key)
        return out

    @router.put("/api/sessions/{sid}/labels")
    def set_labels(sid: int, body: LabelsIn, d: User = Depends(doctor_only), s=Depends(db)):
        """The doctor's correct / incorrect judgement of repetitions of a patient's session (learning stage)."""
        x = s.get(ExSession, sid)
        owner = s.get(User, x.patient_id) if x else None
        if not x or not (owner.doctor_id == d.id or owner.id == d.id):
            raise HTTPException(404, "Not found")
        from .main import audit, patient_of
        if owner.id != d.id:
            patient_of(s, d, owner.id)
        for n, lab in body.labels.items():
            s.query(RepLabel).filter(RepLabel.session_id == sid, RepLabel.rep_n == int(n)).delete()
            if lab in (0, 1):
                s.add(RepLabel(session_id=sid, rep_n=int(n), label=int(lab), doctor_id=d.id))
        audit(s, d.id, "session_labelled", f"{sid}:{len(body.labels)}", patient_id=owner.id if owner.id != d.id else None)
        return dict(ok=True, labels=session_labels(s, sid))

    app.include_router(router)


def session_labels(s, sid: int) -> dict:
    return {str(lb.rep_n): lb.label for lb in s.query(RepLabel).filter(RepLabel.session_id == sid).all()}


def custom_of(s, key: str):
    return s.query(CustomExercise).filter(CustomExercise.key == key).first()


__all__ = ["install", "load_registry", "custom_listing", "can_use", "session_labels", "custom_of", "get_exercise"]
