"""Tests for the LLM suggestion pass over newly ingested data (DESIGN.md §5, §7 Phase A
step 3, §11 "deep analysis on sync").

The deterministic extractors own numeric features; this pass hands ALL newly ingested
observations (activities, per-set rows, health metrics) plus the current profile to the
LLM and stores its proposed trait updates — only user-steerable preferences become
candidates queued for confirmation, hard facts and data inferences are kept silently
(the governor disposes; declared/manual always wins; extractor-owned numerics are never
overwritten by a conflicting LLM number).

No mocks: real InMemoryRepository, real models, real keyless LLMGateway for the offline
paths. The live LLM call is covered in tests/integration/test_llm_live.py (marker `llm`).
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta

import pytest

from app.coach.profile import ProfileService
from app.coach.profile_suggester import (
    ProfileSuggester,
    ProfileSuggestionSet,
    SuggestedTrait,
    render_observations,
    suggest_profile_updates,
)
from app.config import Settings
from app.data.repository import InMemoryRepository
from app.llm.gateway import LLMGateway
from app.models import (
    SINGLE_USER_ID,
    Observation,
    ObservationKind,
    ProfileTrait,
    TraitSource,
    TraitStatus,
    needs_confirmation,
)


def _offline_settings() -> Settings:
    return Settings(
        database_url="memory://",
        llm_provider="anthropic",
        anthropic_api_key="",
        google_api_key="",
        mistral_api_key="",
    )


def _obs(external_id: str, day: date, payload: dict | None = None) -> Observation:
    return Observation(
        user_id=SINGLE_USER_ID,
        kind=ObservationKind.activity,
        source="garmin-personal-api",
        external_id=external_id,
        timestamp=datetime(day.year, day.month, day.day, 7, 0, tzinfo=UTC),
        day=day,
        payload=payload or {"name": "Morning run", "kind": "cardio",
                            "duration_seconds": 1800, "calories": 300, "set_count": 0},
    )


def _suggestion(key: str, value, confidence: float = 0.8, evidence: list[str] | None = None):
    return SuggestedTrait(
        key=key, value=value, confidence=confidence,
        rationale="r", evidence=evidence or ["obs-1"], requires_confirmation=True,
    )


@pytest.fixture
def repo():
    return InMemoryRepository()


@pytest.fixture
def suggester(repo):
    return ProfileSuggester(LLMGateway(_offline_settings()), repo)


# ------------------------------------------------------------------ apply rules
class TestApply:
    def test_new_key_becomes_candidate_with_evidence_and_llm_source(self, suggester, repo):
        applied = suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
            summary="s", suggestions=[_suggestion("preferred_training_time", "morning", evidence=["act-1"])],
        ))
        assert len(applied) == 1
        t = repo.list_traits(SINGLE_USER_ID)[0]
        assert t.key == "preferred_training_time"
        assert t.value == "morning"
        assert t.source is TraitSource.inferred_llm
        assert t.status is TraitStatus.candidate  # suggestion, not asserted fact
        assert "act-1" in t.evidence
        assert t.metadata.get("requires_confirmation") is True

    def test_confident_hard_fact_is_kept_silently_as_active(self, suggester, repo):
        """A fact read from the data (a race the athlete ran) is not a question: it is
        accepted without being queued for confirmation, whatever the model's flag says."""
        suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
            suggestions=[_suggestion("race_history", "Half marathon, October 2026", confidence=0.9)],
        ))
        t = ProfileService(repo).get_trait("race_history")
        assert t.status is TraitStatus.active
        assert t.metadata.get("requires_confirmation") is False
        assert not needs_confirmation(t)

    def test_low_confidence_inference_stays_silent_candidate(self, suggester, repo):
        """A complex data inference (body-battery pattern) the athlete can't meaningfully
        answer stays a low-confidence candidate, never queued for Yes/No."""
        suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
            suggestions=[_suggestion("notes", "Body battery dips after poor sleep", confidence=0.5)],
        ))
        t = ProfileService(repo).get_trait("notes")
        assert t.status is TraitStatus.candidate
        assert t.metadata.get("requires_confirmation") is False
        assert not needs_confirmation(t)

    def test_activity_history_is_profile_data_not_a_question(self, suggester, repo):
        """What the athlete already does (activity mix, usual exercises) is kept silently and
        tidied into general categories: no raw Garmin workout titles (§5)."""
        suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(suggestions=[
            _suggestion("preferred_exercises", ["running", "strength_training", "core (Abs 9 Min)", "Core"]),
        ]))
        # Activity categories are not lifts: they land in the activity mix.
        assert ProfileService(repo).get_trait("preferred_exercises") is None
        t = ProfileService(repo).get_trait("activity_mix")
        assert t.value == ["running", "strength training", "core"]
        assert t.status is TraitStatus.active
        assert not needs_confirmation(t)

    def test_steerable_preference_is_queued_even_when_confident(self, suggester, repo):
        suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
            suggestions=[_suggestion("session_minutes", 40, confidence=0.9)],
        ))
        t = ProfileService(repo).get_trait("session_minutes")
        assert t.status is TraitStatus.candidate
        assert needs_confirmation(t)

    def test_repeat_hard_fact_is_not_demoted_to_candidate(self, suggester, repo):
        for ev in ("act-1", "act-2"):
            suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
                suggestions=[_suggestion("race_history", "Half marathon", confidence=0.9, evidence=[ev])],
            ))
        t = ProfileService(repo).get_trait("race_history")
        assert t.status is TraitStatus.active
        assert not needs_confirmation(t)

    def test_declared_trait_is_never_overridden(self, suggester, repo):
        repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="experience_level", value="advanced",
            source=TraitSource.declared, confidence=1.0, status=TraitStatus.active,
        ))
        applied = suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
            suggestions=[_suggestion("experience_level", "beginner", confidence=0.95)],
        ))
        assert applied == []
        assert ProfileService(repo).get_trait("experience_level").value == "advanced"

    def test_rejected_trait_is_not_resurrected(self, suggester, repo):
        svc = ProfileService(repo)
        svc.update_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="injuries", value=["knee"],
            source=TraitSource.inferred_chat, confidence=0.7, status=TraitStatus.candidate,
        ))
        svc.reject_trait("injuries", "not true", SINGLE_USER_ID)
        applied = suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
            suggestions=[_suggestion("injuries", ["knee"])],
        ))
        assert applied == []
        assert ProfileService(repo).get_trait("injuries").status is TraitStatus.rejected

    def test_conflicting_numeric_never_overwrites_extractor_trait(self, suggester, repo):
        repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="avg_sessions_per_week", value=3.0,
            source=TraitSource.derived, confidence=0.8, status=TraitStatus.active,
        ))
        applied = suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
            suggestions=[_suggestion("avg_sessions_per_week", 9.0, confidence=0.9)],
        ))
        assert applied == []
        assert ProfileService(repo).get_trait("avg_sessions_per_week").value == 3.0

    def test_numeric_suggestion_stored_when_no_extractor_trait_exists(self, suggester, repo):
        # e.g. activity rows (runs) with no set detail: extractors produce nothing, the
        # LLM may still estimate sessions/week from the activity stream
        applied = suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
            suggestions=[_suggestion("avg_sessions_per_week", 4.2, evidence=["act-1", "act-2"])],
        ))
        assert len(applied) == 1
        t = ProfileService(repo).get_trait("avg_sessions_per_week")
        assert t.value == 4.2 and t.status is TraitStatus.candidate

    def test_repeat_suggestion_merges_evidence_and_stays_candidate(self, suggester, repo):
        suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
            suggestions=[_suggestion("primary_training_days", ["Monday"], evidence=["act-1"])],
        ))
        applied = suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
            suggestions=[_suggestion("primary_training_days", ["Monday", "Thursday"], evidence=["act-2"])],
        ))
        assert len(applied) == 1
        t = ProfileService(repo).get_trait("primary_training_days")
        assert t.status is TraitStatus.candidate  # not auto-promoted by one LLM pass
        assert set(t.evidence) >= {"act-1", "act-2"}

    def test_empty_key_and_none_value_are_skipped(self, suggester, repo):
        applied = suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
            suggestions=[_suggestion("  ", "x"), _suggestion("ok_key", None)],
        ))
        assert applied == []
        assert repo.list_traits(SINGLE_USER_ID) == []

    def test_suggestions_survive_profile_rebuild(self, suggester, repo):
        """A stored LLM candidate persists across build_profile (the continuous-profile
        invariant) and is visible to GET /profile and the chat get_profile tool."""
        repo.add_observations([_obs("act-1", date.today())])
        suggester.apply(SINGLE_USER_ID, ProfileSuggestionSet(
            suggestions=[_suggestion("avoided_exercises", ["burpees"], evidence=["act-1"])],
        ))
        profile = ProfileService(repo).build_profile(SINGLE_USER_ID)
        t = next(t for t in profile.traits if t.key == "avoided_exercises")
        assert t.source is TraitSource.inferred_llm
        assert t.status is TraitStatus.candidate


