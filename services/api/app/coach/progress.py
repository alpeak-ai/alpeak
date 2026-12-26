"""Progress: what the athlete has done, lift by lift (the Progress screen).

Built from the same performed sets as everything else (logged workouts and synced
activities, `ExtractionContext.extracted_sets`), never from the plan's targets:

- **weeks**: workouts per week (days with at least one set), the last `WEEKS` weeks, oldest
  first, the current week included.
- **lifts**: per exercise, the best set (by estimated best single, so 60 kg x 8 beats 62.5 kg
  x 3), the first and latest day's best set, and each day's best for a small chart. Lifts done
  without a weight (push-ups, planks) show their best reps or seconds instead.
- **records**: days whose best set beat every earlier day on that lift, in the last
  `RECORD_DAYS` days, newest first. The first time a lift is done is not a record: there is
  nothing to beat yet.

- **moment**: how far they've come since the start, for the screen that opens by itself
  (app/coach/progress_moment.py); `moment_due`: open it now.

Pure: `progress(observations, as_of=...)`; `progress_for` reads the athlete's observations.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.data.dedupe import effective_observations
from app.data.observation import ObservationQuery
from app.data.repository import Repository
from app.models import Observation, Plan, SessionStatus

from . import progress_moment
from .athlete_state import session_day
from .extractors import E1RMExtractor, ExtractedSet, ExtractionContext

if TYPE_CHECKING:
    from app.data.exercise_db import ExerciseCatalog

#: Weeks of workouts shown.
WEEKS = 8
#: How far back the lifts look (a year: the screen is about the long run).
HISTORY_DAYS = 365
#: A record counts as new for this many days.
RECORD_DAYS = 28
#: Lifts listed, most recently done first.
MAX_LIFTS = 20
#: Days per lift in the chart (the latest ones).
MAX_POINTS = 12
#: Reps past which a set says little about the best single.
MAX_REPS = 12


def _score(s: ExtractedSet) -> float:
    """How good a set is: the estimated best single for a weighted set, else the reps (or
    seconds) themselves."""
    if s.weight_kg and s.reps and 0 < s.reps <= MAX_REPS:
        return E1RMExtractor.estimate_1rm(s.reps, s.weight_kg)
    return 0.0


def _set(s: ExtractedSet) -> dict[str, Any]:
    # A watch times every set: the seconds only say something where no reps were counted.
    return {"date": s.day.isoformat(), "weight_kg": s.weight_kg, "reps": s.reps,
            "seconds": None if s.reps else s.seconds}


def progress(observations: list[Observation], *, as_of: date, user_id: str = "",
             plans: list[Plan] | None = None, catalog: ExerciseCatalog | None = None) -> dict[str, Any]:
    """`plans`: the days their workouts were marked done count too (a synced watch workout
    counted as the planned one may bring no named sets), so the weeks agree with the plan."""
    start = as_of - timedelta(days=HISTORY_DAYS)
    recent = [o for o in observations if start < o.day <= as_of]
    sets = [s for s in ExtractionContext(user_id=user_id, observations=recent).extracted_sets
            if s.exercise_name]
    done_days = {session_day(s) for plan in plans or [] for s in plan.all_sessions() if s.status == SessionStatus.done}
    trained = {s.day for s in sets} | {d for d in done_days if start < d <= as_of}

    # ---- workouts per week (Monday weeks)
    monday = as_of - timedelta(days=as_of.weekday())
    first_week = monday - timedelta(weeks=WEEKS - 1)
    days_by_week: dict[date, set[date]] = defaultdict(set)
    for d in trained:
        wk = d - timedelta(days=d.weekday())
        if wk >= first_week:
            days_by_week[wk].add(d)
    weeks = [{"start": (first_week + timedelta(weeks=i)).isoformat(),
              "workouts": len(days_by_week[first_week + timedelta(weeks=i)])}
             for i in range(WEEKS)]

    # ---- each lift's best set per day
    by_lift: dict[str, dict[date, ExtractedSet]] = defaultdict(dict)
    weighted: dict[str, bool] = defaultdict(bool)
    for s in sets:
        name = s.exercise_name or ""
        if s.weight_kg:
            weighted[name] = True
        day = by_lift[name]
        best = day.get(s.day)
        if best is None or _better(s, best):
            day[s.day] = s

    lifts: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    for name, days in by_lift.items():
        ordered = [days[d] for d in sorted(days)]
        if weighted[name]:
            ordered = [s for s in ordered if s.weight_kg]
            if not ordered:
                continue
        best = ordered[0]
        for i, s in enumerate(ordered):
            if i and _better(s, best):
                if (as_of - s.day).days < RECORD_DAYS:
                    records.append({"exercise": name, **_set(s)})
                best = s
            elif not i:
                best = s
        lifts.append({
            "exercise": name,
            "weighted": weighted[name],
            "sessions": len(ordered),
            "last_done": ordered[-1].day.isoformat(),
            "best": _set(best),
            "first": _set(ordered[0]),
            "latest": _set(ordered[-1]),
            "points": [{**_set(s), "e1rm_kg": round(_score(s), 1) or None}
                       for s in ordered[-MAX_POINTS:]],
        })
    lifts.sort(key=lambda x: (x["last_done"], x["sessions"]), reverse=True)
    records.sort(key=lambda r: r["date"], reverse=True)
    return {"as_of": as_of.isoformat(), "weeks": weeks, "lifts": lifts[:MAX_LIFTS],
            "records": records, "workouts": len(trained),
            "weeks_in_a_row": weeks_in_a_row(trained, as_of),
            "last_trained": max(trained).isoformat() if trained else None,
            "moment": progress_moment.summary(sets, trained, plans or [], catalog, as_of) if catalog else None}


def weeks_in_a_row(days: set[date], as_of: date) -> int:
    """Monday weeks in a row with at least one workout, up to this one. This week counts
    once trained in; until then the run up to last week still stands (it isn't broken
    before Sunday is over)."""
    week = as_of - timedelta(days=as_of.weekday())
    weeks = {d - timedelta(days=d.weekday()) for d in days if d <= as_of}
    if week not in weeks:
        week -= timedelta(weeks=1)
    n = 0
    while week in weeks:
        n += 1
        week -= timedelta(weeks=1)
    return n


def _better(a: ExtractedSet, b: ExtractedSet) -> bool:
    """`a` beats `b`: a higher estimated best single; without weights, more reps, or longer
    when neither counted reps (planks, cardio); a heavier set when neither says (reps past
    the range)."""
    sa, sb = _score(a), _score(b)
    if sa or sb:
        return sa > sb
    if a.weight_kg or b.weight_kg:
        return (a.weight_kg or 0) > (b.weight_kg or 0)
    if a.reps or b.reps:
        return (a.reps or 0) > (b.reps or 0)
    return (a.seconds or 0) > (b.seconds or 0)


def _earlier_bests(observations: list[Observation], *, as_of: date, user_id: str
                   ) -> tuple[dict[str, ExtractedSet], dict[str, bool]]:
    """Each lift's best set of every earlier day (the Progress screen's rule), and whether
    it was ever done with a weight."""
    start = as_of - timedelta(days=HISTORY_DAYS)
    earlier = [o for o in observations if start < o.day < as_of]
    best: dict[str, ExtractedSet] = {}
    weighted: dict[str, bool] = defaultdict(bool)
    for s in ExtractionContext(user_id=user_id, observations=earlier).extracted_sets:
        if not s.exercise_name:
            continue
        weighted[s.exercise_name] |= bool(s.weight_kg)
        b = best.get(s.exercise_name)
        if b is None or _better(s, b):
            best[s.exercise_name] = s
    return best, weighted


def new_bests(observations: list[Observation], done: dict[str, tuple[str, int | None, float | None]],
              *, as_of: date, user_id: str = "") -> list[str]:
    """Which of today's sets are new bests, by the Progress screen's rule (`_better`): the
    set beats the best of every earlier day on that lift. `done`: key -> (exercise name as
    logged, reps, kg). A lift never done before has nothing to beat (see `first_times`),
    and a weighted lift done today without a weight is left out, as on the Progress screen."""
    best, weighted = _earlier_bests(observations, as_of=as_of, user_id=user_id)
    out: list[str] = []
    for key, (name, reps, kg) in done.items():
        prev = best.get(name)
        if prev is None or not (reps or kg) or (weighted[name] and not kg):
            continue
        today = ExtractedSet(user_id=user_id, exercise_name=name, sets=1, reps=reps, weight_kg=kg,
                             rpe=None, rir=None, timestamp=prev.timestamp, day=as_of,
                             source="log", external_id="")
        if _better(today, prev):
            out.append(key)
    return out


def first_times(observations: list[Observation], done: dict[str, tuple[str, int | None, float | None]],
                *, as_of: date, user_id: str = "") -> list[str]:
    """Which of today's lifts were never done before: today's set is the number to beat
    next time (the workout summary's "starting line")."""
    best, _ = _earlier_bests(observations, as_of=as_of, user_id=user_id)
    return [key for key, (name, reps, kg) in done.items() if name not in best and (reps or kg)]


def bests_for(repo: Repository, user_id: str, done: dict[str, tuple[str, int | None, float | None]],
              *, as_of: date) -> list[str]:
    """`new_bests` over the athlete's stored observations."""
    return bests_and_firsts_for(repo, user_id, done, as_of=as_of)[0]


def bests_and_firsts_for(repo: Repository, user_id: str,
                         done: dict[str, tuple[str, int | None, float | None]],
                         *, as_of: date) -> tuple[list[str], list[str]]:
    """`new_bests` and `first_times` over the athlete's stored observations."""
    observations = effective_observations(repo, ObservationQuery(
        user_id=user_id, start_day=as_of - timedelta(days=HISTORY_DAYS), end_day=as_of,
    ))
    return (new_bests(observations, done, as_of=as_of, user_id=user_id),
            first_times(observations, done, as_of=as_of, user_id=user_id))


def progress_for(repo: Repository, user_id: str, catalog: ExerciseCatalog, *, as_of: date) -> dict[str, Any]:
    """`progress` over the athlete's stored observations and their plans."""
    observations = effective_observations(repo, ObservationQuery(
        user_id=user_id, start_day=as_of - timedelta(days=HISTORY_DAYS), end_day=as_of,
    ))
    plans = repo.list_plans(user_id)
    out = progress(observations, as_of=as_of, user_id=user_id, plans=plans, catalog=catalog)
    return {**out, "moment_due": progress_moment.due(repo, user_id, out, plans, as_of)}
