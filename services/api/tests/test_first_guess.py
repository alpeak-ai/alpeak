"""A weight on every lift from the first workout (load.first_guess.v1): with nothing known
(no history, no weight given, nothing logged) a weighted lift still gets a light first guess
to start from, shown as a guess and never stored as a starting weight."""

from __future__ import annotations

from datetime import date

import pytest

from app.coach.planner import generate_plan
from app.coach.start_loads import first_guess, loadable
from app.data.exercise_db import get_catalog
from app.models import ExperienceLevel, UserModel

GUESSED = {"barbell", "dumbbell", "kettlebell", "machine", "cable"}


def _plan(equipment: list[str], **over):
    user = UserModel(**{"goals": ["get stronger"], "experience_level": ExperienceLevel.beginner,
                        "days_per_week": 3, "session_minutes": 60, "equipment": equipment,
                        "constraints_asked": True, **over})
    return generate_plan(user, get_catalog(), weeks=4, start=date(2026, 11, 30))


@pytest.mark.parametrize("equipment", [
    ["barbell", "dumbbell", "machine", "cable", "kettlebell", "body only"],
    ["dumbbell"], ["kettlebell", "bands"], ["machine", "cable"],
])
def test_every_weighted_lift_has_a_weight_to_start_from(equipment):
    catalog = get_catalog()
    for s in _plan(equipment).all_sessions():
        for p in s.prescriptions:
            ex = catalog.get(p.exercise_id)
            assert ex is not None
            if loadable(p) and ex.equipment in GUESSED:
                assert p.guess_kg is not None and p.guess_kg > 0, p.display_name
                assert p.start_kg is None
            else:
                assert p.guess_kg is None, p.display_name


def test_the_guess_is_light_and_by_kind_of_lift():
    catalog = get_catalog()
    for s in _plan(["barbell", "dumbbell", "machine", "cable", "kettlebell"]).all_sessions():
        for p in s.prescriptions:
            ex = catalog.get(p.exercise_id)
            if p.guess_kg is None or ex is None:
                continue
            # Light: an empty bar at most, small dumbbells and kettlebells.
            assert p.guess_kg <= 20
            if ex.equipment == "dumbbell":
                assert p.guess_kg <= 10
            if ex.mechanic == "isolation" and ex.equipment == "dumbbell":
                assert p.guess_kg == 4


def test_a_known_weight_replaces_the_guess():
    plan = _plan(["dumbbell"])
    p = next(p for s in plan.all_sessions() for p in s.prescriptions if p.guess_kg)
    p.start_kg = 14.0
    assert first_guess(p) is None and p.guess_kg is None
    assert p.model_dump()["guess_kg"] is None


def test_the_guess_is_sent_with_the_plan():
    plan = _plan(["dumbbell"])
    dumped = plan.model_dump(mode="json")
    guesses = [p["guess_kg"] for b in dumped["blocks"] for w in b["weeks"]
               for s in w["sessions"] for p in s["prescriptions"]]
    assert any(g for g in guesses)
