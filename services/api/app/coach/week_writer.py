"""A strong model writes the weeks from the programme and what the athlete said about their
days (switch `week_writer`, side by side with the day records of app/coach/days.py).

Nothing is edited step by step and nothing has to be "put back": each time the athlete says
something about their days, the model gets the programme as it was built (each workout's
own day and exercises, `Session.base_date` / `base_prescriptions`) and every note they gave
about their days (`Plan.day_notes`, oldest first, the newest wins), and says how the weeks
look now: which days are unusual (can't train, other equipment, less time) and on which day
each workout goes, or that it's skipped. Saying "Friday with bands" after "Friday is off" is
then just the newest note: the Friday workout comes back to Friday, in its bands version.

The code then:
* builds each workout from its programme version, for the day it lands on (the existing
  stand-ins for other equipment, `away.adapt_session`, and the trim for less time,
  `days.fit_minutes`: the model never sees the 800-exercise library);
* runs the plan checks on the whole; a problem goes back to the model once, with the
  check's words, then the week is saved as it is with the issue accepted: the days are the
  athlete's own (AGENTS.md rule 12, warn, never refuse);
* returns the change as one card option (ops against the plan as it is), so the card, the
  "Plan updated" list and Undo (plan versions) work as for any change.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from app import i18n
from app.coach import adaptation, away, days, events, reply_language, rescheduler, safety
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import (
    DayNote,
    DiffOp,
    DiffOpType,
    Plan,
    PlanDiff,
    PlannedEvent,
    Session,
    SessionStatus,
)
from app.models.plan import session_seconds
from app.models.usage import Feature

logger = logging.getLogger("alpeak.week_writer")

#: How far ahead the model writes: this week and the next three.
WEEKS = 4
#: Notes older than this many days are dropped (their days are long past).
KEEP_NOTES_DAYS = 60
MAX_NOTES = 30

Kit = Literal["nothing", "dumbbells", "bands", "kettlebell", "hotel_gym"]


class WriterDay(BaseModel):
    date: str = Field(description="ISO date of one unusual day")
    kind: Literal["off", "equipment", "short", "sport"] = Field(
        description="off: can't train that day; equipment: training with other equipment "
        "than usual (away, at home); short: less time than usual for a workout; sport: "
        "another sport or activity that day (climbing, a match, a long ride)")
    intensity: Literal["easy", "moderate", "hard"] = Field(
        default="moderate", description="for kind sport")
    minutes: int | None = Field(default=None, description="for kind sport, if said")
    equipment: list[Kit] = Field(default_factory=list,
                                 description="for kind equipment: what they'll have")
    max_minutes: int | None = Field(default=None, description="for kind short")
    label: str = Field(default="", description="a few of the athlete's own words naming "
                       "it, e.g. 'Trip to Lyon', 'Flu', in their language")


class WriterWorkout(BaseModel):
    id: str
    date: str | None = Field(default=None,
                             description="ISO date it goes on, or null when it's skipped")


class WriterOut(BaseModel):
    days: list[WriterDay] = Field(default_factory=list)
    workouts: list[WriterWorkout] = Field(default_factory=list)
    ask_equipment: bool = Field(default=False, description="true when they train away but "
                                "never said what equipment they'll have")
    summary: str = Field(default="", description="one or two short sentences to the athlete saying what "
                         "their week now looks like, in plain words, in their language")


@dataclass
class Written:
    plan: Plan
    reschedule: rescheduler.Reschedule
    summary: str
    ask_equipment: bool


ATTEMPTS = 3


class WriterGaveUp(Exception):
    """The model's weeks still broke a plan rule after every attempt."""


def is_on(repo: Repository, user_id: str) -> bool:
    from app import features
    return features.is_on("week_writer", user_id, repo)


