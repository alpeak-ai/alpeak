"""The structured profile (DESIGN.md §5): projection precedence, the three tiers, the
never-lists (declared only, in so many words) and the coaching style dials."""

from __future__ import annotations

from datetime import date

import pytest

from app.coach import planner, structured_profile
from app.coach.profile import ProfileService
from app.coach.profile_refiner import ProfileRefiner, stated_never
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import (
    SINGLE_USER_ID,
    ExperienceLevel,
    ProfileTrait,
    TraitSource,
    TraitStatus,
    UserModel,
    canonical_trait,
    trait_category,
)
from app.models.structured_profile import (
    FieldSource,
    exercise_phrase,
    never_match,
    preset_for,
    style_level,
)


def _trait(key, value, source=TraitSource.declared, status=TraitStatus.active, conf=1.0):
    return ProfileTrait(user_id=SINGLE_USER_ID, key=key, value=value, source=source,
                        confidence=conf, status=status)


# ------------------------------------------------------------------ "never", in so many words
@pytest.mark.parametrize(("message", "gear", "exercises"), [
    ("No barbells ever please", ["barbell"], []),
    ("no machines, ever.", ["machine"], []),
    ("never give me burpees again", [], ["burpees"]),
    ("Please never program dips or lunges in my plan", [], ["dips", "lunges"]),
    ("don't ever give me the leg press, it hurts my back", [], ["leg press"]),
    ("I never want to do Bulgarian split squats", [], ["Bulgarian split squats"]),
    ("no deadlifts ever", [], ["deadlifts"]),
    # A habit, a history, a preference or a loose "no X ever" is not a never.
    ("I never skip leg day", [], []),
    ("I've never done deadlifts", [], []),
    ("I prefer dumbbells or machines over barbells", [], []),
    ("I'd rather not use barbells", [], []),
    ("no rest days ever", [], []),
])
def test_stated_never(message, gear, exercises):
    assert stated_never(message) == (gear, exercises)


def test_stated_never_is_declared_and_merges():
    repo = InMemoryRepository()
    refiner = ProfileRefiner(ProfileService(repo))
    refiner.record_stated_preferences("never give me burpees", SINGLE_USER_ID)
    refiner.record_stated_preferences("and please never program dips", SINGLE_USER_ID)
    refiner.record_stated_preferences("No barbells ever", SINGLE_USER_ID)

    ex = ProfileService(repo).get_trait("never_exercises")
    assert ex is not None and ex.source == TraitSource.declared
    assert ex.value == ["burpees", "dips"]
    assert ProfileService(repo).get_trait("never_equipment").value == ["barbell"]
    inputs = ProfileService(repo).get_planning_inputs(SINGLE_USER_ID)
    assert inputs.never_equipment == ["barbell"]
    assert inputs.never_exercises == ["burpees", "dips"]


def test_preference_does_not_touch_the_never_list():
    repo = InMemoryRepository()
    ProfileRefiner(ProfileService(repo)).record_stated_preferences(
        "I prefer dumbbells or machines over barbells", SINGLE_USER_ID,
    )
    sp = structured_profile.project(UserModel(), repo.list_traits(SINGLE_USER_ID))
    assert sp.equipment.preferred.value == ["dumbbell", "machine"]
    assert not sp.equipment.never.known


def test_inferred_never_list_is_ignored():
    """Only the athlete makes something a hard exclusion: a chat inference under the
    never keys (the analyzer guessing) is never used."""
    traits = [
        _trait("never_equipment", ["barbell"], TraitSource.inferred_chat, TraitStatus.candidate, 0.6),
        _trait("never_exercises", ["squat"], TraitSource.inferred_chat, TraitStatus.active, 0.9),
    ]
    sp = structured_profile.project(UserModel(), traits)
    assert not sp.equipment.never.known and not sp.exercises.never.known
    assert structured_profile.never_equipment(traits) == []
    assert structured_profile.never_exercises(traits) == []


def test_never_keys_have_aliases_and_a_category():
    assert canonical_trait("excluded_equipment", ["barbell"]) == ("never_equipment", ["barbell"])
    assert canonical_trait("banned_exercises", ["dips"]) == ("never_exercises", ["dips"])
    assert canonical_trait("dislikes", ["burpees"]) == ("avoided_exercises", ["burpees"])
    assert trait_category("never_equipment") == "preferences"
    assert trait_category("coaching_push") == "preferences"
    assert trait_category("comfort_zone_exercises") == "history"


# ------------------------------------------------------------------ matching
def test_never_match_covers_variations_not_lookalikes():
    assert exercise_phrase("Bench Presses") == "bench press"
    assert never_match("Barbell Back Squat", ["squats"]) == "squats"
    assert never_match("Dumbbell Goblet Squat", ["squat"]) == "squat"
    assert never_match("Burpee", ["burpees"]) == "burpees"
    assert never_match("Dips - Triceps Version", ["dips"]) == "dips"
    assert never_match("Squat Jerk", ["jerk chicken"]) is None
    assert never_match("Barbell Deadlift", ["dips"]) is None


