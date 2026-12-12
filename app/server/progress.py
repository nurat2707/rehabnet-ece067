"""Multi-session progress tracking (Milestone 4): trends per exercise and weekly adherence."""
from __future__ import annotations

import datetime as dt

import numpy as np

from rehabnet.core.exercises import exercise_name

from . import security as sec
from .db import Assignment, Baseline, Session, now


def _trend(days, values):
    """Least-squares slope per week and a plain-language label."""
    x, y = np.asarray(days, float), np.asarray(values, float)
    ok = np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(y) < 3 or np.ptp(x) < 1:
        return None, "not enough sessions yet"
    slope = float(np.polyfit(x, y, 1)[0]) * 7
    resid = y - np.polyval(np.polyfit(x, y, 1), x)
    noise = float(np.std(resid)) / max(np.sqrt(len(y)), 1)
    if abs(slope) < max(1.0, noise):
        label = "stable"
    else:
        label = "improving" if slope > 0 else "getting worse"
    return round(slope, 2), label


def _rom_vs_baseline(b, sessions) -> dict:
    """Range of motion of the counting movement (degrees) compared with the patient's baseline: the clinically
    useful number for a patient whose range is limited (Milestone 9)."""
    if b is None:
        return dict(baseline=None)
    from .baseline import session_count_rom
    bdata = sec.decrypt_json(b.data_enc) or {}
    base = bdata.get("count_rom")
    roms = [session_count_rom(sec.decrypt_json(x.data_enc) or {}, x.exercise, x.side) for x in sessions]
    after = [r for x, r in zip(sessions, roms) if r is not None and x.started >= b.created]
    last = round(float(np.mean(after[-3:])), 1) if after else None
    return dict(baseline=dict(created=b.created.isoformat() + "Z", count_rom=base, reps=len(bdata.get("reps", []))),
                rom_last_avg=last, rom_vs_baseline=round(last - base, 1) if last is not None and base is not None else None,
                _roms=roms)


def progress_report(s, patient_id: int) -> dict:
    ss = (s.query(Session).filter(Session.patient_id == patient_id, Session.ended.isnot(None))
          .order_by(Session.started).all())
    by_ex = {}
    for x in ss:
        by_ex.setdefault(x.exercise, []).append(x)
    baselines = {}
    for b in s.query(Baseline).filter(Baseline.patient_id == patient_id).order_by(Baseline.created).all():
        baselines[b.exercise] = b   # newest per exercise
    exercises = []
    for exn, lst in by_ex.items():
        t0 = lst[0].started
        days = [(x.started - t0).total_seconds() / 86400 for x in lst]
        scores = [x.mean_score for x in lst]
        slope, label = _trend(days, [v if v is not None else np.nan for v in scores])
        rom = [x.rom_score for x in lst]
        rslope, rlabel = _trend(days, [v if v is not None else np.nan for v in rom])
        first = [v for v in scores[:3] if v is not None]
        last = [v for v in scores[-3:] if v is not None]
        exercises.append(dict(
            exercise=exn, name=exercise_name(exn), sessions=len(lst),
            series=[dict(id=x.id, date=x.started.isoformat() + "Z", score=x.mean_score, reps=x.reps,
                         target=x.target_reps, rom=x.rom_score, stability=x.stability_score,
                         consistency=x.consistency) for x in lst],
            score_trend_per_week=slope, score_trend=label, rom_trend_per_week=rslope, rom_trend=rlabel,
            first_avg=round(float(np.mean(first)), 1) if first else None,
            last_avg=round(float(np.mean(last)), 1) if last else None,
            **_rom_vs_baseline(baselines.get(exn), lst)))
        if baselines.get(exn) is not None:   # range of motion (degrees) per session, for the chart
            roms = exercises[-1].pop("_roms")
            for pt, r in zip(exercises[-1]["series"], roms):
                pt["rom_deg"] = r
        else:
            exercises[-1].pop("_roms", None)
    # weekly adherence over the last 8 weeks: sessions done / sessions planned
    asg = s.query(Assignment).filter(Assignment.patient_id == patient_id).all()
    weeks = []
    today = now()
    for w in range(7, -1, -1):
        a = today - dt.timedelta(days=7 * (w + 1))
        b = today - dt.timedelta(days=7 * w)
        # a prescription counts for a week only if it existed for at least half of that week
        planned = sum(x.per_week for x in asg if x.created <= a + dt.timedelta(days=3.5) and (x.active or x.created > a))
        done = sum(1 for x in ss if a <= x.started < b)
        weeks.append(dict(week_start=a.date().isoformat(), planned=planned, done=done,
                          adherence=(min(100, round(100 * done / planned)) if planned else None)))
    return dict(exercises=exercises, weeks=weeks, total_sessions=len(ss))
