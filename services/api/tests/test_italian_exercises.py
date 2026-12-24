"""Every catalog exercise in Italian (preview language).

Pinned:
1. every catalog exercise has an Italian name, as many Italian how-to steps as the English,
   an Italian cue when the English has one, and an Italian common mistake;
2. the how-to answers in Italian for an Italian reader, in English otherwise.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import i18n
from app.data.exercise_db import get_catalog
from tests.test_tenancy import OWNER, two_user_client


def test_every_catalog_exercise_is_in_italian():
    it = json.loads((i18n.LOCALES_DIR / "it" / "exercises.json").read_text(encoding="utf-8"))
    catalog = get_catalog()
    assert set(it) <= {ex.id for ex in catalog.everything()}, (
        "Italian entry for an exercise the catalog doesn't have"
    )
    for ex in catalog.everything():
        own = it.get(ex.id, {})
        assert own.get("name"), ex.id
        assert len(own.get("steps", [])) == len(ex.instructions[:3]), ex.id
        assert bool(own.get("cue")) == bool(ex.cue), ex.id
        assert bool(own.get("mistake")) == bool(ex.mistake), ex.id


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield from two_user_client()


def test_the_how_to_is_in_italian(client):
    it = client.get("/exercises/sit_to_stand", headers={**OWNER, "Accept-Language": "it"}).json()
    assert it["name"] == "Alzarsi dalla sedia" and it["steps"][0].startswith("Siediti")
    en = client.get("/exercises/sit_to_stand", headers=OWNER).json()
    assert en["steps"][0].startswith("Sit near the front")
    cue = client.get("/exercises/goblet_squat", headers={**OWNER, "Accept-Language": "it"}).json()[
        "cue"
    ]
    assert cue == "Tieni il peso vicino al petto."
