"""Journey 2 — "The plan the coach builds fits me" (DESIGN.md §4, §9 calibration bridge, §10).

After connecting Garmin and finishing intake, the athlete confirms and the coach builds the
first block (the deterministic planner step of the chat spine). The plan must respect what
they declared, what their data shows, and the safety validator.
"""

from __future__ import annotations

from datetime import date

import pytest

from .harness import Scenario
from .personas import PERSONAS


def _plan_for(s: Scenario) -> dict:
    s.connect_garmin()
    s.declare_intake()
    return s.build_plan()


def _params() -> list[str]:
    return list(PERSONAS)


@pytest.mark.parametrize("name", _params())
def test_plan_is_built_and_passes_the_validator(scenario, name):
    s: Scenario = scenario(name)
    plan = _plan_for(s)
    report = s.report(plan["id"])
    assert report["issues"] == [], report["issues"]


@pytest.mark.parametrize("name", _params())
def test_plan_trains_on_the_declared_number_of_days(scenario, name):
    s: Scenario = scenario(name)
    plan = _plan_for(s)
    # Declared wins; an athlete who never said falls back to what they measurably do.
    want = s.persona.intake.days_per_week or s.planning_inputs()["days_per_week"]
    for week in s.weeks(plan):
        days = {ses["date"] for ses in week["sessions"]}
        assert len(days) == want, f"week {week['index']}: {len(days)} days, expected {want}"


@pytest.mark.parametrize("name", _params())
def test_plan_only_uses_equipment_the_athlete_has(scenario, name):
    s: Scenario = scenario(name)
    plan = _plan_for(s)
    allowed = set(s.persona.intake.equipment) | {"body only", None}
    for ses in s.sessions(plan):
        for p in ses["prescriptions"]:
            eq = s.exercise(p["exercise_id"]).equipment
            assert eq in allowed, f"{ses['date']}: {p['display_name']} needs {eq!r}"


@pytest.mark.parametrize("name", _params())
def test_no_session_is_empty_and_the_block_ends_in_a_deload(scenario, name):
    s: Scenario = scenario(name)
    plan = _plan_for(s)
    weeks = s.weeks(plan)
    for ses in s.sessions(plan):
        assert len(ses["prescriptions"]) >= 3, f"{ses['date']}: thin session"
    assert weeks[-1]["is_deload"] and not any(w["is_deload"] for w in weeks[:-1])
    hard = [sum(p["sets"] for ses in w["sessions"] for p in ses["prescriptions"]) for w in weeks]
    assert hard[-1] < hard[0], f"deload week must carry fewer sets: {hard}"


@pytest.mark.parametrize("name", _params())
def test_first_session_is_in_the_future(scenario, name):
    s: Scenario = scenario(name)
    plan = _plan_for(s)
    first = min(ses["date"] for ses in s.sessions(plan))
    assert first >= date.today().isoformat()


def test_knee_injury_keeps_quad_dominant_work_out_of_the_plan(scenario):
    """Only knee-friendly leg work (a chair squat, the bottom stair) with its pain-free
    depth note; no loaded squats, lunges or leg extensions."""
    from app.coach.safety import spares_knee

    s: Scenario = scenario("knee_injury")
    plan = _plan_for(s)
    offenders = sorted({
        p["display_name"]
        for ses in s.sessions(plan) for p in ses["prescriptions"]
        if "quadriceps" in s.exercise(p["exercise_id"]).primary_muscles
        and not (spares_knee(s.exercise(p["exercise_id"])) and "knee" in (p.get("notes") or ""))
    })
    assert not offenders, f"knee-loading exercises prescribed: {offenders}"


def test_returning_lifter_starts_with_a_ramp(scenario):
    s: Scenario = scenario("returning_after_layoff")
    plan = _plan_for(s)
    w1, w2 = s.weeks(plan)[:2]
    sets = [sum(p["sets"] for ses in w["sessions"] for p in ses["prescriptions"]) for w in (w1, w2)]
    assert sets[0] < sets[1], f"week 1 should be lighter than week 2 after a layoff: {sets}"


def test_main_lifts_get_starting_loads_from_measured_e1rm(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _plan_for(s)
    squats = [
        p for ses in s.sessions(plan) for p in ses["prescriptions"]
        if "squat" in p["display_name"].lower() and s.exercise(p["exercise_id"]).equipment == "barbell"
    ]
    assert squats, "expected a barbell squat for a barbell squatter"
    assert all(
        p["intensity_type"] == "percent_1rm" or (p["start_kg"] and "kg" in p["cue"])
        for p in squats
    ), [(p["intensity_type"], p["start_kg"], p["cue"]) for p in squats]
