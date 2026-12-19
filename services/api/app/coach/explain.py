"""Why the plan looks the way it does, read from the decision trace (DESIGN.md §10).

The planner leaves a `why` on every block, session and prescription (rule id, what it
decided, plain coaching text). This module is the one reader of that trace for people:
the coach's `explain` tool answers "why squats on Monday?" from it, so the chat says what
the planner actually did instead of a reason made up afterwards; the app's "Why?" sheets
show the same entries and open the rule's evidence (`GET /rulebook/rules/{id}`).

Targets are resolved leniently: the model often names an exercise or a day instead of an
id, or invents an id ("deadlift_monday_3011"), so an unknown id falls back to the words in
it, then to the exercise name and the day.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app import clock, rulebook
from app.coach import ad_hoc
from app.models import Plan
from app.models.plan import Block, Prescription, Session, Why

#: What each kind of trace entry decided, as the athlete reads it.
KIND_LABELS: dict[str, str] = {
    "goal": "Goal",
    "frequency": "How often",
    "schedule": "Which days",
    "block": "Plan length",
    "effort": "Effort",
    "progression": "Progression",
    "deload": "Lighter week",
    "ramp": "Easing back in",
    "phase": "This week",
    "split": "Workout type",
    "time": "Fitting your time",
    "selection": "Why this exercise",
    "dose": "Sets and reps",
    "volume": "Weekly sets",
    "rest": "Rest",
    "load": "Starting weight",
    "novelty": "New in this plan",
    "change": "Changed since",
    "injury": "Injury",
    "pain": "Pain",
    "soreness": "Soreness",
}

#: How sure the rule book is, by basis, in the athlete's words.
BASIS_LABELS: dict[str, str] = {
    "evidence": "Backed by research",
    "consensus": "Expert consensus",
    "convention": "Coaching practice",
    "preference": "Your preference",
    "safety": "Safety limit",
}

GUIDANCE = (
    "Answer in plain coaching words from `reasons`, in a line or two per point: these are "
    "the reasons the plan was actually built with, so don't add others. Don't quote papers, "
    "authors or rule ids unless the athlete asked what the research says (then call explain "
    "again with evidence=true). The app shows a Why? button with the sources."
)


@dataclass
class Target:
    about: str  # plan | session | exercise
    label: str
    why: list[Why]
    session: Session | None = None
    prescription: Prescription | None = None
    block: Block | None = None


def reasons(why: list[Why]) -> list[dict]:
    """A trace as plain lines: what was decided, why, and the rule behind it."""
    book = rulebook.get()
    out = []
    for w in why:
        try:
            basis = book.rule(w.rule).basis
        except KeyError:
            basis = None
        out.append({
            "decided": KIND_LABELS.get(w.kind, w.kind.replace("_", " ").capitalize()),
            "reason": w.text,
            "rule": w.rule,
            **({"basis": basis} if basis else {}),
        })
    return out


def evidence(rule_ids: list[str]) -> list[dict]:
    """What the research says behind these rules, compact enough for the model: the
    claim, how sure it is and the short source names. Conventions say they're practice."""
    book = rulebook.get()
    out = []
    for rid in dict.fromkeys(rule_ids):
        try:
            rule = book.rule(rid)
        except KeyError:
            continue
        entry: dict = {"rule": rid, "title": rule.title,
                       "basis": BASIS_LABELS.get(rule.basis, rule.basis)}
        claims = []
        for cid in rule.claims:
            c = book.claim(cid)
            claims.append({
                "says": c.statement,
                "certainty": c.certainty,
                "sources": [_short(book.source(s)) for s in c.sources],
            })
        if claims:
            entry["claims"] = claims
        if rule.basis == "convention":
            entry["note"] = ("coaching practice; no study behind it" if not claims else
                             "coaching practice inside what the research allows")
        out.append(entry)
    return out


def _short(source: rulebook.Source) -> str:
    first = re.split(r"[,;&]| and ", source.authors)[0].strip()
    surname = first.split()[0] if first else source.authors
    more = " et al." if any(sep in source.authors for sep in (",", "&", " and ")) else ""
    return f"{surname}{more} {source.year} ({source.kind})"


# ------------------------------------------------------------------ targets
def resolve(plan: Plan, *, session_id: str | None = None, prescription_id: str | None = None,
            exercise: str | None = None, day: str | None = None,
            today: date | None = None) -> Target:
    """The part of the plan a question is about. Ids win when they exist; an unknown id is
    read for the words in it; then the exercise name (on `day` if given, else the next
    session that has it); then the day's session; else the block."""
    today = today or clock.today()
    sessions = plan.all_sessions()
    by_presc = {p.id: (s, p) for s in sessions for p in s.prescriptions}
    by_session = {s.id: s for s in sessions}

    if prescription_id and prescription_id in by_presc:
        return _exercise_target(*by_presc[prescription_id])
    if session_id and session_id in by_session and not exercise:
        return _session_target(by_session[session_id])

    on_day = _day(day, today)
    words = " ".join(w for w in (exercise, _id_words(prescription_id), _id_words(session_id))
                     if w)
    if on_day is None and words:
        on_day = _day(words, today)
    pool = [by_session[session_id]] if session_id in by_session else sessions
    if on_day is not None:
        pool = [s for s in pool if s.date == on_day] or pool
    if words:
        hit = _find_exercise(pool, words, today)
        if hit is not None:
            return _exercise_target(*hit)
    if session_id in by_session:
        return _session_target(by_session[session_id])
    if on_day is not None:
        same = [s for s in sessions if s.date == on_day]
        if same:
            return _session_target(same[0])
    block = plan.blocks[0] if plan.blocks else None
    return Target("plan", plan.title, list(block.why) if block else [], block=block)


