"""Journey — "Every workout trains my legs, and every week squats and hinges".

The full-body template rotated its pattern list one step per workout and kept the top five,
so with three days a week the third workout led with push and never reached squat or hinge
(and the second had no squat). A full-body day now always carries one lower-body main lift
(squat on odd workouts, hinge on even ones, the other if the first can't be done), so the
week covers both patterns. Equipment, injuries and never-exercises still decide the pick.
"""

from __future__ import annotations

import pytest

from .harness import Scenario
from .personas import PERSONAS

LOWER_MAIN = {"squat", "hinge"}
#: Training seated plans no lower-body work (population.trains_seated.v1,
#: test_journey_trains_seated.py).
LEGS = [n for n in PERSONAS if n != "trains_seated"]


def _patterns(s: Scenario, session: dict) -> set[str]:
    """The session's movement patterns; a squat or hinge only counts as a real lower-body
    lift (a compound loading the hips or thighs, not a calf raise named after a press)."""
    out = set()
    for p in session["prescriptions"]:
        ex = s.exercise(p["exercise_id"])
        mp = ex.movement_pattern
        if mp is None:
            continue
        if mp.value in LOWER_MAIN and not (
            ex.mechanic == "compound"
            and set(ex.primary_muscles) & {"quadriceps", "hamstrings", "glutes", "lower back"}
        ):
            continue
        out.add(mp.value)
    return out


def _lifts(s: Scenario, session: dict) -> int:
    patterns = [s.exercise(p["exercise_id"]).movement_pattern for p in session["prescriptions"]]
    return sum(p is not None and p.value != "other" for p in patterns)


def _regular_weeks(s: Scenario, plan: dict) -> list[dict]:
    return [w for w in s.weeks(plan) if not w["is_deload"] and len(w["sessions"]) > 1]


@pytest.mark.parametrize("name", LEGS)
def test_every_full_body_workout_has_a_squat_or_a_hinge(scenario, name):
    s: Scenario = scenario(name)
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()
    for ses in s.sessions(plan):
        if ses["focus"] == "upper_body":
            continue
        got = _patterns(s, ses)
        assert got & LOWER_MAIN, f"{ses['date']} ({ses['focus']}): no squat or hinge in {got}"


@pytest.mark.parametrize("name", [n for n in LEGS if n != "knee_injury"])
def test_every_week_covers_both_squat_and_hinge(scenario, name):
    s: Scenario = scenario(name)
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()
    for week in _regular_weeks(s, plan):
        got = set().union(*(_patterns(s, ses) for ses in week["sessions"]))
        assert LOWER_MAIN <= got, f"week {week['index']}: missing {LOWER_MAIN - got}"
        # Neither pattern is a one-off when the week has room for both twice: a workout of
        # three lifts is one for the legs, a push and a pull (selection.pattern_order.v1).
        full = [ses for ses in week["sessions"]
                if ses["focus"] == "full_body" and _lifts(s, ses) > 3]
        if len(full) >= 3:
            for pattern in LOWER_MAIN:
                n = sum(pattern in _patterns(s, ses) for ses in full)
                assert n >= 2, f"week {week['index']}: {pattern} only {n}x in {len(full)} workouts"


def test_knee_injury_still_hinges_every_workout(scenario):
    s: Scenario = scenario("knee_injury")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()
    for ses in s.sessions(plan):
        assert "hinge" in _patterns(s, ses), f"{ses['date']}: no hinge for the knee-injured lifter"


def test_never_squats_moves_the_lower_slot_to_a_hinge(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    r = s.client.post("/profile/traits", json={"key": "never_exercises", "value": ["squats"]})
    assert r.status_code == 200, r.text
    plan = s.build_plan()
    names = {p["display_name"] for ses in s.sessions(plan) for p in ses["prescriptions"]}
    assert not [n for n in names if "squat" in n.lower()], names
    for ses in s.sessions(plan):
        assert _patterns(s, ses) & LOWER_MAIN, f"{ses['date']}: lost its lower-body lift"
