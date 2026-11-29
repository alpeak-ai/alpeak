"""The You tab's writes over the structured profile (DESIGN.md §5, §13; roadmap PR 4).

Pinned contract:
- GET /profile serves `options`: equipment kinds, gym presets, the coaching-style meanings
  and every capability ladder's rung names, so the pickers never drift from the server.
- GET /exercises?q= searches the catalog by name for the exercise pickers.
- A hand-picked equipment list replaces the gym preset (it becomes the matching preset or
  custom) and the user model's equipment; the three tiers round-trip.
- The never-equipment list can be emptied on the profile screen.
- The rung check stores declared_capabilities in the refiner's shape; declared wins in the
  structured profile and the planning inputs; a bad rung is a 422.
- Dislikes taken off on the profile screen stay off (the intake copy follows), and an
  injury declared or changed with POST /profile/traits updates the planner's injuries.

No mocks: real in-memory repository, real TestClient.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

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


def _repo():
    from app.container import get_container

    return get_container().repo


def _declare(client, key, value):
    r = client.post("/profile/traits", json={"key": key, "value": value})
    assert r.status_code == 200, r.text
    return r.json()


def test_profile_serves_picker_options(client):
    opts = client.get("/profile").json()["options"]
    assert "barbell" in opts["equipment_kinds"] and "body only" in opts["equipment_kinds"]
    assert opts["equipment_presets"]["dumbbells_only"] == ["dumbbell", "body only"]
    assert set(opts["style_meaning"]) == {"push", "novelty", "explanation"}
    pull = next(lad for lad in opts["ladders"] if lad["key"] == "vertical_pull")
    assert pull["rung_names"][3] == "pull-up" and pull["reps_based"] is True
    assert len(opts["ladders"]) == 15
    # Every ladder has an everyday name for the Level screen, never the movement-science one.
    assert pull["title"] == "Pull-ups"
    jargon = {"vertical pull", "hinge", "anti-extension", "olympic", "loaded carry"}
    for lad in opts["ladders"]:
        assert lad["title"], lad["key"]
        assert not any(w in lad["title"].lower() for w in jargon), lad["title"]


def test_exercise_search(client):
    names = [e["name"] for e in client.get("/exercises", params={"q": "bench presses"}).json()]
    assert names and all("bench press" in n.lower() for n in names)
    assert client.get("/exercises", params={"q": "  "}).json() == []
    assert len(client.get("/exercises", params={"q": "curl", "limit": 3}).json()) == 3


def test_hand_picked_equipment_replaces_the_preset(client):
    _declare(client, "equipment_preset", "full_gym")
    _declare(client, "equipment_access", ["dumbbell", "kettlebell"])
    eq = client.get("/profile").json()["structured"]["equipment"]
    assert eq["preset"]["value"] == "custom"
    assert sorted(eq["available"]["value"]) == ["dumbbell", "kettlebell"]
    assert sorted(_repo().get_user_model(SINGLE_USER_ID).equipment) == ["dumbbell", "kettlebell"]

    # Picking the kit of a preset reads as that preset.
    _declare(client, "equipment_access", ["dumbbell", "body only"])
    eq = client.get("/profile").json()["structured"]["equipment"]
    assert eq["preset"]["value"] == "dumbbells_only"


def test_three_tiers_round_trip_and_never_can_be_emptied(client):
    _declare(client, "equipment_access", ["barbell", "dumbbell", "cable", "body only"])
    _declare(client, "preferred_equipment", ["dumbbell"])
    _declare(client, "never_equipment", ["barbell"])
    eq = client.get("/profile").json()["structured"]["equipment"]
    assert eq["preferred"]["value"] == ["dumbbell"]
    assert eq["never"]["value"] == ["barbell"]

    _declare(client, "never_equipment", [])
    eq = client.get("/profile").json()["structured"]["equipment"]
    assert eq["never"]["source"] == "unknown"
    r = client.post("/profile/traits", json={"key": "never_equipment", "value": ["rocks"]})
    assert r.status_code == 422


def test_rung_check_declares_capability(client):
    saved = _declare(client, "declared_capabilities", {"vertical_pull": {"rung": 2, "reps": 6}})
    assert saved["value"]["vertical_pull"] == {
        "rung": 2, "rung_name": "chin-up", "of": 7, "exercise": "chin-up", "reps": 6,
        "source": "declared", "ready": False,
    }
    body = client.get("/profile").json()
    rungs = body["structured"]["capabilities"]["rungs"]
    assert rungs["source"] == "declared"
    assert rungs["value"]["vertical_pull"]["rung"] == 2
    assert "vertical pull" not in body["structured"]["capabilities"]["unknown_families"]["value"]
    assert body["planning_inputs"]["capabilities"]["vertical_pull"]["source"] == "declared"

    for bad in ({"vertical_pull": {"rung": 9}}, {"flying": {"rung": 1}}, ["pull-up"]):
        r = client.post("/profile/traits", json={"key": "declared_capabilities", "value": bad})
        assert r.status_code == 422, bad


def test_dislike_taken_off_stays_off(client):
    repo = _repo()
    user = repo.get_user_model(SINGLE_USER_ID)
    user.dislikes = ["burpees", "lunges"]
    repo.save_user_model(user)
    _declare(client, "avoided_exercises", ["lunges"])
    ex = client.get("/profile").json()["structured"]["exercises"]
    assert ex["disliked"]["value"] == ["lunges"]
    assert repo.get_user_model(SINGLE_USER_ID).dislikes == ["lunges"]


def test_declared_injuries_update_the_planner(client):
    repo = _repo()
    user = repo.get_user_model(SINGLE_USER_ID)
    user.injuries = ["knee"]
    repo.save_user_model(user)
    _declare(client, "injuries", ["shoulder"])
    assert repo.get_user_model(SINGLE_USER_ID).injuries == ["shoulder"]


def test_sex_is_male_female_or_prefer_not_to_say(client):
    # First outside tester (2026-11-29): Profile took any words for sex.
    assert _declare(client, "sex", "Female")["value"] == "female"
    assert _repo().get_user_model(SINGLE_USER_ID).sex == "female"
    assert _declare(client, "sex", "Prefer not to say")["value"] == "unsaid"
    user = _repo().get_user_model(SINGLE_USER_ID)
    assert user.sex is None and "sex" in user.onboarding_answered
    body = client.get("/profile").json()["structured"]["body"]["sex"]
    assert body["value"] == "unsaid" and body["source"] == "declared"
    assert client.post("/profile/traits", json={"key": "sex", "value": "other"}).status_code == 422
    assert client.post("/profile/traits/sex/correct", json={"value": "x"}).status_code == 422
