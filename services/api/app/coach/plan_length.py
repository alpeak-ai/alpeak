"""How many weeks a plan lasts (DESIGN.md §10 rule book, rules `block.length.*`).

A lighter week every 4-8 weeks is what coaches use, and how often one is needed depends on
how the athlete responds (claim `deload_reduces_volume`). So the length is not one number:

- **Asked** (`block.length.asked.v1`): the athlete said how long they want it. Their call.
- **A big day** (`block.length.event.v1`): something they want to be at their best for (a
  race, a competition) 3-8 weeks out ends the plan, with the week of it lighter and a rest
  day before it (claim `taper_before_event`).
- **How the last plan went** (`block.length.response.v1`): went well (workouts done, no lift
  below its forecast) → a week longer, up to 6; lifts slipped or feeling worn out → back
  to 4; otherwise the same as last time.
- **Nothing to go on** (`block.length.v1`): 4 weeks, the last one lighter.

A ramp-up week after a break comes on top (`block.length.ramp.v1`, added by the planner,
which knows about the break). Everything here is plain data in, a `Length` out: the caller
gathers the last plan's numbers (`for_build`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING

from app import rulebook
from app.models import Plan, PlannedEvent, SessionStatus, UserModel
from app.models.plan import Why

if TYPE_CHECKING:
    from app.data.exercise_db import ExerciseCatalog
    from app.data.repository import Repository
    from app.models.readiness import ReadinessEntry

BOOK = rulebook.get()
_DEFAULT = BOOK.rule("block.length.v1")
_RESPONSE = BOOK.rule("block.length.response.v1")
_EVENT = BOOK.rule("block.length.event.v1")
_ASKED = BOOK.rule("block.length.asked.v1")

FIRST_WEEKS = int(_DEFAULT["weeks"])

#: Readiness check-ins (1-5) that read as worn out, over the last two weeks: at least this
#: many entries, and the mean energy or sleep at or under LOW, or soreness/stress at or
#: over HIGH.
_TIRED_MIN_ENTRIES = 3
_LOW = 2.0
_HIGH = 4.0


@dataclass(frozen=True)
class LastPlan:
    """What the last plan says about how the athlete responds."""

    weeks: int  # its length, without lead-in or ramp-up week
    planned: int = 0  # workouts planned up to now (lighter week left out)
    done: int = 0
    #: Forecast lifts by status: ahead | inside | below (no_data / not_started left out).
    lifts: dict[str, int] = field(default_factory=dict)

    @property
    def adherence(self) -> float:
        return self.done / self.planned if self.planned else 0.0


@dataclass(frozen=True)
class Length:
    weeks: int
    why: Why
    #: The plan may grow by a ramp-up week after a break (not when the athlete set the
    #: length, nor when it has to end on a date).
    can_ramp: bool = True
    #: The day the plan builds up to (block.length.event.v1): the week of it is lighter
    #: and nothing is planned on it or the rest days before it.
    peak_day: date | None = None


def default(user: UserModel | None = None) -> Length:
    """The length when nothing but the athlete's own words are known (the first plan)."""
    if user is not None and user.plan_weeks:
        return _asked(user.plan_weeks)
    return Length(FIRST_WEEKS, _DEFAULT.trace(kind="block", weeks=FIRST_WEEKS))


def _asked(weeks: int) -> Length:
    weeks = max(int(_ASKED["min_weeks"]), min(int(_ASKED["max_weeks"]), int(weeks)))
    return Length(weeks, _ASKED.trace(kind="block", weeks=weeks), can_ramp=False)


def worn_out(entries: list[ReadinessEntry], today: date) -> bool:
    """Readiness check-ins of the last two weeks that read as worn out."""
    since = today - timedelta(days=14)
    recent = [e for e in entries if _day(e.day) is not None and _day(e.day) >= since]
    if len(recent) < _TIRED_MIN_ENTRIES:
        return False

    def mean(name: str) -> float | None:
        values = [getattr(e, name) for e in recent if getattr(e, name) is not None]
        return sum(values) / len(values) if len(values) >= _TIRED_MIN_ENTRIES else None

    energy, sleep, sore, stress = mean("energy"), mean("sleep"), mean("soreness"), mean("stress")
    return ((energy is not None and energy <= _LOW) or (sleep is not None and sleep <= _LOW)
            or (sore is not None and sore >= _HIGH) or (stress is not None and stress >= _HIGH))


