"""Journey — "I said I prefer dumbbells over barbells" (Profile quick questions, 2026-11-29).

An athlete told the coach "I prefer dumbells over barbells". The Profile's Quick questions then
asked "Equipment: dumbbells, barbells — No / Yes", with "Picked up from your chats with
the coach. 70% confident · based on 2 data points · last updated Nov 29" under it. That
reads as a question about his whole kit, drops the preference, and shows app internals.

Cause: every piece of gear the chat analyzer *named* in a message became an "equipment you
have" guess waiting for a Yes/No. What should happen:
- the preference is kept as a preference (declared, used by the planner), never asked;
- naming gear is not having it: no equipment question comes out of that turn, and rows
  an older build stored that way are cleaned up;
- whatever is asked is a plain question ("Would you rather train with dumbbells?").
"""

from __future__ import annotations

from app.coach import confirm_questions
from app.coach.conversation_analyzer import Entity, MessageAnalysis, PotentialTrait
from app.coach.profile import ProfileService
from app.coach.profile_refiner import ProfileRefiner
from app.models import SINGLE_USER_ID, ProfileTrait, TraitSource, TraitStatus, utcnow

from .harness import Scenario

MESSAGE = "I prefer dumbells over barbells"


def _reading(message: str = MESSAGE, *, access_too: bool = True) -> MessageAnalysis:
    """The analyzer's reading of the turn, as the model returned it in prod: both pieces
    of gear as entities, the preference, and (sometimes) the same gear as equipment."""
    traits = [PotentialTrait(key="preferred_equipment", value=["dumbbell"], confidence=0.8)]
    if access_too:
        traits.append(PotentialTrait(key="equipment_access", value=["dumbbells", "barbells"],
                                     confidence=0.7))
    return MessageAnalysis(
        raw_text=message,
        entities=[
            Entity(value="dumbbells", type="equipment", context=message),
            Entity(value="barbells", type="equipment", context=message),
        ],
        potential_traits=traits,
    )


def _refiner(s: Scenario) -> ProfileRefiner:
    return ProfileRefiner(ProfileService(s.container.repo))


