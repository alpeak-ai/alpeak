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

REPO = Path(__file__).resolve().parents[3]
PICTURES = REPO / "apps" / "web" / "public" / "exercises"
EXERCISE_DB = REPO / "packages" / "exercise-db"


def test_every_exercise_has_a_short_how_to():
    for ex in get_catalog().everything():
        assert 1 <= len(ex.instructions) <= 3, ex.id
        for step in ex.instructions:
            assert 10 <= len(step) <= 300 and step[-1] in ".!?", (ex.id, step)
            assert not re.search(r"(recommended|prescribed) amount|is your starting position",
                                 step, re.IGNORECASE), (ex.id, step)
        assert ex.cue is None or 5 < len(ex.cue) <= 140, ex.id


def test_every_exercise_names_its_most_common_mistake():
    """One short line, our own writing (packages/exercise-db/how_to_mistakes.py), never the
    key cue said again."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("how_to_mistakes", EXERCISE_DB / "how_to_mistakes.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for ex in get_catalog().everything():
        assert ex.mistake and ex.mistake == mod.MISTAKES[ex.id], ex.id
        assert 10 <= len(ex.mistake) <= 110 and ex.mistake[-1] == ".", (ex.id, ex.mistake)
        assert ex.mistake != ex.cue, ex.id


def test_where_to_feel_it_reads_plainly():
    """From the muscles the catalog lists: the main ones, then at most two helpers, never
    a squat's lower back (feeling it there means form is slipping)."""
    from app.i18n_content import feel_it_in

    assert feel_it_in(["quadriceps"], ["glutes", "hamstrings", "lower back"]) == (
        "the front of your thighs, and a little in your glutes and the back of your thighs")
    assert feel_it_in(["lower back"], ["glutes"]) == "your lower back, and a little in your glutes"
    assert feel_it_in(["chest"], []) == "your chest"
    assert feel_it_in([], ["glutes"]) is None
    for ex in get_catalog().everything():
        if ex.primary_muscles:
            assert feel_it_in(ex.primary_muscles, ex.secondary_muscles), ex.id


def _written_how_tos() -> dict[str, tuple[list[str], str | None]]:
    import importlib.util

    out: dict[str, tuple[list[str], str | None]] = {}
    for name, attr in (("how_to_more", "HOW_TO_MORE"), ("curated_how_to", "HOW_TO")):
        spec = importlib.util.spec_from_file_location(name, EXERCISE_DB / f"{name}.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        out.update(getattr(mod, attr))
    return out


def test_every_how_to_is_our_own_writing():
    """free-exercise-db's instruction text was copied from Bodybuilding.com and is not free
    to use (packages/exercise-db/README.md, AGENTS.md rule 10). Every exercise's steps come
    from text written for this project: curated_how_to.py, how_to_more.py, or the curated
    entries' own steps in curated_exercises.json."""
    import json

    written = _written_how_tos()
    curated = {e["id"]: e for e in json.loads((EXERCISE_DB / "curated_exercises.json").read_text())}
    for ex in get_catalog().everything():
        if ex.id in written:
            assert ex.instructions == written[ex.id][0], ex.id
        else:
            assert ex.id in curated and ex.instructions == curated[ex.id]["instructions"], ex.id


def test_the_planners_usual_picks_have_a_written_cue():
    curated = [ex for ex in get_catalog().everything() if ex.id in {
        "goblet_squat", "romanian_deadlift", "push_up", "dumbbell_bench_press",
        "lat_pulldown", "plank", "seated_cable_row", "reverse_lunge"}]
    assert len(curated) == 8 and all(ex.cue for ex in curated)


def test_names_read_plainly():
    for ex in get_catalog().everything():
        assert not re.search(r" - |[()/]", ex.name), ex.name
    names = {ex.id: ex.name for ex in get_catalog().everything()}
    assert names["hyperextensions_with_no_hyperextension_bench"] == "Partner-Held Back Extension"


def test_no_exercise_pictures():
    """free-exercise-db's pictures were copied from elsewhere and are not free to use
    (packages/exercise-db/README.md), so the app ships none."""
    assert not PICTURES.exists()
    assert "image_source" not in get_catalog().everything()[0].model_dump()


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


def test_the_how_to_says_which_way_the_palms_face(client):
    """Thib (2026-12-24): "not clear neither from the description or the image if it's under
    grip or over grip on the bar". In every language, for every grip in the catalog."""
    from app import i18n, i18n_content

    assert client.get("/exercises/wide_grip_lat_pulldown").json()["grip"] == \
        "Overhand, palms facing away from you."
    assert client.get("/exercises/chin_up").json()["grip"] == "Underhand, palms facing you."
    assert client.get("/exercises/barbell_back_squat").json()["grip"] is None
    grips = {ex.grip for ex in get_catalog().everything() if ex.grip}
    assert len(grips) > 20
    for locale in i18n.SUPPORTED:
        with i18n.use(locale):
            said = {g: i18n_content.grip(g) for g in grips}
        assert all(said.values()), (locale, [g for g, s in said.items() if not s])
        if locale != i18n.SOURCE:
            assert not set(said.values()) & {i18n_content.grip(g) for g in grips}, locale


def test_every_grip_is_for_an_exercise_that_exists():
    import importlib.util

    spec = importlib.util.spec_from_file_location("grips", EXERCISE_DB / "grips.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert {ex.id: ex.grip for ex in get_catalog().everything() if ex.grip} == mod.GRIPS
