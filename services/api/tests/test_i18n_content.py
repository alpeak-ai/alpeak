"""Saved text, shown in the reader's language (app.i18n_content, translation plan PR 4).

Pinned:
1. a decision-trace entry is written again from its rule's template in the reader's
   language, its facts too ("2 reps" -> "2 répétitions", weekdays); the store keeps the
   English it was saved with;
2. one saved before the variant was kept is matched by its English text; one no template
   gives is shown as saved;
3. exercise names and the effort cue follow the reader, the store keeps the saved name;
4. the how-to and the exercise search answer in the reader's language, and find an
   exercise by its English name too;
5. dates, session focus and muscle names (event options, notes) follow the reader.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import i18n, rulebook
from app.data.repository_sql import _dump
from app.i18n_content import STORE
from app.models import Prescription
from app.models.plan import Why
from tests.test_tenancy import OWNER, two_user_client


def test_a_why_is_written_in_the_readers_language():
    w = rulebook.get().rule("dose.hypertrophy.compound.v1").trace(rep_low=8, rep_high=12, in_reserve="2 reps")
    english = w.text
    assert english.startswith("8-12 reps, stopping when you could still do 2 more")
    with i18n.use("fr"):
        shown = w.model_dump()["text"]
        assert shown.startswith("8 à 12 répétitions, en t’arrêtant quand tu pourrais encore en faire 2\u00a0:")
        assert json.loads(w.model_dump_json(context=STORE))["text"] == english
    assert w.model_dump()["text"] == english


def test_variants_old_entries_and_hand_written_ones():
    rule = rulebook.get().rule("goal.bands.v1")
    w = rule.trace("strength")
    assert w.variant == "strength"
    old = Why(rule=w.rule, kind=w.kind, text=w.text, facts=w.facts)  # no variant saved
    by_hand = Why(rule=w.rule, kind=w.kind, text="Built around your race.", facts={})
    with i18n.use("fr"):
        assert w.model_dump()["text"].startswith("Objectif force")
        assert old.model_dump()["text"] == w.model_dump()["text"]
        assert by_hand.model_dump()["text"] == "Built around your race."
    weekdays = next(r for r in rulebook.get().rules if isinstance(r.why, str) and "{weekdays}" in r.why)
    with i18n.use("fr"):
        text = weekdays.trace(weekdays="Monday, Wednesday and Friday").model_dump()["text"]
        assert "lundi, mercredi et vendredi" in text


def test_exercise_names_and_cues_follow_the_reader():
    p = Prescription(exercise_id="push_up", display_name="Push-Up", sets=3, rep_low=8, rep_high=12,
                     intensity_value=2.0)
    assert p.model_dump()["display_name"] == "Push-Up"
    assert p.model_dump()["cue"] == "Bodyweight · stop when you could do 2 to 3 more"
    with i18n.use("fr"):
        out = p.model_dump()
        assert out["display_name"] == "Pompes"
        assert out["cue"] == "Poids du corps · arrête-toi quand tu pourrais en faire encore 2\u00a0ou\u00a03"
        assert json.loads(_dump(p))["display_name"] == "Push-Up"
    unknown = Prescription(exercise_id="no_such_thing", display_name="Sled push")
    with i18n.use("fr"):
        assert unknown.model_dump()["display_name"] == "Sled push"


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield from two_user_client()


def test_how_to_and_search_in_the_readers_language(client):
    fr = {**OWNER, "Accept-Language": "fr"}
    assert client.get("/exercises/push_up", headers=fr).json()["name"] == "Pompes"
    assert client.get("/exercises/push_up", headers=OWNER).json()["name"] == "Push-Up"
    names = [e["name"] for e in client.get("/exercises", params={"q": "pompes"}, headers=fr).json()]
    assert "Pompes" in names
    names = [e["name"] for e in client.get("/exercises", params={"q": "push-up"}, headers=fr).json()]
    assert "Pompes" in names, "the English name still finds it"


def test_vocabulary_in_the_readers_language():
    from datetime import date

    from app.i18n_content import focus_name, muscle_name, short_date

    d = date(2026, 12, 2)  # a Wednesday
    assert (short_date(d), focus_name("upper_body"), muscle_name("quadriceps")) == ("Wed 2 Dec", "upper body", "quads")
    assert focus_name("upper_body (done 2026-11-26)") == "upper body"
    with i18n.use("fr"):
        assert (short_date(d), focus_name("upper_body"), muscle_name("quadriceps")) == (
            "mer. 2 déc.", "haut du corps", "quadriceps")
        assert focus_name("some_new_focus") == "some new focus"