# ------------------------------------------------------------------ offline / no-data
class TestSuggestOffline:
    def test_suggest_returns_none_when_llm_offline(self, suggester):
        assert suggester.suggest(SINGLE_USER_ID, [_obs("act-1", date.today())]) is None

    def test_suggest_returns_none_without_observations(self, suggester):
        assert suggester.suggest(SINGLE_USER_ID, []) is None

    def test_wrapper_returns_empty_when_offline(self, repo):
        settings = _offline_settings()
        gateway = LLMGateway(settings)
        out = suggest_profile_updates(
            settings=settings, gateway=gateway, repo=repo,
            user_id=SINGLE_USER_ID, new_observations=[_obs("act-1", date.today())],
        )
        assert out == []
        assert repo.list_traits(SINGLE_USER_ID) == []

    def test_wrapper_returns_empty_without_new_observations(self, repo):
        settings = _offline_settings()
        out = suggest_profile_updates(
            settings=settings, gateway=LLMGateway(settings), repo=repo,
            user_id=SINGLE_USER_ID, new_observations=[],
        )
        assert out == []


# ------------------------------------------------------------------ prompt rendering
class TestRender:
    def test_render_formats_activity_set_and_health_lines(self):
        day = date(2026, 1, 5)
        obs = [
            _obs("act-1", day),
            _obs("act-1_set_0", day, {"type": "set", "exercise_name": "bench press",
                                       "reps": 8, "weight_kg": 80.0, "rpe": 8, "rir": 2}),
            Observation(user_id=SINGLE_USER_ID, kind=ObservationKind.health,
                        source="garmin-personal-api", external_id=f"{day}_hrv",
                        timestamp=datetime(day.year, day.month, day.day, tzinfo=UTC), day=day,
                        payload={"metric": "hrv", "value": 45.0, "unit": "ms"}),
        ]
        text = render_observations(obs)
        assert "act-1" in text and "Morning run" in text
        assert "bench press" in text and "80" in text
        assert "hrv" in text and "45" in text

    def test_render_caps_the_number_of_lines(self):
        day = date(2026, 1, 5)
        obs = [_obs(f"act-{i}", day - timedelta(days=i)) for i in range(500)]
        lines = [ln for ln in render_observations(obs).splitlines() if ln.startswith("- ")]
        assert 0 < len(lines) <= 200


