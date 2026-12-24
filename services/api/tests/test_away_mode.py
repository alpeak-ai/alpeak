"""Away mode (app/coach/away.py): days somewhere else, still training, with what's there.

Pinned contract:
- A workout away gets exercises that work with the away equipment and keeps its sets.
- Body weight only: nothing left in it needs equipment.
(Which days are away is the week writer's: tests/test_week_writer*.py.)

Real catalog, planner, validator and repositories; no mocks.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from app.coach import away
from app.data.exercise_db import fits
from app.models import UserModel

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


def test_kit_names_and_words_map_to_equipment():
    assert away.equipment_for("nothing") == ["body only"]
    assert away.equipment_for(["dumbbells", "bench"]) == ["bench", "dumbbell"]
    # Not an answer any more (nobody knows what a hotel gym has); older phones still send it.
    assert "hotel_gym" not in away.KITS
    assert away.equipment_for("hotel_gym") == ["dumbbell", "bench"]
    assert away.equipment_for("something odd") == ["body only"]




@pytest.mark.parametrize(("kit", "allowed", "kept"), [
    ("nothing", {"body only"}, None),
    (["dumbbells", "bench"], {"dumbbell", "body only"}, "dumbbell"),
])
def test_a_workout_away_works_with_what_is_there(client, kit, allowed, kept):
    from app.coach import novelty
    from app.coach.profile import ProfileService
    from app.container import get_container

    c = get_container()
    plan = _plan(3)
    user = c.repo.get_user_model(plan.user_id)
    inputs = ProfileService(c.repo).get_planning_inputs(plan.user_id)
    s = plan.all_sessions()[0]
    new = away.adapt_session(s, c.catalog, away.equipment_for(kit), user, inputs,
                             novelty.history_for([], user, c.catalog), rationale="away")
    assert new
    used = {c.catalog.get(p.exercise_id).equipment for p in new}
    assert used <= allowed and (kept is None or kept in used)
    assert all(fits(c.catalog.get(p.exercise_id), away.equipment_for(kit)) for p in new)
    # Sets of an exercise that can't be done there go to a similar one, never past 4 sets.
    before = {p.exercise_id: p.sets for p in s.prescriptions}
    assert sum(p.sets for p in new) <= sum(before.values())
    assert all(p.sets <= max(away.MAX_HOST_SETS, max(before.values())) for p in new)



def test_an_exercise_takes_over_sets_only_up_to_four():
    """On a trip, an exercise that can't be done hands its sets to a similar one there,
    which stops at 4: Thib's row came back at 6 sets after a no-equipment trip (a row and
    a pull-up, 3 sets each, on one exercise)."""
    from datetime import date

    from app.coach import novelty
    from app.coach.planner import generate_plan
    from app.data.exercise_db import get_catalog

    catalog = get_catalog()
    user = UserModel(days_per_week=3, goals=["hypertrophy"], session_minutes=75,
                     equipment=["barbell", "dumbbell", "cable", "machine", "body only"])
    plan = generate_plan(user, catalog, weeks=4, start=date(2026, 1, 5))
    hosts = []
    for s in plan.all_sessions()[:3]:
        for kit in ("nothing", "bands", "dumbbells", ["dumbbells", "bench"]):
            new = away.adapt_session(s, catalog, away.equipment_for(kit), user, None,
                                     novelty.history_for([], user, catalog), rationale="away")
            hosts += [p for p in new or [] if len(p.stands_for) > 1]
    assert hosts, "a trip workout where one exercise takes over another's sets"
    assert all(p.sets <= 4 for p in hosts)
