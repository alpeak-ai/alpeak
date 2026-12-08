"""Warm-up moves (rule book `warmup.*`): our own how-tos in English and French, a Garmin
warm-up step for each, and never picked as a workout's exercise or as a stand-in for one.
The planner puts them in the warm-up (next step of the warm-up work)."""

from __future__ import annotations

import pytest

from app.coach.adaptation import _named_substitute
from app.data.exercise_db import get_catalog
from app.integrations.garmin import catalog as garmin

from .harness import Scenario
from .personas import PERSONAS

CATALOG = get_catalog()
MOVES = [ex for ex in CATALOG.all() if ex.category == "warm_up"]


def test_there_are_warm_up_moves_for_standing_floor_and_seated():
    ids = {ex.id for ex in MOVES}
    assert {"arm_circles", "leg_swings", "hip_circles", "walkout", "rock_backs", "ankle_rocks",
            "lunge_and_reach", "open_book", "shoulder_rolls", "seated_trunk_turns"} <= ids
    assert {ex.id for ex in MOVES if ex.seated} >= {"arm_circles", "shoulder_rolls",
                                                     "seated_trunk_turns"}


def test_every_warm_up_move_needs_no_equipment_and_has_no_lift_pattern():
    for ex in MOVES:
        assert ex.equipment == "body only" and not ex.needs, ex.id
        assert ex.movement_pattern is None, ex.id


def test_every_warm_up_move_is_a_garmin_warm_up_step():
    pytest.importorskip("garmin_fit_sdk")
    for ex in MOVES:
        assert ex.garmin_category == "warm_up", ex.id
        assert ex.garmin_exercise_name in garmin.exercises_in("warm_up"), ex.id


def test_a_warm_up_move_never_stands_in_for_a_lift():
    for lift in ("barbell_back_squat", "barbell_bench_press", "romanian_deadlift", "lat_pulldown"):
        ex = CATALOG.get(lift)
        assert ex is not None
        for gentle in (False, True):
            sub = _named_substitute(CATALOG, ex, gentle=gentle,
                                    avoid={ex.movement_pattern} if ex.movement_pattern else None)
            assert sub is None or sub.category != "warm_up", (lift, sub.id)


@pytest.mark.parametrize("name", list(PERSONAS))
def test_the_planner_never_picks_a_warm_up_move_as_an_exercise(scenario, name):
    s: Scenario = scenario(name)
    s.declare_intake()
    plan = s.build_plan()
    for ses in s.sessions(plan):
        for p in ses["prescriptions"]:
            assert s.exercise(p["exercise_id"]).category != "warm_up", (ses["date"], p["exercise_id"])
