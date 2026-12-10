"""Stretches built into the programme (rule mobility.stretches.v1).

Thib (2026-12-10): stretching is part of the programme itself for the people it fits
(older adults, after having a baby, someone who asked for mobility), inside the workouts,
not extra days on top: every workout ends with a few stretches for what it trained.
Separate stretching days only for someone who asks for them; they sit on rest days in
their own list (`Week.mobility`), so nothing that counts workouts sees them, and the
athlete's own yoga counts as one. Fixed dates: the planner takes `start`.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.coach import mobility, plan_service, planner, session_log
from app.coach.plan_brief import PlanBrief
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import Actual, CoachNote, SessionStatus, UserModel
from app.models.body import LifeStage

RULE_ID = "mobility.stretches.v1"
MONDAY = date(2026, 12, 14)
HOME = ["body only", "dumbbell"]
STRETCH_DAYS = CoachNote(kind="goal_detail", text="Wants stretching days", focus="stretching_days")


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


def _stretches(session) -> list[str]:
    return [p.exercise_id for p in session.prescriptions
            if p.why and p.why[0].rule == RULE_ID]


def test_older_adults_end_every_workout_with_stretches(catalog):
    plan = _plan(catalog, age=67, session_minutes=60)
    for s in plan.all_sessions():
        ids = _stretches(s)
        assert len(ids) == mobility.RULE["finish_count"], (s.date, ids)
        # Last in the workout, inside its time, never down on the floor from 60.
        assert [p.exercise_id for p in s.prescriptions[-len(ids):]] == ids
        assert s.estimated_minutes <= 60
        for i in ids:
            assert i not in mobility.RULE["kneeling"]
            assert not i.startswith(("lying_", "kneeling_"))
    # No extra days on top of the workouts.
    assert plan.mobility_sessions() == []
    assert any(w.rule == RULE_ID for w in plan.blocks[0].why)


def test_stretches_follow_what_the_day_trained(catalog):
    plan = _plan(catalog, age=67, days=4, session_minutes=60,
                 equipment=["barbell", "dumbbell", "machine", "cable", "body only"])
    regions = {r["region"]: {i for k in ("floor", "standing", "chair") for i in r[k]}
               for r in mobility.RULE["regions"]}
    for s in plan.blocks[0].weeks[0].sessions:
        first = _stretches(s)[0]
        lead = "chest" if s.focus == "upper_body" else "hip_front"
        assert first in regions[lead], (s.focus, first)


def test_a_short_workout_keeps_its_lifts_and_fewer_stretches(catalog):
    plan = _plan(catalog, age=67, days=2, session_minutes=30)
    for s in plan.all_sessions():
        assert 1 <= len(_stretches(s)) <= mobility.RULE["finish_count_short"]


def test_no_reason_no_stretches(catalog):
    plan = _plan(catalog, age=35)
    assert plan.mobility_sessions() == []
    assert not any(_stretches(s) for s in plan.all_sessions())
    assert not any(w.rule == RULE_ID for w in plan.blocks[0].why)


def test_asking_for_mobility_ends_workouts_with_stretches(catalog):
    plan = _plan(catalog, age=35, brief=PlanBrief(focus=("mobility",)))
    assert all(len(_stretches(s)) == mobility.RULE["finish_count"] for s in plan.all_sessions())
    assert plan.mobility_sessions() == []


def test_their_own_yoga_means_fewer_stretches(catalog):
    plan = _plan(catalog, age=64, brief=PlanBrief(own_activity=("Yoga on Sundays",)))
    assert all(len(_stretches(s)) == mobility.RULE["finish_count_short"] for s in plan.all_sessions())
    assert any(w.rule == RULE_ID and "yoga" in w.text for w in plan.blocks[0].why)


def test_seated_people_only_get_chair_stretches(catalog):
    plan = _plan(catalog, age=72, brief=PlanBrief(seated=True))
    for s in plan.all_sessions():
        for i in _stretches(s):
            ex = catalog.get(i)
            assert ex is not None and ex.seated, i


def test_stretching_days_only_when_asked(catalog):
    plan = _plan(catalog, age=35, brief=PlanBrief(focus=("stretching_days",)))
    for week in plan.blocks[0].weeks:
        training = {s.date for s in week.sessions}
        assert len(week.mobility) == 2
        assert not training & {s.date for s in week.mobility}
        assert all(mobility.is_mobility(s) and s.estimated_minutes <= mobility.RULE["max_minutes"]
                   for s in week.mobility)
    assert all(s.focus != "mobility" for s in plan.all_sessions())
    # Their own yoga counts as one of the two.
    with_yoga = _plan(catalog, age=35, brief=PlanBrief(focus=("stretching_days",),
                                                       own_activity=("Yoga on Sundays",)))
    assert len(with_yoga.blocks[0].weeks[0].mobility) == 1


def test_after_birth_stretching_days_open_with_breathing(catalog):
    plan = _plan(catalog, age=33, life_stage=LifeStage.after_birth,
                 goal="get back in shape after having a baby",
                 brief=PlanBrief(focus=("stretching_days",)))
    first = plan.mobility_sessions()[0]
    assert first.prescriptions[0].exercise_id == mobility.RULE["after_birth_opener"]
    assert all(_stretches(s) for s in plan.all_sessions())


def test_stretching_logs_and_moves_by_id(catalog):
    repo = InMemoryRepository()
    user = UserModel(user_id="u", days_per_week=3, goals=["general fitness"],
                     equipment=HOME, coach_notes=[STRETCH_DAYS])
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
                     equipment=HOME, coach_notes=[STRETCH_DAYS])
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
