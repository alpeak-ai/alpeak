"""Every workout runs big lifts first and core work last, whatever day the programme starts
(selection.big_lifts_first.v1, selection.core_last.v1).

The exercise rotation depends on the dates, so a check on one start date passes or fails
with the calendar: on 2026-12-13 a fat-loss workout paired a bench-supported row with a
dead bug (the only partner in the same spot), which put core work before a leg press.
Swept over four weeks of start dates, every goal, 2-5 days a week, the session lengths and
experience levels cycling alongside, on a full gym and a home kit. Keyless, in memory.
"""

from __future__ import annotations

import itertools
from datetime import date, timedelta

import pytest

from app.coach import planner
from app.data.exercise_db import get_catalog
from app.models import SINGLE_USER_ID, UserModel
from app.models.user import ExperienceLevel

CATALOG = get_catalog()
FIRST = date(2026, 12, 7)  # a Monday
STARTS = [FIRST + timedelta(days=d) for d in range(28)]
GOALS = ["build muscle", "get stronger", "lose fat", "general fitness", "health"]
LEVELS = list(ExperienceLevel)
DAYS = [2, 3, 4, 5]
MINUTES = [20, 30, 45, 60, 75]
KITS = {"gym": ["barbell", "dumbbell", "cable", "machine", "body only"],
        "home": ["dumbbell", "bands", "body only"]}
CORE = {"core", "rotation", "carry"}


def _tier(ex) -> int:
    if ex.movement_pattern is not None and ex.movement_pattern.value in CORE:
        return 3
    if ex.category in ("plyometrics", "olympic weightlifting"):
        return 0
    return 1 if ex.mechanic == "compound" else 2


def _problems(session) -> list[str]:
    lifts = [(p, CATALOG.get(p.exercise_id)) for p in session.prescriptions]
    lifts = [(p, ex) for p, ex in lifts if ex is not None and not planner._is_finisher(ex)]
    names = [(ex.name, p.superset_group) for p, ex in lifts]
    out = []
    tiers = [_tier(ex) for _, ex in lifts]
    if 3 in tiers and any(t != 3 for t in tiers[tiers.index(3):]):
        out.append(f"{session.date}: a lift after core work in {names}")
    # A pair counts as its first lift, the lead's too (a leg press paired with a leg curl).
    rounds, groups = [], {p.superset_group for p, _ in lifts[:1]}
    for p, ex in lifts[1:]:
        g = p.superset_group
        if g and g in groups:
            continue
        if g:
            groups.add(g)
        rounds.append(_tier(ex))
    rounds = [t for t in rounds if t < 3]
    if rounds != sorted(rounds):
        out.append(f"{session.date}: out of order {names}")
    return out


@pytest.mark.parametrize("kit", list(KITS))
@pytest.mark.parametrize("goal", GOALS)
def test_lifts_in_order_on_any_start_date(goal, kit):
    problems: list[str] = []
    combos = itertools.cycle(itertools.product(DAYS, MINUTES))
    for n, start in enumerate(STARTS):
        days, minutes = next(combos)
        user = UserModel(user_id=SINGLE_USER_ID, goals=[goal],
                         experience_level=LEVELS[n % len(LEVELS)], days_per_week=days,
                         session_minutes=minutes, equipment=KITS[kit], constraints_asked=True)
        plan = planner.generate_plan(user, CATALOG, weeks=2, start=start)
        for ses in (s for b in plan.blocks for w in b.weeks for s in w.sessions):
            problems += [f"{days}d {minutes}min: {p}" for p in _problems(ses)]
    assert not problems, f"{len(problems)} workouts out of order, e.g. {problems[:5]}"


@pytest.mark.parametrize("injury", [None, "lower back", "knee", "hip", "shoulder"])
@pytest.mark.parametrize("kit", list(KITS))
def test_a_small_exercise_never_opens_a_workout_that_has_a_bigger_one(kit, injury):
    """With squats and hinges out for a sore lower back, a leg curl or leg extension was all
    that was left of them, and opened the workout ahead of the presses and rows."""
    problems = []
    for goal, level, days, minutes in itertools.product(
            ("build muscle", "lose fat"), LEVELS, DAYS, (30, 60)):
        user = UserModel(user_id=SINGLE_USER_ID, goals=[goal], experience_level=level,
                         days_per_week=days, session_minutes=minutes, equipment=KITS[kit],
                         injuries=[injury] if injury else [], constraints_asked=True)
        plan = planner.generate_plan(user, CATALOG, weeks=2, start=FIRST)
        for ses in (s for b in plan.blocks for w in b.weeks for s in w.sessions):
            lifts = [ex for p in ses.prescriptions if (ex := CATALOG.get(p.exercise_id))
                     and not planner._is_finisher(ex)]
            if _tier(lifts[0]) > 1 and any(_tier(ex) < 2 for ex in lifts):
                problems.append(f"{goal} {level.value} {days}d {minutes}min: "
                                f"{[ex.name for ex in lifts]}")
    assert not problems, f"{len(problems)} workouts, e.g. {problems[:3]}"
