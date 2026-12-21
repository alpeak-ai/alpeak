"""Planned events (DESIGN.md §9 planned events).

Pinned contract:
- An event is saved with the day resolved in code, the sport map's muscles, and (for a
  weekly one) a copy every week of the block plus a declared `recurring_events` trait.
- The planner builds a new block around a weekly event.
- Without a model nothing writes the weeks: the Plan screen and the coach say nothing
  changed. (The week writer's own tests: tests/test_week_writer*.py.)

Real catalog, planner, validator and repositories; no mocks.
"""

from __future__ import annotations

import os
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.coach import athlete_state, events, planner
from app.coach.tools import ToolContext, execute_tool
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import (
    SINGLE_USER_ID,
    PlanningInputs,
    UserModel,
)

MONDAY = date(2026, 11, 30)  # the block's first day
TUESDAY, WEDNESDAY, FRIDAY, SUNDAY = (MONDAY + timedelta(days=d) for d in (1, 2, 4, 6))
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _plan(catalog, days: int, inputs: PlanningInputs | None = None):
    user = UserModel(days_per_week=days, goals=["hypertrophy"], equipment=GEAR)
    return planner.generate_plan(user, catalog, weeks=4, start=MONDAY - timedelta(days=5),
                                 inputs=inputs)


def _climb(day: date, **kw):
    return events.make_event(activity="bouldering", iso=day.isoformat(), intensity="hard",
                             minutes=90, today=MONDAY, **kw)


def _week(plan, monday: date):
    return [s for s in plan.all_sessions() if monday <= s.date <= monday + timedelta(days=6)]


def _loads(session, muscles, catalog) -> int:
    return sum(p.sets for p in session.prescriptions
               if set(catalog.get(p.exercise_id).primary_muscles or []) & set(muscles))


def test_an_event_reads_the_day_and_the_muscles_from_what_was_said():
    ev = events.make_event(activity="bouldering", day="wednesday", intensity="hard",
                           today=MONDAY)
    assert ev.date == WEDNESDAY
    assert {"lats", "biceps", "forearms"} <= set(ev.muscles)
    assert ev.minutes == events.DEFAULT_MINUTES
    away = events.make_event(activity="travel", day="friday", end_day="sunday",
                             unavailable=True, today=MONDAY)
    assert (away.date, away.end_date, away.muscles) == (FRIDAY, SUNDAY, [])
    # "next week Thursday to Sunday": the end is the Sunday after that Thursday.
    nxt = events.make_event(activity="wedding", day="next thursday", end_day="next sunday",
                            unavailable=True, today=MONDAY)
    assert (nxt.date, nxt.end_date) == (MONDAY + timedelta(days=10), MONDAY + timedelta(days=13))
    legs = events.make_event(activity="trail day", day="saturday", muscles=["legs"],
                             today=MONDAY)
    assert "quadriceps" in legs.muscles
    # Named muscles add to a known sport, never replace it.
    named = events.make_event(activity="bouldering", day="wednesday", today=MONDAY,
                              muscles=["abdominals", "shoulders"])
    assert {"lats", "biceps", "forearms", "shoulders"} <= set(named.muscles)
    with pytest.raises(events.EventError):
        events.make_event(activity="bouldering", iso="2026-11-01", today=MONDAY)


def test_a_weekly_event_is_on_every_week_of_the_block(catalog):
    plan = _plan(catalog, 3)
    copies = events.weekly_copies(plan, _climb(TUESDAY))
    assert [e.date for e in copies] == [TUESDAY + timedelta(weeks=w) for w in range(4)]
    assert len({e.series for e in copies}) == 1


def test_the_planner_builds_the_block_around_a_weekly_climb(catalog):
    climb = _climb(TUESDAY)
    entry = events.recurring_entry(climb)
    plan = _plan(catalog, 4, PlanningInputs(recurring_events=[entry]))
    for s in _week(plan, MONDAY):
        if abs((s.date - TUESDAY).days) <= 1:
            assert _loads(s, climb.muscles, catalog) == 0, (s.date, s.focus)
    rules = [w.rule for w in plan.blocks[0].why]
    assert "events.recurring.v1" in rules
    away = {"weekday": "saturday", "activity": "family day", "unavailable": True}
    plan = _plan(catalog, 4, PlanningInputs(recurring_events=[away],
                                            training_days=["Monday", "Tuesday", "Thursday",
                                                           "Saturday"]))
    assert all(s.date.weekday() != 5 for s in plan.all_sessions())


