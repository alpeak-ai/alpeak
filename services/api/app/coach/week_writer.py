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
* runs the plan checks on the whole; a problem goes back to the model with the check's
  words (up to three answers, in the background); weeks that still break a rule are not
  saved and the week stays as it was (the coach says so);
* returns the change as one card option (ops against the plan as it is), so the card, the
  "Plan updated" list and Undo (plan versions) work as for any change.
"""

from __future__ import annotations

import json
import logging
import re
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
#: The furthest a day said ahead makes it write.
MAX_WEEKS = 12
#: Notes older than this many days are dropped (their days are long past).
KEEP_NOTES_DAYS = 60
MAX_NOTES = 30

Kit = Literal["nothing", "dumbbells", "bands", "kettlebell", "hotel_gym"]


class WriterDay(BaseModel):
    date: str = Field(description="ISO date of an unusual day, or the first day of a "
                      "stretch of them")
    until: str | None = Field(default=None, description="for a stretch of days of the same "
                              "kind: ISO date of its last day (included)")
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


#: Answers it gets: the first, then retries with the checks' words (live runs 2026-12-15:
#: this beat one answer at medium or high reasoning on quality and cost).
ATTEMPTS = 3


class WriterGaveUp(Exception):
    """The model's weeks broke a plan rule, or its answer couldn't be read."""


def is_on(repo: Repository, user_id: str) -> bool:
    from app import features
    return features.is_on("week_writer", user_id, repo)


def available(repo: Repository, gateway, user_id: str) -> bool:
    """The switch is on for them and the model can answer (keyless installs and tests use
    the day records of app/coach/days.py)."""
    return (gateway is not None
            and not getattr(gateway, "is_offline", lambda _f: True)(Feature.week_writing)
            and is_on(repo, user_id))


def _day(d: date) -> str:
    return f"{d:%A} {d.isoformat()}"


def _span(e: PlannedEvent) -> str:
    if e.end_date and e.end_date > e.date:
        return f"from {_day(e.date)} to {_day(e.end_date)}"
    return f"on {_day(e.date)}"


def note_for(e: PlannedEvent, *, removed: bool = False, weekly: bool = False) -> str:
    """What the athlete said on the Plan screen or Today, as a note in their days: the
    sheet's own fields, dates spelled out, so the model reads it like a chat message."""
    name = e.activity.strip()
    if weekly:
        when = f"every {e.date:%A} from {_day(e.date)}"
        if removed:
            return (f"(on the Plan screen) I've stopped {name or 'my weekly sport'}: no more "
                    f"{name or 'sport'} {when}.")
        return (f"(on the Plan screen) I do {name or 'another sport'}, "
                f"{e.intensity.value}" + (f", {e.minutes} min" if e.minutes else "")
                + f", {when}.")
    if removed:
        return (f"(on the Plan screen) Forget what I said about {name or 'these days'} "
                f"{_span(e)}: those days are normal again.")
    if e.unavailable:
        what = "I can't train"
    elif e.equipment is not None:
        kit = [k for k in e.equipment if k != away.BODY_ONLY]
        what = f"I'm away, training with: {', '.join(kit) or 'no equipment'}"
    elif e.max_minutes:
        what = f"I only have {e.max_minutes} minutes per workout"
    else:
        what = (f"I'm doing {name or 'another sport'}, {e.intensity.value}"
                + (f", {e.minutes} min" if e.minutes else ""))
    return f"(on the Plan screen) {what} {_span(e)}" + (f" ({name})." if name else ".")


def _legacy(plan: Plan, first: date, last: date, today: date) -> list[DayNote]:
    """Days saved before the writer (no note of theirs says them): kept as notes, so the
    model writes them again instead of dropping them."""
    return [DayNote(said=note_for(e), on=today) for e in plan.events
            if not e.series and e.note != "written" and _inside(e, first, last)
            and (e.end_date or e.date) >= today]


