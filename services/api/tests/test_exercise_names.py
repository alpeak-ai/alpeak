"""Exercise names as people say them at the gym, and the search that finds them.

Thib, mid-workout, 2026-12-31: typed "Shoulder press" and couldn't find the ordinary
machine; it was eighth, as "Machine Shoulder, Military Press".
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app import clock, i18n, i18n_content
from app.coach import ad_hoc, planner
from app.coach.extractors import E1RMExtractor, ExtractionContext
from app.data.exercise_db import current_name, get_catalog
from app.models import Exercise, Observation, ObservationKind
from app.routers.profile import search_exercises


def _found(q: str, locale: str = "en") -> list[str]:
    with i18n.use(locale):
        return [h.id for h in search_exercises(q, 12, "me")]


@pytest.mark.parametrize(("locale", "q"), [
    ("en", "Shoulder press"), ("fr", "développé épaules"), ("fr", "developpe epaules"),
    ("de", "Schulterpresse"), ("it", "shoulder press"),
])
def test_the_usual_machine_is_among_the_first_found(locale, q):
    found = _found(q, locale)
    assert "machine_shoulder_military_press" in found[:2]
    assert found.index("machine_shoulder_military_press") < found.index("leverage_shoulder_press")


@pytest.mark.parametrize(("q", "first"), [
    ("chest press", "machine_chest_press"), ("bench press", "barbell_bench_press"),
    ("squat", "barbell_back_squat"), ("leg press", "leg_press"), ("butterfly", "butterfly"),
    ("leverage shoulder press", "leverage_shoulder_press"),
])
def test_what_most_people_do_comes_first(q, first):
    assert _found(q)[0] == first


def test_a_result_is_never_listed_twice_under_one_name():
    for locale in ("en", "fr", "de", "it"):
        with i18n.use(locale):
            for q in ("press", "squat", "curl", "pompes"):
                names = [h.name for h in search_exercises(q, 50, "me")]
                assert len(names) == len(set(names))


def test_another_name_belongs_to_one_exercise():
    everything = get_catalog().everything()
    names = [planner._norm(e.name) for e in everything]
    others = [o.lower() for e in everything for o in e.also_called]
    assert len(others) == len(set(others))
    assert not {e.name.lower() for e in everything} & set(others)
    assert len(names) == len(set(names))


def _set(name: str, kg: float, days_ago: int, n: int) -> Observation:
    at = clock.now() - timedelta(days=days_ago)
    return Observation(user_id="me", kind=ObservationKind.activity, source="manual",
                       external_id=f"{days_ago}:{n}", timestamp=at, day=at.date(),
                       payload={"type": "set", "exercise_name": name, "reps": 8,
                                "weight_kg": kg, "rpe": 8.0})


def test_what_was_logged_under_the_old_name_still_counts():
    ex: Exercise = get_catalog().get("machine_shoulder_military_press")
    old = "Machine Shoulder, Military Press"
    assert current_name(old) == ex.name == current_name("machine_shoulder,_military_press")
    assert planner._norm("machine_shoulder,_military_press") == planner._norm(ex.name)
    assert ad_hoc.resolve_exercise(get_catalog(), old) is ex
    # A plan saved before the rename reads with today's name.
    assert i18n_content.exercise_name(ex.id, old) == ex.name

    # Sets under both names are one exercise's.
    ctx = ExtractionContext(user_id="me", observations=[
        *(_set(old, 40, 7, n) for n in range(3)), *(_set(ex.name, 42.5, 2, n) for n in range(3))])
    traits = E1RMExtractor().extract(ctx).traits
    assert [t.metadata["exercise"] for t in traits] == [ex.name]
    assert traits[0].metadata["n_sets"] == 6


def test_a_dislike_said_under_the_old_name_still_holds():
    from app.models.structured_profile import never_match

    ex = get_catalog().get("butterfly")
    assert any(never_match(n, ["Butterfly"]) for n in (ex.name, *ex.also_called))
    twin = get_catalog().get("machine_shoulder_military_press")
    assert "Leverage Shoulder Press" in twin.same_as


def test_a_dumbbell_press_offers_the_ordinary_machine_as_a_swap():
    from app.coach import novelty
    from app.models import UserModel

    catalog = get_catalog()
    user = UserModel(id="me", equipment=["barbell", "dumbbell", "machine", "cable", "body only"])
    for planned in ("dumbbell_shoulder_press", "arnold_dumbbell_press"):
        found = [e.id for e in planner.alternatives_for(
            catalog.get(planned), catalog, user, None, novelty.History(), taken=set(),
            focuses=set(), limit=4)]
        assert "machine_shoulder_military_press" in found and "leverage_shoulder_press" not in found
