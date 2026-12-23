"""The coach works around the athlete's own calendar (behind the `calendar_feed` switch).

The phone app reads its calendar (Google, iCloud, Outlook... whatever the phone holds) and
sends each event as a plain block: when it starts and ends, what kind it is (`busy`,
`travel` or `sport`) and, for a sport, which one and how hard. The model reads the kind
from the event's name, once (app/coach/calendar_events.py), and the name is not kept: a
title can say a lot about someone's health or life. Places, notes and guests never leave
the phone, nor do names when the athlete said no to that: their events count by their
hours alone.

The server keeps the blocks of the next three weeks, replaced on each refresh and dropped
when the athlete stops it. From them:

* With the week writer (app/coach/week_writer.py) able to answer for them, the calendar is
  part of everything it writes their weeks around, every time it writes them. When what the
  calendar says for training changes (`what_matters`: a busy block over their usual time,
  a travel day, a sport block), the weeks are written again in the background, around all
  of it at once, and a second call reviews the answer before the code checks
  (app/coach/week_jobs.py). The result comes in the chat with Undo, and as a notification.
  Nothing that changes nothing for training (a short meeting at another hour) costs a call.
* Without it (no model on a self-hosted server, allowance used up) the blocks are only
  kept: the weeks are written around them the next time the model can answer.
* A trip (two days or more travelling) is never acted on from the calendar: what they'll
  have there can't be read from it, so the coach asks, once per trip (check_ins "trip"),
  and their answer is what counts.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta

from pydantic import Field

from app.coach import (
    calendar_events,
    calendar_feed,
    check_ins,
    training_time,
    week_jobs,
    week_writer,
)
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import CalendarBlock, UserModel
from app.models.common import Base
from app.models.user import PhoneBlock

logger = logging.getLogger(__name__)

FEATURE = calendar_feed.FEATURE
DAYS_AHEAD = 21
MAX_BLOCKS = 300
#: Without a known usual time: a day this busy (between 6:00 and 22:00) has no room left.
FULL_DAY_MINUTES = 9 * 60
_DAY_START, _DAY_END = 6 * 60, 22 * 60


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


# ------------------------------------------------------------------ acting on them


def what_matters(blocks: list[CalendarBlock], window: object, today: date,
                 sports: dict[str, str] | None = None) -> list[str]:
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
                what = (sports or {}).get(b.start.isoformat())
                keys.add(f"sport:{day.isoformat()}:{b.start:%H%M}-{b.end:%H%M}"
                         + (f":{what}" if what else ""))
        usual = training_time.start_on(window, day)
        busy = [b for b in todays if b.kind == "busy"]
        if usual is not None:
            lo, hi = usual
            if any(b.all_day or _minutes_on(b, day, lo, hi) > 0 for b in busy):
                keys.add(f"busy:{day.isoformat()}")
        elif sum(_minutes_on(b, day, _DAY_START, _DAY_END) for b in busy) >= FULL_DAY_MINUTES:
            keys.add(f"full:{day.isoformat()}")
    return sorted(keys)


def react(repo: Repository, catalog: ExerciseCatalog, user: UserModel, blocks: list[PhoneBlock],
          today: date, container=None) -> Reacted:
    """Save the blocks, then work around them.

    With the week writer (app/coach/week_writer.py) able to answer for them: when what the
    calendar says for training changed since last time, the weeks are written again in the
    background around all of it at once, with a review pass (app/coach/week_jobs.py); the
    answer says so. Without it the blocks are only kept."""
    user.calendar_blocks = keep([CalendarBlock(start=b.start, end=b.end, kind=b.kind, all_day=b.all_day)
                                 for b in blocks], today)
    kept = {b.start.isoformat() for b in user.calendar_blocks}
    user.calendar_sports = {
        at: said for b in blocks if b.kind == "sport"
        and (at := b.start.replace(tzinfo=None).isoformat()) in kept
        and (said := " ".join(x for x in (b.effort, calendar_events.plain(b.sport)) if x))}
    out = Reacted(trips=trips(user.calendar_blocks))
    plans = repo.list_plans(user.user_id)
    plan = plans[-1] if plans else None
    if plan is None:
        repo.save_user_model(user)
        return out
    window = usual_window(repo, user.user_id)
    if container is not None and week_writer.available(repo, container.gateway, user.user_id):
        now = what_matters(user.calendar_blocks, window, today, user.calendar_sports)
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
        repo.save_user_model(user)
    if out.trips:
        plan = repo.get_plan(plan.id) or plan
        check_ins.ask(repo, catalog, user, plan, today, only="trip")
    return out


def _key_day(key: str) -> date:
    try:
        return date.fromisoformat(key.split(":")[1][:10])
    except (IndexError, ValueError):
        return date.min


def usual_window(repo: Repository, user_id: str) -> object:
    t = next((t for t in repo.list_traits(user_id) if t.key == "preferred_training_time"), None)
    return t.value if t is not None else None
