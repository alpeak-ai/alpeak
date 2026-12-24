"""The catalog's `seated` tag (population.trains_seated.v1): work done from a chair or a
wheelchair, enough of it for a whole plan at home or at a gym. Real catalog, no mocks."""

from __future__ import annotations

from app.data.exercise_db import fits, get_catalog
from app.models import MovementPattern

LEGS = {"quadriceps", "hamstrings", "glutes", "calves", "adductors", "abductors"}


def test_seated_work_never_trains_legs_or_needs_the_floor():
    seated = [ex for ex in get_catalog().everything() if ex.seated]
    assert len(seated) >= 50
    for ex in seated:
        # A chair stretch for the hamstrings or hips stretches the legs, it doesn't train them.
        assert ex.category == "mobility" or not set(ex.primary_muscles) & LEGS, ex.name
        assert not {"bench", "box", "pull-up bar"} & set(ex.needs), ex.name
        assert not any(w in ex.name.lower() for w in ("lying", "on the floor", "standing calf",
                                                       "squat", "lunge")), ex.name


def test_enough_seated_work_for_a_plan_at_home_and_at_a_gym():
    home = ["bands", "body only", "dumbbell"]
    gym = ["barbell", "dumbbell", "machine", "cable", "body only"]
    for kit in (home, gym):
        pool = [ex for ex in get_catalog().everything() if ex.seated and fits(ex, kit)]
        patterns = {ex.movement_pattern for ex in pool}
        assert {MovementPattern.horizontal_push, MovementPattern.horizontal_pull,
                MovementPattern.vertical_push, MovementPattern.isolation} <= patterns, kit
        assert any(ex.category == "cardio" for ex in pool), kit
    assert get_catalog().get("arm_ergometer").seated
    assert get_catalog().get("seated_punches").seated
