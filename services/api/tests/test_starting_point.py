"""Goal kinds, where the athlete starts from, and a return after birth (DESIGN.md §5, §7).

One goal vocabulary (app/models/goal.py) that free text, onboarding taps and any reader map
onto; optional height, weight and day-to-day activity, each with one validator; pregnancy
still goes to the midwife, a return after birth is coached. Keyless, no mocks.
"""

from __future__ import annotations

import pytest

from app.coach import goal_copy, onboarding, red_flags, rest
from app.coach.intake import IntakeTurn, apply_updates
from app.data.repository import InMemoryRepository
from app.models import SINGLE_USER_ID
from app.models.body import (
    ActivityLevel,
    LifeStage,
    parse_measurements,
    valid_activity_level,
    valid_body_mass_kg,
    valid_height_cm,
)
from app.models.goal import GOAL_BAND, GOAL_TEXT, GoalKind, parse_goal_kind


@pytest.mark.parametrize("kind", list(GoalKind))
def test_every_goal_kind_reads_back_from_its_own_text(kind):
    assert rest.goal_kind(GOAL_TEXT[kind]) == kind
    assert rest.goal_band(GOAL_TEXT[kind]) == GOAL_BAND[kind]


@pytest.mark.parametrize("text,kind", [
    ("get back in shape after having a baby", GoalKind.after_birth),
    ("lose the baby weight", GoalKind.after_birth),
    ("stay strong and independent, keep my balance", GoalKind.health),
    ("keep up with my grandkids", GoalKind.health),
    ("lose weight, I'm 135 kg and very unfit", GoalKind.fat_loss),
    ("lose 5 kg for my wedding", GoalKind.fat_loss),
    ("lose fat and get strong", GoalKind.strength),
    ("get fitter", GoalKind.fitness),
    ("look good on the beach", GoalKind.muscle),
])
def test_goal_words_pick_the_kind(text, kind):
    assert rest.goal_kind(text) == kind


def test_a_goal_kind_parses_from_its_value_only():
    assert parse_goal_kind("fat loss") == GoalKind.fat_loss
    assert parse_goal_kind("after_birth") == GoalKind.after_birth
    assert parse_goal_kind("get huge") is None


@pytest.mark.parametrize("text,weight,height", [
    ("170 cm, 80 kg", 80.0, 170.0),
    ("1m70 and 80kg", 80.0, 170.0),
    ("1.65m 135kg", 135.0, 165.0),
    ("5'10 210 lbs", 95.3, 178.0),
    ("13 stone 4, 5 ft 4", 84.4, 163.0),
    ("about 90", None, None),  # no unit: never guessed
    ("900 kg 30 cm", None, None),  # not a body
])
def test_measurements_are_read_with_their_units(text, weight, height):
    assert parse_measurements(text) == (weight, height)


def test_validators_drop_what_is_not_plausible():
    assert valid_body_mass_kg(72.24) == 72.2
    assert valid_body_mass_kg("80,5") == 80.5
    assert valid_body_mass_kg(12) is None and valid_body_mass_kg(True) is None
    assert valid_height_cm(171.4) == 171.0 and valid_height_cm(300) is None
    assert valid_activity_level("Inactive") == ActivityLevel.inactive
    assert valid_activity_level("couch") is None


def test_typed_height_weight_and_activity_fill_their_steps():
    repo = InMemoryRepository()
    user = repo.get_user_model(SINGLE_USER_ID)
    turn = IntakeTurn.model_validate({"updates": {
        "goals": ["get back in shape after my baby"], "activity_level": "inactive",
        "height_cm": "165 cm", "body_mass_kg": 400,
    }})
    filled = apply_updates(user, turn.updates)
    assert set(filled) == {"goal", "activity", "body"}
    assert (user.height_cm, user.body_mass_kg) == (165.0, None), "400 kg is dropped"
    assert user.life_stage == LifeStage.after_birth


def test_tapping_the_after_baby_goal_sets_the_life_stage():
    repo = InMemoryRepository()
    user = repo.get_user_model(SINGLE_USER_ID)
    onboarding.apply_answer(repo, user, "goal", ["after_baby"])
    assert user.life_stage == LifeStage.after_birth
    assert rest.goal_focus(user.goals[0]) == rest.AFTER_BIRTH


def test_a_typed_weight_is_the_declared_body_weight():
    repo = InMemoryRepository()
    user = repo.get_user_model(SINGLE_USER_ID)
    assert onboarding.apply_answer(repo, user, "body", ["170 cm, 80 kg"]) == "Thanks, that helps."
    trait = next(t for t in repo.list_traits(SINGLE_USER_ID) if t.key == "body_mass_kg")
    assert trait.value == 80.0 and trait.source.value == "declared"
    assert onboarding.apply_answer(repo, user, "body", ["no idea"]) is None


@pytest.mark.parametrize("text", [
    "I gave birth four months ago and my doctor cleared me to exercise again",
    "I just had a baby and want to get back into it",
    "get back in shape after my pregnancy",
])
def test_a_return_after_birth_is_coached(text):
    assert red_flags.screen(text) is None


@pytest.mark.parametrize("text", ["I'm pregnant", "I'm 20 weeks pregnant, is lifting ok?"])
def test_pregnancy_still_goes_to_the_midwife(text):
    flag = red_flags.screen(text)
    assert flag is not None and flag.kind == "pregnancy"


def test_the_after_birth_plan_reasons_carry_the_caution():
    why = goal_copy.goal_reason(GOAL_TEXT[GoalKind.after_birth])
    assert "postnatal check" in why and "pain, heaviness or leaking" in why


def test_resistance_bands_at_home_is_one_tap():
    from app.coach import structured_profile
    from app.data.exercise_db import fits, get_catalog

    repo = InMemoryRepository()
    user = repo.get_user_model(SINGLE_USER_ID)
    assert onboarding.apply_answer(repo, user, "equipment", ["bands"]) == (
        "Resistance bands at home, noted.")
    assert set(user.equipment) == {"bands", "body only"}
    banded = [e for e in get_catalog().all() if e.needs == ["bands"]]
    assert banded and all(fits(e, user.equipment) for e in banded)
    sp = structured_profile.project(user, repo.list_traits(user.user_id))
    assert sp.equipment.preset.value == "bands_home"


@pytest.mark.parametrize("said,model_wrote,kind", [
    ("I want to get back in shape after having my baby", "general fitness", GoalKind.after_birth),
    ("I want to stay strong and independent and keep my balance", "strength", GoalKind.health),
])
def test_a_typed_goal_keeps_the_kind_the_athlete_said(said, model_wrote, kind):
    from app.coach.intake import IntakeUpdates

    repo = InMemoryRepository()
    user = repo.get_user_model(SINGLE_USER_ID)
    assert "goal" in apply_updates(user, IntakeUpdates(goals=[model_wrote]), said)
    assert rest.goal_kind(user.goals[0]) == kind


def test_the_models_goal_stands_when_the_words_agree():
    from app.coach.intake import IntakeUpdates

    repo = InMemoryRepository()
    user = repo.get_user_model(SINGLE_USER_ID)
    apply_updates(user, IntakeUpdates(goals=["lose weight"]), "I need to lose weight, I'm 135 kg")
    assert user.goals == ["lose weight"]
