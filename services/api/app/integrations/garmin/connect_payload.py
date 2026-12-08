"""Convert our Workout model into the JSON shape that Connect's
POST /workout-service/workout endpoint accepts.

Schema reverse-engineered from real `get_workout_by_id` responses on Garmin Connect.

Connect expects:
  - workoutName, sportType, workoutSegments[0].workoutSteps[]
  - Each "set group" wrapped in a RepeatGroupDTO with numberOfIterations
  - Inside the repeat: ExecutableStepDTO(s) for the working set + (optionally)
    a rest step (lap-button or fixed-time)
  - Between separate exercises: a top-level rest ExecutableStepDTO (2 min default)
  - For strength: category + exerciseName as UPPER_SNAKE_CASE enum strings

Rest semantics (a prescribed `rest_seconds` / `rest_after_seconds` always wins; the
defaults below only apply to workouts without one, e.g. a screenshot import):
  - Rest between sets: a timed rest step of `rest_seconds` inside the repeat group,
    skipped after the last set. Default: lap.button (advance when ready), 30 s per_side.
  - Superset pair / circuit (a run of exercises chained by `superset_with_next`): one
    repeat group of rounds. Inside a round, a timed rest step after each exercise but the
    last when its `rest_after_seconds` > 0 (default none: straight into the next one);
    then a timed rest step of the last exercise's `rest_seconds` between rounds, skipped
    after the last round. Default: none (interleaved A,B,A,B,A,B).
  - Timed work (`duration_seconds`): the exercise step ends on time, so the watch counts
    the interval down and moves on by itself.
  - Between exercises (or after a superset pair): a timed rest step of the exercise's
    `rest_after_seconds` (the pair's second exercise for a superset). Default 120 s.
    Never after the very last exercise; 0 means no rest step.
  - estimatedDurationInSecs: working sets (~4 s per rep, the hold time for timed sets)
    plus every rest step, plus the warm-up below.

Warm-up (warmup.general.v1, warmup.lighter_sets.v1), when the caller gives one:
  - The general warm-up: one timed warmup step first, its moves in the step's notes.
  - Lighter sets: warmup steps of the exercise itself (reps, and the weight when known)
    right before its working sets, each followed by its timed rest. Garmin files them as
    warm-up sets, which the pull already leaves out of the log.
"""
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .catalog import categories, exercises_in
from .fit_models import StrengthExercise, Workout

_SPORT_STRENGTH = {
    "sportTypeId": 5,
    "sportTypeKey": "strength_training",
    "displayOrder": 5,
}

_STEP_TYPE_WARMUP = {"stepTypeId": 1, "stepTypeKey": "warmup", "displayOrder": 1}
_STEP_TYPE_INTERVAL = {"stepTypeId": 3, "stepTypeKey": "interval", "displayOrder": 3}
_STEP_TYPE_REST = {"stepTypeId": 5, "stepTypeKey": "rest", "displayOrder": 5}
_STEP_TYPE_REPEAT = {"stepTypeId": 6, "stepTypeKey": "repeat", "displayOrder": 6}

_END_REPS = {
    "conditionTypeId": 10,
    "conditionTypeKey": "reps",
    "displayOrder": 10,
    "displayable": True,
}
_END_TIME = {
    "conditionTypeId": 2,
    "conditionTypeKey": "time",
    "displayOrder": 2,
    "displayable": True,
}
_END_LAP_BUTTON = {
    "conditionTypeId": 1,
    "conditionTypeKey": "lap.button",
    "displayOrder": 1,
    "displayable": True,
}
_END_ITERATIONS = {
    "conditionTypeId": 7,
    "conditionTypeKey": "iterations",
    "displayOrder": 7,
    "displayable": False,
}

_NO_TARGET = {
    "workoutTargetTypeId": 1,
    "workoutTargetTypeKey": "no.target",
    "displayOrder": 1,
}

_NULL_STROKE = {"strokeTypeId": 0, "strokeTypeKey": None, "displayOrder": 0}
_NULL_EQUIPMENT = {"equipmentTypeId": 0, "equipmentTypeKey": None, "displayOrder": 0}

_DEFAULT_REST_BETWEEN_EXERCISES = 120
_DEFAULT_REST_PER_SIDE = 30
#: Connect's limit on a step's notes.
_NOTES_MAX = 500


