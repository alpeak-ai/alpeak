"""A move the plan checks warn about is the athlete's call: "Do it anyway".

Moving tomorrow's full-body workout to today, the day after one, trains the same muscles
two days running. The athlete reads that, and the nearest day that works, and may still do
it: the workout goes on their day, and the later workouts make up for it (one moves on a
day when that gives the rest back, or is a little lighter). Only the rhythm of the week
can be overridden; a done workout, a past day or a day outside the plan stay refused.
Fixed dates: the app takes `today` as a parameter.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest

from app.coach import adaptation, plan_service, safety, session_move
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import Plan, PlannedEvent, SessionStatus, UserModel

MONDAY = date(2026, 11, 2)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _plan(catalog, days: int = 3) -> Plan:
    user = UserModel(days_per_week=days, goals=["hypertrophy"], equipment=GEAR,
                     experience_level="intermediate")
    return plan_service.create_plan(InMemoryRepository(), catalog, user, start=MONDAY, weeks=4)


def _week(plan: Plan, n: int) -> list:
    start = MONDAY + timedelta(days=7 * (n - 1))
    return sorted((s for s in plan.all_sessions() if start <= s.date < start + timedelta(7)),
                  key=lambda s: s.date)


def _on(plan: Plan, sid: str) -> date:
    return next(s.date for s in plan.all_sessions() if s.id == sid)


def _apply(plan, move, catalog, today: date) -> Plan:
    result = adaptation.validate_and_apply(plan, move.diff, catalog, today=today,
                                           accepted=move.accepted)
    assert result.applied, result.new_issues
    return result.plan


def _back_to_back(plan: Plan, catalog) -> tuple[Plan, object, date]:
    """Yesterday's workout done; the next one, the day after tomorrow or later, would land
    the day after it when done today: the plan checks warn."""
    first, second = _week(plan, 2)[:2]
    first.status = SessionStatus.done
    today = first.date + timedelta(days=1)
    assert second.date > today
    return plan, second, today


def test_the_warning_says_why_and_offers_the_day_that_works(catalog):
    plan, later, today = _back_to_back(_plan(catalog), catalog)

    with pytest.raises(session_move.MoveRefused) as refused:
        session_move.plan_move(plan, later.id, today, catalog, today=today)

    assert refused.value.warning.startswith("It would mean training the same muscles")
    assert refused.value.other_day is not None and refused.value.other_day > today


def test_do_it_anyway_puts_it_on_the_day_picked(catalog):
    plan, later, today = _back_to_back(_plan(catalog), catalog)

    move = session_move.plan_move(plan, later.id, today, catalog, today=today, anyway=True)
    after = _apply(plan, move, catalog, today)

    assert _on(after, later.id) == today
    assert move.accepted
    assert {s.id for s in after.all_sessions()} == {s.id for s in plan.all_sessions()}
    # Only what they were warned about: the same muscles on back-to-back days.
    new = set(safety.validate_plan(after, catalog, today=today)) - set(
        safety.validate_plan(plan, catalog, today=today))
    assert new and all(i.kind == "recovery" for i in new)


def test_the_workout_after_it_moves_on_or_eases_to_get_its_rest(catalog):
    """Week 2's first workout moved to the day before the second (away the rest of the
    week, so nothing can make room): the second one now comes the day after the same
    muscles. It moves on a day, or is a little lighter."""
    plan = _plan(catalog)
    first, second, third = _week(plan, 2)
    today = first.date
    day = second.date - timedelta(days=1)
    assert day > first.date
    plan.events.append(PlannedEvent(date=second.date + timedelta(days=1),
                                    end_date=third.date + timedelta(days=2),
                                    activity="trip", unavailable=True))

    with pytest.raises(session_move.MoveRefused):
        session_move.plan_move(plan, first.id, day, catalog, today=today)
    move = session_move.plan_move(plan, first.id, day, catalog, today=today, anyway=True)
    after = _apply(plan, move, catalog, today)

    assert _on(after, first.id) == day
    moved_on = _on(after, second.id) > second.date
    sets = lambda p, sid: sum(x.sets for s in p.all_sessions() if s.id == sid
                              for x in s.prescriptions)
    lighter = sets(after, second.id) < sets(plan, second.id)
    assert moved_on or lighter
    assert move.note


def test_what_isn_t_the_week_s_rhythm_stays_refused_with_no_anyway(catalog):
    plan = _plan(catalog)
    first, second = _week(plan, 1)[:2]
    first.status = SessionStatus.done
    for sid, day in ((first.id, second.date + timedelta(days=1)),
                     (second.id, second.date - timedelta(days=7))):
        with pytest.raises(session_move.MoveRefused) as refused:
            session_move.plan_move(plan, sid, day, catalog, today=second.date, anyway=True)
        assert refused.value.warning == ""


@pytest.mark.parametrize("days", [3, 4])
def test_every_workout_to_every_day_goes_with_anyway_or_says_why_not(catalog, days):
    """Any planned workout of week 2, to any day from today to the end of the week after,
    with "Do it anyway": it lands there, nothing lost, nothing new but the rhythm of the
    week; or the athlete reads why not (and is never offered "anyway" for it)."""
    plan = _plan(catalog, days)
    start = MONDAY + timedelta(days=7)
    ids = {s.id for s in plan.all_sessions()}
    base = set(safety.validate_plan(plan, catalog))
    for today in (start + timedelta(days=k) for k in range(0, 7, 2)):
        for s in _week(plan, 2):
            if s.date < today:
                continue
            for day in (today + timedelta(days=k) for k in range(10)):
                try:
                    move = session_move.plan_move(plan, s.id, day, catalog, today=today,
                                                  anyway=True)
                except session_move.MoveRefused as exc:
                    assert not exc.warning
                    assert not re.search(r"\d{4}-\d{2}-\d{2}", str(exc)), str(exc)
                    continue
                after = _apply(plan, move, catalog, today)
                assert _on(after, s.id) == day
                assert {x.id for x in after.all_sessions()} == ids
                new = set(safety.validate_plan(after, catalog, today=today)) - base - set(
                    safety.validate_plan(plan, catalog, today=today))
                assert all(i.kind in session_move.OVERRIDABLE for i in new), new
