"""Back after a week or more away (app/coach/welcome_back.py, rule ramp.after_gap.v1), on
real plans from the planner: the week they stopped before starts now, its first workout is
short and easier, nothing is lost further on, and Undo puts it all back."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import features
from app.coach import change_commit, plan_service, welcome_back
from app.coach.ad_hoc import monday
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import Plan, PlannedEvent, SessionStatus, UserModel

from .sources import client  # noqa: F401 (fixture)

MONDAY = date(2026, 11, 2)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _setup(catalog, *, days: int = 3, done: int = 3, repo=None):
    """A plan from MONDAY with its first `done` workouts done."""
    repo = repo or InMemoryRepository()
    user = UserModel(days_per_week=days, goals=["hypertrophy"], equipment=GEAR)
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, catalog, user, start=MONDAY)

    def _done(p: Plan) -> None:
        for s in welcome_back._planned(p)[:done]:
            s.status = SessionStatus.done

    return repo, user, plan_service.update_plan(repo, plan.id, _done)


def _weeks(plan: Plan):
    return plan.blocks[0].weeks


def test_a_week_without_a_workout_counts_as_away(catalog):
    _, _, plan = _setup(catalog)
    last = max(s.date for s in plan.all_sessions() if s.status == SessionStatus.done)
    assert welcome_back.away(plan, last + timedelta(days=6)) is None
    gap = welcome_back.away(plan, last + timedelta(days=9))
    assert gap is not None and gap.days == 9 and gap.last_done == last


@pytest.mark.parametrize("days", [2, 3, 4, 5])
@pytest.mark.parametrize("weekday", range(7))
def test_the_week_they_stopped_before_starts_now(catalog, days, weekday):
    repo, user, plan = _setup(catalog, days=days, done=days)
    today = MONDAY + timedelta(days=21 + weekday)
    before = {s.id: s.model_copy(deep=True) for s in plan.all_sessions()}
    out = welcome_back.pick_up(repo, catalog, user, plan, today)
    assert out is not None
    weeks = _weeks(out.plan)
    assert [s.date for s in weeks[0].sessions] == [before[s.id].date for s in weeks[0].sessions]
    ahead = [s for s in welcome_back._planned(out.plan) if s.status == SessionStatus.planned]
    # Nothing left in the past, one a day, and the first one within two days.
    dates = [s.date for s in ahead]
    assert min(dates) >= today and len(set(dates)) == len(dates)
    assert (min(dates) - today).days <= 2
    assert ahead[0].id == min(weeks[1].sessions, key=lambda s: before[s.id].date).id
    every = [s.date for w in weeks[1:] for s in w.sessions]
    assert len(set(every)) == len(every), "a skipped one never shares a day with one to do"
    # Each week keeps to its own calendar week, one after the other, and all of the later
    # weeks are whole.
    starts = [{monday(s.date) for s in w.sessions if s.status == SessionStatus.planned}
              for w in weeks[1:]]
    assert all(len(x) == 1 for x in starts)
    flat = [x.pop() for x in starts]
    assert flat == [flat[0] + timedelta(weeks=i) for i in range(len(flat))]
    for w in weeks[2:]:
        assert all(s.status == SessionStatus.planned for s in w.sessions)
        assert [s.date.weekday() for s in w.sessions] == [before[s.id].date.weekday() for s in w.sessions]
    # The first is shorter and easier, the rest of that week easier.
    first = ahead[0]
    assert len(first.prescriptions) <= len(before[first.id].prescriptions)
    assert first.estimated_minutes < before[first.id].estimated_minutes
    for s in weeks[1].sessions:
        assert s.status != SessionStatus.planned or any(w.rule == welcome_back.RULE for w in s.why)
    assert not any(w.rule == welcome_back.RULE for s in weeks[2].sessions for w in s.why)
    assert welcome_back.away(out.plan, today) is None
    assert out.undo_version is not None
    back = change_commit.undo(repo, user.user_id, plan.id, out.undo_version)
    assert {s.id: (s.date, s.status, len(s.prescriptions)) for s in back.all_sessions()} == {
        i: (s.date, s.status, len(s.prescriptions)) for i, s in before.items()}


def test_nine_days_away_eases_only_the_first_workout(catalog):
    repo, user, plan = _setup(catalog)
    last = max(s.date for s in plan.all_sessions() if s.status == SessionStatus.done)
    out = welcome_back.pick_up(repo, catalog, user, plan, last + timedelta(days=9))
    assert out is not None
    eased = [s for s in out.plan.all_sessions() if any(w.rule == welcome_back.RULE for w in s.why)]
    assert len(eased) == 1


def test_a_trip_ahead_keeps_the_dates(catalog):
    repo, user, plan = _setup(catalog)
    today = MONDAY + timedelta(days=16)
    trip = today + timedelta(days=8)

    def _trip(p: Plan) -> None:
        p.events.append(PlannedEvent(date=trip, unavailable=True, activity="travel"))

    plan = plan_service.update_plan(repo, plan.id, _trip)
    dates = {s.id: s.date for s in plan.all_sessions()}
    out = welcome_back.pick_up(repo, catalog, user, plan, today)
    assert out is not None
    assert {s.id: s.date for s in out.plan.all_sessions()} == dates
    assert all(s.status != SessionStatus.planned for s in welcome_back._planned(out.plan) if s.date < today)
    first = next(s for s in welcome_back._planned(out.plan) if s.date >= today)
    assert any(w.rule == welcome_back.RULE for w in first.why)


def test_the_route_and_the_daily_job_follow_the_switch(client, catalog):  # noqa: F811
    from app import clock
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    c = get_container()
    _, _, plan = _setup(catalog, repo=c.repo)
    # The whole plan has gone by since their third workout.
    late = clock.today() - max(s.date for s in plan.all_sessions()) - timedelta(days=3)

    def _shift(p: Plan) -> None:
        for s in p.all_sessions():
            s.date += late

    plan = plan_service.update_plan(c.repo, plan.id, _shift)
    features.set_everyone(c.repo, welcome_back.FEATURE, "off")
    assert client.post(f"/plans/{plan.id}/back").status_code == 404
    features.set_everyone(c.repo, welcome_back.FEATURE, "on")
    BackgroundScheduler(c)._run_check_ins(today=clock.today())
    assert [p.id for p in c.repo.list_plans(plan.user_id)] == [plan.id], "no next plan on top"
    out = client.post(f"/plans/{plan.id}/back")
    assert out.status_code == 200 and out.json()["note"].startswith("Your plan continues ")
    assert client.post(f"/plans/{plan.id}/back").status_code == 409