def test_a_stated_preference_is_kept_and_not_asked_as_kit(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.declare_intake(equipment=["barbell", "dumbbell", "machine", "cable"])

    _refiner(s).refine_from_turn(_reading(), MESSAGE, SINGLE_USER_ID)

    profile = s.profile()
    assert profile["to_confirm"] == [], profile["to_confirm"]
    pref = s.trait("preferred_equipment")
    assert pref is not None and pref["value"] == ["dumbbell"] and pref["source"] == "declared"
    # What they have is still what they told us at setup, not the two names in the message.
    assert s.trait("equipment_access") is None
    available = profile["structured"]["equipment"]["available"]["value"]
    assert set(available) == {"barbell", "dumbbell", "machine", "cable"}
    assert profile["structured"]["equipment"]["preferred"]["value"] == ["dumbbell"]
    assert s.planning_inputs()["preferred_equipment"] == ["dumbbell"]


def test_the_model_reading_alone_is_enough(scenario):
    """Wording the code doesn't parse ("dumbbells feel way better than a barbell"): the
    analyzer's preferred_equipment still keeps the gear it named out of the kit."""
    s: Scenario = scenario("upper_body_gym_goer")
    said = "dumbbells feel way better than a barbell for me"

    _refiner(s).refine_from_turn(_reading(said), said, SINGLE_USER_ID)

    assert s.trait("equipment_access") is None
    assert "equipment_access" not in s.profile()["to_confirm"]


def test_saying_what_you_have_is_still_heard(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    said = "I've got dumbbells and a bench at home"
    reading = MessageAnalysis(
        raw_text=said,
        entities=[Entity(value="dumbbells", type="equipment"), Entity(value="bench", type="equipment")],
        potential_traits=[PotentialTrait(key="equipment_access", value=["dumbbells", "bench"],
                                         confidence=0.7)],
    )

    _refiner(s).refine_from_turn(reading, said, SINGLE_USER_ID)

    profile = s.profile()
    assert profile["to_confirm"] == ["equipment_access"]
    assert profile["questions"] == {"equipment_access": "Can you train with dumbbells and a bench?"}


def test_gear_named_before_this_fix_is_not_asked_and_is_cleaned_up(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.declare_intake(equipment=["barbell", "dumbbell", "machine"])
    # The row the older build stored for that message.
    s.container.repo.save_trait(ProfileTrait(
        user_id=SINGLE_USER_ID, key="equipment_access", value=["dumbbells", "barbells"],
        source=TraitSource.inferred_chat, confidence=0.7, status=TraitStatus.candidate,
        evidence=[MESSAGE, MESSAGE], first_seen=utcnow(), last_seen=utcnow(),
        metadata={"from_conversation": True, "entity_type": "equipment",
                  "requires_confirmation": True},
    ))

    profile = s.profile()
    assert "equipment_access" not in profile["to_confirm"]
    assert set(profile["structured"]["equipment"]["available"]["value"]) == {
        "barbell", "dumbbell", "machine"}

    ProfileService(s.container.repo).build_profile(SINGLE_USER_ID)
    assert s.trait("equipment_access") is None


def _ask(key: str, value) -> str | None:
    return confirm_questions.question(ProfileTrait(
        user_id=SINGLE_USER_ID, key=key, value=value, source=TraitSource.inferred_chat,
        confidence=0.7, status=TraitStatus.candidate,
    ))


def test_every_quick_question_is_a_plain_question():
    assert _ask("preferred_equipment", ["dumbbell"]) == "Would you rather train with dumbbells?"
    assert _ask("equipment_access", ["barbell", "dumbbell", "machine"]) == (
        "Can you train with a barbell, dumbbells and machines?")
    assert _ask("session_minutes", 45) == "Do your workouts usually last about 45 minutes?"
    assert _ask("avg_sessions_per_week", 3) == "Do you usually train 3 times a week?"
    assert _ask("avg_sessions_per_week", 2) == "Do you usually train twice a week?"
    assert _ask("primary_training_days", ["Monday", "Thursday"]) == (
        "Do you usually train on Monday and Thursday?")
    assert _ask("preferred_training_time", "morning") == "Do you like to train in the morning?"
    assert _ask("preferred_training_time", "lunchtime") == "Do you like to train around lunchtime?"
    assert _ask("goals", ["hypertrophy", "fat_loss"]) == "Is your goal building muscle and losing fat?"
    assert _ask("avoided_exercises", ["lunges"]) == "Would you rather skip lunges?"
    assert _ask("experience_level", "returning") == "Are you getting back into training after a break?"


def test_no_question_shows_numbers_or_field_names(scenario):
    """Every key the profile may ask about has a question, and none reads like a form."""
    from app.models import CONFIRMABLE_TRAIT_KEYS

    samples = {
        "goal": "strength", "goals": ["strength"], "target_event": "Half marathon in March",
        "session_length": 45, "session_minutes": 45, "session_duration": 45,
        "days_per_week": 3, "typical_frequency": 3, "training_frequency": 3,
        "avg_sessions_per_week": 3, "sessions_per_week": 3,
        "primary_training_days": ["Monday"], "training_days": ["Monday"],
        "available_days": ["Monday"], "preferred_training_time": "evening",
        "equipment": ["dumbbell"], "equipment_access": ["dumbbell"],
        "available_equipment": ["dumbbell"], "preferred_equipment": ["dumbbell"],
        "avoided_exercises": ["lunges"], "dislikes": ["lunges"],
        "experience_level": "intermediate",
    }
    assert set(samples) == set(CONFIRMABLE_TRAIT_KEYS)
    for key, value in samples.items():
        q = _ask(key, value)
        assert q and q.endswith("?"), (key, q)
        assert "_" not in q and "%" not in q and ":" not in q, (key, q)
