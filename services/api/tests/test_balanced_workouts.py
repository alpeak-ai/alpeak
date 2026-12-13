"""A change keeps every movement a workout had (change.balanced_patterns.v1).

Pinned contract, with the `balanced_workouts` switch on:
- A change that leaves a workout still to do with two lifts for one main movement and none
  for another it had (a pulldown swapped for a second row) is refused, and the athlete's
  words say why without numbers.
- A swap within the movement passes; so does adding a second lift of a movement without
  taking one away (the athlete's call).
- Switch off: the old checks only.

Real catalog, planner and validator; no mocks.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.coach import adaptation, plan_fix, planner, safety
from app.data.exercise_db import get_catalog
from app.models import DiffOp, DiffOpType, MovementPattern, PlanDiff, UserModel

GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]
START = date(2026, 12, 14)


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


@pytest.fixture
def switch(monkeypatch):
    def set_to(mode: str) -> None:
        monkeypatch.setenv("FEATURE_BALANCED_WORKOUTS", mode)
    return set_to


def _session_with_both_pulls(catalog):
    plan = planner.generate_plan(UserModel(days_per_week=3, goals=["general_fitness"],
                                           equipment=GEAR), catalog, weeks=4,
                                 start=START - timedelta(days=1))
    for s in plan.all_sessions():
        kinds = {catalog.get(p.exercise_id).movement_pattern: p for p in s.prescriptions}
        if MovementPattern.vertical_pull in kinds and MovementPattern.horizontal_pull in kinds:
            return plan, s, kinds[MovementPattern.vertical_pull], kinds[MovementPattern.horizontal_pull]
    raise AssertionError("no workout with both pulls")


def _other_row(catalog, session, row_id: str) -> str:
    used = {p.exercise_id for p in session.prescriptions}
    return next(e.id for e in catalog.by_pattern(MovementPattern.horizontal_pull, GEAR)
                if e.id not in used and e.id != row_id and e.mechanic == "compound")


def test_a_pulldown_swapped_for_a_second_row_is_refused(catalog, switch):
    switch("on")
    plan, s, pulldown, row = _session_with_both_pulls(catalog)
    diff = PlanDiff(ops=[DiffOp(op=DiffOpType.swap_exercise, session_id=s.id,
                                prescription_id=pulldown.id,
                                new_exercise_id=_other_row(catalog, s, row.exercise_id))])
    result = adaptation.validate_and_apply(plan, diff, catalog)
    assert not result.applied
    gaps = [i for i in result.new_issues if i.kind == "pattern_gap"]
    assert gaps and gaps[0].days == (s.date,)
    words = plan_fix.why(result.new_issues)
    assert "two exercises for one movement" in words and not any(c.isdigit() for c in words)


def test_a_swap_within_the_movement_or_an_added_lift_passes(catalog, switch):
    switch("on")
    plan, s, pulldown, row = _session_with_both_pulls(catalog)
    other_pulldown = next(e.id for e in catalog.by_pattern(MovementPattern.vertical_pull, GEAR)
                          if e.id != pulldown.exercise_id)
    same = PlanDiff(ops=[DiffOp(op=DiffOpType.swap_exercise, session_id=s.id,
                                prescription_id=pulldown.id, new_exercise_id=other_pulldown)])
    assert not safety.pattern_gaps(plan, adaptation.apply_diff(plan, same, catalog), catalog)
    extra = row.model_copy(update={"id": "extra-row",
                                   "exercise_id": _other_row(catalog, s, row.exercise_id)})
    added = PlanDiff(ops=[DiffOp(op=DiffOpType.set_exercises, session_id=s.id,
                                 new_prescriptions=[*s.prescriptions, extra])])
    after = adaptation.apply_diff(plan, added, catalog)
    assert len(after.all_sessions()) == len(plan.all_sessions())
    assert not safety.pattern_gaps(plan, after, catalog)


def test_switch_off_keeps_the_old_checks(catalog, switch):
    switch("off")
    plan, s, pulldown, row = _session_with_both_pulls(catalog)
    diff = PlanDiff(ops=[DiffOp(op=DiffOpType.swap_exercise, session_id=s.id,
                                prescription_id=pulldown.id,
                                new_exercise_id=_other_row(catalog, s, row.exercise_id))])
    result = adaptation.validate_and_apply(plan, diff, catalog)
    assert not [i for i in result.new_issues or [] if i.kind == "pattern_gap"]
