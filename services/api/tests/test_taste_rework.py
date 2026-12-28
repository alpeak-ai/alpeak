"""Profile likes rework the programme only when the athlete chooses to
(app/coach/taste_rework.py, GET/POST /plans/{id}/taste-rework): a rework swaps the
workouts still to do toward what they like, leaves done ones alone, and Undo puts it back."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from app import clock
from app.models import SINGLE_USER_ID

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


def _container():
    from app.container import get_container

    return get_container()


def _declare(client, key, value):
    r = client.post("/profile/traits", json={"key": key, "value": value})
    assert r.status_code == 200, r.text


def _plan(client):
    from app.coach import plan_service

    _declare(client, "equipment_access", ["barbell", "dumbbell", "cable", "machine", "body only"])
    c = _container()
    user = c.repo.get_user_model(SINGLE_USER_ID)
    user.days_per_week = 3
    user.goals = ["strength"]
    c.repo.save_user_model(user)
    return plan_service.create_plan(c.repo, c.catalog, user, start=clock.today())


def _upcoming_gear(plan) -> list[str]:
    c = _container()
    return [c.catalog.get(p.exercise_id).equipment for s in plan.all_sessions()
            if s.date >= clock.today() for p in s.prescriptions if c.catalog.get(p.exercise_id)]


def test_saving_a_like_changes_nothing_until_the_athlete_chooses(client):
    plan = _plan(client)
    assert "barbell" in _upcoming_gear(plan), "a strength plan with a full gym has barbell lifts"
    assert client.get(f"/plans/{plan.id}/taste-rework").json() == {"changes": 0}

    _declare(client, "preferred_equipment", ["dumbbell"])
    _declare(client, "never_equipment", ["barbell"])
    # Saved on Profile: the plan itself hasn't moved.
    assert _container().repo.get_plan(plan.id).version == plan.version
    offered = client.get(f"/plans/{plan.id}/taste-rework").json()["changes"]
    assert offered > 0

    r = client.post(f"/plans/{plan.id}/taste-rework")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["note"].startswith("Your coming workouts have changed")
    after = _container().repo.get_plan(plan.id)
    assert "barbell" not in _upcoming_gear(after)
    assert "dumbbell" in _upcoming_gear(after)
    # Nothing left to rework, so nothing is offered again.
    assert client.get(f"/plans/{plan.id}/taste-rework").json() == {"changes": 0}
    assert client.post(f"/plans/{plan.id}/taste-rework").status_code == 409

    undone = client.post(f"/plans/{plan.id}/undo", params={"version": body["undo_version"]})
    assert undone.status_code == 200, undone.text
    assert "barbell" in _upcoming_gear(_container().repo.get_plan(plan.id))


def test_a_disliked_exercise_leaves_every_workout_still_to_do(client):
    plan = _plan(client)
    c = _container()
    first = min((s for s in plan.all_sessions()), key=lambda s: s.date)
    target = c.catalog.get(next(p.exercise_id for p in first.prescriptions
                                if c.catalog.get(p.exercise_id).movement_pattern is not None))
    _declare(client, "avoided_exercises", [target.name])
    assert client.post(f"/plans/{plan.id}/taste-rework").status_code == 200
    after = c.repo.get_plan(plan.id)
    left = [p.exercise_id for s in after.all_sessions() if s.date >= clock.today()
            for p in s.prescriptions]
    assert target.id not in left


def test_someone_elses_plan_is_not_found(client):
    assert client.get("/plans/nope/taste-rework").status_code == 404
    assert client.post("/plans/nope/taste-rework").status_code == 404
