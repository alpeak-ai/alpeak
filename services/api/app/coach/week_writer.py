"""A strong model writes the weeks from the programme and what the athlete said about their
days: the one way the plan follows what they say about their days.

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
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from app import clock, i18n
from app.coach import adaptation, away, days, events, reply_language, safety
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import (
    DayNote,
    DiffOp,
    DiffOpType,
    Plan,
    PlanDiff,
    PlannedEvent,
    Prescription,
    Session,
    SessionStatus,
)
from app.models.common import Base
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

#: Kept equal to away.KITS (tests/test_week_writer_base.py): a kit the model can't name gets
#: written as another one (a full gym came out as no equipment).
Kit = Literal["nothing", "dumbbells", "bands", "kettlebell", "bench", "machines", "cables",
              "full_gym"]


class WriterDay(BaseModel):
    date: str = Field(description="ISO date of an unusual day, or the first day of a "
                      "stretch of them")
    until: str | None = Field(default=None, description="for a stretch of days of the same "
                              "kind: ISO date of its last day (included)")
    kind: Literal["off", "equipment", "short", "sport", "usual"] = Field(
        description="off: can't train that day; equipment: training with other equipment "
        "than usual (away, at home, a full gym); short: less time than usual for a workout; "
        "sport: another sport or activity that day (climbing, a match, a long ride); usual: "
        "a day inside a stretch that is back to normal (their usual equipment and time)")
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
    next_workout: str | None = Field(default=None, description="ISO date, only when they "
                                     "said when they train next, or that they won't before a "
                                     "day: that day. Null otherwise")
    days: list[WriterDay] = Field(default_factory=list)
    workouts: list[WriterWorkout] = Field(default_factory=list)
    ask_equipment: bool = Field(default=False, description="true when they train away but "
                                "never said what equipment they'll have")
    summary: str = Field(default="", description="one or two short sentences to the athlete saying what "
                         "their week now looks like, in plain words, in their language")


class ChangedWorkout(Base):
    """One workout the written weeks change, as the card lists it: its day after the
    change, its focus and what changes in it (change_log lines)."""

    session_id: str
    date: date
    focus: str
    lines: list[str] = Field(default_factory=list)
    tag: str = "changed"


def changed_workouts(after: Plan, ops: list[DiffOp]) -> list[ChangedWorkout]:
    """The workouts `ops` changed in `after`, with what changed (their change marks)."""
    ids = {op.session_id for op in ops if op.session_id}
    out = [ChangedWorkout(session_id=s.id, date=s.date, focus=s.focus, lines=s.change.lines,
                          tag=s.change.tag)
           for s in after.all_sessions() if s.id in ids and s.change is not None]
    return sorted(out, key=lambda c: c.date)


@dataclass
class Written:
    plan: Plan
    #: The day the weeks were written around (the first unusual day, or today).
    event: PlannedEvent
    #: What the written weeks do to the plan (empty: the week works as it is).
    ops: list[DiffOp]
    #: Each workout they change, in the order of the days, as the card lists it.
    changes: list[ChangedWorkout]
    #: Plan-check warnings the weeks knowingly go past because they follow what the athlete
    #: said (fewer sets on a short day, a day off): the save accepts these only.
    accepted: list[str]
    summary: str
    ask_equipment: bool
    #: The plan before anything was saved: what Undo puts back (the notes, days and kept
    #: programme versions saved here are part of the change, not of the plan before it).
    before: Plan


#: Answers it gets: the first, then retries with the checks' words (live runs 2026-12-15:
#: this beat one answer at medium or high reasoning on quality and cost).
ATTEMPTS = 3


class WriterGaveUp(Exception):
    """The model's weeks broke a plan rule, or its answer couldn't be read."""


def available(repo: Repository, gateway, user_id: str) -> bool:
    """The model can answer (not on a keyless install, nor when their allowance is used
    up): nothing writes their weeks otherwise."""
    return (gateway is not None
            and not getattr(gateway, "is_offline", lambda _f: True)(Feature.week_writing))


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
          drop: set[str] | None = None, review: bool = False) -> Written:
    """Add `said` to the athlete's notes about their days and have the weeks written again
    from the programme. Saves the notes, the unusual days (as plan events, which the Plan
    screen and the coach read) and each workout's programme version; returns the card for
    the workouts. `through`: a day the weeks must reach (a trip further ahead than the
    usual four weeks). `add` / `drop`: weekly sports put on or taken off with this note,
    saved only with the weeks written around them (it writes every week they touch).
    The phone's calendar (app/coach/calendar_read.py), when they share it, is always part
    of what it writes around. `review`: once the answer passes the code checks, a second
    call reads it against everything it was given and may send it back once with what to
    change (calendar changes, which nobody asked for in words).
    Raises WriterGaveUp / LLMNotConfiguredError / PlanVersionConflict."""
    from app.coach import plan_service

    today = today or clock.today()
    before = plan.model_copy(deep=True)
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
    plan = plan.model_copy(deep=True)
    pool = _pool(plan, first, last, today)
    programme = _programme(plan, pool)
    for sid, rx in programme.items():
        pool[sid].base_prescriptions = rx
    ctx = days.context(repo, catalog, plan)
    calendar = calendar_lines(repo, plan, first, last, today)
    reviewed = not review
    # Up to ATTEMPTS answers: a retry gets the checks' own words. It runs in the background
    # (app/coach/week_jobs.py), so nobody waits on a retry.
    problems = ""
    out: WriterOut | None = None
    ops: list[DiffOp] = []
    written: list[PlannedEvent] = []
    for _attempt in range(ATTEMPTS):
        out = _ask(gateway, plan, notes, pool, first, last, today, dialogue, problems,
                   calendar)
        if out is None:
            problems = "your answer couldn't be read as the JSON asked for"
            continue
        _keep_free(out, today)
        placed, wrong = _placed(out, pool, first, last, today)
        written = _events(out, first, last, plan)
        ops = _ops(plan, pool, placed, written, catalog, ctx)
        # Checked against the weeks as written: its own days and sports, not the old ones.
        probe = plan.model_copy(deep=True)
        probe.events = [e for e in probe.events
                        if e.series or not _inside(e, today, last)] + written
        result = adaptation.validate_and_apply(probe, PlanDiff(ops=ops), catalog, today=today)
        if not wrong and result.applied:
            if reviewed:
                break
            reviewed = True  # one review: its second answer is checked by code only
            problems = _review(gateway, out, notes, pool, first, last, today, calendar)
            if not problems:
                break
            logger.info("week writer review sent it back: %s", problems)
            continue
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
        # one-off days and sports still ahead in these weeks (weekly sports stay, and are
        # shown to it; days already over stay as they were).
        p.events = [e for e in p.events
                    if e.series or not _inside(e, today, last)] + written
        for s in p.all_sessions():
            if s.id in pool:
                s.base_date = s.base_date or s.date
                s.base_prescriptions = [q.model_copy(deep=True) for q in programme[s.id]]
        p.version += 1
        from app.models import utcnow
        p.updated_at = utcnow()

    saved = plan_service.update_plan(repo, plan.id, _mut)
    allowed = set(safety.validate_plan(adaptation.apply_diff(saved, PlanDiff(ops=ops), catalog),
                                       catalog, today=today))
    result = adaptation.validate_and_apply(saved, PlanDiff(ops=ops), catalog, today=today,
                                           accepted=allowed)
    # The card is about what this note changed, not the first unusual day of the weeks.
    known = {_days_of(e) for e in plan.events}
    focus = next((e for e in written if _days_of(e) not in known), None) or (
        written[0] if written else events.make_event(
            activity="busy", iso=today.isoformat(), unavailable=True, today=today))
    return Written(plan=saved, event=focus, ops=ops, accepted=sorted(allowed),
                   changes=changed_workouts(result.plan, ops) if result.applied else [],
                   summary=out.summary.strip(), ask_equipment=out.ask_equipment, before=before)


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


def _programme(plan: Plan, pool: dict[str, Session]) -> dict[str, list[Prescription]]:
    """Each workout's programme version (its exercises before any day changed them), which
    the writer builds every day's version from:
    * on a day with no other equipment and no time limit, what it holds now: only a change
      to the programme itself (a swap, the plan following their likes, a coach edit,
      progression) made it what it is, so nothing the writer didn't touch goes back to the
      copy it kept from an earlier week;
    * on a day fitted before, the copy kept then (`Session.base_prescriptions`)."""
    fitted: set[date] = set()
    for e in plan.events:
        if e.series or e.unavailable or (e.equipment is None and not e.max_minutes):
            continue
        d = e.date
        while d <= (e.end_date or e.date):
            fitted.add(d)
            d += timedelta(days=1)
    out: dict[str, list[Prescription]] = {}
    for sid, s in pool.items():
        if s.date in fitted and s.base_prescriptions is not None:
            out[sid] = s.base_prescriptions
        else:
            out[sid] = s.prescriptions
        out[sid] = [q.model_copy(deep=True) for q in out[sid]]
    return out


def _base(s: Session) -> tuple[date, list]:
    return s.base_date or s.date, (s.base_prescriptions if s.base_prescriptions is not None
                                   else s.prescriptions)


def _hm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def calendar_lines(repo: Repository, plan: Plan, first: date, last: date, today: date
                   ) -> list[str]:
    """Their phone calendar for the weeks written, as plain lines (app/coach/calendar_read.py:
    when and what kind, never a title), and their usual training time. Trips are left out:
    the coach asks whether they'll train there (check_ins "trip"), and their answer comes
    in as a note."""
    from app.coach import calendar_read, training_time

    user = repo.get_user_model(plan.user_id)
    blocks = [b for b in user.calendar_blocks
              if b.end.date() >= max(first, today) and b.start.date() <= last]
    if not blocks:
        return []
    on_trip = {d for t in calendar_read.trips(blocks) for d in calendar_read.span(t)}
    out: list[str] = []
    for b in blocks:
        days_of = [d for d in calendar_read.block_days(b) if d not in on_trip]
        if not days_of:
            continue
        said = user.calendar_sports.get(b.start.isoformat()) if b.kind == "sport" else None
        what = f"{b.kind} ({said})" if said else b.kind
        if b.all_day or len(days_of) > 1:
            when = _day(days_of[0]) + (f" to {_day(days_of[-1])}" if len(days_of) > 1 else "")
            hours = "no hour set" if b.kind == "sport" else "all day"
            out.append(f"{what}, {hours}, {when}")
        else:
            out.append(f"{what}, {_day(days_of[0])} {b.start:%H:%M}-{b.end:%H:%M}")
    if not out:
        return []
    window = calendar_read.usual_window(repo, plan.user_id)
    parts = training_time.parse(window) if window is not None else {}
    usual = "; ".join(f"{k} {_hm(lo)}-{_hm(hi)}" for k, (lo, hi) in parts.items())
    out.append(f"their usual training time: {usual or 'not known yet'}")
    return out


class ReviewOut(BaseModel):
    ok: bool = Field(description="true when these weeks are what a good coach would do with "
                     "everything given")
    problems: str = Field(default="", description="when not ok: what to change, plainly, "
                          "naming days and workouts")


def _review(gateway, out: WriterOut, notes: list[DayNote], pool: dict[str, Session],
            first: date, last: date, today: date, calendar: list[str]) -> str:
    """A second read of an answer that passed the code checks: does it make sense with
    everything known (calendar, notes, programme)? Returns what to change, or "" when it
    does (or the review can't be read: the code checks already passed)."""
    programme = [{"id": s.id, "focus": s.focus,
                  "programmed_day": f"{_base(s)[0].isoformat()} ({_base(s)[0]:%A})"}
                 for s in sorted(pool.values(), key=lambda x: _base(x)[0])]
    system = (
        "You check a training week plan another coach just wrote around an athlete's real "
        "life. Say ok when it's what a good coach would do with everything given; otherwise "
        "say plainly what to change. Look for: a workout left on a day the calendar or "
        "their notes leave no time for; a workout moved when nothing was in the way; a busy "
        "block treated as a day off though it leaves their usual time free; workouts "
        "bunched on consecutive days when a better spread existed in the same week; a "
        "workout skipped when a free day in its week was left; a workout "
        "on a moderate or hard sport day when a free or easier day was left; a summary that says something the days don't show. Small taste "
        "differences are ok.")
    user = (
        f"Today: {today.isoformat()} ({today:%A}). Weeks: {first.isoformat()} to "
        f"{last.isoformat()}.\n"
        f"Programme:\n{json.dumps(programme, ensure_ascii=False, indent=1)}\n"
        + (("Their phone calendar:\n" + "\n".join(f"- {x}" for x in calendar) + "\n")
           if calendar else "")
        + "What they told you about their days:\n"
        + ("\n".join(f"- ({n.on.isoformat()}) {n.said}" for n in notes) or "- nothing")
        + f"\n\nThe weeks as written:\n{out.model_dump_json(indent=1)}")
    verdict, _res = gateway.complete_json(
        schema=ReviewOut, messages=[{"role": "user", "content": user}],
        feature=Feature.week_writing, system=system, max_tokens=2000, retry_unusable=False)
    if verdict is None or verdict.ok:
        return ""
    return ("a review of your answer found: " + verdict.problems.strip())[:800] \
        if verdict.problems.strip() else ""


def _ask(gateway, plan: Plan, notes: list[DayNote], pool: dict[str, Session], first: date,
         last: date, today: date, dialogue: list[dict] | None, problems: str = "",
         calendar: list[str] | None = None) -> WriterOut | None:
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
                if not e.series and _inside(e, today, last)]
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
        "days); a day back to normal inside one (home that day, their own gym) is kind "
        "usual. A trip runs without a gap from the day they leave to the day they're back: "
        "when they place it by a later stretch, the days between leaving and that stretch "
        "belong to the trip too. Travel days belong to the trip they start or end (same kind "
        "as the trip), not days off, unless they say they can't train that day. How far "
        "ahead they ask you to plan is not how long something lasts: a trip, a day off or "
        "a short week covers only the days they said it does. Resolve "
        "dates from today exactly; a weekday alone is its next occurrence (today counts), "
        "a day named after another (\"that Saturday\") is in the same week as it, and "
        "\"the week after\" a day is the Monday-to-Sunday week that follows that day's "
        "week.\n"
        "- next_workout: when a note says which day they train next, or that they don't "
        "before some day, give that day: no workout goes between today and it, whatever else is on "
        "those days, and when they named it as a training day a workout goes on it. A "
        "newer note that has them training sooner replaces it.\n"
        "- Days before today are over: leave them out of days and of the summary (a stretch "
        "still running keeps its first day).\n"
        "- Their days as you wrote them last time are given: keep the dates you gave the "
        "older notes then; only the newest note is new to place.\n"
        "- workouts: every workout listed, each with the date it goes on or null to skip it. "
        "Think about each week as a whole, as a good coach would: workouts, sports and days "
        "off together. A sport counts as training: no workout on a moderate or hard sport "
        "day, and not the day right before or after a hard one when another day works. Keep "
        "workouts on their programmed days when nothing gets in the way; when something "
        "does, you may shift the week's rhythm, keeping a rest day "
        "between workouts where possible and each workout in its own week. Skip a workout "
        "only when no day of its week works, and never for a sport: when every day left has "
        "one, the workout goes on the easiest sport day. Never put two workouts on one day. Workouts on equipment or short days stay there: the app builds their "
        "version for that day.\n"
        "- The app checks your answer and saves nothing if: a workout listed is missing, or "
        "on a day they can't train, or between today and next_workout, or before today, or "
        "outside the weeks; two workouts share a day; or two workouts that work the same muscles fall on consecutive days. "
        "Consecutive includes Sunday and the next Monday: the weeks run on, so look at the "
        "days around each week's edges too. Go through these before you answer.\n"
        "- Their phone calendar, when given, is what it shows now for these weeks (only "
        "when and what kind). It's a fact about their days, not something they "
        "said: what they told you wins for the days it names. A busy or travel block gets in "
        "the way only when it covers their usual training time that day, or leaves no real "
        "time to train when that time isn't known; a short one that leaves room elsewhere in "
        "the day changes nothing. A sport block counts as training, as hard as it says; when it doesn't say, moderate "
        "unless it runs long. One with no hour set happens some time that day. Put the calendar's "
        "days in days like any other (label: a plain word such as 'Busy' or 'Travel', in "
        "their language) only when they change something; leave the rest out.\n"
        "- If they'll train away and never said what equipment they'll have (a small gym "
        "somewhere, like in a hotel or a building, doesn't say what is in it), use "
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
        + (("Their phone calendar now:\n" + "\n".join(f"- {line}" for line in calendar) + "\n")
           if calendar else "")
        + "What they told you about their days, oldest first:\n"
        + ("\n".join(f"- ({n.on.isoformat()}) {n.said}" for n in notes) or "- nothing")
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


