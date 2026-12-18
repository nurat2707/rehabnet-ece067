"""Automated PDF progress report for a patient (Milestone 4)."""
from __future__ import annotations

import datetime as dt
import io
from xml.sax.saxutils import escape as _esc

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from reportlab.lib import colors  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet  # noqa: E402
from reportlab.lib.units import cm  # noqa: E402
from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle  # noqa: E402

from rehabnet.core.exercises import exercise_name  # noqa: E402

from . import security as sec  # noqa: E402
import numpy as np  # noqa: E402

from .db import Assignment, Session, User  # noqa: E402
from .progress import progress_report  # noqa: E402

NAVY = colors.HexColor("#122B4A")
TEAL = colors.HexColor("#0F766E")
FACTOR = {"form": "form check", "posture": "movement path", "similarity": "movement shape", "rom": "range of motion",
          "stability": "stability", "tempo": "tempo", "symmetry": "symmetry"}


def _png(fig) -> io.BytesIO:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=170, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return buf


def _exercise_chart(points):
    """Session score and range of motion (degrees) of one exercise over time."""
    d = [p["date"] for p in points]
    fig, ax = plt.subplots(figsize=(7.6, 2.3))
    sc = [p["score"] for p in points]
    ax.plot(d, sc, "o-", color="#0F766E", lw=1.8, ms=4, label="session score")
    ax.set_ylim(0, 100); ax.set_ylabel("score (0-100)", fontsize=8)
    ax.axhspan(80, 100, color="#0F766E", alpha=0.06)
    ax.tick_params(labelsize=7.5)
    ax.spines[["top"]].set_visible(False)
    rom = [p["rom_deg"] for p in points]
    if any(v is not None for v in rom):
        ax2 = ax.twinx()
        dd = [x for x, v in zip(d, rom) if v is not None]
        ax2.plot(dd, [v for v in rom if v is not None], "s--", color="#D97706", lw=1.4, ms=3.5, label="range of motion")
        ax2.set_ylabel("range (\u00b0)", fontsize=8, color="#B45309")
        ax2.tick_params(labelsize=7.5, colors="#B45309")
        ax2.spines[["top"]].set_visible(False)
        ax2.set_ylim(0, max(10, max(v for v in rom if v is not None) * 1.25))
        h1, l1 = ax.get_legend_handles_labels(); h2, l2 = ax2.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, frameon=False, fontsize=7.5, loc="lower left", ncol=2)
    fig.autofmt_xdate()
    return _png(fig)


def _adherence_chart(weeks):
    fig, ax = plt.subplots(figsize=(7.6, 1.9))
    x = [w["week_start"][5:] for w in weeks]
    ax.bar(x, [w["planned"] for w in weeks], color="#E5E7EB", label="planned")
    ax.bar(x, [w["done"] for w in weeks], color="#0F766E", width=0.5, label="done")
    ax.set_ylabel("sessions", fontsize=8); ax.tick_params(labelsize=7.5)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(frameon=False, fontsize=7.5, loc="upper left", ncol=2)
    return _png(fig)


def _session_details(s, x):
    """(range of motion in degrees, repetitions flagged, corrections) of one finished session."""
    from collections import Counter
    data = sec.decrypt_json(x.data_enc) or {}
    reps = data.get("reps", [])
    fb = Counter()
    for r in reps:
        for m in r.get("feedback", []):
            if m.get("severity", 0) > 0:
                fb[m["text"].split(" (")[0].split(" - this one")[0]] += 1
    try:
        from .baseline import session_count_rom
        rom = session_count_rom(data, x.exercise, x.side)
    except Exception:          # an exercise that no longer exists
        rom = None
    return rom, sum(1 for r in reps if r.get("score", 100) < 60), len(reps), fb


