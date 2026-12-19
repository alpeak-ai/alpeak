"""How long a plan lasts (rules block.length.*, app/coach/plan_length.py).

A lighter week every 4-8 weeks, how often depending on how the athlete responds: the first
plan is 4 weeks, the next follows how the last one went, a big day ends the plan with a
lighter week, a ramp-up week after a break comes on top, and the athlete's own ask wins.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import clock
from app.coach import events, plan_length, plan_service, planner
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import PlanningInputs, SessionStatus, UserModel
from app.models.readiness import ReadinessEntry

MONDAY = date(2026, 12, 7)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _user(**kw) -> UserModel:
    return UserModel(**{"days_per_week": 3, "goals": ["hypertrophy"], "equipment": GEAR, **kw})


def _last(weeks=4, planned=9, done=9, **lifts) -> plan_length.LastPlan:
    return plan_length.LastPlan(weeks=weeks, planned=planned, done=done, lifts=lifts)


def test_the_first_plan_is_four_weeks_with_the_last_one_lighter(catalog):
    plan = planner.generate_plan(_user(), catalog, start=MONDAY)
    weeks = plan.blocks[0].weeks
    assert len(weeks) == 4 and plan.blocks[0].base_weeks == 4
    assert [w.is_deload for w in weeks] == [False, False, False, True]
    assert any(w.rule == "block.length.v1" for w in plan.blocks[0].why)


def test_a_plan_that_went_well_runs_a_week_longer_up_to_six():
    user = _user()
    four = plan_length.choose(user, block_start=MONDAY, last=_last(4, inside=2, ahead=1))
    assert four.weeks == 5 and four.why.variant == "longer"
    assert "went well" in four.why.text
    six = plan_length.choose(user, block_start=MONDAY, last=_last(6, inside=3))
    assert six.weeks == 6 and six.why.variant == "same"


def test_slipping_lifts_or_feeling_worn_out_bring_the_lighter_week_sooner():
    user = _user()
    slipped = plan_length.choose(user, block_start=MONDAY, last=_last(6, inside=2, below=1))
    assert slipped.weeks == 4 and slipped.why.variant == "sooner_lifts"
    tired = plan_length.choose(user, block_start=MONDAY, last=_last(6, inside=3), tired=True)
    assert tired.weeks == 4 and tired.why.variant == "sooner_tired"


def test_missed_workouts_or_no_logged_lifts_keep_the_same_length():
    user = _user()
    missed = plan_length.choose(user, block_start=MONDAY, last=_last(5, planned=10, done=5,
                                                                     inside=3))
    assert missed.weeks == 5 and missed.why.variant == "same"
    unknown = plan_length.choose(user, block_start=MONDAY, last=_last(5))
    assert unknown.weeks == 5


def test_worn_out_reads_the_last_two_weeks_of_check_ins():
    def entry(days_ago, **kw):
        return ReadinessEntry(day=MONDAY - timedelta(days=days_ago), **kw)

    low = [entry(d, energy=2, sleep=3) for d in (1, 3, 5)]
    assert plan_length.worn_out(low, MONDAY)
    assert not plan_length.worn_out(low[:2], MONDAY)  # too few to say
    old = [entry(d, energy=1) for d in (20, 22, 25)]
    assert not plan_length.worn_out(old, MONDAY)
    fine = [entry(d, energy=4, soreness=2) for d in (1, 3, 5)]
    assert not plan_length.worn_out(fine, MONDAY)


def test_the_athletes_own_ask_wins():
    user = _user(plan_weeks=8)
    length = plan_length.choose(user, block_start=MONDAY, last=_last(4, below=2), tired=True)
    assert length.weeks == 8 and not length.can_ramp
    assert length.why.rule == "block.length.asked.v1"


def _race(day: date):
    return events.make_event(activity="10 km race", iso=day.isoformat(), intensity="hard",
                             peak=True, today=MONDAY - timedelta(days=7))


def test_a_big_day_ends_the_plan_with_a_lighter_week_and_rest_before_it(catalog):
    race = _race(MONDAY + timedelta(weeks=5, days=5))  # Saturday of week 6
    length = plan_length.choose(_user(), block_start=MONDAY, events=[race])
    assert length.weeks == 6 and length.peak_day == race.date
    assert "10 km race" in length.why.text
    plan = planner.generate_plan(_user(), catalog, start=MONDAY, length=length)
    weeks = plan.blocks[0].weeks
    assert len(weeks) == 6 and weeks[-1].is_deload
    assert not any(w.is_deload for w in weeks[:-1])
    days = {s.date for s in weeks[-1].sessions}
    assert race.date not in days and race.date - timedelta(days=1) not in days
    assert weeks[-1].sessions  # the early part of the week still trains, lighter


def test_only_a_big_day_three_to_eight_weeks_out_sets_the_length():
    user = _user()
    soon = _race(MONDAY + timedelta(days=10))
    far = _race(MONDAY + timedelta(weeks=10))
    game = events.make_event(activity="football", iso=(MONDAY + timedelta(weeks=4)).isoformat(),
                             intensity="hard", today=MONDAY)
    away = events.make_event(activity="race", iso=(MONDAY + timedelta(weeks=4)).isoformat(),
                             unavailable=True, peak=True, today=MONDAY)
    assert not away.peak  # days off can't be a day to peak for
    for evs in ([soon], [far], [game], [away]):
        assert plan_length.choose(user, block_start=MONDAY, events=evs).peak_day is None


def test_a_ramp_up_week_comes_on_top_after_a_break(catalog):
    user = _user(experience_level="returning")
    plan = planner.generate_plan(user, catalog, start=MONDAY,
                                 length=plan_length.default(user))
    block = plan.blocks[0]
    assert len(block.weeks) == 5 and block.base_weeks == 4
    assert block.weeks[-1].is_deload
    assert any(w.rule == "block.length.ramp.v1" for w in block.why)
    assert planner.plan_weeks(plan_length.default(user), user, None) == 5
    # The athlete's own number is the whole plan, ramp-up week included.
    asked = _user(experience_level="returning", plan_weeks=4)
    assert planner.plan_weeks(plan_length.default(asked), asked, None) == 4


def test_detraining_seen_in_the_history_also_adds_the_ramp_up_week():
    inputs = PlanningInputs(detraining_flag=True, ramp=0.5)
    assert planner.plan_weeks(plan_length.default(), _user(), inputs) == 5


def test_the_next_plan_follows_how_the_last_one_went(catalog):
    repo = InMemoryRepository()
    user = _user()
    repo.save_user_model(user)
    today = clock.today()
    first = plan_service.create_plan(repo, catalog, user, start=today - timedelta(weeks=5))
    assert first.blocks[0].base_weeks == 4
    # Every workout done: no lift data to judge, so the same length again.
    for s in first.all_sessions():
        s.status = SessionStatus.done
    repo.save_plan(first)
    second = plan_service.create_plan(repo, catalog, user)
    assert second.blocks[0].base_weeks == 4
    assert any(w.rule == "block.length.response.v1" for w in second.blocks[0].why)


def test_a_big_day_on_the_last_plan_carries_into_the_next_ones_length(catalog):
    repo = InMemoryRepository()
    user = _user()
    repo.save_user_model(user)
    today = clock.today()
    first = plan_service.create_plan(repo, catalog, user, start=today - timedelta(weeks=3))
    start = planner.block_start_for(None, today)
    race = events.make_event(activity="half marathon", iso=(start + timedelta(weeks=4, days=6)
                                                            ).isoformat(),
                             peak=True, today=today)
    events.add_events(first, [race])
    repo.save_plan(first)
    second = plan_service.create_plan(repo, catalog, user, start=today)
    block = second.blocks[0]
    assert block.base_weeks == 5 and block.weeks[-1].is_deload
    assert race.date in {e.date for e in second.events}