def _exercise_target(session: Session, presc: Prescription) -> Target:
    return Target("exercise", f"{presc.display_name} on {_when(session.date)}",
                  list(presc.why), session=session, prescription=presc)


def _session_target(session: Session) -> Target:
    focus = session.focus.replace("_", " ")
    return Target("session", f"{focus} on {_when(session.date)}", list(session.why),
                  session=session)


def _when(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b}"


def _day(text: str | None, today: date) -> date | None:
    if not text:
        return None
    try:
        return ad_hoc.resolve_day(text, today)
    except ad_hoc.AdHocError:
        return None


_STOP = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
         "today", "tomorrow", "session", "the", "on", "and", "my", "of", "next", "this",
         "workout", "exercise", "day", "week"}


def _id_words(raw: str | None) -> str:
    """An invented id ("deadlift_monday_3011") read as words ("deadlift monday")."""
    if not raw:
        return ""
    return " ".join(w for w in re.split(r"[^a-z]+", raw.lower()) if len(w) > 2)


def _tokens(text: str) -> set[str]:
    words = {w for w in re.findall(r"[a-z]+", text.lower()) if w not in _STOP}
    # "squats" names the same lift as "squat"
    return {w[:-1] if w.endswith("s") and len(w) > 3 else w for w in words}


def _find_exercise(sessions: list[Session], words: str, today: date,
                   ) -> tuple[Session, Prescription] | None:
    want = _tokens(words)
    if not want:
        return None
    best: tuple[float, int, Session, Prescription] | None = None
    for s in sessions:
        for p in s.prescriptions:
            have = _tokens(p.display_name + " " + p.exercise_id.replace("_", " "))
            overlap = len(want & have)
            if not overlap:
                continue
            score = overlap / len(want)
            # the next session that has it, else the most recent one
            distance = (s.date - today).days
            order = distance if distance >= 0 else 10_000 - distance
            key = (score, -order)
            if best is None or key > (best[0], best[1]):
                best = (score, -order, s, p)
    if best is None or best[0] < 0.5:
        return None
    return best[2], best[3]


def answer(plan: Plan, *, session_id: str | None = None, prescription_id: str | None = None,
           exercise: str | None = None, day: str | None = None, with_evidence: bool = False,
           today: date | None = None) -> dict:
    """The `explain` tool's plan part: what the question is about and the trace's reasons.
    An exercise also carries its session's reasons; a session its block's."""
    target = resolve(plan, session_id=session_id, prescription_id=prescription_id,
                     exercise=exercise, day=day, today=today)
    out: dict = {"about": target.about, "target": target.label,
                 "reasons": reasons(target.why)}
    if target.session is not None:
        out["session_id"] = target.session.id
        if target.about == "exercise":
            out["session_reasons"] = reasons(target.session.why)
    if target.prescription is not None:
        out["prescription_id"] = target.prescription.id
    if target.session is not None:
        sid = target.session.id
        week = next((w for b in plan.blocks for w in b.weeks
                     if any(s.id == sid for s in w.sessions)), None)
        if week is not None and week.is_deload:
            out["week"] = f"week {week.index} is a lighter week"
    if target.about == "plan":
        # "Why so much rest on my first exercise?" names no exercise or day: the next
        # session's reasons let the coach answer it from the trace instead of guessing.
        upcoming = next_session(plan, today or clock.today())
        if upcoming is not None:
            out["next_session"] = {
                "session": _session_target(upcoming).label,
                "session_id": upcoming.id,
                "reasons": reasons(upcoming.why),
                "exercises": [
                    {"exercise": p.display_name, "prescription_id": p.id,
                     "reasons": [{"decided": r["decided"], "reason": r["reason"]}
                                 for r in reasons(p.why)]}
                    for p in upcoming.prescriptions
                ],
            }
    if not target.why and target.about != "plan":
        out["note"] = ("no recorded reasons for this one (built before reasons were kept, or "
                       "added by hand); say what you can see and don't invent a rule")
    if with_evidence:
        out["evidence"] = evidence([w.rule for w in target.why])
    out["how_to_answer"] = GUIDANCE
    return out


def next_session(plan: Plan, today: date) -> Session | None:
    """The next session still to do: today or later, not done or skipped."""
    open_ = [s for s in plan.all_sessions() if s.date >= today
             and s.status.value not in ("done", "skipped")]
    return min(open_, key=lambda s: s.date, default=None)


def rule_ids(out: dict) -> list[str]:
    """The rules an explain answer used, in order, for the reply's Why? chips."""
    ids = [r["rule"] for r in out.get("reasons") or []]
    ids += [r["rule"] for r in out.get("session_reasons") or []]
    return list(dict.fromkeys(ids))