def _day(value: object) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def choose(user: UserModel, *, block_start: date, last: LastPlan | None = None,
           tired: bool = False, events: list[PlannedEvent] | None = None) -> Length:
    """The length of the plan starting on `block_start` (a Monday)."""
    if user.plan_weeks:
        return _asked(user.plan_weeks)
    peak = _peak(events or [], block_start)
    if peak is not None:
        weeks = (peak.date - block_start).days // 7 + 1
        from app.coach import events as event_words

        return Length(weeks, _EVENT.trace(kind="block", weeks=weeks, activity=peak.activity,
                                          day=event_words.when(peak)),
                      can_ramp=False, peak_day=peak.date)
    if last is None:
        return default()
    low, high = int(_RESPONSE["min_weeks"]), int(_RESPONSE["max_weeks"])
    before = max(low, min(high, last.weeks))
    if tired:
        return _response(low, "sooner_tired")
    if last.lifts.get("below", 0):
        return _response(low, "sooner_lifts")
    judged = last.lifts.get("ahead", 0) + last.lifts.get("inside", 0)
    if judged and last.adherence >= float(_RESPONSE["min_adherence"]):
        return _response(min(high, before + int(_RESPONSE["step_weeks"])),
                         "longer" if before < high else "same")
    return _response(before, "same")


def _response(weeks: int, variant: str) -> Length:
    return Length(weeks, _RESPONSE.trace(variant, kind="block", weeks=weeks))


def _peak(events: list[PlannedEvent], block_start: date) -> PlannedEvent | None:
    """The first big day `min_weeks` to `max_weeks` into a plan starting `block_start`."""
    first = block_start + timedelta(weeks=int(_EVENT["min_weeks"]) - 1)
    last = block_start + timedelta(weeks=int(_EVENT["max_weeks"])) - timedelta(days=1)
    days = sorted((e for e in events if e.peak and not e.unavailable and e.series is None
                   and first <= e.date <= last), key=lambda e: e.date)
    return days[0] if days else None


def rest_days_before() -> int:
    return int(_EVENT["rest_days_before"])


def last_plan(plan: Plan, today: date, *, lifts: dict[str, int] | None = None) -> LastPlan | None:
    """How `plan` went up to `today`: its length, workouts planned and done (the lighter
    week left out: it's meant to be easy) and its forecast lifts by status."""
    if not plan.blocks:
        return None
    block = plan.blocks[0]
    weeks = [w for w in block.weeks if w.index >= 1]
    if not weeks:
        return None
    length = block.base_weeks or (len(weeks) - (1 if block.name == "Ramp-up block" else 0))
    sessions = [s for w in block.weeks if not w.is_deload for s in w.sessions
                if not s.ad_hoc and s.date < today]
    done = sum(1 for s in sessions if s.status == SessionStatus.done)
    return LastPlan(weeks=max(1, length), planned=len(sessions), done=done, lifts=lifts or {})


def for_build(repo: Repository, catalog: ExerciseCatalog, user: UserModel, *,
              previous: Plan | None, block_start: date, today: date,
              said_worn_out: bool = False, ahead: tuple[PlannedEvent, ...] = ()) -> Length:
    """`choose`, with the last plan's numbers, the readiness check-ins and the big days
    still ahead gathered from the store. `said_worn_out`: they said so at a check-in.
    `ahead`: days they said they want to be ready for."""
    if user.plan_weeks:
        return _asked(user.plan_weeks)
    from app.coach import forecast

    last = None
    events: list[PlannedEvent] = [*ahead]
    if previous is not None:
        events += [e for e in previous.events if e.date >= today]
        lifts: dict[str, int] = {}
        if previous.blocks and previous.blocks[0].forecasts:
            observations = forecast.history_for(repo, user.user_id, previous)
            for s in forecast.check(previous, previous.blocks[0].forecasts, observations,
                                    catalog, as_of=today):
                if s.status in ("ahead", "inside", "below"):
                    lifts[s.status] = lifts.get(s.status, 0) + 1
        last = last_plan(previous, today, lifts=lifts)
    tired = said_worn_out or worn_out(repo.list_readiness(user.user_id, limit=14), today)
    return choose(user, block_start=block_start, last=last, tired=tired, events=events)
