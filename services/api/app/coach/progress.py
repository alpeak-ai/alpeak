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

Pure: `progress(observations, as_of=...)`; `progress_for` reads the athlete's observations.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from app.data.dedupe import effective_observations
from app.data.observation import ObservationQuery
from app.data.repository import Repository
from app.models import Observation

from .extractors import E1RMExtractor, ExtractedSet, ExtractionContext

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
    return {"date": s.day.isoformat(), "weight_kg": s.weight_kg, "reps": s.reps}


def progress(observations: list[Observation], *, as_of: date, user_id: str = "") -> dict[str, Any]:
    start = as_of - timedelta(days=HISTORY_DAYS)
    recent = [o for o in observations if start < o.day <= as_of]
    sets = [s for s in ExtractionContext(user_id=user_id, observations=recent).extracted_sets
            if s.exercise_name]

    # ---- workouts per week (Monday weeks)
    monday = as_of - timedelta(days=as_of.weekday())
    first_week = monday - timedelta(weeks=WEEKS - 1)
    days_by_week: dict[date, set[date]] = defaultdict(set)
    for s in sets:
        wk = s.day - timedelta(days=s.day.weekday())
        if wk >= first_week:
            days_by_week[wk].add(s.day)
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
            "records": records, "workouts": len({s.day for s in sets})}


def _better(a: ExtractedSet, b: ExtractedSet) -> bool:
    """`a` beats `b`: a higher estimated best single; without weights, more reps; a heavier
    set when neither says (reps past the range)."""
    sa, sb = _score(a), _score(b)
    if sa or sb:
        return sa > sb
    if a.weight_kg or b.weight_kg:
        return (a.weight_kg or 0) > (b.weight_kg or 0)
    return (a.reps or 0) > (b.reps or 0)


def progress_for(repo: Repository, user_id: str, *, as_of: date) -> dict[str, Any]:
    """`progress` over the athlete's stored observations."""
    observations = effective_observations(repo, ObservationQuery(
        user_id=user_id, start_day=as_of - timedelta(days=HISTORY_DAYS), end_day=as_of,
    ))
    return progress(observations, as_of=as_of, user_id=user_id)