def _header_footer(title, generated):
    def draw(canvas, doc):
        canvas.saveState()
        w, h = A4
        canvas.setFillColor(NAVY)
        canvas.rect(0, h - 1.15 * cm, w, 1.15 * cm, fill=1, stroke=0)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 10.5)
        canvas.drawString(1.8 * cm, h - 0.75 * cm, "RehabNet  |  Remote physiotherapy monitoring")
        canvas.setFont("Helvetica", 8.5)
        canvas.drawRightString(w - 1.8 * cm, h - 0.75 * cm, "CONFIDENTIAL - medical record")
        canvas.setFillColor(colors.grey)
        canvas.setFont("Helvetica", 7.5)
        canvas.drawString(1.8 * cm, 0.9 * cm, f"{title}  |  generated {generated}")
        canvas.drawRightString(w - 1.8 * cm, 0.9 * cm, f"Page {doc.page}")
        canvas.setStrokeColor(colors.lightgrey)
        canvas.line(1.8 * cm, 1.2 * cm, w - 1.8 * cm, 1.2 * cm)
        canvas.restoreState()
    return draw


def patient_pdf(s, p: User) -> bytes:
    from collections import Counter
    styles = getSampleStyleSheet()
    title = ParagraphStyle("t", parent=styles["Title"], textColor=NAVY, fontSize=17, spaceAfter=2, alignment=0)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], textColor=TEAL, fontSize=12, spaceBefore=12, spaceAfter=5, keepWithNext=1)
    h3 = ParagraphStyle("h3", parent=styles["Heading3"], textColor=NAVY, fontSize=10.5, spaceBefore=8, spaceAfter=3, keepWithNext=1)
    body = ParagraphStyle("b", parent=styles["BodyText"], fontSize=9.3, leading=13)
    small = ParagraphStyle("s", parent=body, fontSize=7.8, leading=10, textColor=colors.HexColor("#555555"))
    bullet = ParagraphStyle("bl", parent=body, leftIndent=12, bulletIndent=2)
    nowdt = dt.datetime.now()
    generated = nowdt.strftime("%d %b %Y %H:%M")
    doctor = s.get(User, p.doctor_id) if p.doctor_id else None
    prog = progress_report(s, p.id)
    asg = s.query(Assignment).filter(Assignment.patient_id == p.id).order_by(Assignment.created).all()
    sess = s.query(Session).filter(Session.patient_id == p.id, Session.ended.isnot(None)).order_by(Session.started).all()
    details = {x.id: _session_details(s, x) for x in sess}
    report_id = f"RN-{p.id:04d}-{nowdt.strftime('%Y%m%d')}"

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm, topMargin=1.9 * cm,
                            bottomMargin=1.7 * cm, title=f"Progress report - {p.full_name}", author="RehabNet")
    el = [Paragraph("Physiotherapy progress report", title),
          Paragraph(f"Home exercise programme monitored with RehabNet &nbsp;|&nbsp; Report {report_id}", small), Spacer(1, 8)]

    # ---- patient and clinician
    age = f"{nowdt.year - p.birth_year} years (born {p.birth_year})" if p.birth_year else "-"
    period = f"{sess[0].started:%d %b %Y} to {sess[-1].started:%d %b %Y}" if sess else "no sessions yet"
    info = [[_b("Patient"), _x(p.full_name), _b("Patient ID"), _x(p.username)],
            [_b("Age"), age, _b("Condition"), Paragraph(_x(p.condition) or "-", body)],
            [_b("Treating clinician"), _x(doctor.full_name) if doctor else "-", _b("Report date"), nowdt.strftime("%d %b %Y")],
            [_b("Reporting period"), period, _b("Sessions recorded"), str(len(sess))]]
    t = Table(info, colWidths=[3.3 * cm, 5.4 * cm, 3.2 * cm, 5.5 * cm])
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9), ("BOX", (0, 0), (-1, -1), 0.6, NAVY),
                           ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey), ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F1F5F9")),
                           ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#F1F5F9")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    el.append(t)

    # ---- summary
    el.append(Paragraph("1. Summary", h2))
    last4 = [w for w in prog["weeks"][-4:] if w["planned"]]
    done4, plan4 = sum(w["done"] for w in last4), sum(w["planned"] for w in last4)
    adh = min(100, round(100 * done4 / max(1, plan4))) if last4 else None
    all_scores = [x.mean_score for x in sess if x.mean_score is not None]
    first3 = float(np.mean(all_scores[:3])) if all_scores else None
    last3 = float(np.mean(all_scores[-3:])) if all_scores else None
    active = [a for a in asg if a.active]
    obs = _observations(prog, details, sess, adh, first3, last3)
    if sess:
        narrative = (f"{_x(p.full_name.split(' (')[0])} completed {len(sess)} monitored session{'s' if len(sess) != 1 else ''} "
                     f"between {sess[0].started:%d %b} and {sess[-1].started:%d %b %Y}, with {len(active)} exercise"
                     f"{'s' if len(active) != 1 else ''} currently prescribed.")
        if adh is not None:
            narrative += (f" Over the last 4 weeks {done4} sessions were done of {plan4} planned"
                          + (f" ({adh} %)." if done4 <= plan4 else " - more than prescribed."))
        if first3 is not None and len(all_scores) >= 4:
            narrative += f" The average session score moved from {first3:.0f} (first 3 sessions) to {last3:.0f} (last 3)."
    else:
        narrative = "No monitored sessions have been recorded yet."
    el.append(Paragraph(narrative, body))
    kf = [["Sessions recorded", "Adherence (last 4 weeks)", "Score: first 3 sessions", "Score: last 3 sessions"],
          [str(len(sess)), "-" if adh is None else f"{adh} %", _n(first3), _n(last3)]]
    t = Table(kf, colWidths=[4.35 * cm] * 4)
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, 0), 7.8), ("TEXTCOLOR", (0, 0), (-1, 0), colors.grey),
                           ("FONTSIZE", (0, 1), (-1, 1), 15), ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
                           ("TEXTCOLOR", (0, 1), (-1, 1), NAVY), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                           ("BOX", (0, 0), (-1, -1), 0.4, colors.lightgrey), ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.lightgrey),
                           ("TOPPADDING", (0, 1), (-1, 1), 6), ("BOTTOMPADDING", (0, 1), (-1, 1), 8)]))
    el += [Spacer(1, 6), t]

    # ---- programme
    el.append(Paragraph("2. Current home exercise programme", h2))
    if active:
        rows = [["Exercise", "Side", "Dose", "Per week", "Prescribed", "Instructions"]]
        for a in active:
            rows.append([Paragraph(_x(exercise_name(a.exercise)), body), {"l": "left", "r": "right"}.get(a.side, "both"),
                         f"{a.sets} x {a.reps}", f"{a.per_week}x", a.created.strftime("%d %b %Y"), Paragraph(_x(a.notes) or "-", small)])
        el.append(_table(rows, [3.8, 1.4, 1.6, 1.6, 2.4, 6.6]))
        paused = [a for a in asg if not a.active]
        if paused:
            el.append(Paragraph("Paused: " + ", ".join(_x(exercise_name(a.exercise)) for a in paused) + ".", small))
    else:
        el.append(Paragraph("No exercise is currently prescribed.", body))

    # ---- progress by exercise
    el.append(Paragraph("3. Progress by exercise", h2))
    if not prog["exercises"]:
        el.append(Paragraph("No sessions yet.", body))
    for k, e in enumerate(prog["exercises"], 1):
        xs = [x for x in sess if x.exercise == e["exercise"]]
        pts = [dict(date=x.started, score=x.mean_score, rom_deg=details[x.id][0]) for x in xs]
        roms = [p_["rom_deg"] for p_ in pts if p_["rom_deg"] is not None]
        flagged = sum(details[x.id][1] for x in xs)
        total = sum(details[x.id][2] for x in xs)
        fb = Counter()
        for x in xs:
            fb.update(details[x.id][3])
        block = [Paragraph(f"3.{k} {_x(e['name'])}", h3)]
        rows = [["Sessions", "Period", "Score: first 3 / last 3", "Score trend", "Range: first / latest / best", "Reps needing correction"],
                [str(e["sessions"]), f"{xs[0].started:%d %b} - {xs[-1].started:%d %b}",
                 f"{_n(e['first_avg'])} / {_n(e['last_avg'])}",
                 e["score_trend"] + (f" ({e['score_trend_per_week']:+.1f}/wk)" if e["score_trend_per_week"] is not None else ""),
                 " / ".join(_deg(v) for v in ((roms[0], roms[-1], max(roms)) if roms else (None, None, None))),
                 f"{flagged} of {total} ({round(100 * flagged / total)} %)" if total else "-"]]
        block.append(_table(rows, [1.9, 2.6, 2.5, 3.3, 3.7, 3.4]))
        if e.get("baseline"):
            b = e["baseline"]
            txt = f"Personal baseline set {b['created'][:10]}: range {_deg(b['count_rom'])}"
            if e.get("rom_last_avg") is not None:
                txt += f"; recent sessions {_deg(e['rom_last_avg'])}" + ("" if e.get("rom_vs_baseline") is None else f" ({e['rom_vs_baseline']:+.0f}\u00b0)")
            block.append(Paragraph(txt + ".", small))
        if len(pts) >= 2:
            block.append(Image(_exercise_chart(pts), width=17 * cm, height=5.1 * cm))
        if fb:
            block.append(Paragraph("Most frequent corrections: " + "; ".join(
                f"{_x(t_)} ({c} rep{'s' if c != 1 else ''})" for t_, c in fb.most_common(3)) + ".", small))
        el.append(KeepTogether(block))

    # ---- adherence
    wk = [w for w in prog["weeks"] if w["planned"]]
    if wk:
        el.append(Paragraph("4. Adherence (sessions done / planned, by week)", h2))
        first = next(i for i, w in enumerate(prog["weeks"]) if w["planned"] or w["done"])
        el.append(Image(_adherence_chart(prog["weeks"][max(0, first - 1):]), width=17 * cm, height=4.2 * cm))
        rows = [["Week from"] + [w["week_start"][5:] for w in wk], ["Done / planned"] + [f"{w['done']}/{w['planned']}" for w in wk],
                ["Adherence"] + [f"{w['adherence']} %" for w in wk]]
        el.append(_table(rows, [2.6] + [14.4 / len(wk)] * len(wk)))

    # ---- session log
    el.append(Paragraph("5. Session log (most recent 15)", h2))
    if sess:
        rows = [["Date", "Exercise", "Reps", "Score", "Range", "Weakest factor", "Main correction"]]
        for x in list(reversed(sess))[:15]:
            rom, _, _, fb = details[x.id]
            top = fb.most_common(1)[0][0] if fb else "none needed"
            rows.append([x.started.strftime("%d %b %H:%M"), Paragraph(_x(exercise_name(x.exercise)), small), f"{x.reps}/{x.target_reps}",
                         _n(x.mean_score), _deg(rom), FACTOR.get(x.weakest, x.weakest or "-"), Paragraph(_x(top), small)])
        el.append(_table(rows, [2.3, 3.0, 1.4, 1.4, 1.5, 2.6, 5.2]))
    else:
        el.append(Paragraph("No sessions yet.", body))

    # ---- clinical impression and sign-off
    el.append(Paragraph("6. Observations", h2))
    el.append(Paragraph("Generated from the session data; for the clinician to confirm.", small))
    for o in obs or ["No notable findings from the session data."]:
        el.append(Paragraph(o, bullet, bulletText="\u2022"))
    el.append(Paragraph("7. Clinician's assessment and plan", h2))
    lines = Table([[""] for _ in range(6)], colWidths=[17.4 * cm], rowHeights=[0.75 * cm] * 6)
    lines.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.lightgrey)]))
    el.append(lines)
    el.append(Spacer(1, 14))
    sign = Table([[f"Clinician: {_x(doctor.full_name) if doctor else ''}", "Signature: ______________________", "Date: ______________"]],
                 colWidths=[6.6 * cm, 6.6 * cm, 4.2 * cm])
    sign.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9)]))
    el.append(sign)
    el.append(Spacer(1, 12))
    el.append(Paragraph("About the measurements: the patient's own camera tracks 33 body landmarks; only the landmarks are "
                        "stored, never video. Scores (0-100) compare each repetition with correct demonstrations measured the "
                        "same way; range of motion is the median movement of the main joint per repetition. These figures "
                        "support, but do not replace, clinical examination and judgement.", small))
    hf = _header_footer(f"Progress report - {p.full_name} ({report_id})", generated)
    doc.build(el, onFirstPage=hf, onLaterPages=hf)
    return buf.getvalue()