def write(repo: Repository, catalog: ExerciseCatalog, gateway, plan: Plan, said: str, *,
          today: date | None = None, dialogue: list[dict] | None = None,
          through: date | None = None, add: list[PlannedEvent] | None = None,
          drop: set[str] | None = None) -> Written:
    """Add `said` to the athlete's notes about their days and have the weeks written again
    from the programme. Saves the notes, the unusual days (as plan events, which the Plan
    screen and the coach read) and each workout's programme version; returns the card for
    the workouts. `through`: a day the weeks must reach (a trip further ahead than the
    usual four weeks). `add` / `drop`: weekly sports put on or taken off with this note,
    saved only with the weeks written around them (it writes every week they touch).
    Raises WriterGaveUp / LLMNotConfiguredError / PlanVersionConflict."""
    from app.coach import plan_service

    today = today or date.today()
    add, drop = list(add or []), set(drop or ())
    gone = [e for e in plan.events if e.id in drop]
    if add or drop:
        plan = plan.model_copy(update={"events": [e for e in plan.events
                                                  if e.id not in drop] + add})
        reach = max((e.end_date or e.date) for e in [*add, *gone])
        through = max(through or reach, reach)
    first = today - timedelta(days=today.weekday())
    last = first + timedelta(days=7 * WEEKS - 1)
    if through is not None and through > last:
        last = min(through + timedelta(days=6 - through.weekday()),
                   first + timedelta(days=7 * MAX_WEEKS - 1))
    notes = _notes(plan, said, today, _legacy(plan, first, last, today))
    pool = _pool(plan, first, last, today)
    ctx = days._context(repo, catalog, plan)
    # Up to ATTEMPTS answers: a retry gets the checks' own words. It runs in the background
    # (app/coach/week_jobs.py), so nobody waits on a retry.
    problems = ""
    out: WriterOut | None = None
    ops: list[DiffOp] = []
    written: list[PlannedEvent] = []
    for _attempt in range(ATTEMPTS):
        out = _ask(gateway, plan, notes, pool, first, last, today, dialogue, problems)
        if out is None:
            problems = "your answer couldn't be read as the JSON asked for"
            continue
        placed, wrong = _placed(out, pool, first, last, today)
        wrong += _that_day_problems(out, said)
        written = _events(out, first, last, plan)
        ops = _ops(plan, pool, placed, written, catalog, ctx)
        # Checked against the weeks as written: its own days and sports, not the old ones.
        probe = plan.model_copy(deep=True)
        probe.events = [e for e in probe.events
                        if e.series or not _inside(e, first, last)] + written
        result = adaptation.validate_and_apply(probe, PlanDiff(ops=ops), catalog, today=today)
        if not wrong and result.applied:
            break
        problems = "; ".join([*wrong, *((result.new_issues or [
            result.rejected_reason or ""]) if not result.applied else [])])
        logger.info("week writer retry: %s", problems)
    else:
        # Its own picks must follow the rules (AGENTS.md rule 12): nothing is saved, and
        # the week stays as it was.
        raise WriterGaveUp(problems)
    assert out is not None

    def _mut(p: Plan) -> None:
        p.day_notes = notes
        p.events = [e for e in p.events if e.id not in drop] + [
            e for e in add if all(x.id != e.id for x in p.events)]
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


def _notes(plan: Plan, said: str, today: date, legacy: list[DayNote] | None = None
           ) -> list[DayNote]:
    keep = [n for n in plan.day_notes if (today - n.on).days <= KEEP_NOTES_DAYS]
    keep += legacy or []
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
         last: date, today: date, dialogue: list[dict] | None, problems: str = ""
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
             f"{(first + timedelta(days=7 * i + 6)).isoformat()}"
             for i in range(((last - first).days + 1) // 7)]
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
        "days\") is one entry with date and until, covering every day in it, days without "
        "a workout included; one said from now (\"the next 3 days\", \"until Thursday\") "
        "starts today. Every day they named is in days, even one with no workout on it. A "
        "single day named inside a stretch is its own entry (the stretch keeps its other "
        "days). A trip runs without a gap from the day they leave to the day they're back: "
        "when they place it by a later stretch, the days between leaving and that stretch "
        "belong to the trip too. Travel days belong to the trip they start or end (same kind "
        "as the trip), not days off, unless they say they can't train that day. Resolve "
        "dates from today exactly; a weekday alone is its next occurrence (today counts), "
        "a day named after another (\"that Saturday\") is in the same week as it, and "
        "\"the week after\" a day is the Monday-to-Sunday week that follows that day's "
        "week.\n"
        "- Their days as you wrote them last time are given: keep the dates you gave the "
        "older notes then; only the newest note is new to place.\n"
        "- workouts: every workout listed, each with the date it goes on or null to skip it. "
        "Think about each week as a whole, as a good coach would: workouts, sports and days "
        "off together. A sport counts as training: no workout on a moderate or hard sport "
        "day, and not the day right before or after a hard one when another day works. Keep "
        "workouts on their programmed days when nothing gets in the way; when something "
        "does, you may shift the week's rhythm, keeping a rest day "
        "between workouts where possible and each workout in its own week. Skip a workout "
        "only when no day of its week works. Never put two workouts on one day. Workouts on equipment or short days stay there: the app builds their "
        "version for that day.\n"
        "- The app checks your answer and saves nothing if: a workout listed is missing, or "
        "on a day they can't train, or before today, or outside the weeks; two workouts "
        "share a day; or two workouts that work the same muscles fall on consecutive days. "
        "Consecutive includes Sunday and the next Monday: the weeks run on, so look at the "
        "days around each week's edges too. Go through these before you answer.\n"
        "- If they'll train away and never said what equipment they'll have, use "
        "equipment [\"nothing\"] for those days and set ask_equipment.\n"
        "- summary: what changed, warm and plain: name each day they told you about and "
        "what it holds now, and each workout that moved with the day it moved to. Say only "
        "what your days show; leave out what didn't change. No rules, no numbers they don't "
        "need, never 'can't'. Don't ask a question in it.")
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
        feature=Feature.week_writing, system=reply_language.add(system), max_tokens=8000,
        retry_unusable=False)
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


