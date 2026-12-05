"""Moving a workout of the lead-in week keeps it in the plan.

Live 2026-12-04 (a Friday): a first plan built that day had one lead-in workout, on
Saturday. "Move tomorrow's workout to today" got a card, Apply was tapped, the change was
reported done, and the workout was gone: the lead-in week holding only that workout was
dropped when it left, and the workout went back into the dropped week. Moves now keep
every week until all moving workouts have landed, and `validate_and_apply` refuses any
change that would lose a workout, so a lost workout can never be reported as moved.
Fixed dates: the app takes `today` as a parameter.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.coach import adaptation, plan_service
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import Plan, PlanDiff, UserModel
from app.models.diff import DiffOp, DiffOpType

FRIDAY = date(2026, 12, 4)
NEXT_MONDAY = date(2026, 12, 7)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _first_plan(catalog) -> Plan:
    user = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=GEAR)
    return plan_service.create_plan(InMemoryRepository(), catalog, user,
                                    start=NEXT_MONDAY, from_day=FRIDAY)


def _move(plan: Plan, session_id: str, day: date) -> PlanDiff:
    return PlanDiff(ops=[DiffOp(op=DiffOpType.move_session, session_id=session_id,
                                new_date=day, rationale="move")])


def _lead_in(plan: Plan):
    weeks = [w for w in plan.blocks[0].weeks if w.index <= 0]
    assert len(weeks) == 1 and len(weeks[0].sessions) == 1, "the plan needs a one-workout lead-in"
    return weeks[0].sessions[0]


def test_moving_the_only_lead_in_workout_keeps_it(catalog):
    plan = _first_plan(catalog)
    lead_in = _lead_in(plan)
    target = lead_in.date + timedelta(days=1)  # Friday to Saturday, before the first full week
    assert target < NEXT_MONDAY
    count = len(plan.all_sessions())

    result = adaptation.validate_and_apply(plan, _move(plan, lead_in.id, target), catalog)

    assert result.applied
    moved = [s for s in result.plan.all_sessions() if s.id == lead_in.id]
    assert [s.date for s in moved] == [target]
    assert len(result.plan.all_sessions()) == count
    assert any(w.index <= 0 and w.sessions for w in result.plan.blocks[0].weeks)


def test_lead_in_workout_moved_into_week_one_leaves_no_empty_week(catalog):
    plan = _first_plan(catalog)
    lead_in = _lead_in(plan)
    week_one = {s.date for s in plan.all_sessions() if s.date >= NEXT_MONDAY
                and s.date < NEXT_MONDAY + timedelta(days=7)}
    free = next(NEXT_MONDAY + timedelta(days=k) for k in range(7)
                if NEXT_MONDAY + timedelta(days=k) not in week_one)

    result = adaptation.apply_diff(plan, _move(plan, lead_in.id, free), catalog)

    assert {s.id for s in result.all_sessions()} == {s.id for s in plan.all_sessions()}
    assert all(w.sessions for w in result.blocks[0].weeks)


def test_lost_sessions_names_every_dropped_workout(catalog):
    """The general guard `validate_and_apply` runs on every change: any workout of the
    plan missing after a change is named, so that change is refused, never reported done."""
    plan = _first_plan(catalog)
    after = plan.model_copy(deep=True)
    dropped = after.blocks[0].weeks[-1].sessions.pop()

    assert adaptation.lost_sessions(plan, after) == [dropped.id]
    assert adaptation.lost_sessions(plan, plan.model_copy(deep=True)) == []