def write(repo: Repository, catalog: ExerciseCatalog, gateway, plan: Plan, said: str, *,
          today: date | None = None, dialogue: list[dict] | None = None) -> Written:
    """Add `said` to the athlete's notes about their days and have the weeks written again
    from the programme. Saves the notes, the unusual days (as plan events, which the Plan
    screen and the coach read) and each workout's programme version; returns the card for
    the workouts. Raises LLMNotConfiguredError / LLMUnusableError / PlanVersionConflict."""
    from app.coach import plan_service
    from app.llm.gateway import LLMUnusableError

    today = today or date.today()
    first = today - timedelta(days=today.weekday())
    last = first + timedelta(days=7 * WEEKS - 1)
    notes = _notes(plan, said, today)
    pool = _pool(plan, first, last, today)
    ctx = days._context(repo, catalog, plan)
    problems = ""
    out: WriterOut | None = None
    ops: list[DiffOp] = []
    ok = False
    for _attempt in range(ATTEMPTS):
        out = _ask(gateway, plan, notes, pool, first, last, today, problems, dialogue)
        if out is None:
            raise LLMUnusableError("week writer output was unusable")
        placed, wrong = _placed(out, pool, first, last, today)
        written = _events(out, first, last)
        ops = _ops(plan, pool, placed, written, catalog, ctx)
        # Checked against the weeks as written: its own days and sports, not the old ones.
        probe = plan.model_copy(deep=True)
        probe.events = [e for e in probe.events
                        if e.series or not _inside(e, first, last)] + written
        result = adaptation.validate_and_apply(probe, PlanDiff(ops=ops), catalog, today=today)
        if result.applied and not wrong:
            ok = True
            break
        problems = "; ".join([*wrong, *((result.new_issues or [result.rejected_reason or ""])
                                        if not result.applied else [])])
        logger.info("week writer retry: %s", problems)
    if not ok:
        # Its own picks must follow the rules (AGENTS.md rule 12): the caller fits the days
        # the usual way instead.
        raise WriterGaveUp(problems)
    assert out is not None
    written = _events(out, first, last)

    def _mut(p: Plan) -> None:
        p.day_notes = notes
        # The unusual days are the model's reading of every note: they replace the
        # one-off days and sports in these weeks (weekly sports stay, and are shown to it).
        p.events = [e for e in p.events
                    if e.series or not _inside(e, first, last)] + written
        for s in p.all_sessions():
            if s.id in pool and s.base_date is None:
                s.base_date = s.date
                s.base_prescriptions = [q.model_copy(deep=True) for q in s.prescriptions]
        p.version += 1
        from app.models import utcnow
        p.updated_at = utcnow()

    saved = plan_service.update_plan(repo, plan.id, _mut)
    allowed = set(safety.validate_plan(adaptation.apply_diff(saved, PlanDiff(ops=ops), catalog),
                                       catalog, today=today))
    result = adaptation.validate_and_apply(saved, PlanDiff(ops=ops), catalog, today=today,
                                           accepted=allowed)
    focus = written[0] if written else events.make_event(
        activity="busy", iso=today.isoformat(), unavailable=True, today=today)
    rs = rescheduler.Reschedule(event=focus)
    if ops:
        rs.options = [rescheduler.Option(
            kind="writer", label=out.summary.strip(), ops=ops, recommended=True,
            accepted=sorted(allowed),
            changes=rescheduler.changed_workouts(result.plan, ops) if result.applied else [],
            score=days._score(saved, ops))]
        rs.fits = False
    else:
        rs.fits = True
    rs.note = rs.rationale = out.summary.strip()
    return Written(plan=saved, reschedule=rs, summary=out.summary.strip(),
                   ask_equipment=out.ask_equipment)


def _notes(plan: Plan, said: str, today: date) -> list[DayNote]:
    keep = [n for n in plan.day_notes if (today - n.on).days <= KEEP_NOTES_DAYS]
    if said.strip():
        keep.append(DayNote(said=said.strip()[:600], on=today))
    return keep[-MAX_NOTES:]


def _pool(plan: Plan, first: date, last: date, today: date) -> dict[str, Session]:
    """The workouts the model places: open ones in the weeks it writes, and those it skipped
    before (still its to place)."""
    out: dict[str, Session] = {}
    for s in plan.all_sessions():
        day = s.base_date or s.date
        if not (first <= day <= last) or s.date < today:
            continue
        if s.status in (SessionStatus.planned, SessionStatus.synced) or (
                s.status == SessionStatus.skipped and s.base_date is not None):
            out[s.id] = s
    return out


def _base(s: Session) -> tuple[date, list]:
    return s.base_date or s.date, (s.base_prescriptions if s.base_prescriptions is not None
                                   else s.prescriptions)


