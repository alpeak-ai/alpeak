"""Short stretching workouts built into the programme (rule mobility.sessions.v1).

Thib (2026-12-10): stretching should be part of the programme itself for the people it
fits (older adults, after having a baby, someone who asked for mobility), not an add-on.
They sit on rest days in their own list (`Week.mobility`), so nothing that counts
workouts (adherence, recovery, week totals) sees them. The athlete's own yoga or Pilates
counts as one of the two a week. Fixed dates: the planner takes `start`.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.coach import mobility, plan_service, planner, session_log
from app.coach.plan_brief import PlanBrief
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import Actual, SessionStatus, UserModel
from app.models.body import LifeStage

RULE_ID = "mobility.sessions.v1"
MONDAY = date(2026, 12, 14)
HOME = ["body only", "dumbbell"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _plan(catalog, brief: PlanBrief | None = None, **kw):
    user = UserModel(user_id="u", days_per_week=kw.pop("days", 3),
                     goals=[kw.pop("goal", "general fitness")],
                     equipment=kw.pop("equipment", HOME), **kw)
    return planner.generate_plan(user, catalog, start=MONDAY, brief=brief)


def _weekdays(week) -> tuple[set[int], set[int]]:
    return ({s.date.weekday() for s in week.sessions},
            {s.date.weekday() for s in week.mobility})


def test_older_adults_get_two_on_rest_days(catalog):
    plan = _plan(catalog, age=67)
    for week in plan.blocks[0].weeks:
        training, stretching = _weekdays(week)
        assert len(week.mobility) == 2
        assert not training & stretching
        for s in week.mobility:
            assert mobility.is_mobility(s)
            assert s.estimated_minutes <= mobility.RULE["max_minutes"]
            # Longer holds for older adults (ACSM), standing moves first (easier to get into).
            assert all(p.work_seconds == mobility.RULE["older_hold_seconds"] for p in s.prescriptions)
    # Never counted as workouts.
    assert all(s.focus != "mobility" for s in plan.all_sessions())
    assert any(w.rule == RULE_ID for w in plan.blocks[0].why)


def test_no_reason_no_stretching_workouts(catalog):
    plan = _plan(catalog, age=35)
    assert plan.mobility_sessions() == []
    assert not any(w.rule == RULE_ID for w in plan.blocks[0].why)


def test_after_birth_opens_with_breathing(catalog):
    plan = _plan(catalog, age=33, life_stage=LifeStage.after_birth,
                 goal="get back in shape after having a baby")
    first = plan.mobility_sessions()[0]
    assert first.prescriptions[0].exercise_id == mobility.RULE["after_birth_opener"]


def test_asking_for_mobility_adds_them_and_keeps_workouts_clean(catalog):
    plan = _plan(catalog, age=35, brief=PlanBrief(focus=("mobility",)))
    assert len(plan.blocks[0].weeks[0].mobility) == 2
    # The focus no longer tacks a stretch onto the end of every workout.
    assert not any(p.exercise_id == "cat_cow" for s in plan.all_sessions() for p in s.prescriptions)


def test_their_own_yoga_counts_as_one(catalog):
    plan = _plan(catalog, age=64, brief=PlanBrief(own_activity=("Yoga on Sundays",)))
    assert len(plan.blocks[0].weeks[0].mobility) == 1
    own = [w for w in plan.blocks[0].why if w.rule == RULE_ID and "yoga" in w.text]
    assert own, [w.text for w in plan.blocks[0].why]


def test_seated_people_only_get_chair_stretches(catalog):
    plan = _plan(catalog, age=72, brief=PlanBrief(seated=True))
    for s in plan.mobility_sessions():
        for p in s.prescriptions:
            ex = catalog.get(p.exercise_id)
            assert ex is not None and ex.seated, p.exercise_id


def test_stretching_logs_and_moves_by_id(catalog):
    repo = InMemoryRepository()
    user = UserModel(user_id="u", days_per_week=3, goals=["general fitness"],
                     equipment=HOME, age=67)
    plan = plan_service.create_plan(repo, catalog, user, start=MONDAY, weeks=4)
    stretch = plan.mobility_sessions()[0]
    entries = {p.id: Actual(sets=p.sets, duration_seconds=p.work_seconds)
               for p in stretch.prescriptions}

    logged = session_log.log_session(plan, stretch.id, entries, mark_done=True)

    assert logged.status == SessionStatus.done
    assert plan.find_session(stretch.id) is logged
    # Workouts are untouched: nothing counts a stretch as training done.
    assert all(s.status != SessionStatus.done for s in plan.all_sessions())


def test_moving_a_stretch_changes_only_its_day(catalog):
    from fastapi import HTTPException

    from app.routers.log import _move_mobility

    class C:
        pass

    repo = InMemoryRepository()
    user = UserModel(user_id="u", days_per_week=3, goals=["general fitness"],
                     equipment=HOME, age=67)
    plan = plan_service.create_plan(repo, catalog, user, start=MONDAY, weeks=4)
    c = C()
    c.repo = repo  # type: ignore[attr-defined]
    stretch = plan.mobility_sessions()[0]
    workouts = {s.id: s.date for s in plan.all_sessions()}
    new_day = stretch.date + timedelta(days=1)

    stored = _move_mobility(c, plan.id, stretch.id, new_day, MONDAY)

    assert stored.find_session(stretch.id).date == new_day  # type: ignore[union-attr]
    assert {s.id: s.date for s in stored.all_sessions()} == workouts
    with pytest.raises(HTTPException):
        _move_mobility(c, plan.id, stretch.id, MONDAY - timedelta(days=1), MONDAY)
