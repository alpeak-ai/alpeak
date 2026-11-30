"""Every exercise has a how-to and a plain name (packages/exercise-db, GET /exercises/{id}).

First outside tester (2026-11-29): "I didn't know how to do half of these", and names
like "Hyperextensions With No Hyperextension Bench". No mocks: the real catalog and app.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.data.exercise_db import get_catalog

PICTURES = Path(__file__).resolve().parents[3] / "apps" / "web" / "public" / "exercises"


def test_every_exercise_has_a_short_how_to():
    for ex in get_catalog().all():
        assert 1 <= len(ex.instructions) <= 3, ex.id
        for step in ex.instructions:
            assert 10 <= len(step) <= 300 and step[-1] in ".!?", (ex.id, step)
            assert not re.search(r"(recommended|prescribed) amount|is your starting position",
                                 step, re.IGNORECASE), (ex.id, step)
        assert ex.cue is None or 5 < len(ex.cue) <= 140, ex.id


def test_the_planners_usual_picks_have_a_written_cue():
    curated = [ex for ex in get_catalog().all() if ex.id in {
        "goblet_squat", "romanian_deadlift", "push_up", "dumbbell_bench_press",
        "lat_pulldown", "plank", "seated_cable_row", "reverse_lunge"}]
    assert len(curated) == 8 and all(ex.cue for ex in curated)


def test_names_read_plainly():
    for ex in get_catalog().all():
        assert not re.search(r" - |[()/]", ex.name), ex.name
    names = {ex.id: ex.name for ex in get_catalog().all()}
    assert names["hyperextensions_with_no_hyperextension_bench"] == "Partner-Held Back Extension"


def test_no_exercise_pictures():
    """free-exercise-db's pictures were copied from elsewhere and are not free to use
    (packages/exercise-db/README.md), so the app ships none."""
    assert not PICTURES.exists()
    assert "image_source" not in get_catalog().all()[0].model_dump()


@pytest.fixture
def client():
    env = {"DATABASE_URL": "memory://", "APP_TOKEN": "test-token", "LLM_PROVIDER": "offline"}
    os.environ.update(env)
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    from app.main import create_app

    c = TestClient(create_app())
    c.headers["Authorization"] = "Bearer test-token"
    yield c
    for k in env:
        os.environ.pop(k, None)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def test_how_to_endpoint(client):
    body = client.get("/exercises/goblet_squat").json()
    assert body["name"] == "Goblet Squat" and len(body["steps"]) == 3 and body["cue"]
    assert "image" not in body
    assert client.get("/exercises/not_an_exercise").status_code == 404