def _ask(gateway, plan: Plan, notes: list[DayNote], pool: dict[str, Session], first: date,
         last: date, today: date, problems: str, dialogue: list[dict] | None
         ) -> WriterOut | None:
    workouts = []
    for s in sorted(pool.values(), key=lambda x: _base(x)[0]):
        day, prescriptions = _base(s)
        probe = s.model_copy(update={"prescriptions": prescriptions})
        workouts.append({
            "id": s.id, "programmed_day": f"{day.isoformat()} ({day:%A})", "focus": s.focus,
            "minutes": round(session_seconds(probe) / 60),
            "exercises": [p.display_name for p in prescriptions]})
    sports = [events.describe(e) for e in plan.events
              if e.series and _inside(e, first, last)]
    days_now = [events.describe(e) for e in plan.events
                if not e.series and _inside(e, first, last)]
    weeks = [f"{(first + timedelta(days=7 * i)).isoformat()} to "
             f"{(first + timedelta(days=7 * i + 6)).isoformat()}" for i in range(WEEKS)]
    system = (
        "You plan an athlete's training weeks around their real life. You get their "
        "programme as it was built (each workout on its programmed day) and everything they "
        "told you about their days, oldest first. Write how the weeks look NOW.\n"
        "- The newest note wins for the days it names; older notes still hold for every "
        "other day. A note that takes back an earlier one (\"actually I can train Friday\") "
        "puts things back as the programme had them, adjusted to what the newest note says.\n"
        "- days: only the unusual days, one entry per date: off (can't train), equipment "
        "(training with other equipment than usual: say which), short (less time: "
        "max_minutes), sport (another sport or activity: its intensity). A stretch (\"from Saturday for a week\", \"next week\", \"the next 3 "
        "days\") is every date in it, days without a workout included. Resolve dates from "
        "today exactly; a weekday alone is its next occurrence (today counts), and a day "
        "named after another (\"that Saturday\") is in the same week as it.\n"
        "- Their days as you wrote them last time are given: keep the dates you gave the "
        "older notes then; only the newest note is new to place.\n"
        "- workouts: every workout listed, each with the date it goes on or null to skip it. "
        "Think about each week as a whole, as a good coach would: workouts, sports and days "
        "off together. A sport counts as training: no workout on a moderate or hard sport "
        "day, and not the day right before or after a hard one when another day works. Keep "
        "workouts on their programmed days when nothing gets in the way; when something "
        "does, you may shift the week's rhythm (e.g. Tuesday/Thursday/Saturday becomes "
        "Monday/Friday around a Wednesday climb and a Saturday flight), keeping a rest day "
        "between workouts where possible and each workout in its own week. Skip a workout "
        "only when no day of its week works. Never put two workouts on one day. Workouts on equipment or short days stay there: the app builds their "
        "version for that day.\n"
        "- If they'll train away and never said what equipment they'll have, use "
        "equipment [\"nothing\"] for those days and set ask_equipment.\n"
        "- summary: what their week now looks like, warm and plain, no rules, no numbers "
        "they don't need, never 'can't'. Don't ask a question in it.")
    user = (
        f"Today: {today.isoformat()} ({today:%A}).\n"
        f"Weeks you write: {'; '.join(weeks)}.\n"
        f"Workouts:\n{json.dumps(workouts, ensure_ascii=False, indent=1)}\n"
        f"Sports already planned around (leave them): {sports or 'none'}\n"
        f"Their days as you wrote them last time: {days_now or 'none'}\n"
        "What they told you about their days, oldest first:\n"
        + "\n".join(f"- ({n.on.isoformat()}) {n.said}" for n in notes)
        + (f"\n\nYour last answer didn't work: {problems}. Fix that." if problems else ""))
    out, res = gateway.complete_json(
        schema=WriterOut, messages=[*(dialogue or [])[-6:], {"role": "user", "content": user}],
        feature=Feature.week_writing, system=reply_language.add(system), max_tokens=8000)
    if out is None:
        text = getattr(res, "text", "") or ""
        logger.warning("week writer answer unusable (%d chars, %s tokens out, truncated %s): %s",
                       len(text), getattr(res, "tokens_out", "?"),
                       getattr(res, "truncated", "?"), text[-300:])
    return out


def _iso(text: str | None) -> date | None:
    try:
        return date.fromisoformat((text or "")[:10])
    except ValueError:
        return None


def _placed(out: WriterOut, pool: dict[str, Session], first: date, last: date, today: date
            ) -> tuple[dict[str, date | None], list[str]]:
    """Each workout's day (None: skipped), and what was wrong with the model's answer."""
    off = {d for x in out.days if x.kind == "off" and (d := _iso(x.date))}
    placed: dict[str, date | None] = {}
    wrong: list[str] = []
    told = {w.id: w for w in out.workouts}
    used: set[date] = set()
    for sid, s in pool.items():
        w = told.get(sid)
        if w is None:
            wrong.append(f"workout {sid} missing")
            placed[sid] = _base(s)[0] if _base(s)[0] not in off else None
            continue
        if w.date is None:
            placed[sid] = None
            continue
        d = _iso(w.date)
        if d is None or not (max(first, today) <= d <= last):
            wrong.append(f"workout {sid}: {w.date} is outside the weeks or in the past")
            d = _base(s)[0]
        if d in off:
            wrong.append(f"workout {sid} is on {d.isoformat()}, a day they can't train")
            placed[sid] = None
            continue
        if d in used:
            wrong.append(f"two workouts on {d.isoformat()}")
        used.add(d)
        placed[sid] = d
    return placed, wrong


