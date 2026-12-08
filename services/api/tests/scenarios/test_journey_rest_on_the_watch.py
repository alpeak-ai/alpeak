"""Journey 5 — "My plan tells me how long to rest, and my watch times it" (DESIGN.md §9, §10).

The first block is prescribed down to the rest between sets and between exercises, chosen
by lift type, intensity and goal. Sending a session to Garmin turns those rests into timed
rest steps on the watch, and importing the finished workout brings back the rest the
athlete actually took.
"""

from __future__ import annotations

import itertools
from datetime import date

import pytest

from .harness import Scenario
from .personas import PERSONAS


def _plan_for(s: Scenario) -> dict:
    s.connect_garmin()
    s.declare_intake()
    return s.build_plan()


def _pairs(session: dict) -> list[tuple[dict, dict]]:
    ps = session["prescriptions"]
    return [
        (a, b) for a, b in itertools.pairwise(ps)
        if a["superset_group"] and a["superset_group"] == b["superset_group"]
    ]


@pytest.mark.parametrize("name", list(PERSONAS))
def test_every_set_and_every_exercise_change_has_a_rest(scenario, name):
    s: Scenario = scenario(name)
    plan = _plan_for(s)
    for session in s.sessions(plan):
        ps = session["prescriptions"]
        for p in ps:
            assert 30 <= p["rest_seconds"] <= 300, (session["date"], p)
            assert p["rest_seconds"] % 15 == 0, p
        assert ps[-1]["rest_after_seconds"] is None, "no rest after the last exercise"
        for p in ps[:-1]:
            assert p["rest_after_seconds"] is not None, (session["date"], p)


@pytest.mark.parametrize("name", list(PERSONAS))
def test_heavy_lifts_rest_longer_than_accessories(scenario, name):
    s: Scenario = scenario(name)
    plan = _plan_for(s)
    for session in s.sessions(plan):
        # Straight sets only: the exercises of a superset share one rest after each round
        # (a fat-loss plan pairs every lift, time.paired_sets.v1).
        opens_alone = not session["prescriptions"][0]["superset_group"]
        ps = [p for p in session["prescriptions"] if not p["superset_group"]]
        kind = {p["id"]: s.exercise(p["exercise_id"]).mechanic for p in ps}
        compound = [p["rest_seconds"] for p in ps if kind[p["id"]] == "compound"]
        if not compound:
            continue
        for p in ps:
            if kind[p["id"]] == "isolation":
                assert p["rest_seconds"] < max(compound), (session["date"], p)
        # the session opens with its longest rest when it opens with a compound
        if opens_alone and kind[ps[0]["id"]] == "compound":
            assert ps[0]["rest_seconds"] == max(compound), session["date"]


@pytest.mark.parametrize("name", list(PERSONAS))
def test_supersets_go_straight_into_the_second_exercise(scenario, name):
    s: Scenario = scenario(name)
    plan = _plan_for(s)
    pairs = [pair for session in s.sessions(plan) for pair in _pairs(session)]
    assert pairs, "the planner supersets the trailing accessories"
    for a, b in pairs:
        assert a["rest_after_seconds"] == 0, a
        assert a["rest_seconds"] == b["rest_seconds"], (a, b)


@pytest.mark.parametrize("name", list(PERSONAS))
def test_sessions_fit_the_declared_session_length(scenario, name):
    s: Scenario = scenario(name)
    plan = _plan_for(s)
    budget = s.persona.intake.session_minutes
    for week in s.weeks(plan):
        # A deload week cuts a set from every exercise, so a short workout gets shorter.
        floor = 10 if week["is_deload"] else 15
        for session in week["sessions"]:
            assert floor <= session["estimated_minutes"] <= budget, (
                session["date"], session["estimated_minutes"], budget
            )


