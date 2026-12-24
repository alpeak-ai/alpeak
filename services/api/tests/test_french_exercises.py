"""Every catalog exercise in French (translation plan, French next steps).

Pinned:
1. every catalog exercise has a French name, as many French how-to steps as the English,
   a French cue when the English has one, and a French common mistake (all written for this
   project, not copied);
2. the how-to answers in French for a French reader, in English otherwise.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import i18n
from app.data.exercise_db import get_catalog
from tests.test_tenancy import OWNER, two_user_client

CURATED = Path(__file__).resolve().parents[3] / "packages" / "exercise-db" / "curated_exercises.json"


def test_every_catalog_exercise_is_in_french():
    fr = json.loads((i18n.LOCALES_DIR / "fr" / "exercises.json").read_text(encoding="utf-8"))
    catalog = get_catalog()
    curated = {entry["id"] for entry in json.loads(CURATED.read_text(encoding="utf-8"))}
    ids = {ex.id for ex in catalog.everything()}
    assert curated <= ids
    assert set(fr) <= ids, "French entry for an exercise the catalog doesn't have"
    for ex in catalog.everything():
        own = fr.get(ex.id, {})
        assert own.get("name"), ex.id
        assert len(own.get("steps", [])) == len(ex.instructions[:3]), ex.id
        assert bool(own.get("cue")) == bool(ex.cue), ex.id
        assert bool(own.get("mistake")) == bool(ex.mistake), ex.id


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield from two_user_client()


def test_the_how_to_is_in_french(client):
    fr = client.get("/exercises/sit_to_stand", headers={**OWNER, "Accept-Language": "fr"}).json()
    assert fr["name"] == "Assis-debout" and fr["steps"][0].startswith("Assieds-toi")
    en = client.get("/exercises/sit_to_stand", headers=OWNER).json()
    assert en["steps"][0].startswith("Sit near the front")
    cue = client.get("/exercises/goblet_squat", headers={**OWNER, "Accept-Language": "fr"}).json()["cue"]
    assert cue == "Garde le poids près de la poitrine."


def test_the_mistake_and_where_to_feel_it_are_in_the_readers_language(client):
    en = client.get("/exercises/goblet_squat", headers=OWNER).json()
    fr = client.get("/exercises/goblet_squat", headers={**OWNER, "Accept-Language": "fr"}).json()
    assert en["mistake"] and fr["mistake"] and en["mistake"] != fr["mistake"]
    assert en["feel"].startswith("the front of your thighs")
    assert fr["feel"].startswith("l’avant des cuisses")