def _each_day(out: WriterOut) -> list[tuple[date, WriterDay]]:
    """Every unusual day, a stretch spelled out day by day. A single day named inside a
    stretch is that day (a day off during a trip); otherwise the later entry wins a day
    named twice."""
    by_day: dict[date, WriterDay] = {}
    def stretch(x: WriterDay) -> bool:
        return bool(_iso(x.until)) and x.until != x.date

    for x in sorted(out.days, key=stretch, reverse=True):  # stretches first, then days
        a = _iso(x.date)
        if a is None:
            continue
        b = _iso(x.until) or a
        d = a
        while d <= min(b, a + timedelta(days=7 * MAX_WEEKS)):
            by_day[d] = x
            d += timedelta(days=1)
    return sorted(by_day.items(), key=lambda r: r[0])


#: "that Saturday", "ce samedi-là", "quel sabato": a weekday named after another day,
#: which puts it in that day's week ("ce samedi" alone is this Saturday).
_THAT_DAY = re.compile(r"\bthat\s+(?P<a>[a-z]+)|\bce\s+(?P<b>[a-z]+)-la\b|\bquel\s+(?P<c>[a-z]+)")


def _that_day_problems(out: WriterOut, said: str) -> list[str]:
    """The newest note's "that <weekday>" must land in the week of a day it follows (the
    prompt's rule, checked in code: twice the model put "flying out that Saturday" a week
    before the climbing day it followed). Only checked when the answer has other dated
    days to anchor it."""
    from app.coach.ad_hoc import _WEEKDAYS
    from app.coach.day_check import _fold

    words = [m.group("a") or m.group("b") or m.group("c")
             for m in _THAT_DAY.finditer(_fold(said))]
    wanted = {_WEEKDAYS[w] for w in words if w in _WEEKDAYS}
    if not wanted:
        return []
    rows = _each_day(out)
    problems: list[str] = []
    for wd in sorted(wanted):
        named = [d for d, _ in rows if d.weekday() == wd]
        others = {d - timedelta(days=d.weekday()) for d, _ in rows if d.weekday() != wd}
        if named and others and not any(d - timedelta(days=d.weekday()) in others
                                        for d in named):
            problems.append(
                f"\"{_fold(said)[:80]}\": a weekday named after another day (\"that "
                f"<day>\") is in the same Monday-to-Sunday week as the day it follows, "
                f"not {named[0].isoformat()}")
    return problems


def _placed(out: WriterOut, pool: dict[str, Session], first: date, last: date, today: date
            ) -> tuple[dict[str, date | None], list[str]]:
    """Each workout's day (None: skipped), and what was wrong with the model's answer."""
    off = {d for d, x in _each_day(out) if x.kind == "off"}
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


def _events(out: WriterOut, first: date, last: date, plan: Plan | None = None
            ) -> list[PlannedEvent]:
    """The unusual days as plan events, a run of the same kind of day as one (a sport is one
    day each; a weekly sport already on that day isn't written twice)."""
    weekly = {e.date for e in (plan.events if plan else []) if e.series}
    rows = sorted(((d, x) for d, x in _each_day(out) if first <= d <= last),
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
            if a in weekly:
                continue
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