def _keep_free(out: WriterOut, today: date) -> None:
    """The days before the workout they said is their next one, as days off (unless the
    answer says something else about them): kept with the plan, so nothing else puts a
    workout there later. Today's own workout isn't the next one: the answer places it."""
    until = _iso(out.next_workout)
    if until is None:
        return
    named = {d for d, _ in _each_day(out)}
    d = today + timedelta(days=1)
    while d < min(until, today + timedelta(days=7 * MAX_WEEKS)):
        if d not in named:
            out.days.append(WriterDay(date=d.isoformat(), kind="off"))
        d += timedelta(days=1)


def _placed(out: WriterOut, pool: dict[str, Session], first: date, last: date, today: date
            ) -> tuple[dict[str, date | None], list[str]]:
    """Each workout's day (None: skipped), and what was wrong with the model's answer."""
    off = {d for d, x in _each_day(out) if x.kind == "off"}
    placed: dict[str, date | None] = {}
    wrong: list[str] = []
    told = {w.id: w for w in out.workouts}
    used: set[date] = set()
    next_on = _iso(out.next_workout)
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
        if next_on is not None and today < d < next_on:
            wrong.append(f"workout {sid} is on {d.isoformat()}, before {next_on.isoformat()}, "
                         "the day they train next")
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
    day each; a weekly sport already on that day isn't written twice). Days already over
    are left out: the plan keeps what it has for them."""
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
        if x.kind == "usual" or b < clock.today():
            continue
        if x.kind == "sport":
            if a in weekly:
                continue
            try:
                ev = events.make_event(activity=x.label.strip() or "sport", iso=a.isoformat(),
                                       intensity=x.intensity, minutes=x.minutes,
                                       today=min(a, clock.today()))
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


def _days_of(e: PlannedEvent) -> tuple:
    """Which days an event is about and what they hold, whatever it's called."""
    return (e.date, e.end_date or e.date, e.unavailable, e.max_minutes,
            None if e.equipment is None else tuple(sorted(e.equipment)))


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