@dataclass(frozen=True)
class WarmUpStep:
    """The general warm-up, as one timed step: how long, and its moves in words."""
    seconds: int
    notes: str | None = None


@dataclass(frozen=True)
class LighterSet:
    """A lighter set before an exercise's working sets, and the rest after it."""
    reps: int
    kg: float | None = None
    rest_seconds: int = 0


def _midpoint_reps(ex: StrengthExercise) -> int | None:
    if ex.reps is not None:
        return ex.reps
    if ex.reps_low is not None and ex.reps_high is not None:
        return (ex.reps_low + ex.reps_high + 1) // 2
    return None


def _executable_template(step_order: int, step_type: dict, child_step_id: int | None) -> dict[str, Any]:
    """Boilerplate fields Connect expects on every ExecutableStepDTO."""
    return {
        "type": "ExecutableStepDTO",
        "stepOrder": step_order,
        "stepType": step_type,
        "childStepId": child_step_id,
        "description": None,
        "preferredEndConditionUnit": None,
        "endConditionCompare": None,
        "targetType": _NO_TARGET,
        "targetValueOne": None,
        "targetValueTwo": None,
        "targetValueUnit": None,
        "zoneNumber": None,
        "secondaryTargetType": None,
        "secondaryTargetValueOne": None,
        "secondaryTargetValueTwo": None,
        "secondaryTargetValueUnit": None,
        "secondaryZoneNumber": None,
        "endConditionZone": None,
        "strokeType": _NULL_STROKE,
        "equipmentType": _NULL_EQUIPMENT,
        "category": None,
        "exerciseName": None,
        "workoutProvider": None,
        "providerExerciseSourceId": None,
        "weightValue": None,
        "weightUnit": None,
    }


def _weight(step: dict[str, Any], kg: float | None) -> None:
    if kg is not None:
        step["weightValue"] = float(kg)
        step["weightUnit"] = {"unitId": 8, "unitKey": "kilogram", "factor": 1000.0}


def _warm_up_step(warm: WarmUpStep, ctr: "_Counter") -> dict[str, Any]:
    step = _executable_template(ctr.next_order(), _STEP_TYPE_WARMUP, None)
    step["endCondition"] = _END_TIME
    step["endConditionValue"] = float(warm.seconds)
    if warm.notes:
        step["description"] = warm.notes[:_NOTES_MAX]
    return step


def _lighter_steps(ex: StrengthExercise, sets: Sequence[LighterSet],
                   ctr: "_Counter") -> list[dict[str, Any]]:
    """Each lighter set as a warmup step of the exercise, then its timed rest."""
    out: list[dict[str, Any]] = []
    for s in sets:
        step = _executable_template(ctr.next_order(), _STEP_TYPE_WARMUP, None)
        step["endCondition"] = _END_REPS
        step["endConditionValue"] = float(s.reps)
        step["category"] = ex.category.upper()
        if ex.exercise_name is not None:
            step["exerciseName"] = ex.exercise_name.upper()
        _weight(step, s.kg)
        out.append(step)
        if s.rest_seconds > 0:
            out.append(_rest_step(ctr.next_order(), seconds=s.rest_seconds, child_step_id=None))
    return out


def _exercise_step(ex: StrengthExercise, step_order: int, child_step_id: int | None) -> dict[str, Any]:
    step = _executable_template(step_order, _STEP_TYPE_INTERVAL, child_step_id)
    reps = _midpoint_reps(ex)
    if ex.duration_seconds is not None:
        # One timed step covers both sides of a one-sided hold (the watch can't split it).
        step["endCondition"] = _END_TIME
        step["endConditionValue"] = float(ex.duration_seconds * (2 if ex.per_side else 1))
    elif reps is not None:
        step["endCondition"] = _END_REPS
        step["endConditionValue"] = float(reps)
    else:
        step["endCondition"] = _END_LAP_BUTTON
        step["endConditionValue"] = 10.0
    step["category"] = ex.category.upper()
    if ex.exercise_name is not None:
        step["exerciseName"] = ex.exercise_name.upper()
    _weight(step, ex.weight_kg)
    description = ex.notes
    if ex.duration_seconds is not None and ex.per_side:
        side = f"{ex.duration_seconds}s per side"
        description = f"{side}. {description}" if description else side
    if description:
        step["description"] = description
    return step