def test_constraints_exclude_never_items_everywhere():
    catalog = get_catalog()
    from app.models import PlanningInputs

    inputs = PlanningInputs(never_equipment=["barbell"], never_exercises=["lunge"],
                            preferred_equipment=["barbell", "dumbbell"])
    c = planner._constraints_for(UserModel(), inputs)
    assert c.preferred_equipment == ("dumbbell",)  # never beats prefer
    for ex in catalog.all():
        if ex.equipment == "barbell" or "lunge" in ex.name.lower():
            assert not c.allows(ex), ex.name


# ------------------------------------------------------------------ projection
def test_precedence_declared_trait_then_intake_then_measured():
    user = UserModel(session_minutes=45, days_per_week=3, goals=["hypertrophy"],
                     experience_level=ExperienceLevel.intermediate)
    measured = [
        _trait("session_minutes", 60, TraitSource.inferred_activity),
        _trait("avg_sessions_per_week", 4.2, TraitSource.inferred_activity),
    ]
    sp = structured_profile.project(user, measured)
    assert (sp.schedule.session_minutes.value, sp.schedule.session_minutes.source) == (
        45, FieldSource.declared)
    assert sp.schedule.days_per_week.value == 3

    declared = [*measured, _trait("session_minutes", 30)]
    sp = structured_profile.project(user, declared)
    assert sp.schedule.session_minutes.value == 30  # the You tab beats the intake answer

    sp = structured_profile.project(UserModel(), measured)
    assert (sp.schedule.session_minutes.value, sp.schedule.session_minutes.source) == (
        60, FieldSource.measured)
    assert sp.schedule.days_per_week.value == 4.2
    assert "schedule.session_minutes" not in sp.unknown
    assert "goals.primary" in sp.unknown


def test_rejected_traits_never_show():
    traits = [_trait("session_minutes", 60, TraitSource.inferred_activity,
                     TraitStatus.rejected)]
    sp = structured_profile.project(UserModel(), traits)
    assert not sp.schedule.session_minutes.known


def test_equipment_tiers_and_preset():
    user = UserModel(equipment=["dumbbell"])
    traits = [_trait("preferred_equipment", ["dumbbell", "barbell"]),
              _trait("never_equipment", ["barbell"])]
    sp = structured_profile.project(user, traits)
    assert sp.equipment.available.value == ["dumbbell"]
    assert sp.equipment.preset.value == "dumbbells_only"
    assert sp.equipment.preferred.value == ["dumbbell"]
    assert sp.equipment.never.value == ["barbell"]

    sp = structured_profile.project(user, [_trait("equipment_preset", "home_gym")])
    assert sp.equipment.preset.value == "home_gym"
    assert "barbell" in sp.equipment.available.value
    assert preset_for(["barbell", "dumbbell", "machine", "cable", "kettlebell"]) == "full_gym"
    assert preset_for(["dumbbell", "cable"]) == "custom"


def test_exercise_tiers():
    user = UserModel(dislikes=["burpees"])
    traits = [
        _trait("liked_exercises", ["Hip Thrust"]),
        _trait("never_exercises", ["Dips"]),
        _trait("avoided_exercises", ["dips", "lunges"], TraitSource.inferred_chat,
               TraitStatus.candidate, 0.6),
        _trait("comfort_zone_exercises", ["Lat Pulldown"], TraitSource.inferred_activity),
    ]
    sp = structured_profile.project(user, traits)
    assert sp.exercises.liked.value == ["Hip Thrust"]
    assert sp.exercises.never.value == ["Dips"]
    assert sp.exercises.disliked.value == ["burpees", "lunges"]  # never isn't repeated
    assert sp.exercises.comfort_zone.source == FieldSource.measured


def test_coaching_style_defaults_to_moderate():
    sp = structured_profile.project(UserModel(), [])
    assert sp.coaching_style.push.value == "moderate"
    assert sp.coaching_style.push.source == FieldSource.default
    sp = structured_profile.project(UserModel(), [_trait("coaching_push", "push me hard")])
    assert (sp.coaching_style.push.value, sp.coaching_style.push.source) == (
        "high", FieldSource.declared)
    assert style_level(0) is not None and style_level("banana") is None


def test_soreness_is_dated():
    user = UserModel(sore_regions={"knee": "2026-11-20"})
    assert structured_profile.project(user, [], today=date(2026, 11, 21)).body.soreness.known
    assert not structured_profile.project(user, [], today=date(2026, 12, 1)).body.soreness.known


def test_prompt_lines_say_never_and_style():
    user = UserModel(goals=["hypertrophy"], equipment=["dumbbell", "barbell"])
    traits = [_trait("never_equipment", ["barbell"]), _trait("never_exercises", ["burpees"])]
    text = "\n".join(structured_profile.render_for_prompt(structured_profile.project(user, traits)))
    assert "NEVER barbell (hard exclusion)" in text
    assert "NEVER burpees (hard exclusion)" in text
    assert "Coaching style: push moderate" in text
    assert "Not known yet:" in text


def test_usable_equipment():
    assert structured_profile.usable_equipment(None, []) is None
    assert structured_profile.usable_equipment(["dumbbell"], []) == ["dumbbell"]
    assert "barbell" not in structured_profile.usable_equipment(None, ["barbell"])
    assert structured_profile.usable_equipment(["barbell"], ["barbell"]) == ["body only"]
