"""A workout done before its week: the ones after it move up, so no week is left short.

Thib (2026-12-05): his programme started on a Monday; on the Saturday before he did the
first week's Tuesday workout instead, and next week was left with two workouts. The coach
keeps the rhythm instead: each later workout takes the training day before its own, every
week keeps its count, and the programme ends a training day earlier. Never closer together
than the plan's own days allow (48 h for the same muscles), and only for a workout pulled
out of its week. Fixed dates: the app takes `today` as a parameter.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from itertools import pairwise

import pytest

from app.coach import ad_hoc, adaptation, plan_service, safety, session_move
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import Plan, UserModel

MONDAY = date(2026, 12, 7)
SATURDAY_BEFORE = MONDAY - timedelta(days=2)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _plan(catalog, days: int) -> Plan:
    user = UserModel(days_per_week=days, goals=["hypertrophy"], equipment=GEAR,
                     experience_level="intermediate")
    return plan_service.create_plan(InMemoryRepository(), catalog, user, start=MONDAY, weeks=4)


def _apply(plan, move, catalog, today: date) -> Plan:
    result = adaptation.validate_and_apply(plan, move.diff, catalog, today=today)
    assert result.applied, result.new_issues
    return result.plan


def _per_week(plan: Plan) -> Counter:
    return Counter(ad_hoc.monday(s.date) for s in plan.all_sessions())


def _order(plan: Plan) -> list[str]:
    return [s.id for s in sorted(plan.all_sessions(), key=lambda s: s.date)]


@pytest.mark.parametrize("days", [2, 3, 4])
def test_first_workout_done_the_saturday_before_leaves_no_week_short(catalog, days):
    plan = _plan(catalog, days)
    first = min(plan.all_sessions(), key=lambda s: s.date)
    weeks = _per_week(plan)

    move = session_move.plan_move(plan, first.id, SATURDAY_BEFORE, catalog,
                                  today=SATURDAY_BEFORE)
    after = _apply(plan, move, catalog, SATURDAY_BEFORE)

    got = _per_week(after)
    # Every week of the programme keeps its workouts but the last, which ends a day early.
    last = max(weeks)
    assert got[ad_hoc.monday(SATURDAY_BEFORE)] == 1
    assert all(got[m] == n for m, n in weeks.items() if m != last)
    assert got[last] == weeks[last] - 1
    # Same workouts, same order, on the plan's own training days.
    assert _order(after) == _order(plan)
    days_used = {s.date.weekday() for s in plan.all_sessions()}
    assert {s.date.weekday() for s in after.all_sessions()
            if s.date >= MONDAY} <= days_used
    # Weekly sets still count in the week each workout was programmed for.
    def sets(p: Plan) -> dict:
        return {w: m for w, m in safety.weekly_volume(p, catalog).items() if m}

    assert sets(after) == sets(plan)
    assert move.note == "Your next workouts move up so every week stays full."


def test_the_rhythm_never_gets_tighter_than_the_plan_s_own_days(catalog):
    plan = _plan(catalog, 3)
    gaps = [(b - a).days for a, b in pairwise(sorted(s.date for s in plan.all_sessions()))]
    first = min(plan.all_sessions(), key=lambda s: s.date)

    move = session_move.plan_move(plan, first.id, SATURDAY_BEFORE, catalog,
                                  today=SATURDAY_BEFORE)
    after = _apply(plan, move, catalog, SATURDAY_BEFORE)

    new_gaps = [(b - a).days for a, b in pairwise(sorted(s.date for s in after.all_sessions()))]
    assert min(new_gaps) >= min(gaps)


def test_sunday_doing_monday_s_keeps_the_rest_where_it_is(catalog):
    """Mon/Wed/Fri: Wednesday's can't move up to the Monday after a Sunday workout (two days
    in a row), so nothing else moves."""
    plan = _plan(catalog, 3)
    sunday = MONDAY + timedelta(days=6)
    monday_s = min((s for s in plan.all_sessions() if s.date > sunday), key=lambda s: s.date)

    move = session_move.plan_move(plan, monday_s.id, sunday, catalog, today=sunday)

    assert [op.session_id for op in move.diff.ops] == [monday_s.id]
    assert move.note == ""


def test_a_workout_brought_forward_within_its_week_moves_nothing_else(catalog):
    plan = _plan(catalog, 2)  # Monday and Thursday
    wednesday = MONDAY + timedelta(days=2)
    thursday_s = next(s for s in plan.all_sessions() if s.date == MONDAY + timedelta(days=3))

    move = session_move.plan_move(plan, thursday_s.id, wednesday, catalog, today=wednesday)

    assert [op.session_id for op in move.diff.ops] == [thursday_s.id]
    assert move.note == ""
