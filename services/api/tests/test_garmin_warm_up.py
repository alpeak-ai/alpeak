"""The watch workout starts with the warm-up (warmup.general.v1) and does the lighter sets
(warmup.lighter_sets.v1) right before their exercise, as Garmin warm-up steps."""

from __future__ import annotations

from datetime import date

from app.coach.planner import generate_plan
from app.config import get_settings
from app.data.exercise_db import get_catalog
from app.integrations.garmin.adapter import GarminAdapter
from app.integrations.garmin.connect_payload import LighterSet, WarmUpStep, to_connect_payload
from app.integrations.garmin.fit_models import StrengthExercise, Workout
from app.models import UserModel
from app.models.plan import WarmUpStyle

CATALOG = get_catalog()


def _ex(**kw) -> StrengthExercise:
    kw.setdefault("sets", 3)
    kw.setdefault("reps", 5)
    kw.setdefault("rest_seconds", 120)
    return StrengthExercise(display_name="Squat", category="squat",
                            exercise_name="barbell_back_squat", **kw)


def _steps(payload) -> list[dict]:
    return payload["workoutSegments"][0]["workoutSteps"]


def test_warm_up_first_then_lighter_sets_before_their_exercise():
    workout = Workout(name="t", exercises=[_ex(rest_after_seconds=120), _ex(sets=2)])
    plain = to_connect_payload(workout)
    payload = to_connect_payload(
        workout, warm_up=WarmUpStep(seconds=300, notes="Bike 3 min · Cat-cow 1 min"),
        lighter={0: [LighterSet(reps=8, kg=40, rest_seconds=60),
                     LighterSet(reps=3, kg=60, rest_seconds=120)]})
    steps = _steps(payload)
    warm, l1, r1, l2, r2, group = steps[:6]
    assert warm["stepType"]["stepTypeKey"] == "warmup"
    assert warm["endCondition"]["conditionTypeKey"] == "time" and warm["endConditionValue"] == 300
    assert warm["description"].startswith("Bike")
    assert [s["stepType"]["stepTypeKey"] for s in (l1, l2)] == ["warmup", "warmup"]
    assert l1["exerciseName"] == "BARBELL_BACK_SQUAT" and l1["endConditionValue"] == 8
    assert l1["weightValue"] == 40 and l2["weightValue"] == 60
    assert [r1["endConditionValue"], r2["endConditionValue"]] == [60, 120]
    assert group["type"] == "RepeatGroupDTO"
    # The second exercise has none: the rest between exercises leads straight into it.
    assert [s["type"] for s in steps[6:]] == ["ExecutableStepDTO", "RepeatGroupDTO"]
    orders = [s["stepOrder"] for s in steps]
    assert orders == sorted(orders) and len(set(orders)) == len(orders)
    extra = payload["estimatedDurationInSecs"] - plain["estimatedDurationInSecs"]
    assert extra == 300 + 4 * (8 + 3) + 60 + 120


def test_lighter_sets_of_a_superset_come_before_the_pair():
    workout = Workout(name="t", exercises=[_ex(superset_with_next=True), _ex()])
    steps = _steps(to_connect_payload(workout, lighter={1: [LighterSet(reps=5)]}))
    assert steps[0]["stepType"]["stepTypeKey"] == "warmup" and "weightValue" in steps[0]
    assert steps[0]["weightValue"] is None
    assert steps[1]["type"] == "RepeatGroupDTO"


def test_a_planned_workout_goes_to_the_watch_with_its_warm_up():
    user = UserModel(goals=["strength"], days_per_week=3,
                     equipment=["barbell", "dumbbell", "cable", "machine", "body only"])
    plan = generate_plan(user, CATALOG, weeks=4, start=date(2026, 1, 5))
    s = next(x for x in plan.all_sessions() if x.warm_up is not None and x.lighter_sets)
    adapter = GarminAdapter(get_settings(), CATALOG)
    res = adapter.push_session(s, dry_run=True, user_id=plan.user_id)
    assert res.status == "dry_run", res.detail
    steps = _steps(res.payload)
    assert steps[0]["stepType"]["stepTypeKey"] == "warmup"
    assert steps[0]["endConditionValue"] == s.warm_up_seconds - sum(
        4 * ls.reps + ls.rest_seconds for sets in s.lighter_sets.values() for ls in sets)
    lighter = [x for x in steps[1:] if x["stepType"]["stepTypeKey"] == "warmup"]
    assert len(lighter) == sum(len(v) for v in s.lighter_sets.values())
    # Skipped warm-up: the watch workout is the work alone.
    s.warm_up_style = WarmUpStyle(skip=True)
    res = adapter.push_session(s, dry_run=True, user_id=plan.user_id)
    assert all(x["stepType"]["stepTypeKey"] != "warmup" for x in _steps(res.payload))


def test_the_pull_leaves_out_lighter_sets_and_the_rest_after_them():
    from app.integrations.garmin.sets import parse_exercise_sets

    sq = {"category": "SQUAT", "name": "BARBELL_BACK_SQUAT"}
    sets = parse_exercise_sets([
        {"setType": "ACTIVE", "repetitionCount": 10, "weight": 20000, "exercises": [sq]},
        {"setType": "REST", "duration": 120},
        {"setType": "WARMUP", "repetitionCount": 5, "weight": 40000, "exercises": [sq]},
        {"setType": "REST", "duration": 90},
        {"setType": "ACTIVE", "repetitionCount": 5, "weight": 80000, "exercises": [sq]},
    ])
    assert [(s.reps, s.weight_kg) for s in sets] == [(10, 20), (5, 80)]
    assert sets[0].rest_seconds == 120, "the rest after a lighter set isn't a transition rest"
