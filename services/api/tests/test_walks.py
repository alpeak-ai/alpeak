"""Walks on the plan (rule cardio.walks.v1, switch `walks`): the weekly walking target as
walks on days, ticked off or filled in from the phone, moving when the week changes, and
growing with what the person really did. Fixed dates: a plan built on a Monday.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app import clock, features
from app.coach import orchestrator, plan_service, planner, pull_sync, session_log, walks
from app.coach.plan_brief import PlanBrief
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import (
    ActivityKind,
    ActivitySummary,
    Observation,
    ObservationKind,
    PlannedEvent,
    SessionStatus,
    UserModel,
)

MONDAY = date(2027, 1, 4)
CATALOG = get_catalog()


@pytest.fixture
def repo():
    r = InMemoryRepository()
    features.set_everyone(r, walks.FEATURE, "on")
    return r


def _plan(repo, goal="get healthier", from_day=MONDAY, **kw):
    user = UserModel(user_id="u", goals=[goal], equipment=["body only", "dumbbell"],
                     **{"days_per_week": 3, "activity_level": "inactive", **kw})
    repo.save_user_model(user)
    return plan_service.create_plan(repo, CATALOG, user, start=from_day)


def _weeks(plan):
    return [w for w in plan.blocks[0].weeks if w.index >= 1]


def _act(day, minutes, sport="walking", ident="a1", kind=ActivityKind.cardio):
    return ActivitySummary(external_id=ident, provider="health_connect", day=day, sport=sport,
                           start=datetime(day.year, day.month, day.day, 12, tzinfo=UTC),
                           duration_seconds=minutes * 60, kind=kind, name=sport)


def _stored(repo, act):
    repo.add_observations([Observation(
        user_id="u", source=act.provider, external_id=act.external_id, day=act.day,
        timestamp=act.start, kind=ObservationKind.activity,
        payload={"kind": act.kind.value, "sport": act.sport, "name": act.name,
                 "duration_seconds": act.duration_seconds})])


def _tick(plan, week, minutes=None):
    for s in week.walks:
        walks.finish(s, minutes or walks.minutes_of(s))


# ------------------------------------------------------------------ on the week


def test_a_health_plan_has_walks_between_its_workouts_growing_to_the_goal(repo):
    plan = _plan(repo)
    weeks = _weeks(plan)
    assert weeks[0].walk_minutes == 60
    assert [w.walk_minutes for w in weeks] == sorted(w.walk_minutes for w in weeks)
    assert max(w.walk_minutes for w in weeks) <= 150
    for w in weeks:
        assert sum(walks.minutes_of(s) for s in w.walks) == w.walk_minutes
        assert 2 <= len(w.walks) <= 5
        assert max(walks.minutes_of(s) for s in w.walks) <= 45
        assert not {s.date for s in w.walks} & {s.date for s in w.sessions}
        assert {walks.monday_of(w)} == {d.date - timedelta(days=d.date.weekday()) for d in w.walks}
    # Never one of the workouts.
    assert not any(walks.is_walk(s) for s in plan.all_sessions())


def test_many_training_days_still_leave_no_walk_too_long(repo):
    plan = _plan(repo, days_per_week=6, activity_level="active")
    for w in _weeks(plan):
        assert max(walks.minutes_of(s) for s in w.walks) <= 45, w.index
        assert len({s.date for s in w.walks}) == len(w.walks)


@pytest.mark.parametrize("goal", ["build muscle", "get stronger"])
def test_no_walks_for_muscle_and_strength(repo, goal):
    assert _plan(repo, goal=goal).walk_sessions() == []


def test_losing_weight_gets_walks_too(repo):
    assert _plan(repo, goal="lose fat").walk_sessions()


def test_no_walks_when_seated_or_when_their_own_sport_covers_it():
    for goal in ("get healthier", "lose fat"):
        user = UserModel(user_id="u", goals=[goal], days_per_week=3, equipment=["dumbbell"])
        plan = planner.generate_plan(user, CATALOG, start=MONDAY, brief=PlanBrief(seated=True))
        walks.add(plan, CATALOG, MONDAY)
        assert plan.walk_sessions() == [], goal
    user = UserModel(user_id="u", goals=["get healthier"], days_per_week=3)
    plan = planner.generate_plan(user, CATALOG, start=MONDAY,
                                 brief=PlanBrief(own_activity=("Cycling to work",)))
    walks.add(plan, CATALOG, MONDAY)
    assert plan.walk_sessions() == []


def test_switched_off_nothing_changes():
    repo = InMemoryRepository()
    features.set_everyone(repo, walks.FEATURE, "off")
    plan = _plan(repo)
    assert plan.walk_sessions() == []
    assert walks.refresh(repo, "u", plan, CATALOG, MONDAY + timedelta(days=7)) is plan


def test_a_first_plan_midweek_starts_walking_this_week(repo):
    thursday = MONDAY + timedelta(days=3)
    user = UserModel(user_id="u", goals=["get healthier"], days_per_week=3,
                     activity_level="inactive")
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, CATALOG, user, from_day=thursday)
    first = plan.blocks[0].weeks[0]
    if first.index < 1:
        assert first.walks and all(s.date >= thursday for s in first.walks)
        assert first.walk_minutes < 60
    assert _weeks(plan)[0].walk_minutes == 60


def test_the_plan_message_says_the_walks_are_on_it(repo):
    text = orchestrator.plan_ready_message(_plan(repo), can_sync=False)
    assert "3 a week to start" in text and "60 minutes" in text and "150 minutes" in text
    assert "on any days that suit you" not in text
    assert "Your walks are on your plan" in orchestrator.plan_ready_message(
        _plan(repo, goal="lose fat"), can_sync=False)


# ------------------------------------------------------------------ done


def test_a_recorded_walk_fills_in_that_days_walk_once(repo):
    plan = _plan(repo)
    walk = _weeks(plan)[0].walks[0]
    act = _act(walk.date, 32)
    pull_sync.apply_activities(plan, [act])
    pull_sync.apply_activities(plan, [act])
    assert walk.status == SessionStatus.done and walk.activity_id == "a1"
    assert walks.minutes_of(walk) == 32
    assert [s.status for s in _weeks(plan)[0].walks].count(SessionStatus.done) == 1
    assert all(s.status == SessionStatus.planned for s in plan.all_sessions())


def test_a_walk_on_another_day_takes_the_nearest_one_of_that_week(repo):
    plan = _plan(repo)
    week = _weeks(plan)[0]
    day = next(d for i in range(7) if (d := MONDAY + timedelta(days=i))
               not in {s.date for s in week.walks})
    pull_sync.apply_activities(plan, [_act(day, 25)])
    done = [s for s in week.walks if s.status == SessionStatus.done]
    assert [s.date for s in done] == [day] and len(week.walks) == 3


def test_a_ticked_walk_takes_its_recording_so_it_counts_once(repo):
    plan = _plan(repo)
    walk = _weeks(plan)[0].walks[0]
    walks.finish(walk, 20)
    act = _act(walk.date, 28)
    _stored(repo, act)
    pull_sync.apply_activities(plan, [act])
    assert walks.did(repo, "u", plan, MONDAY, CATALOG) == 28


@pytest.mark.parametrize(("sport", "kind", "counts"), [
    ("running", ActivityKind.cardio, True), ("walking", ActivityKind.cardio, True),
    ("tennis", ActivityKind.other, True), ("yoga", ActivityKind.other, False),
    ("strength_training", ActivityKind.strength, False), ("breathwork", ActivityKind.cardio, False)])
def test_what_adds_to_the_week_without_taking_a_walks_place(repo, sport, kind, counts):
    plan = _plan(repo)
    act = _act(MONDAY + timedelta(days=1), 8 if sport == "walking" else 40, sport, kind=kind)
    _stored(repo, act)
    walks.fold(plan, [act])
    assert not any(s.status == SessionStatus.done for s in plan.walk_sessions())
    assert walks.did(repo, "u", plan, MONDAY, CATALOG) == (
        (act.duration_seconds // 60) if counts else 0)


# ------------------------------------------------------------------ the week changes


def test_a_workout_landing_on_a_walks_day_moves_the_walk(repo):
    plan = _plan(repo)
    week = _weeks(plan)[0]
    walk, workout = week.walks[1], week.sessions[1]

    before = plan.model_copy(deep=True)
    plan.find_session(workout.id).date = walk.date
    walks.follow(before, plan, MONDAY)
    moved = plan.find_session(walk.id)
    assert moved.date not in {s.date for s in plan.all_sessions()}
    assert moved.date - timedelta(days=moved.date.weekday()) == MONDAY
    assert len({s.date for s in week.walks}) == len(week.walks)


def test_a_day_off_moves_the_walk_and_a_full_week_keeps_it(repo):
    plan = _plan(repo)
    walk = _weeks(plan)[0].walks[0]
    before = plan.model_copy(deep=True)
    plan.events.append(PlannedEvent(date=walk.date, unavailable=True))
    walks.follow(before, plan, MONDAY)
    assert walk.date != before.find_session(walk.id).date
    before = plan.model_copy(deep=True)
    plan.events.append(PlannedEvent(date=MONDAY, end_date=MONDAY + timedelta(days=6),
                                    unavailable=True))
    walks.follow(before, plan, MONDAY)
    assert walk.date == before.find_session(walk.id).date


def test_moving_a_walk_to_another_week_counts_it_there(repo):
    plan = _plan(repo)
    one, two = _weeks(plan)[:2]
    walk = two.walks[0]
    walks.move(plan, walk, MONDAY + timedelta(days=6))
    assert walk in one.walks and walk not in two.walks


# ------------------------------------------------------------------ growing


@pytest.mark.parametrize(("last", "walked", "want"), [
    (60, 60, (75, "grew")), (60, 85, (85, "grew")), (60, 240, (90, "grew")),
    (140, 150, (150, "grew")), (150, 200, (150, "goal")), (60, 45, (60, "held")),
    (75, 20, (60, "eased")), (40, 10, (40, "held")), (75, 0, (75, "ahead"))])
def test_next_weeks_minutes_follow_what_they_did(last, walked, want):
    assert walks.next_minutes(last, walked, 150) == want


def test_a_new_week_is_set_from_the_last_one_and_stays_put(repo):
    plan = _plan(repo)
    _tick(plan, _weeks(plan)[0], 30)  # 90 of 60
    repo.save_plan(plan)
    monday = MONDAY + timedelta(days=7)
    plan = walks.refresh(repo, "u", plan, CATALOG, monday)
    week = _weeks(plan)[1]
    assert week.walk_minutes == 90
    assert "90 minutes last week" in week.walks[0].why[0].text
    assert _weeks(plan)[2].walk_minutes in (90, 105)
    version = plan.version
    assert walks.refresh(repo, "u", plan, CATALOG, monday + timedelta(days=1)).version == version


def test_a_late_sync_still_counts_and_keeps_walks_already_done(repo):
    plan = _plan(repo)
    monday = MONDAY + timedelta(days=7)
    plan = walks.refresh(repo, "u", plan, CATALOG, monday)
    walks.finish(_weeks(plan)[1].walks[0], 25)
    repo.save_plan(plan)
    for i in range(4):
        _stored(repo, _act(MONDAY + timedelta(days=i), 20, "running", ident=f"r{i}"))
    plan = walks.refresh(repo, "u", plan, CATALOG, monday + timedelta(days=3))
    week = _weeks(plan)[1]
    assert week.walk_minutes == 80
    assert [s.status for s in week.walks].count(SessionStatus.done) == 1


def test_minutes_they_asked_for_stay(repo):
    plan = _plan(repo)
    _tick(plan, _weeks(plan)[0])
    monday = MONDAY + timedelta(days=7)
    assert walks.ask_for(plan, 40, CATALOG, monday)
    repo.save_plan(plan)
    plan = walks.refresh(repo, "u", plan, CATALOG, monday)
    assert {w.walk_minutes for w in _weeks(plan)[1:]} == {40}


def test_a_plan_from_before_gets_walks_from_its_next_week(repo):
    features.set_everyone(repo, walks.FEATURE, "off")
    plan = _plan(repo)
    features.set_everyone(repo, walks.FEATURE, "on")
    assert walks.to_come(plan, MONDAY)
    last = max(w.sessions[0].date for w in _weeks(plan))
    assert not walks.to_come(plan, last)  # nothing left to put them on
    plan = walks.refresh(repo, "u", plan, CATALOG, MONDAY + timedelta(days=2))
    assert not _weeks(plan)[0].walks and _weeks(plan)[1].walk_minutes == 60


def test_a_recording_they_said_was_not_the_walk_never_fills_it_in_again(repo):
    plan = _plan(repo)
    walk = _weeks(plan)[0].walks[0]
    act = _act(walk.date, 30)
    assert walks.fold(plan, [act]) == 1 and walk.status == SessionStatus.done
    session_log.set_session_status(plan, walk.id, SessionStatus.planned)
    assert walks.fold(plan, [act]) == 0 and walk.status == SessionStatus.planned


def test_the_announcement_reaches_people_whose_programme_has_or_gets_walks(repo):
    from app import news

    a = news.get("walks")
    assert a is not None and a.applies is not None
    today = clock.today()
    monday = today - timedelta(days=today.weekday())
    assert not a.applies(repo, "u")  # no programme yet
    _plan(repo, goal="build muscle", from_day=monday)
    assert not a.applies(repo, "u")
    _plan(repo, from_day=monday)
    assert a.applies(repo, "u")
    features.set_everyone(repo, walks.FEATURE, "off")
    _plan(repo, from_day=monday)  # one from before: walks come with its next week
    assert not repo.list_plans("u")[-1].walk_sessions() and a.applies(repo, "u")


def test_sick_nothing_is_reworked(repo):
    plan = _plan(repo)
    _tick(plan, _weeks(plan)[0])
    plan.sick_since = MONDAY + timedelta(days=6)
    assert walks.refresh(repo, "u", plan, CATALOG, MONDAY + timedelta(days=7)) is plan


def test_the_next_programme_goes_on_from_there(repo):
    plan = _plan(repo)
    last = _weeks(plan)[-1]
    _tick(plan, last)
    repo.save_plan(plan)
    user = repo.get_user_model("u")
    again = plan_service.create_plan(repo, CATALOG, user,
                                     start=walks.monday_of(last) + timedelta(days=7))
    want = walks.next_minutes(last.walk_minutes, last.walk_minutes, 150)[0]
    assert _weeks(again)[0].walk_minutes == want > 60


# ------------------------------------------------------------------ in the chat


def _ctx(repo, message=""):
    from app.coach.tools import ToolContext

    return ToolContext(repo=repo, catalog=CATALOG, memory=None, user_id="u",
                       conversation_id="c", plan_provider=lambda: repo.list_plans("u")[-1],
                       message=message)


def test_the_coach_sees_logs_moves_skips_and_resizes_walks(repo):
    from app.coach.tools import execute_tool, tool_dicts

    today = clock.today()
    monday = today - timedelta(days=today.weekday())
    plan = _plan(repo, from_day=monday)
    assert "change_walks" in str(tool_dicts(plan)) and "change_walks" not in str(tool_dicts())
    assert execute_tool("get_plan", {}, _ctx(repo))["walks"]["weeks"][0]["target_minutes"] == 60

    out = execute_tool("change_walks", {"day": "today", "walked_minutes": 40}, _ctx(repo))
    assert out["ok"], out
    plan = repo.list_plans("u")[-1]
    assert [walks.minutes_of(s) for s in plan.walk_sessions()
            if s.status == SessionStatus.done and s.date == today] == [40]

    walk = next(s for s in plan.walk_sessions() if s.date > today)
    day, to = walk.date.isoformat(), (walk.date + timedelta(days=1)).isoformat()
    assert execute_tool("change_walks", {"day": day, "move_to": to}, _ctx(repo))["ok"]
    assert repo.list_plans("u")[-1].find_session(walk.id).date.isoformat() == to
    assert execute_tool("change_walks", {"day": to, "skip": True}, _ctx(repo))["ok"]
    assert execute_tool("change_walks", {"weekly_minutes": 90}, _ctx(repo))["ok"]
    assert _weeks(repo.list_plans("u")[-1])[1].walk_minutes == 90
    assert not execute_tool("change_walks", {}, _ctx(repo))["ok"]
