"""Exercises done back to back are done in one spot (time.same_spot_pairs.v1).

At the gym a cable exercise followed by a plank means crossing the gym between every set:
cable and machine stations seldom have floor space or a bench next to them (Thib,
2026-12-12, after a cable move paired with a plank). Before the rule, 43% of the pairs in
full-gym programmes mixed a station with floor, bench or barbell work.

Swept over fresh setups (no history): every goal, 2-5 days a week, every workout length,
the experience levels cycling alongside, on a full gym and on home kits. Keyless, in memory.
"""

from __future__ import annotations

import itertools
from collections import defaultdict
from datetime import date

import pytest

from app.coach import hard_efforts, planner
from app.data.exercise_db import get_catalog
from app.models import SINGLE_USER_ID, UserModel
from app.models.plan import Prescription
from app.models.user import ExperienceLevel

CATALOG = get_catalog()
START = date(2026, 12, 7)  # a Monday
GOALS = ["build muscle", "get stronger", "lose fat", "general fitness", "health"]
LEVELS = list(ExperienceLevel)
DAYS = [2, 3, 4, 5]
MINUTES = [20, 30, 45, 60, 75]
FULL_GYM = ["barbell", "dumbbell", "cable", "machine", "body only"]
HOME_KITS = [["dumbbell", "body only"], ["body only"], ["bands", "body only"],
             ["barbell", "dumbbell", "bench", "body only"]]


def _plan(goal: str, level: ExperienceLevel, days: int, minutes: int, kit: list[str]):
    user = UserModel(user_id=SINGLE_USER_ID, goals=[goal], experience_level=level,
                     days_per_week=days, session_minutes=minutes, equipment=kit,
                     constraints_asked=True)
    return planner.generate_plan(user, CATALOG, weeks=2, start=START)


def _pairs(session) -> list[list]:
    groups: dict[str, list] = defaultdict(list)
    for p in session.prescriptions:
        if p.superset_group and p.superset_group != hard_efforts.CIRCUIT_TAG:
            groups[p.superset_group].append(CATALOG.get(p.exercise_id))
    return [g for g in groups.values() if len(g) > 1]


def test_spots():
    def spot(ex_id: str) -> str:
        ex = CATALOG.get(ex_id)
        assert ex is not None, ex_id
        return planner.spot(ex)

    assert spot("cable_fly") == spot("lat_pulldown") == spot("leg_press") == "station"
    assert spot("plank") == spot("barbell_back_squat") == spot("dumbbell_bench_press") \
        == spot("push_up") == "open"
    assert spot("goblet_squat") == spot("lateral_raise") == "anywhere"
    assert spot("dumbbell_floor_press") == "open"  # done lying on the floor
    station, floor, carried = (CATALOG.get(i) for i in ("cable_fly", "plank", "hammer_curls"))
    assert not planner.same_spot(station, floor)
    assert planner.same_spot(station, carried) and planner.same_spot(floor, carried)


@pytest.mark.parametrize("goal", GOALS)
def test_gym_pairs_stay_in_one_spot(goal):
    mixed: list[str] = []
    paired = 0
    for n, (days, minutes) in enumerate(itertools.product(DAYS, MINUTES)):
        plan = _plan(goal, LEVELS[n % len(LEVELS)], days, minutes, FULL_GYM)
        for ses in (s for b in plan.blocks for w in b.weeks for s in w.sessions):
            for group in _pairs(ses):
                paired += 1
                a, b = group
                if not planner.same_spot(a, b):
                    mixed.append(f"{days}d {minutes}min {ses.date}: {a.name} + {b.name}")
    assert paired, "the gym programmes still pair exercises"
    assert not mixed, f"{len(mixed)} pairs cross the gym, e.g. {mixed[:5]}"


@pytest.mark.parametrize("kit", HOME_KITS, ids=lambda k: "+".join(k))
def test_home_pairs_are_unchanged(kit):
    """At home everything is in one spot: the last two lifts still go back to back."""
    for goal, days, minutes in itertools.product(GOALS, [3], [45, 60]):
        plan = _plan(goal, ExperienceLevel.beginner, days, minutes, kit)
        for ses in (s for b in plan.blocks for w in b.weeks for s in w.sessions):
            lifts = [p for p in ses.prescriptions
                     if not planner._is_finisher(CATALOG.get(p.exercise_id))]
            if len(lifts) >= 2:
                assert _pairs(ses), (goal, minutes, ses.date)


def _day(*ids: str) -> list[Prescription]:
    return [Prescription(exercise_id=i, display_name=i) for i in ids]


def test_last_two_in_one_spot_go_back_to_back():
    day = _day("barbell_bench_press", "lat_pulldown", "cable_fly", "hammer_curls")
    out = planner.superset_trailing(day, CATALOG)
    assert out is not None
    assert [p.superset_group for p in out] == [None, None, "A", "A"]


def test_a_cable_exercise_and_a_plank_are_not_back_to_back():
    """The latest pair from the last few lifts that shares a spot goes back to back, the
    earlier one moved next to its partner; the plank stays last, on its own."""
    day = _day("barbell_bench_press", "seated_cable_row", "cable_fly", "plank")
    out = planner.superset_trailing(day, CATALOG)
    assert out is not None
    assert [(p.exercise_id, p.superset_group) for p in out] == [
        ("barbell_bench_press", None), ("seated_cable_row", "A"), ("cable_fly", "A"),
        ("plank", None)]
    # Nothing after the lead shares a spot: nothing goes back to back.
    assert planner.superset_trailing(
        _day("barbell_bench_press", "cable_fly", "plank"),
        CATALOG) is None
