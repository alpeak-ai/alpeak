"""Away mode (app/coach/away.py): days somewhere else, still training, with what's there.

Pinned contract:
- Every open workout in those days gets exercises that work with the away equipment, keeps
  its sets, and starts without a weight; workouts outside those days don't change.
- Body weight only: nothing left in those workouts needs equipment.
- The change is the event's one option, saved through the plan checks like any change.
- Taking the event off puts the changed workouts back.
- The coach's plan_event tool takes `away_equipment`.

Real catalog, planner, validator and repositories; no mocks.
"""

from __future__ import annotations

import os
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.coach import away
from app.coach.tools import ToolContext, execute_tool
from app.data.exercise_db import fits
from app.models import SINGLE_USER_ID, UserModel

GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]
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


def _plan(days: int = 4):
    from app.coach import plan_service
    from app.container import get_container

    c = get_container()
    user = UserModel(days_per_week=days, goals=["hypertrophy"], equipment=GEAR)
    c.repo.save_user_model(user)
    return plan_service.create_plan(c.repo, c.catalog, user, weeks=4)


def _second_week(plan) -> tuple[date, date]:
    first = plan.start_date()
    assert first is not None
    start = first + timedelta(days=7 - first.weekday())
    return start, start + timedelta(days=6)


def _apply(client, plan_id: str, card: dict) -> dict:
    r = client.post(f"/plans/{plan_id}/adapt/apply", json={
        "ops": card["ops"], "scope": card["scope"], "expected_version": card["expected_version"],
    })
    assert r.status_code == 200, r.text
    return r.json()


def test_kit_names_and_words_map_to_equipment():
    assert away.equipment_for("nothing") == ["body only"]
    assert away.equipment_for("hotel_gym") == ["dumbbell", "bench"]
    assert away.equipment_for("a hotel gym with a few machines") == ["dumbbell", "bench"]
    assert away.equipment_for("je n'aurai rien") == ["body only"]
    assert away.equipment_for("something odd") == ["body only"]


def test_away_with_nothing_changes_only_those_days_and_puts_them_back(client):
    from app.container import get_container

    c = get_container()
    plan = _plan()
    start, end = _second_week(plan)
    before = {s.id: [p.exercise_id for p in s.prescriptions] for s in plan.all_sessions()}
    sets_before = {s.id: sum(p.sets for p in s.prescriptions) for s in plan.all_sessions()}
    r = client.post(f"/plans/{plan.id}/events", json={
        "activity": "At my parents'", "date": start.isoformat(), "end_date": end.isoformat(),
        "kit": "nothing",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    card = body["preview"]
    assert len(card["options"]) == 1 and card["options"][0]["recommended"]
    assert card["expected_version"] == body["plan"]["version"]
    after = _apply(client, plan.id, card)
    inside = [s for w in after["blocks"][0]["weeks"] for s in w["sessions"]
              if start.isoformat() <= s["date"] <= end.isoformat()]
    assert inside
    for s in inside:
        for p in s["prescriptions"]:
            ex = c.catalog.get(p["exercise_id"])
            assert ex is not None and fits(ex, ["body only"]), ex
            assert p["start_kg"] is None
        assert sum(p["sets"] for p in s["prescriptions"]) <= sets_before[s["id"]]
        assert [p["exercise_id"] for p in s["prescriptions"]] != before[s["id"]]
    outside = [s for w in after["blocks"][0]["weeks"] for s in w["sessions"]
               if not start.isoformat() <= s["date"] <= end.isoformat()]
    for s in outside:
        assert [p["exercise_id"] for p in s["prescriptions"]] == before[s["id"]]

    event_id = body["added"][0]["id"]
    gone = client.delete(f"/plans/{plan.id}/events/{event_id}")
    assert gone.status_code == 200, gone.text
    restored = c.repo.get_plan(plan.id)
    assert restored is not None and restored.events == []
    for s in restored.all_sessions():
        assert [p.exercise_id for p in s.prescriptions] == before[s.id]


def test_a_hotel_gym_keeps_dumbbell_work(client):
    from app.container import get_container

    c = get_container()
    plan = _plan(3)
    start, end = _second_week(plan)
    r = client.post(f"/plans/{plan.id}/events", json={
        "activity": "Work trip", "date": start.isoformat(), "end_date": end.isoformat(),
        "kit": "hotel_gym",
    })
    assert r.status_code == 200, r.text
    after = _apply(client, plan.id, r.json()["preview"])
    used = {c.catalog.get(p["exercise_id"]).equipment
            for w in after["blocks"][0]["weeks"] for s in w["sessions"]
            if start.isoformat() <= s["date"] <= end.isoformat() for p in s["prescriptions"]}
    assert used <= {"dumbbell", "body only"} and "dumbbell" in used


def test_the_coach_tool_records_an_away_stretch(client):
    from app.container import get_container

    c = get_container()
    plan = _plan()
    start, end = _second_week(plan)
    ctx = ToolContext(repo=c.repo, catalog=c.catalog, memory=None, user_id=SINGLE_USER_ID,
                      conversation_id="main", garmin=None,
                      plan_provider=lambda: c.repo.get_plan(plan.id))
    out = execute_tool("plan_event", {
        "activity": "Christmas at my parents'", "date": start.isoformat(),
        "end_day": end.isoformat(), "away_equipment": "nothing"}, ctx)
    assert out["ok"], out
    assert "away, training with: body only" in out["described"]
    assert out["options"] and out["options"][0]["kind"] == "away"
    stored = c.repo.get_plan(plan.id)
    assert stored is not None and stored.events[0].equipment == ["body only"]
    assert stored.events[0].originals
