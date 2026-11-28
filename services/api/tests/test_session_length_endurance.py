"""Session length is about gym workouts; running feeds endurance (DESIGN.md §5, §7).

Pinned contract:
- Session length is one number: the strength-workout length. A per-activity value such
  as {"running": 40, "strength": 30} keeps its strength entry (storage, display, planning).
- A per-sport duration "preference" (preferred running duration…) is never stored: a run's
  length depends on its purpose.
- Running activities feed endurance history traits (runs/week, weekly minutes, longest
  run), never queued for confirmation.

No mocks: real models, real InMemoryRepository, real keyless gateway.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.coach.extractors import EnduranceExtractor, ExtractionContext
from app.coach.profile import ProfileService
from app.coach.profile_suggester import ProfileSuggester, ProfileSuggestionSet, SuggestedTrait
from app.config import Settings
from app.data.repository import InMemoryRepository
from app.llm.gateway import LLMGateway
from app.models import (
    SINGLE_USER_ID,
    ActivityKind,
    Observation,
    ObservationKind,
    ProfileTrait,
    TraitSource,
    TraitStatus,
    is_sport_duration_key,
    needs_confirmation,
    normalize_trait_value,
    trait_category,
)

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)


def _activity(ext: str, days_ago: int, *, kind=ActivityKind.cardio, sport=None, name="Activity",
              minutes=40) -> Observation:
    ts = NOW - timedelta(days=days_ago)
    payload = {"name": name, "kind": kind, "duration_seconds": minutes * 60, "calories": 300,
               "set_count": 0}
    if sport is not None:
        payload["sport"] = sport
    return Observation(
        user_id=SINGLE_USER_ID, kind=ObservationKind.activity, source="garmin",
        external_id=ext, timestamp=ts, day=ts.date(), payload=payload,
    )


def _suggester(repo) -> ProfileSuggester:
    settings = Settings(database_url="memory://", llm_provider="anthropic", anthropic_api_key="",
                        google_api_key="", mistral_api_key="")
    return ProfileSuggester(LLMGateway(settings), repo)


def _suggest(key, value, confidence=0.8) -> ProfileSuggestionSet:
    return ProfileSuggestionSet(suggestions=[SuggestedTrait(
        key=key, value=value, confidence=confidence, rationale="r", evidence=["act-1"],
    )])


class TestSessionLengthIsWorkoutsOnly:
    def test_per_activity_value_keeps_strength_entry(self):
        assert normalize_trait_value("session_minutes", {"running": 40, "strength": 30}) == 30
        assert normalize_trait_value("session_minutes", {"Running": 40, "Gym workout": 45}) == 45
        assert normalize_trait_value("session_minutes", 50) == 50

    def test_llm_per_activity_session_length_stored_as_strength_number(self):
        repo = InMemoryRepository()
        _suggester(repo).apply(SINGLE_USER_ID, _suggest("session_minutes", {"running": 40, "strength": 30}))
        t = ProfileService(repo).get_trait("session_minutes")
        assert t.value == 30
        assert needs_confirmation(t)

    def test_running_only_session_length_is_dropped(self):
        repo = InMemoryRepository()
        applied = _suggester(repo).apply(SINGLE_USER_ID, _suggest("session_minutes", {"running": 40}))
        assert applied == []

    def test_preferred_running_duration_is_never_stored(self):
        for key in ("preferred_running_duration", "running_session_minutes", "run_length"):
            assert is_sport_duration_key(key)
        assert not is_sport_duration_key("session_minutes")
        repo = InMemoryRepository()
        applied = _suggester(repo).apply(SINGLE_USER_ID, _suggest("preferred_running_duration", 45))
        assert applied == []
        assert repo.list_traits(SINGLE_USER_ID) == []

    def test_planning_uses_strength_entry_of_stored_per_activity_value(self):
        repo = InMemoryRepository()
        repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="session_minutes", value={"running": 40, "strength": 30},
            source=TraitSource.inferred_llm, confidence=0.8, status=TraitStatus.active,
        ))
        profile = ProfileService(repo).get_profile(SINGLE_USER_ID)
        assert profile.planning_inputs.session_minutes == 30


class TestEnduranceFromRunning:
    def test_runs_become_endurance_history_traits(self):
        obs = [_activity(f"run-{i}", i * 5, sport="running", minutes=30 + i) for i in range(8)]
        obs.append(_activity("ride-1", 2, sport="cycling", minutes=120))  # not a run
        obs.append(_activity("gym-1", 1, kind=ActivityKind.strength, name="Strength", minutes=50))
        out = EnduranceExtractor.extract(ExtractionContext(user_id=SINGLE_USER_ID, observations=obs, as_of=NOW))
        by_key = {t.key: t for t in out.traits}
        assert by_key["running_sessions_per_week"].value == 1.0  # 8 runs over 8 weeks
        assert by_key["longest_recent_run_minutes"].value == 37
        assert by_key["weekly_running_minutes"].value == round(sum(30 + i for i in range(8)) / 8)
        for t in out.traits:
            assert trait_category(t.key) == "history"
            assert t.source is TraitSource.inferred_activity
            assert not needs_confirmation(t)

    def test_older_observations_without_sport_fall_back_to_name(self):
        obs = [_activity(f"run-{i}", i * 3, name="Morning Run") for i in range(4)]
        obs += [_activity(f"swim-{i}", i * 3 + 1, name="Pool Swim") for i in range(4)]
        out = EnduranceExtractor.extract(ExtractionContext(user_id=SINGLE_USER_ID, observations=obs, as_of=NOW))
        assert {t.key: t.value for t in out.traits}["running_sessions_per_week"] == 0.5

    def test_too_few_or_old_runs_yield_nothing(self):
        obs = [_activity("run-1", 1, sport="running"), _activity("run-2", 3, sport="running")]
        obs += [_activity(f"old-{i}", 70 + i, sport="running") for i in range(5)]
        out = EnduranceExtractor.extract(ExtractionContext(user_id=SINGLE_USER_ID, observations=obs, as_of=NOW))
        assert out.traits == []