# ------------------------------------------------------------------ sync wiring (offline LLM)
BASE_ENV = {
    "DATABASE_URL": "memory://",
    "APP_TOKEN": "test-token",
    "LLM_PROVIDER": "anthropic",
    "ANTHROPIC_API_KEY": "",
    "GOOGLE_API_KEY": "",
    "MISTRAL_API_KEY": "",
}


@pytest.fixture
def client():
    made = set(BASE_ENV)
    os.environ.update(BASE_ENV)
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    from fastapi.testclient import TestClient

    from app.main import create_app

    c = TestClient(create_app())
    c.headers["Authorization"] = f"Bearer {os.environ['APP_TOKEN']}"
    yield c
    for k in made:
        os.environ.pop(k, None)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def test_daily_pull_with_offline_llm_still_ingests_and_builds_profile(client):
    """The suggestion pass must be a best-effort add-on: with no LLM key the scheduler
    pull still ingests, builds the deterministic profile, and records a clean status."""
    from app.container import get_container
    from app.data.observation import ObservationQuery
    from app.integrations.garmin.adapter import GarminAdapter
    from app.models import ActivityKind, ActivitySummary
    from app.scheduler import BackgroundScheduler

    class _FakeGarmin(GarminAdapter):
        def pull_activities(self, start: date, end: date):
            return [ActivitySummary(
                provider="garmin", external_id="a-1",
                start=datetime(start.year, start.month, start.day, 7, tzinfo=UTC),
                day=start, kind=ActivityKind.cardio, name="run",
                duration_seconds=1800, calories=300,
            )]

        def pull_recovery(self, day: date):
            from app.models import RecoverySnapshot
            return RecoverySnapshot(provider="garmin", day=day, hrv_ms=44.0, resting_hr=54)

    cont = get_container()
    cont.settings.garmin_personal_api_key = "test-key"
    cont.garmin = _FakeGarmin(cont.settings, cont.catalog, repo=cont.repo)

    BackgroundScheduler(cont)._run_daily_pull()

    last = cont.garmin.last_sync_status(SINGLE_USER_ID)
    assert last is not None and last["ok"] is True
    assert "profile built from" in last["detail"]
    stored = cont.repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID))
    assert any(o.external_id == "a-1" for o in stored)
    # offline LLM -> no suggestions, but nothing breaks
    assert not any(
        t.source is TraitSource.inferred_llm for t in cont.repo.list_traits(SINGLE_USER_ID)
    )
