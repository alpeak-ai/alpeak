"""A workout moved from the app goes to the day the athlete picked, or tells them why not.

"Do it today" on any planned workout, and "Move to another day", go through
`session_move.plan_move`: the workout lands on the day picked, a planned workout already
there trades days with it, other workouts move when the plan checks need it (and the
athlete reads which), and nothing is ever lost or reported moved without being moved.
Fixed dates: the app takes `today` as a parameter.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest

from app.coach import adaptation, plan_service, safety, session_move
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import Plan, SessionStatus, UserModel

MONDAY = date(2026, 11, 2)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _plan(catalog, days: int = 3) -> Plan:
    user = UserModel(days_per_week=days, goals=["hypertrophy"], equipment=GEAR,
                     experience_level="intermediate")
    return plan_service.create_plan(InMemoryRepository(), catalog, user, start=MONDAY, weeks=4)


def _on(plan: Plan, sid: str) -> date:
    return next(s.date for s in plan.all_sessions() if s.id == sid)


def _apply(plan, move, catalog, today: date) -> Plan:
    result = adaptation.validate_and_apply(plan, move.diff, catalog, today=today)
    assert result.applied, result.new_issues
    return result.plan


def test_do_a_later_workout_today(catalog):
    plan = _plan(catalog)
    today = MONDAY + timedelta(days=7 + 1)  # week 2's Tuesday, no workout on it
    assert all(s.date != today for s in plan.all_sessions())
    # Yesterday's workout was never logged: missed, so it trained nothing and today is free.
    assert any(s.date == today - timedelta(days=1) for s in plan.all_sessions())
    later = next(s for s in plan.all_sessions() if s.date > today)

    move = session_move.plan_move(plan, later.id, today, catalog, today=today)
    after = _apply(plan, move, catalog, today)

    assert _on(after, later.id) == today
    assert len(after.all_sessions()) == len(plan.all_sessions())


def test_today_s_workout_trades_days_with_the_one_done_instead(catalog):
    plan = _plan(catalog)
    week2 = sorted((s for s in plan.all_sessions()
                    if MONDAY + timedelta(days=7) <= s.date < MONDAY + timedelta(days=14)),
                   key=lambda s: s.date)
    today_s, later = week2[0], week2[1]

    move = session_move.plan_move(plan, later.id, today_s.date, catalog, today=today_s.date)
    after = _apply(plan, move, catalog, today_s.date)

    assert _on(after, later.id) == today_s.date
    assert _on(after, today_s.id) == later.date
    assert move.note.startswith("The ")


def test_a_done_workout_or_a_past_day_is_refused_in_plain_words(catalog):
    plan = _plan(catalog)
    first, second = sorted(plan.all_sessions(), key=lambda s: s.date)[:2]
    first.status = SessionStatus.done
    with pytest.raises(session_move.MoveRefused, match="already done"):
        session_move.plan_move(plan, first.id, second.date + timedelta(days=1), catalog,
                               today=second.date)
    with pytest.raises(session_move.MoveRefused, match="today or a later day"):
        session_move.plan_move(plan, second.id, second.date - timedelta(days=1), catalog,
                               today=second.date)


@pytest.mark.parametrize("days", [3, 4])
def test_every_workout_to_every_day_of_its_week_moves_or_says_why(catalog, days):
    """Any planned workout of week 2, to any day of week 2 from today on: either it lands on
    that day with nothing lost and the plan passing its checks, or the athlete reads why
    (no ids, no dates in ISO form, nothing technical)."""
    plan = _plan(catalog, days)
    week_start = MONDAY + timedelta(days=7)
    week = [s for s in plan.all_sessions() if week_start <= s.date < week_start + timedelta(7)]
    ids = {s.id for s in plan.all_sessions()}
    for today in (week_start + timedelta(days=k) for k in range(7)):
        for s in week:
            if s.date < today:
                continue
            for day in (today + timedelta(days=k) for k in range((week_start - today).days + 7)):
                try:
                    move = session_move.plan_move(plan, s.id, day, catalog, today=today)
                except session_move.MoveRefused as exc:
                    said = str(exc)
                    assert not re.search(r"\d{4}-\d{2}-\d{2}|session_id|[0-9a-f]{8}-", said), said
                    continue
                after = _apply(plan, move, catalog, today)
                assert _on(after, s.id) == day
                assert {x.id for x in after.all_sessions()} == ids
                assert not set(safety.validate_plan(after, catalog, today=today)) - set(
                    safety.validate_plan(plan, catalog, today=today))


def test_next_week_s_first_workout_done_on_sunday_still_counts_in_its_week(catalog):
    """Pulled a week early, a workout keeps counting in the week it was programmed for: its
    old week isn't a sudden drop and the week after isn't a jump (the weekly checks would
    otherwise refuse "do Monday's today" on a Sunday)."""
    plan = _plan(catalog)
    sunday = MONDAY + timedelta(days=13)  # week 2's Sunday
    monday_s = min((s for s in plan.all_sessions() if s.date > sunday), key=lambda s: s.date)
    before = safety.weekly_volume(plan, catalog)

    move = session_move.plan_move(plan, monday_s.id, sunday, catalog, today=sunday)
    after = _apply(plan, move, catalog, sunday)

    moved = next(s for s in after.all_sessions() if s.id == monday_s.id)
    assert moved.date == sunday and moved.counts_in_week == 3
    assert safety.weekly_volume(after, catalog) == before
    # Moved back to its own week, it is simply in it again.
    back = session_move.plan_move(after, monday_s.id, monday_s.date, catalog, today=sunday)
    again = _apply(after, back, catalog, sunday)
    assert next(s for s in again.all_sessions() if s.id == monday_s.id).counts_in_week is None


def test_a_past_workout_never_logged_counts_as_missed(catalog):
    """Thib (2026-12-05): a past workout that was neither logged nor skipped was missed; it
    trained nothing, so doing the next one the day after isn't "two days in a row"."""
    plan = _plan(catalog)
    week2 = sorted((s for s in plan.all_sessions()
                    if MONDAY + timedelta(days=7) <= s.date < MONDAY + timedelta(days=14)),
                   key=lambda s: s.date)
    missed, later = week2[0], week2[1]
    today = missed.date + timedelta(days=1)
    diff = session_move.plan_move(plan, later.id, today, catalog, today=today).diff

    assert adaptation.validate_and_apply(plan, diff, catalog, today=today).applied
    # Logged, it did train those muscles: then the day after is too soon.
    missed.status = SessionStatus.done
    assert not adaptation.validate_and_apply(plan, diff, catalog, today=today).applied


def test_a_coach_move_to_the_day_it_is_already_on_is_dropped(catalog):
    """The coach once moved "Friday 11 Dec to Friday 11 Dec" and the athlete got a card
    that changed nothing: such a move is dropped and said in `dropped`."""
    from app.coach.tools import _without_moves_in_place
    from app.models import DiffOp, DiffOpType

    plan = _plan(catalog)
    first, second = sorted(plan.all_sessions(), key=lambda s: s.date)[:2]
    in_place = DiffOp(op=DiffOpType.move_session, session_id=first.id, new_date=first.date)
    real = DiffOp(op=DiffOpType.move_session, session_id=second.id,
                  new_date=second.date + timedelta(days=1))
    notes: list[str] = []

    assert _without_moves_in_place([in_place, real], plan, notes) == [real]
    assert len(notes) == 1 and "already on that day" in notes[0]
    assert _without_moves_in_place([in_place], plan, []) == []
