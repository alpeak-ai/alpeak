"""Journey — "Only ask me to confirm something I can actually answer" (DESIGN.md §5, §13 You).

The You screen's "To confirm" list is a Yes/No on what the coach inferred. A question like
"Sessions per week: Multiple times per week" steers nothing: the planner needs a number of
sessions, the athlete can't meaningfully say yes or no. Every inferred steerable value must
be concrete ("3 per week", Mon/Wed/Fri, 45 min, intermediate) or never reach the athlete —
whether it comes from the data suggestion pass, the chat analyzer, or was stored before
this rule existed.
"""

from __future__ import annotations

from app.coach.conversation_analyzer import MessageAnalysis, PotentialTrait
from app.coach.profile import ProfileService
from app.coach.profile_refiner import ProfileRefiner
from app.coach.profile_suggester import ProfileSuggester, ProfileSuggestionSet, SuggestedTrait
from app.models import (
    SINGLE_USER_ID,
    ProfileTrait,
    TraitSource,
    TraitStatus,
    concrete_steerable_value,
)

from .harness import Scenario

VAGUE = {
    "avg_sessions_per_week": "Multiple times per week",
    "primary_training_days": "Varies",
    "session_minutes": "Varies by workout",
    "equipment_access": "Various equipment",
    "experience_level": "Some experience",
    "preferred_training_time": "Flexible",
}


def _asked(s: Scenario) -> dict:
    """What the You screen asks about: key -> the value shown next to Yes/No."""
    profile = s.profile()
    by_key = {t["key"]: t for t in profile["traits"]}
    return {k: by_key[k]["value"] for k in profile["to_confirm"]}


def _assert_all_asked_are_concrete(s: Scenario) -> None:
    for key, value in _asked(s).items():
        assert concrete_steerable_value(key, value) == value, (key, value)


def _suggest(s: Scenario, values: dict) -> None:
    """The data suggestion pass proposes these steerable values (as the LLM would)."""
    ProfileSuggester(s.container.gateway, s.container.repo).apply(
        SINGLE_USER_ID,
        ProfileSuggestionSet(suggestions=[
            SuggestedTrait(key=k, value=v, confidence=0.6, rationale="from the data")
            for k, v in values.items()
        ]),
    )


def test_vague_data_suggestions_are_never_asked(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()

    _suggest(s, VAGUE)

    asked = _asked(s)
    for key, vague in VAGUE.items():
        assert asked.get(key) != vague, (key, asked.get(key))
        t = s.trait(key)
        assert t is None or t["value"] != vague, t
    _assert_all_asked_are_concrete(s)
    # The measured number still describes the athlete.
    assert isinstance(s.value("avg_sessions_per_week"), (int, float))


def test_vague_chat_inference_is_dropped(scenario):
    s: Scenario = scenario("steady_intermediate")
    refiner = ProfileRefiner(ProfileService(s.container.repo))

    applied = refiner.refine_from_analysis(MessageAnalysis(
        raw_text="I train a few times a week, whenever I can",
        potential_traits=[
            PotentialTrait(key="workout_frequency", value="multiple times per week", confidence=0.7),
            PotentialTrait(key="primary_training_days", value="whenever I can", confidence=0.7),
        ],
    ))

    assert applied == []
    assert s.profile()["to_confirm"] == []


def test_concrete_phrasing_is_normalized_and_asked(scenario):
    s: Scenario = scenario("steady_intermediate")
    refiner = ProfileRefiner(ProfileService(s.container.repo))

    refiner.refine_from_analysis(MessageAnalysis(
        raw_text="I lift Mon/Wed/Fri for about an hour",
        potential_traits=[
            PotentialTrait(key="primary_training_days", value="Mon/Wed/Fri", confidence=0.7),
            PotentialTrait(key="workout_duration", value="about an hour", confidence=0.7),
        ],
    ))

    assert s.value("primary_training_days") == ["Monday", "Wednesday", "Friday"]
    assert s.value("session_minutes") == 60
    to_confirm = s.profile()["to_confirm"]
    assert "primary_training_days" in to_confirm and "session_minutes" in to_confirm


def test_vague_trait_stored_earlier_is_cleaned_up(scenario):
    """A tester's case: a vague frequency stored by an older build sat in To confirm."""
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    measured = s.value("avg_sessions_per_week")
    assert isinstance(measured, (int, float))

    # What an older build left behind: the vague LLM value took the key.
    s.container.repo.save_trait(ProfileTrait(
        user_id=SINGLE_USER_ID, key="avg_sessions_per_week", value="Multiple times per week",
        source=TraitSource.inferred_llm, confidence=0.95, status=TraitStatus.candidate,
        metadata={"requires_confirmation": True},
    ))
    s.container.repo.save_trait(ProfileTrait(
        user_id=SINGLE_USER_ID, key="sessions_per_week", value="3 times a week",
        source=TraitSource.inferred_llm, confidence=0.6, status=TraitStatus.candidate,
        metadata={"requires_confirmation": True},
    ))

    s.daily_pull()

    freq = s.trait("avg_sessions_per_week")
    assert freq is not None and freq["source"] != "inferred_llm", freq
    # The measured number takes the key back; that one is worth a Yes/No.
    assert freq["value"] == measured
    asked = _asked(s)
    assert asked.get("avg_sessions_per_week") == measured
    # The alias row ("sessions_per_week") is folded into the one frequency trait, where
    # the measurement wins: one fact, one question.
    assert "sessions_per_week" not in asked
    assert s.trait("sessions_per_week") is None
    _assert_all_asked_are_concrete(s)


def test_athletes_own_words_are_never_rewritten(scenario):
    s: Scenario = scenario("steady_intermediate")
    r = s.client.post("/profile/traits", json={"key": "training_days", "value": "it varies"})
    assert r.status_code == 200, r.text

    s.daily_pull()

    # Stored under the profile's one training-days key, in the athlete's own words.
    assert s.value("primary_training_days") == "it varies"