# ------------------------------------------------------------------ coach

def test_the_coach_sees_whats_coming_up(catalog):
    repo = InMemoryRepository()
    plan = _plan(catalog, 4)
    events.add_events(plan, [_climb(TUESDAY)])
    state = athlete_state.build(repo, catalog, UserModel(), plan, today=MONDAY)
    block = state.prompt_block()
    assert "Coming up" in block and "bouldering" in block and "2026-12-01" in block


def test_a_sport_named_in_french_loads_the_same_muscles_as_in_english():
    # A planned sport comes in the athlete's own words, in either language the app speaks.
    pairs = [("climbing", "escalade"), ("running", "course à pied"), ("swimming", "natation"),
             ("cycling", "sortie vélo"), ("hiking", "randonnée"), ("rowing", "aviron")]
    for en, fr in pairs:
        a = events.make_event(activity=en, day="wednesday", today=MONDAY)
        b = events.make_event(activity=fr, day="wednesday", today=MONDAY)
        assert a.muscles and a.muscles == b.muscles, (en, fr)


def test_a_sport_nobody_listed_still_loads_the_body_unless_easy():
    # Guessing "loads nothing" would leave the workouts next to it untouched.
    odd = events.make_event(activity="kitesurf", day="wednesday", intensity="hard", today=MONDAY)
    assert {"quadriceps", "lats", "chest"} <= set(odd.muscles)
    easy = events.make_event(activity="kitesurf", day="wednesday", intensity="easy",
                             today=MONDAY)
    assert easy.muscles == []
    for calm in ("yoga", "walk with friends", "balade en forêt", "stretching"):
        assert events.make_event(activity=calm, day="wednesday", today=MONDAY).muscles == []
    # Named muscles are taken as said.
    named = events.make_event(activity="kitesurf", day="wednesday", muscles=["legs"],
                              today=MONDAY)
    assert "chest" not in named.muscles and "quadriceps" in named.muscles


BASE_ENV = {
    "DATABASE_URL": "memory://",
    "APP_TOKEN": "test-token",
    "LLM_PROVIDER": "anthropic",
    "ANTHROPIC_API_KEY": "",
    "GOOGLE_API_KEY": "",
    "MISTRAL_API_KEY": "",
}


@pytest.fixture
def client():
    os.environ.update(BASE_ENV)
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    from app.main import create_app

    c = TestClient(create_app())
    c.headers["Authorization"] = f"Bearer {os.environ['APP_TOKEN']}"
    yield c
    for k in BASE_ENV:
        os.environ.pop(k, None)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def _api_plan(days: int = 4):
    from app.coach import plan_service
    from app.container import get_container

    c = get_container()
    user = UserModel(days_per_week=days, goals=["hypertrophy"], equipment=GEAR)
    c.repo.save_user_model(user)
    return plan_service.create_plan(c.repo, c.catalog, user, weeks=4)


def test_api_refuses_a_past_day(client):
    plan = _api_plan()
    r = client.post(f"/plans/{plan.id}/events",
                    json={"activity": "bouldering", "date": "2020-01-01"})
    assert r.status_code == 422




def test_without_a_model_a_day_changes_nothing_and_says_so(client):
    from app.container import get_container

    c = get_container()
    plan = _api_plan()
    first = plan.start_date()
    assert first is not None
    r = client.post(f"/plans/{plan.id}/events", json={
        "activity": "away", "date": (first + timedelta(days=1)).isoformat(),
        "unavailable": True})
    assert r.status_code == 503 and "nothing has changed" in r.text
    assert c.repo.get_plan(plan.id).events == []  # type: ignore[union-attr]
    ctx = ToolContext(repo=c.repo, catalog=c.catalog, memory=None, user_id=SINGLE_USER_ID,
                      conversation_id="main",
                      plan_provider=lambda: c.repo.get_plan(plan.id))
    out = execute_tool("plan_event", {"activity": "away", "unavailable": True, "date": (
        first + timedelta(days=1)).isoformat()}, ctx)
    assert not out["ok"] and "nothing changed" in out["detail"]