def _observations(prog, details, sess, adh, first3, last3) -> list[str]:
    """Plain-language findings from the data, for the clinician to confirm or strike out."""
    out = []
    if adh is not None:
        if adh < 60:
            out.append(f"Low adherence: {adh} % of planned sessions in the last 4 weeks - discuss barriers to home exercise.")
        elif adh >= 90:
            out.append(f"Very good adherence ({adh} % of planned sessions in the last 4 weeks).")
    for e in prog["exercises"]:
        nm = _x(e["name"])
        if e["score_trend"] in ("improving", "getting worse") and e["sessions"] >= 4:
            out.append(f"{nm}: movement quality {e['score_trend']} "
                       f"({e['score_trend_per_week']:+.1f} points per week over {e['sessions']} sessions).")
        if e.get("rom_vs_baseline") is not None and abs(e["rom_vs_baseline"]) >= 8:
            out.append(f"{nm}: range of motion {'up' if e['rom_vs_baseline'] > 0 else 'down'} "
                       f"{abs(e['rom_vs_baseline']):.0f}\u00b0 compared with the personal baseline.")
        xs = [x for x in sess if x.exercise == e["exercise"]]
        tot = sum(details[x.id][2] for x in xs)
        fl = sum(details[x.id][1] for x in xs)
        if tot >= 10 and fl / tot >= 0.4:
            from collections import Counter
            fb = Counter()
            for x in xs:
                fb.update(details[x.id][3])
            top = fb.most_common(1)[0][0] if fb else "form"
            out.append(f"{nm}: {round(100 * fl / tot)} % of repetitions needed a correction, most often \u201c{_x(top)}\u201d - "
                       "consider reviewing technique with the patient.")
    if first3 is not None and last3 is not None and len(sess) >= 6 and last3 - first3 <= -10:
        out.append(f"Overall scores dropped from {first3:.0f} to {last3:.0f} - check for pain, fatigue or camera set-up.")
    return out


def _b(text):
    return Paragraph(f"<b>{_x(text)}</b>", ParagraphStyle("lab", fontSize=8.5, textColor=NAVY))


def _x(text) -> str:
    """Text from the database is printed as text: ReportLab paragraphs interpret <tags> (links, fonts), so a note
    must never be able to add a link or break the report (docs/security_audit.md M-4)."""
    return _esc(str(text or ""), {'"': "&quot;"})


def _deg(v):
    return "-" if v is None else f"{v:.0f}\u00b0"


def _n(v):
    return "-" if v is None else f"{v:.0f}"


_CELL = ParagraphStyle("cell", fontName="Helvetica", fontSize=8.3, leading=10)
_HEAD = ParagraphStyle("head", fontName="Helvetica-Bold", fontSize=8.3, leading=10, textColor=colors.white)


def _table(rows, widths_cm):
    # text cells wrap inside their column instead of running into the next one
    rows = [[Paragraph(_x(c), _HEAD if i == 0 else _CELL) if isinstance(c, str) else c for c in r] for i, r in enumerate(rows)]
    t = Table(rows, colWidths=[w * cm for w in widths_cm], repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.whitesmoke, colors.white]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return t
