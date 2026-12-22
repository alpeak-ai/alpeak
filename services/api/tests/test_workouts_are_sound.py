"""What a new programme contains, whoever it is for: every whole-body workout trains legs, a
push and a pull; the main movements get well-known exercises; no big muscle group is left
behind over the week; and with a gym at hand nobody leads a workout with a bodyweight lift
(selection.pattern_order.v1, selection.staples_first.v1).

On 2026-12-22 a review of the workouts for 8 common kinds of people found days with no
pulling at all, kettlebell swings leading a 66-year-old's workout, 18 weekly sets for the lats
beside 3 for the hamstrings, and a push-up as a strength plan's main lift. Swept over goals,
levels, days, lengths and equipment with no history. Keyless, in memory.
"""

from __future__ import annotations

import itertools
from collections import Counter
from datetime import date

import pytest

from app.coach import planner
from app.data.exercise_db import get_catalog
from app.models import SINGLE_USER_ID, UserModel
from app.models.structured_profile import EQUIPMENT_PRESETS
from app.models.user import ExperienceLevel

CATALOG = get_catalog()
START = date(2026, 12, 7)  # a Monday
GOALS = ["build muscle", "get stronger", "lose weight", "general fitness", "feel healthier"]
LEGS, PUSH = {"squat", "hinge", "lunge"}, {"horizontal_push", "vertical_push"}
PULL = {"horizontal_pull", "vertical_pull"}
_RULE = planner.BOOK.rule("selection.staples_first.v1")
KNOWN = {i for picks in (_RULE["picks"], _RULE["strength_picks"],
                         planner.BOOK.rule("selection.easy_to_pair.v1")["picks"])
         for ids in picks.values() for i in ids} | {
             i for groups in planner._FILL.values() for ids in groups for i in ids}


def _weeks(goal: str, kit: str, days: tuple[int, ...], minutes: tuple[int, ...]):
    """A regular week's workouts for each setup, as (setup, [(sets, exercise), ...] a day)."""
    for level, n, mins, age in itertools.product(ExperienceLevel, days, minutes, (35, 66)):
        user = UserModel(user_id=SINGLE_USER_ID, goals=[goal], experience_level=level,
                         days_per_week=n, session_minutes=mins, age=age,
                         equipment=list(EQUIPMENT_PRESETS[kit]), constraints_asked=True)
        plan = planner.generate_plan(user, CATALOG, start=START, from_day=START)
        week = next(w for w in plan.blocks[0].weeks if w.index == 2)
        yield f"{level.value} {n}x{mins} age {age}", [
            (s.focus, [(p.sets, ex) for p in s.prescriptions
                       if (ex := CATALOG.get(p.exercise_id)) is not None
                       and ex.movement_pattern is not None
                       and ex.category in ("strength", "powerlifting")])
            for s in week.sessions]


@pytest.mark.parametrize("kit", ["full_gym", "dumbbells_only", "bodyweight_only"])
@pytest.mark.parametrize("goal", GOALS)
def test_every_whole_body_workout_trains_legs_a_push_and_a_pull(goal, kit):
    for who, days in _weeks(goal, kit, (2, 3), (30, 45, 60)):
        for focus, lifts in days:
            if focus != "full_body":
                continue
            got = {ex.movement_pattern.value for _, ex in lifts}
            assert got & LEGS and got & PUSH and got & PULL, f"{who}: only {got}"


@pytest.mark.parametrize("goal", GOALS)
def test_a_gym_programme_is_well_known_lifts_for_every_big_muscle(goal):
    for who, days in _weeks(goal, "full_gym", (3, 4), (45, 60)):
        sets: Counter[str] = Counter()
        for _, lifts in days:
            lead = lifts[0][1]
            assert lead.equipment != "body only" or lead.movement_pattern.value in PULL, \
                f"{who}: {lead.name} leads"
            for n, ex in lifts:
                if ex.mechanic == "compound" and ex.movement_pattern.value in (LEGS | PUSH | PULL):
                    assert ex.id in KNOWN, f"{who}: {ex.name}"
                # A muscle an exercise only helps with counts as half a set.
                for m in ex.primary_muscles:
                    sets[m] += 2 * n
                for m in ex.secondary_muscles:
                    sets[m] += n
        few = {m: sets[m] / 2 for m in ("quadriceps", "hamstrings", "glutes", "chest", "lats",
                                        "shoulders") if sets[m] < 8}
        assert not few, f"{who}: under 4 sets a week for {few}"