def test_strength_goal_rests_longer_than_general_fitness(scenario):
    def main_rest(name: str) -> int:
        s: Scenario = scenario(name)
        plan = _plan_for(s)
        return max(s.sessions(plan)[0]["prescriptions"][0]["rest_seconds"], 0)

    strength = main_rest("steady_intermediate")  # "get stronger"
    fitness = main_rest("home_dumbbell_beginner")  # "general fitness"
    assert strength >= 150
    assert fitness < strength


# --------------------------------------------------------------------------- Garmin


def _rest_steps(steps: list[dict]) -> list[dict]:
    return [x for x in steps if x["stepType"]["stepTypeKey"] == "rest"]


@pytest.mark.parametrize("name", list(PERSONAS))
def test_garmin_workout_times_every_prescribed_rest(scenario, name):
    s: Scenario = scenario(name)
    plan = _plan_for(s)
    session = s.sessions(plan)[0]
    workout = s.garmin_preview(plan["id"], session)
    steps = workout["workoutSegments"][0]["workoutSteps"]
    ps = session["prescriptions"]

    groups = [x for x in steps if x["type"] == "RepeatGroupDTO"]
    # The warm-up and the lighter sets (warm-up steps, each with its rest) come before
    # their exercise (tests/test_garmin_warm_up.py); the rests between exercises are the rest.
    warm = {i for i, x in enumerate(steps) if x["stepType"]["stepTypeKey"] == "warmup"}
    between = [x for i, x in enumerate(steps) if x["type"] != "RepeatGroupDTO"
               and i not in warm and i - 1 not in warm]
    pairs = {id(a) for a, _ in _pairs(session)}
    # one repeat group per exercise, one per superset pair
    assert len(groups) == len(ps) - len(pairs)

    i = 0
    expected_between: list[int] = []
    for g in groups:
        p = ps[i]
        superset = id(p) in pairs
        last = ps[i + 1] if superset else p
        (rest,) = _rest_steps(g["workoutSteps"])
        assert rest["endCondition"]["conditionTypeKey"] == "time", rest
        assert rest["endConditionValue"] == last["rest_seconds"], (p["display_name"], rest)
        assert g["skipLastRestStep"] is True
        assert g["numberOfIterations"] == max(p["sets"], last["sets"])
        work = [x for x in g["workoutSteps"] if x["stepType"]["stepTypeKey"] != "rest"]
        assert len(work) == (2 if superset else 1)
        if last["rest_after_seconds"]:
            expected_between.append(last["rest_after_seconds"])
        i += 2 if superset else 1

    assert [x["endConditionValue"] for x in between] == expected_between
    assert all(x["endCondition"]["conditionTypeKey"] == "time" for x in between)
    assert steps[-1]["type"] == "RepeatGroupDTO", "no rest step after the last exercise"
    # The watch gets the whole workout, warm-up included.
    assert workout["estimatedDurationInSecs"] == pytest.approx(
        session["estimated_minutes"] * 60, abs=60
    )


def test_import_brings_back_the_rest_actually_taken(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _plan_for(s)
    session = s.sessions(plan)[0]
    workout = s.garmin_preview(plan["id"], session)

    s.train_on_watch(session, workout, rest_scale=1.25)  # rested a bit long every time
    day = date.fromisoformat(session["date"])
    report = s.import_from_garmin(plan["id"], day, day)
    assert report["matched_sessions"] == 1, report
    assert report["actuals_written"] > 0, report

    done = next(x for x in s.sessions(s.plan(plan["id"])) if x["id"] == session["id"])
    assert done["status"] == "done"
    main = done["prescriptions"][0]
    rests = [a["rest_seconds"] for a in main["actuals"]]
    assert len(rests) == main["sets"], main["actuals"]
    # between sets: 1.25 × the prescribed rest; after the last set: the transition rest
    assert rests[:-1] == [round(main["rest_seconds"] * 1.25)] * (main["sets"] - 1)
    assert rests[-1] == round(main["rest_after_seconds"] * 1.25)
    assert all(a["source"] == "garmin" for a in main["actuals"])