def _rest_step(
    step_order: int,
    *,
    seconds: int | None,
    child_step_id: int | None,
) -> dict[str, Any]:
    """Rest step. seconds=None → lap.button rest."""
    step = _executable_template(step_order, _STEP_TYPE_REST, child_step_id)
    if seconds is None:
        step["endCondition"] = _END_LAP_BUTTON
        step["endConditionValue"] = 10.0
    else:
        step["endCondition"] = _END_TIME
        step["endConditionValue"] = float(seconds)
    return step


def _repeat_group(
    step_order: int,
    iterations: int,
    children: list[dict[str, Any]],
    child_step_id: int,
    *,
    skip_last_rest: bool,
) -> dict[str, Any]:
    return {
        "type": "RepeatGroupDTO",
        "stepOrder": step_order,
        "stepType": _STEP_TYPE_REPEAT,
        "childStepId": child_step_id,
        "numberOfIterations": iterations,
        "workoutSteps": children,
        "endConditionValue": float(iterations),
        "preferredEndConditionUnit": None,
        "endConditionCompare": None,
        "endCondition": _END_ITERATIONS,
        "skipLastRestStep": skip_last_rest,
        "smartRepeat": False,
    }


def _validate(workout: Workout) -> None:
    cats = categories()
    for ex in workout.exercises:
        if ex.category not in cats:
            raise ValueError(f"Unknown Garmin category: {ex.category!r}")
        if ex.exercise_name is None:
            continue  # category-only step is valid
        allowed = exercises_in(ex.category)
        if allowed and ex.exercise_name not in allowed:
            raise ValueError(
                f"Unknown exercise_name {ex.exercise_name!r} in category {ex.category!r}"
            )


class _Counter:
    """Shared mutable counters threaded through emit_* helpers."""

    def __init__(self) -> None:
        self.step_order = 1
        self.child_id = 1

    def next_order(self) -> int:
        v = self.step_order
        self.step_order += 1
        return v

    def next_child(self) -> int:
        v = self.child_id
        self.child_id += 1
        return v


def _emit_solo(ex: StrengthExercise, ctr: _Counter) -> dict[str, Any]:
    """Build a Repeat-N-sets group for a single exercise.

    - per_side → 30s fixed rest between sets
    - else → lap.button rest between sets
    skipLastRestStep=True so the in-set rest doesn't fire after the final set; the
    inter-exercise 2 min rest (added by the caller) handles the gap to whatever's next.
    """
    cid = ctr.next_child()
    wrapper_order = ctr.next_order()
    ex_step = _exercise_step(ex, ctr.next_order(), cid)
    rest_seconds: int | None = ex.rest_seconds
    if rest_seconds is None:
        rest_seconds = _DEFAULT_REST_PER_SIDE if ex.per_side else None
    rest_step = _rest_step(ctr.next_order(), seconds=rest_seconds, child_step_id=cid)
    return _repeat_group(
        wrapper_order,
        iterations=ex.sets,
        children=[ex_step, rest_step],
        child_step_id=cid,
        skip_last_rest=True,
    )


def _emit_circuit(group: list[StrengthExercise], ctr: _Counter) -> dict[str, Any]:
    """Build a Repeat-N-rounds group for a superset pair or circuit: each exercise in
    order with its in-round pause (`rest_after_seconds`, when > 0) after every exercise
    but the last, then the round rest (last exercise's `rest_seconds`) as a timed step,
    skipped after the last round.

    Iterations = the most sets of any exercise in the group; every exercise is done each
    round (matched sets are the norm for supersets and circuits).
    """
    cid = ctr.next_child()
    wrapper_order = ctr.next_order()
    children: list[dict[str, Any]] = []
    for ex in group[:-1]:
        children.append(_exercise_step(ex, ctr.next_order(), cid))
        if ex.rest_after_seconds:
            children.append(
                _rest_step(ctr.next_order(), seconds=ex.rest_after_seconds, child_step_id=cid)
            )
    last = group[-1]
    children.append(_exercise_step(last, ctr.next_order(), cid))
    round_rest = last.rest_seconds if last.rest_seconds is not None else group[0].rest_seconds
    if round_rest:
        children.append(_rest_step(ctr.next_order(), seconds=round_rest, child_step_id=cid))
    rounds = max(ex.sets for ex in group)
    return _repeat_group(
        wrapper_order,
        iterations=rounds,
        children=children,
        child_step_id=cid,
        skip_last_rest=True,
    )