def _events(out: WriterOut, first: date, last: date) -> list[PlannedEvent]:
    """The unusual days as plan events, a run of the same kind of day as one (a sport is one
    day each)."""
    rows = sorted(((d, x) for x in out.days if (d := _iso(x.date)) and first <= d <= last),
                  key=lambda r: r[0])
    merged: list[tuple[date, date, WriterDay]] = []
    for d, x in rows:
        key = (x.kind, tuple(sorted(x.equipment)), x.max_minutes, x.label.strip().lower())
        if merged and merged[-1][1] + timedelta(days=1) == d and (
                merged[-1][2].kind, tuple(sorted(merged[-1][2].equipment)),
                merged[-1][2].max_minutes, merged[-1][2].label.strip().lower()) == key:
            merged[-1] = (merged[-1][0], d, merged[-1][2])
        elif not merged or merged[-1][1] != d or x.kind == "sport":
            merged.append((d, d, x))
    out_events: list[PlannedEvent] = []
    for a, b, x in merged:
        if x.kind == "sport":
            try:
                ev = events.make_event(activity=x.label.strip() or "sport", iso=a.isoformat(),
                                       intensity=x.intensity, minutes=x.minutes,
                                       today=min(a, date.today()))
            except events.EventError:
                continue
            out_events.append(ev.model_copy(update={"note": "written"}))
            continue
        name = x.label.strip() or {"off": "busy", "equipment": "away",
                                   "short": "short on time"}[x.kind]
        out_events.append(PlannedEvent(
            date=a, end_date=b if b > a else None, activity=name, minutes=None, muscles=[],
            unavailable=x.kind == "off",
            equipment=(away.equipment_for(list(x.equipment) or ["nothing"])
                       if x.kind == "equipment" else None),
            max_minutes=(max(10, min(240, x.max_minutes or 30)) if x.kind == "short"
                         else None),
            note="written"))
    return out_events


def _inside(e: PlannedEvent, first: date, last: date) -> bool:
    return e.date <= last and (e.end_date or e.date) >= first


def _ops(plan: Plan, pool: dict[str, Session], placed: dict[str, date | None],
         written: list[PlannedEvent], catalog: ExerciseCatalog, ctx) -> list[DiffOp]:
    """The change from the plan as it is to the weeks as written: each workout from its
    programme version, on its day, in that day's version."""
    by_day: dict[date, PlannedEvent] = {}
    for e in written:
        d = e.date
        while d <= (e.end_date or e.date):
            by_day[d] = e
            d += timedelta(days=1)
    why = i18n._("Fitted around your days.")
    ops: list[DiffOp] = []
    for sid, s in pool.items():
        base_day, base_rx = _base(s)
        day = placed.get(sid, base_day)
        if day is None:
            if s.status != SessionStatus.skipped:
                ops.append(DiffOp(op=DiffOpType.set_session_status, session_id=sid,
                                  new_status=SessionStatus.skipped.value, rationale=why))
            continue
        if s.status == SessionStatus.skipped:
            ops.append(DiffOp(op=DiffOpType.set_session_status, session_id=sid,
                              new_status=SessionStatus.planned.value, rationale=why))
        if day != s.date:
            ops.append(DiffOp(op=DiffOpType.move_session, session_id=sid,
                              new_date=day.isoformat(), rationale=why))
        probe = s.model_copy(update={"prescriptions": [p.model_copy(deep=True)
                                                       for p in base_rx], "date": day})
        e = by_day.get(day)
        version = None
        if e is not None and e.equipment is not None:
            version = away.adapt_session(probe, catalog, list(e.equipment), ctx.user,
                                         ctx.inputs, ctx.history,
                                         rationale=i18n._("Away, {kit}.",
                                                          kit=away.kit_words(list(e.equipment))))
        elif e is not None and e.max_minutes:
            version = days.fit_minutes(probe, e.max_minutes, catalog)
        want = version if version is not None else probe.prescriptions
        if [(p.exercise_id, p.sets) for p in want] != [(p.exercise_id, p.sets)
                                                       for p in s.prescriptions]:
            ops.append(DiffOp(op=DiffOpType.set_exercises, session_id=sid,
                              new_prescriptions=want, rationale=why))
    return ops
