"""The coach works around the athlete's own calendar (behind the `calendar_feed` switch).

The phone app reads its calendar (Google, iCloud, Outlook... whatever the phone holds) and
turns each event into a plain block before anything leaves the phone: when it starts and
ends, and what kind it is (`busy`, `travel` or `sport`). Titles, places, notes and guests
stay on the phone: a title can say a lot about someone's health or life.

The server keeps the blocks of the next three weeks, replaced on each refresh and dropped
when the athlete stops it. From them:

* With the week writer (app/coach/week_writer.py) able to answer for them, the calendar is
  part of everything it writes their weeks around, every time it writes them. When what the
  calendar says for training changes (`what_matters`: a busy block over their usual time,
  a travel day, a sport block), the weeks are written again in the background, around all
  of it at once, and a second call reviews the answer before the code checks
  (app/coach/week_jobs.py). The result comes in the chat with Undo, and as a notification.
  Nothing that changes nothing for training (a short meeting at another hour) costs a call.
* Without it (no model on a self-hosted server, or the writer isn't theirs yet): a planned
  workout that clashes puts an "unavailable" day (or a sport day) on the plan and the
  rescheduler's best way around it is saved, every clash at once, as one change with one
  Undo. Each clash is acted on once (`UserModel.calendar_handled`).
* A trip (two days or more travelling) is never acted on from the calendar: what they'll
  have there can't be read from it, so the coach asks, once per trip (check_ins "trip"),
  and their answer is what counts.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Literal

from pydantic import Field

from app import i18n, i18n_content
from app.coach import (
    calendar_feed,
    check_ins,
    event_service,
    events,
    pending_proposal,
    plan_service,
    training_time,
    week_jobs,
    week_writer,
)
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import PlanVersionConflict, Repository
from app.models import CalendarBlock, Plan, PlanDiff, PlannedEvent, SessionStatus, UserModel
from app.models.common import Base

logger = logging.getLogger(__name__)

FEATURE = calendar_feed.FEATURE
DAYS_AHEAD = 21
MAX_BLOCKS = 300
#: Without a known usual time: a day this busy (between 6:00 and 22:00) has no room left.
FULL_DAY_MINUTES = 9 * 60
_DAY_START, _DAY_END = 6 * 60, 22 * 60

Kind = Literal["busy", "travel", "sport"]


class Clash(Base):
    day: date
    kind: Kind
    key: str


class Trip(Base):
    start: date
    end: date


class Reacted(Base):
    # The coach is rewriting their weeks around the calendar in the background (the
    # result comes in the chat, with a notification): the app says so at once.
    working: bool = False
    note: str = ""
    plan_id: str | None = None
    undo_version: int | None = None
    plan_version: int | None = None
    trips: list[Trip] = Field(default_factory=list)


# ------------------------------------------------------------------ blocks


def keep(blocks: list[CalendarBlock], today: date) -> list[CalendarBlock]:
    """The blocks worth keeping: well formed, from today to three weeks ahead."""
    last = today + timedelta(days=DAYS_AHEAD)
    out = [b for b in blocks
           if b.end > b.start and b.end.date() >= today and b.start.date() <= last]
    out.sort(key=lambda b: b.start)
    return [b.model_copy(update={"start": b.start.replace(tzinfo=None),
                                 "end": b.end.replace(tzinfo=None)}) for b in out[:MAX_BLOCKS]]


def _days(b: CalendarBlock) -> list[date]:
    """The days a block covers (an all-day block's end is the next midnight)."""
    last = (b.end - timedelta(microseconds=1)).date()
    d, out = b.start.date(), []
    while d <= last:
        out.append(d)
        d += timedelta(days=1)
    return out


def _minutes_on(b: CalendarBlock, day: date, lo: int, hi: int) -> int:
    """How many minutes of [lo, hi) on `day` the block covers."""
    start = datetime.combine(day, time()) + timedelta(minutes=lo)
    end = datetime.combine(day, time()) + timedelta(minutes=hi)
    return max(0, int((min(end, b.end) - max(start, b.start)).total_seconds() // 60))


block_days = _days


def span(t: Trip) -> list[date]:
    out, d = [], t.start
    while d <= t.end:
        out.append(d)
        d += timedelta(days=1)
    return out


def travel_days(blocks: list[CalendarBlock]) -> set[date]:
    return {d for b in blocks if b.kind == "travel" for d in _days(b)}


def trips(blocks: list[CalendarBlock]) -> list[Trip]:
    """Runs of two days or more travelling."""
    days = sorted(travel_days(blocks))
    out: list[Trip] = []
    run: list[date] = []
    for d in days:
        if run and d - run[-1] > timedelta(days=1):
            if len(run) >= 2:
                out.append(Trip(start=run[0], end=run[-1]))
            run = []
        run.append(d)
    if len(run) >= 2:
        out.append(Trip(start=run[0], end=run[-1]))
    return out


def clashes(plan: Plan, blocks: list[CalendarBlock], window: object, today: date
            ) -> list[Clash]:
    """The planned workouts ahead the calendar leaves no room for, earliest first. Days
    on a trip are left out (the coach asks about those)."""
    on_trip = {d for t in trips(blocks) for d in _span(t.start, t.end)}
    taken = {e.date for e in plan.events}
    out: list[Clash] = []
    for s in sorted(plan.all_sessions(), key=lambda s: s.date):
        day = s.date
        if (s.status != SessionStatus.planned or day < today or day in on_trip
                or day > today + timedelta(days=DAYS_AHEAD)):
            continue
        hit = _clash_on(blocks, day, window, taken)
        if hit is not None:
            out.append(Clash(day=day, kind=hit, key=f"{hit}:{day.isoformat()}"))
    return out


def _span(a: date, b: date) -> list[date]:
    return [a + timedelta(days=i) for i in range((b - a).days + 1)]


def _clash_on(blocks: list[CalendarBlock], day: date, window: object,
              taken: set[date]) -> Kind | None:
    todays = [b for b in blocks if day in _days(b)]
    if not todays:
        return None
    if any(b.kind == "travel" for b in todays):
        return "travel"
    usual = training_time.start_on(window, day)
    if usual is not None:
        lo, hi = usual
        if any(b.kind == "busy" and not b.all_day and _minutes_on(b, day, lo, hi) > 0
               for b in todays):
            return "busy"
    else:
        busy = sum(_minutes_on(b, day, _DAY_START, _DAY_END)
                   for b in todays if b.kind == "busy" and not b.all_day)
        if busy >= FULL_DAY_MINUTES:
            return "busy"
    if day not in taken and any(b.kind == "sport" for b in todays):
        return "sport"
    return None


# ------------------------------------------------------------------ acting on them


def what_matters(blocks: list[CalendarBlock], window: object, today: date) -> list[str]:
    """The calendar as far as training goes, from today on: the days it can change
    something on (a busy block over their usual time, or a full day when that time isn't
    known; a travel day outside a trip; a sport block with its hours). Trips are left out
    (the coach asks about them). When this list changes, the weeks are written again;
    an event that changes nothing for training (a short meeting at another hour) costs
    nothing."""
    on_trip = {d for t in trips(blocks) for d in span(t)}
    keys: set[str] = set()
    days = sorted({d for b in blocks for d in _days(b)
                   if d >= today and d not in on_trip})
    for day in days:
        todays = [b for b in blocks if day in _days(b)]
        if any(b.kind == "travel" for b in todays):
            keys.add(f"travel:{day.isoformat()}")
        for b in todays:
            if b.kind == "sport":
                keys.add(f"sport:{day.isoformat()}:{b.start:%H%M}-{b.end:%H%M}")
        usual = training_time.start_on(window, day)
        busy = [b for b in todays if b.kind == "busy"]
        if usual is not None:
            lo, hi = usual
            if any(b.all_day or _minutes_on(b, day, lo, hi) > 0 for b in busy):
                keys.add(f"busy:{day.isoformat()}")
        elif sum(_minutes_on(b, day, _DAY_START, _DAY_END) for b in busy) >= FULL_DAY_MINUTES:
            keys.add(f"full:{day.isoformat()}")
    return sorted(keys)


def react(repo: Repository, catalog: ExerciseCatalog, user: UserModel, blocks: list[CalendarBlock],
          today: date, container=None) -> Reacted:
    """Save the blocks, then work around them.

    With the week writer (app/coach/week_writer.py) able to answer for them: when what the
    calendar says for training changed since last time, the weeks are written again in the
    background around all of it at once, with a review pass (app/coach/week_jobs.py); the
    answer says so. Without it (no model, or the writer isn't theirs): every clash not
    acted on yet, at once, as one change with one Undo."""
    user.calendar_blocks = keep(blocks, today)
    out = Reacted(trips=trips(user.calendar_blocks))
    plans = repo.list_plans(user.user_id)
    plan = plans[-1] if plans else None
    if plan is None:
        repo.save_user_model(user)
        return out
    window = usual_window(repo, user.user_id)
    if container is not None and week_writer.available(repo, container.gateway, user.user_id):
        now = what_matters(user.calendar_blocks, window, today)
        before = sorted(k for k in user.calendar_handled if _key_day(k) >= today)
        user.calendar_handled = now
        repo.save_user_model(user)
        if now != before:
            week_jobs.start(container, week_jobs.Job(
                user_id=user.user_id, plan_id=plan.id, said="", locale=user.locale,
                calendar=True))
            out.working = True
            out.plan_id = plan.id
    else:
        _act_on_all(repo, catalog, user, plan, today, window, out)
    if out.trips:
        plan = repo.get_plan(plan.id) or plan
        check_ins.ask(repo, catalog, user, plan, today, only="trip")
    return out


def _key_day(key: str) -> date:
    try:
        return date.fromisoformat(key.split(":")[1][:10])
    except (IndexError, ValueError):
        return date.min


def _act_on_all(repo: Repository, catalog: ExerciseCatalog, user: UserModel, plan: Plan,
                today: date, window: object, out: Reacted) -> None:
    """Every clash not acted on yet, one after the other on the plan, saved as one change:
    one note and one Undo back to the plan before the first."""
    done = set(user.calendar_handled)
    todo = [c for c in clashes(plan, user.calendar_blocks, window, today) if c.key not in done]
    before = plan  # Undo puts back the plan as it was before the first of them
    notes: list[str] = []
    for clash in todo:
        user.calendar_handled = [*user.calendar_handled, clash.key][-60:]
        acted = _act(repo, catalog, user, plan, clash, user.calendar_blocks, today)
        plan = repo.get_plan(plan.id) or plan
        if acted is None:
            continue
        notes.append(acted[0])
        out.plan_version = acted[1]
    if notes:
        with i18n.use(user.locale):
            out.note = notes[0] if len(notes) == 1 else i18n.ngettext(
                "I moved your week around {n} day in your calendar.",
                "I moved your week around {n} days in your calendar.", len(notes))
        out.plan_id = plan.id
        out.undo_version = out.plan_version
        pending_proposal.applied(user, plan.id, notes, before=before,
                                 after_version=out.plan_version)
    repo.save_user_model(user)


def usual_window(repo: Repository, user_id: str) -> object:
    t = next((t for t in repo.list_traits(user_id) if t.key == "preferred_training_time"), None)
    return t.value if t is not None else None


def _event(clash: Clash, blocks: list[CalendarBlock], today: date) -> PlannedEvent:
    if clash.kind == "sport":
        minutes = max((_minutes_on(b, clash.day, 0, 24 * 60) for b in blocks
                       if b.kind == "sport" and clash.day in _days(b)), default=0)
        return events.make_event(activity="sport", iso=clash.day.isoformat(),
                                 minutes=min(minutes, 240) or None, note="calendar",
                                 today=today)
    return events.make_event(activity="busy", iso=clash.day.isoformat(), unavailable=True,
                             note="calendar", today=today)


def _act(repo: Repository, catalog: ExerciseCatalog, user: UserModel, plan: Plan,
         clash: Clash, blocks: list[CalendarBlock], today: date) -> tuple[str, int] | None:
    try:
        event = _event(clash, blocks, today)
        rec = event_service.record(repo, catalog, plan.id, event, today=today)
    except (events.EventError, PlanVersionConflict) as exc:
        logger.info("calendar clash not put on the plan: %s", exc)
        return None
    best = next((o for o in rec.reschedule.options if o.recommended), None)
    if best is None or best.kind == "keep" or not best.ops:
        return None
    with i18n.use(user.locale):
        note = _note(clash)
    diff = PlanDiff(ops=best.ops, scope="week", rationale=note)
    result = plan_service.apply_diff_versioned(repo, catalog, rec.plan.id, diff,
                                               expected_version=rec.plan.version, today=today)
    if not result.applied:
        logger.info("calendar change fails the plan checks: %s", result.rejected_reason)
        return None
    return note, result.plan.version


def _note(clash: Clash) -> str:
    day = i18n_content.short_date(clash.day)
    if clash.kind == "travel":
        return i18n._("You're travelling on {day}, so I moved your week around it.", day=day)
    if clash.kind == "sport":
        return i18n._("You have sport on {day}, so I made room for it in your week.", day=day)
    return i18n._("Your calendar is full on {day} when you usually train, so I moved your week around it.", day=day)
