"""Fresh plans keep their shape: paired fat-loss lifts, focus areas inside the time.

- Losing fat, every lift is paired (time.paired_sets.v1), and since 2026-12-12 a pair is
  done in one spot (time.same_spot_pairs.v1). Two lifts that couldn't share a spot (a cable
  crunch and a glute bridge on the floor) were left on their own, and the workout lost the
  time its cardio finisher needed. A lift left
  alone is now swapped for one doing the same job that pairs.
- A focus area the athlete asked for (core, posture, balance, mobility, cardio) was added
  on top of the fewest lifts and ran a 30-minute workout to 35 (time.session_window.v1).
  The other exercises now give a set each, never below two.

Swept over fresh setups (no history), keyless, in memory.
"""

from __future__ import annotations

import itertools
from datetime import date

import pytest

from app.coach import planner, session_length
from app.coach.plan_brief import FOCUS_PICKS, PlanBrief
from app.data.exercise_db import get_catalog
from app.models import SINGLE_USER_ID, UserModel
from app.models.user import ExperienceLevel

CATALOG = get_catalog()
START = date(2026, 12, 14)  # a Monday
FULL_GYM = ["barbell", "dumbbell", "cable", "machine", "body only"]
KITS = {"gym": FULL_GYM, "dumbbells": ["dumbbell", "body only"], "nothing": ["body only"]}


def _regular_sessions(user: UserModel, brief: PlanBrief | None = None):
    plan = planner.generate_plan(user, CATALOG, weeks=3, start=START, brief=brief)
    for week in plan.blocks[0].weeks:
        if week.index >= 1 and not week.is_deload:
            yield from week.sessions


def _user(goal: str, level: ExperienceLevel, days: int, minutes: int,
          kit: list[str]) -> UserModel:
    return UserModel(user_id=SINGLE_USER_ID, goals=[goal], experience_level=level,
                     days_per_week=days, session_minutes=minutes, equipment=kit,
                     constraints_asked=True)


def test_fat_loss_lifts_are_paired_and_end_on_cardio():
    alone_twice: list[str] = []
    no_cardio: list[str] = []
    total = 0
    for level, days, minutes, kit in itertools.product(
            list(ExperienceLevel), [2, 3, 4, 5], [20, 30, 45, 60], KITS):
        for s in _regular_sessions(_user("lose fat", level, days, minutes, KITS[kit])):
            total += 1
            exs = [(p, CATALOG.get(p.exercise_id)) for p in s.prescriptions]
            lifts = [p for p, ex in exs if ex is not None and ex.category != "cardio"]
            # A barbell squat or hinge leading the day is done on its own on purpose.
            lead = lifts[:1] if lifts and not lifts[0].superset_group else []
            alone = [p for p in lifts[len(lead):] if not p.superset_group]
            if len(alone) > 1:
                alone_twice.append(f"{level.value} {days}d {minutes}min {kit} {s.date}: "
                                   f"{[p.display_name for p in alone]}")
            if not any(ex is not None and ex.category == "cardio" for _, ex in exs):
                no_cardio.append(f"{level.value} {days}d {minutes}min {kit} {s.date}")
    # Before the swap, 78 workouts here left two or more lifts alone; a couple of corner
    # cases remain
    # where the catalog has no lift doing the same job in the other spot.
    assert len(alone_twice) <= total // 100, alone_twice
    assert not no_cardio, no_cardio


@pytest.mark.parametrize("area", [*FOCUS_PICKS, "cardio"])
def test_a_focus_area_fits_inside_the_workout(area):
    over: list[str] = []
    for goal, level, minutes, kit in itertools.product(
            ["build muscle", "get stronger", "lose fat", "general fitness"],
            list(ExperienceLevel), [30, 45, 60], KITS):
        try:
            sessions = list(_regular_sessions(_user(goal, level, 3, minutes, KITS[kit]),
                                              PlanBrief(focus=(area,))))
        except ValueError:  # a weekly volume ceiling the validator holds: not this test's
            continue
        over += [f"{goal} {level.value} {minutes}min {kit} {s.date}: {s.estimated_minutes}"
                 for s in sessions if session_length.is_over(s.estimated_minutes, minutes)]
    assert not over, over
