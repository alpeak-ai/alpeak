"""Progress in everyday life (app/coach/everyday.py): what they'd like to feel, rated after
their first workout and near the end of each plan."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import features
from app.coach import check_ins, everyday, plan_service
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import SessionStatus, UserModel

from .sources import client  # noqa: F401 (fixture)

MONDAY = date(2026, 11, 2)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture
def member():
    repo = InMemoryRepository()
    user = UserModel(user_id="u1", days_per_week=3, goals=["hypertrophy"], equipment=GEAR)
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, get_catalog(), user, start=MONDAY)
    return repo, plan


def _first_done(repo, plan) -> date:
    first = min(plan.all_sessions(), key=lambda s: s.date)

    def _do(p):
        next(s for s in p.all_sessions() if s.id == first.id).status = SessionStatus.done

    plan_service.update_plan(repo, plan.id, _do)
    return first.date


def test_asked_the_day_after_the_first_workout_then_near_the_end_of_the_plan(member):
    repo, plan = member

    def ask(day):
        return everyday.ask(repo, repo.get_user_model("u1"), day)

    assert ask(MONDAY + timedelta(days=3)) is None, "no workout done yet"
    first = _first_done(repo, plan)
    assert ask(first) is None, "not on top of the first workout"
    start = first + timedelta(days=1)
    assert ask(start) == "pick"

    everyday.rate(repo, "u1", {"stairs": 2, "sleep": 3}, start)
    last_week = check_ins.last_week(repo.get_plan(plan.id))[0]
    assert ask(start) is None and ask(last_week - timedelta(days=1)) is None
    assert ask(last_week) == "again"
    everyday.rate(repo, "u1", {"stairs": 4, "sleep": 3}, last_week)
    assert ask(last_week + timedelta(days=1)) is None


def test_ratings_are_kept_and_an_area_left_out_is_dropped(member):
    repo, _ = member
    everyday.rate(repo, "u1", {"stairs": 2, "sleep": 3}, MONDAY)
    everyday.rate(repo, "u1", {"stairs": 1, "sleep": 3}, MONDAY)  # changed their mind that day
    user = everyday.rate(repo, "u1", {"stairs": 4, "mood": 3}, MONDAY + timedelta(days=30))
    assert [(a.area, [r.score for r in a.ratings]) for a in user.everyday] == [
        ("stairs", [1, 4]), ("mood", [3])]
    note = everyday.note(user)
    assert "climbing stairs: bad (2026-11-02), then good (2026-12-02)" in note
    for wrong in ({}, {"stairs": 1, "sleep": 1, "mood": 1}, {"abs": 3}, {"stairs": 6}):
        with pytest.raises(ValueError):
            everyday.rate(repo, "u1", wrong, MONDAY)


def test_the_coach_and_the_programme_writer_hear_nothing_until_they_pick():
    assert everyday.note(UserModel(user_id="u1")) == ""


def test_the_routes_follow_the_switch(client):  # noqa: F811
    from app.container import get_container

    repo = get_container().repo
    features.set_everyone(repo, everyday.FEATURE, "off")
    assert client.get("/everyday").status_code == 404
    features.set_everyone(repo, everyday.FEATURE, "on")
    assert client.get("/everyday").json() == {"ask": None, "areas": []}
    out = client.put("/everyday", json={"scores": {"stairs": 2}})
    assert out.status_code == 200 and out.json()["areas"][0]["ratings"][0]["score"] == 2
    assert client.put("/everyday", json={"scores": {"stairs": 9}}).status_code == 422
    assert client.get("/everyday").json()["areas"][0]["area"] == "stairs"
