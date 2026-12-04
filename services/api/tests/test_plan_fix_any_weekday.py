"""A refused "move today's workout to tomorrow" gets a working card on every weekday.

Tomorrow would train the same muscles as the workout the day after, so the plan checks
refuse the move as asked and `plan_fix.find` looks for room. On a Friday that day after is
Sunday, the week's last day: no other day of its week is free from today on, so the fix
used to find nothing and the athlete got "pick another day" (CI went red every Friday).
A workout on a week's last day may now go one day on, to the next week's free Monday,
when nothing inside the week works. Fixed dates, so every weekday is checked every day.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.coach import ad_hoc, adaptation, plan_fix, plan_service
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import PlanDiff, SessionStatus, UserModel
from app.models.diff import DiffOp, DiffOpType

MONDAY = date(2026, 11, 2)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _today_then_day_after(catalog, today: date):
    """A plan with a workout today, nothing tomorrow, and the next workout the day after."""
    user = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=GEAR,
                     experience_level="intermediate")
    plan = plan_service.create_plan(InMemoryRepository(), catalog, user, start=MONDAY)
    days = [today + timedelta(days=k) for k in range(3)]
    upcoming = sorted((s for s in plan.all_sessions()
                       if s.status == SessionStatus.planned and s.date >= today),
                      key=lambda s: s.date)
    first, second = upcoming[0], upcoming[1]
    for s in [*[x for x in plan.all_sessions() if x.date in days], first, second]:
        ad_hoc.remove_session(plan, s.id)
    first.date, second.date = days[0], days[2]
    ad_hoc.place_session(plan, first)
    ad_hoc.place_session(plan, second)
    return plan, first, second


@pytest.mark.parametrize("weekday", range(7), ids=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])
def test_moving_today_to_tomorrow_finds_room_on_every_weekday(catalog, weekday):
    today = MONDAY + timedelta(days=7 + weekday)  # the plan's second week
    plan, first, second = _today_then_day_after(catalog, today)
    tomorrow = today + timedelta(days=1)
    diff = PlanDiff(ops=[DiffOp(op=DiffOpType.move_session, session_id=first.id,
                                new_date=tomorrow, rationale="move")])
    refused = adaptation.validate_and_apply(plan, diff, catalog)
    assert not refused.applied  # the move alone trains the same muscles two days in a row

    fix = plan_fix.find(plan, diff, refused, catalog, today=today)

    assert fix is not None and fix.kind == "moved_others", fix
    moved = {op.session_id: op.new_date for op in fix.diff.ops}
    assert moved[first.id] == tomorrow  # the athlete's day is kept
    assert all(d >= today for d in moved.values())
    if weekday == 4:  # Friday: Sunday's workout goes to Monday, the only room there is
        assert moved[second.id] == second.date + timedelta(days=1)


def test_a_workout_only_leaves_its_week_when_nothing_inside_it_works(catalog):
    """Wednesday: the day-after workout (Friday) has room in its own week, so it stays in it."""
    today = MONDAY + timedelta(days=9)
    plan, first, _second = _today_then_day_after(catalog, today)
    diff = PlanDiff(ops=[DiffOp(op=DiffOpType.move_session, session_id=first.id,
                                new_date=today + timedelta(days=1), rationale="move")])
    refused = adaptation.validate_and_apply(plan, diff, catalog)
    fix = plan_fix.find(plan, diff, refused, catalog, today=today)
    assert fix is not None
    sunday = ad_hoc.monday(today) + timedelta(days=6)
    assert all(op.new_date <= sunday for op in fix.diff.ops)