def _emit_inter_exercise_rest(seconds: int, ctr: _Counter) -> dict[str, Any]:
    return _rest_step(ctr.next_order(), seconds=seconds, child_step_id=None)


def _set_seconds(ex: StrengthExercise) -> int:
    if ex.duration_seconds is not None:
        work = ex.duration_seconds
    else:
        work = 4 * (_midpoint_reps(ex) or 10)
    return work * (2 if ex.per_side else 1)


def _estimate_seconds(steps: list[dict[str, Any]], workout: Workout,
                      warm_up: WarmUpStep | None = None,
                      lighter: dict[int, Sequence[LighterSet]] | None = None) -> int:
    """Sum the timed rest steps plus the working sets, the warm-up and the lighter sets.
    Inside a repeat group a rest step runs every round, except the group's final rest
    step, which is skipped after the last round."""
    work = warm_up.seconds if warm_up is not None else 0
    work += sum(4 * s.reps for sets in (lighter or {}).values() for s in sets)
    for ex in workout.exercises:
        work += ex.sets * _set_seconds(ex)
    rest = 0
    for step in steps:
        if step["type"] == "RepeatGroupDTO":
            n = step["numberOfIterations"]
            children = step["workoutSteps"]
            for k, child in enumerate(children):
                if child["stepType"] is _STEP_TYPE_REST and child["endCondition"] is _END_TIME:
                    times = n - 1 if k == len(children) - 1 else n
                    rest += int(child["endConditionValue"]) * times
        elif step["stepType"] is _STEP_TYPE_REST and step["endCondition"] is _END_TIME:
            rest += int(step["endConditionValue"])
    return work + rest


def to_connect_payload(workout: Workout, *, warm_up: WarmUpStep | None = None,
                       lighter: dict[int, Sequence[LighterSet]] | None = None) -> dict[str, Any]:
    """`warm_up`: the general warm-up, first. `lighter`: lighter sets by exercise index,
    before that exercise's working sets (before the whole group for a superset or circuit)."""
    _validate(workout)

    ctr = _Counter()
    steps: list[dict[str, Any]] = []
    if warm_up is not None and warm_up.seconds <= 0:
        warm_up = None
    if warm_up is not None:
        steps.append(_warm_up_step(warm_up, ctr))
    lighter = lighter or {}
    exercises = workout.exercises
    i = 0
    while i < len(exercises):
        ex = exercises[i]
        if ex.superset_with_next and i + 1 < len(exercises):
            group = [ex]
            while group[-1].superset_with_next and i + len(group) < len(exercises):
                group.append(exercises[i + len(group)])
            last = group[-1]
            for k, member in enumerate(group):
                steps += _lighter_steps(member, lighter.get(i + k, ()), ctr)
            steps.append(_emit_circuit(group, ctr))
            i += len(group)
        else:
            last = ex
            steps += _lighter_steps(ex, lighter.get(i, ()), ctr)
            steps.append(_emit_solo(ex, ctr))
            i += 1

        if i < len(exercises):
            after = last.rest_after_seconds
            if after is None:
                after = _DEFAULT_REST_BETWEEN_EXERCISES
            if after > 0:
                steps.append(_emit_inter_exercise_rest(after, ctr))

    estimate = _estimate_seconds(steps, workout, warm_up, lighter)

    return {
        "workoutName": workout.name,
        "description": None,
        "sportType": _SPORT_STRENGTH,
        "subSportType": None,
        "estimatedDurationInSecs": estimate,
        "estimatedDistanceInMeters": 0.0,
        "workoutSegments": [
            {
                "segmentOrder": 1,
                "sportType": _SPORT_STRENGTH,
                "poolLengthUnit": None,
                "poolLength": None,
                "avgTrainingSpeed": None,
                "estimatedDurationInSecs": estimate,
                "estimatedDistanceInMeters": None,
                "estimatedDistanceUnit": None,
                "estimateType": None,
                "description": None,
                "workoutSteps": steps,
            }
        ],
    }
