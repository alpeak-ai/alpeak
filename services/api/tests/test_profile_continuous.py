"""Tests for the continuously-built AthleteProfile (DESIGN.md §5, §7, §11).

The profile is never static and never "missing": every input — the Garmin backfill,
incremental pulls, chat messages, logged workouts — folds into the persisted trait set
(one row per (user, key)), and asking for the profile returns whatever is known so far
(partial state is normal). These tests pin:

- trait storage on the Repository seam (in-memory + sqlite): upsert by (user, key),
  stable row id, wipe
- build_profile persists merged traits and accumulates across inputs (backfill +
  chat); rejected traits are not resurrected by re-extraction; rebuilds are idempotent
- chat surfaces see the profile: the stable context prefix, the explain tool, the
  intake prompt
- the scheduler's first pull (bounded backfill) persists traits — the original bug was
  that the backfill built a transient profile the bot then couldn't see
- a manual session log becomes observations and updates the profile (API level)
- the ingest endpoint rebuilds the profile after pulling

No mocks: real repositories, real models, real TestClient flows; the Garmin adapter
subclass replaces only the network pull (same pattern as test_garmin_sync.py).
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.coach.profile import ProfileService
from app.coach.tools import ToolContext, execute_tool
from app.config import Settings
from app.data.exercise_db import get_catalog
from app.data.observation import ObservationQuery
from app.data.repository import InMemoryRepository
from app.data.repository_sql import SqliteRepository
from app.models import (
    SINGLE_USER_ID,
    Observation,
    ObservationKind,
    ProfileTrait,
    TraitSource,
    TraitStatus,
    UserModel,
)
from app.models.user import ExperienceLevel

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
    from app.main import create_app

    c = TestClient(create_app())
    c.headers["Authorization"] = f"Bearer {os.environ['APP_TOKEN']}"
    yield c
    for k in made:
        os.environ.pop(k, None)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def _set_obs(repo, user_id, ext, days_ago, exercise="Back Squat", reps=5, weight=100.0, rpe=8.0):
    day = date.today() - timedelta(days=days_ago)
    return repo.add_observation(
        Observation(
            user_id=user_id,
            kind=ObservationKind.activity,
            source="garmin",
            external_id=ext,
            timestamp=datetime(day.year, day.month, day.day, 7, 0, tzinfo=UTC),
            day=day,
            payload={
                "type": "set",
                "exercise_name": exercise,
                "reps": reps,
                "weight_kg": weight,
                "rpe": rpe,
            },
        )
    )


def _seed_garmin_sets(repo, user_id=SINGLE_USER_ID):
    for d in (0, 2):
        for i in range(3):
            _set_obs(repo, user_id, f"sq-{d}-{i}", d)


# ------------------------------------------------------------------ trait storage
class TestTraitStorage:
    @pytest.mark.parametrize("make_repo", [InMemoryRepository, lambda: SqliteRepository(":memory:")])
    def test_roundtrip_upsert_preserves_id_and_wipe(self, make_repo):
        repo = make_repo()
        t = ProfileTrait(
            user_id=SINGLE_USER_ID, key="experience_level", value="intermediate",
            source=TraitSource.declared, confidence=0.95, status=TraitStatus.active,
        )
        saved = repo.save_trait(t)
        again = repo.save_trait(saved.model_copy(update={"confidence": 0.99}))
        traits = repo.list_traits(SINGLE_USER_ID)
        assert len(traits) == 1  # upsert by (user, key): one governed row per key
        assert traits[0].id == saved.id == again.id  # row id stable across rebuilds
        assert traits[0].confidence == 0.99
        repo.wipe_user_data(SINGLE_USER_ID)
        assert repo.list_traits(SINGLE_USER_ID) == []


# ------------------------------------------------------------------ continuous build
class TestContinuousBuild:
    @pytest.mark.parametrize("make_repo", [InMemoryRepository, lambda: SqliteRepository(":memory:")])
    def test_backfill_persists_traits_and_chat_trait_survives_rebuild(self, make_repo):
        repo = make_repo()
        _seed_garmin_sets(repo)
        svc = ProfileService(repo)

        # first backfill, like any other input, starts building the profile
        profile = svc.build_profile(SINGLE_USER_ID)
        persisted = {t.key: t for t in repo.list_traits(SINGLE_USER_ID)}
        assert any(k.startswith("e1rm:") for k in persisted), persisted.keys()
        assert len(persisted) == len(profile.traits)

        # a chat-derived trait lands via the refiner path (update_trait) and survives
        # the next observation-driven rebuild
        svc.update_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="primary_goal", value="build strength",
            source=TraitSource.inferred_chat, confidence=0.6, status=TraitStatus.candidate,
        ))
        svc.build_profile(SINGLE_USER_ID)
        persisted = {t.key: t for t in repo.list_traits(SINGLE_USER_ID)}
        assert persisted["primary_goal"].source == TraitSource.inferred_chat
        assert any(k.startswith("e1rm:") for k in persisted)
        assert all(0.0 <= t.confidence <= 1.0 for t in persisted.values())

        # rebuilds are idempotent: one row per key, stable ids
        ids_before = {t.key: t.id for t in repo.list_traits(SINGLE_USER_ID)}
        svc.build_profile(SINGLE_USER_ID)
        keys = [t.key for t in repo.list_traits(SINGLE_USER_ID)]
        assert len(keys) == len(set(keys))
        assert {t.key: t.id for t in repo.list_traits(SINGLE_USER_ID)} == ids_before

    def test_rejected_trait_not_resurrected_by_reextraction(self):
        repo = InMemoryRepository()
        _seed_garmin_sets(repo)
        svc = ProfileService(repo)
        svc.build_profile(SINGLE_USER_ID)
        e1rm = next(t for t in repo.list_traits(SINGLE_USER_ID) if t.key.startswith("e1rm:"))
        svc.reject_trait(e1rm.key, "user corrected it", SINGLE_USER_ID)
        svc.build_profile(SINGLE_USER_ID)  # re-derives e1rm from the same observations
        after = next(t for t in repo.list_traits(SINGLE_USER_ID) if t.key.startswith("e1rm:"))
        assert after.status == TraitStatus.rejected
        assert after.id == e1rm.id


# ------------------------------------------------------------------ chat surfaces
class TestChatSurfaces:
    def test_semantic_snapshot_includes_profile_traits(self):
        from app.coach.memory.store import DefaultMemoryStore

        repo = InMemoryRepository()
        _seed_garmin_sets(repo)
        ProfileService(repo).build_profile(SINGLE_USER_ID)
        store = DefaultMemoryStore(repo, Settings(database_url="memory://"))
        bundle = store.assemble_context("conv-1", SINGLE_USER_ID, None)
        assert "What I know about you:" in bundle.prefix
        assert any("e1rm:" in line for line in bundle.prefix.splitlines())

    def test_explain_tool_answers_from_profile_traits(self):
        repo = InMemoryRepository()
        _seed_garmin_sets(repo)
        svc = ProfileService(repo)
        svc.build_profile(SINGLE_USER_ID)
        svc.update_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="primary_goal", value="build strength",
            source=TraitSource.inferred_chat, confidence=0.6, status=TraitStatus.candidate,
        ))
        ctx = ToolContext(
            repo=repo, catalog=get_catalog(), memory=None,
            user_id=SINGLE_USER_ID, conversation_id="conv-1",
            garmin=None, plan_provider=lambda: None,
        )
        out = execute_tool("explain", {"question": "what do you know about me?"}, ctx)
        assert out["ok"] is True
        assert "primary_goal" in out["answer"]
        assert "e1rm:" in out["answer"]

    def test_explain_tool_empty_only_when_truly_nothing(self):
        repo = InMemoryRepository()
        ctx = ToolContext(
            repo=repo, catalog=get_catalog(), memory=None,
            user_id=SINGLE_USER_ID, conversation_id="conv-1",
            garmin=None, plan_provider=lambda: None,
        )
        out = execute_tool("explain", {"question": "my profile?"}, ctx)
        assert out["answer"] == "Nothing recorded yet."

    def test_intake_prompt_includes_inferred_traits(self):
        from app.coach.orchestrator import Orchestrator
        from app.llm.gateway import LLMGateway

        repo = InMemoryRepository()
        _seed_garmin_sets(repo)
        ProfileService(repo).build_profile(SINGLE_USER_ID)
        settings = Settings(database_url="memory://")
        orch = Orchestrator(
            settings, repo, LLMGateway(settings), None, get_catalog(), garmin=None,
        )
        prompt = orch._intake_system_prompt(UserModel(user_id=SINGLE_USER_ID))
        assert "e1rm:" in prompt  # proposes inferred facts for confirmation, doesn't re-ask


# ------------------------------------------------------------------ API level
class TestProfileFromInputsApi:
    def test_scheduler_first_pull_backfill_persists_profile(self, client):
        """The original bug: after the initial Garmin backfill the bot had no profile.
        The backfill must persist traits like any other input."""
        from app.container import get_container
        from app.integrations.garmin.adapter import GarminAdapter
        from app.models import ActivityKind, ActivitySummary, RecoverySnapshot
        from app.scheduler import BackgroundScheduler

        class FakeAdapter(GarminAdapter):
            def pull_activities(self, start, end):
                old = date.today() - timedelta(days=120)
                return [ActivitySummary(
                    provider="garmin", external_id="old-1",
                    start=datetime(old.year, old.month, old.day, 7, 0, tzinfo=UTC),
                    day=old, kind=ActivityKind.strength, name="strength",
                )]

            def pull_recovery(self, day):
                return RecoverySnapshot(
                    provider="garmin", day=day,
                    hrv_ms=42.0, resting_hr=55, sleep_hours=7.5,
                )

        cont = get_container()
        cont.settings.garmin_personal_api_key = "test-key"
        cont.garmin = FakeAdapter(cont.settings, cont.catalog, repo=cont.repo)

        BackgroundScheduler(cont)._run_daily_pull()

        last = cont.garmin.last_sync_status(SINGLE_USER_ID)
        assert last is not None and last["ok"] is True
        assert "initial backfill" in last["detail"]
        assert "profile built from" in last["detail"]
        traits = cont.repo.list_traits(SINGLE_USER_ID)
        assert traits, "backfill must persist profile traits"
        # and the chat prefix can now show them
        from app.coach.memory.store import DefaultMemoryStore

        bundle = DefaultMemoryStore(cont.repo, cont.settings).assemble_context(
            "conv", SINGLE_USER_ID, None
        )
        assert any(t.key in bundle.prefix for t in traits)

    def test_ingest_endpoint_rebuilds_profile(self, client):
        from app.container import get_container
        from app.integrations.garmin.adapter import GarminAdapter
        from app.models import ActivityKind, ActivitySummary, RecoverySnapshot

        class FakeAdapter(GarminAdapter):
            def pull_activities(self, start, end):
                day = date.today() - timedelta(days=5)
                return [ActivitySummary(
                    provider="garmin", external_id="a-1",
                    start=datetime(day.year, day.month, day.day, 7, 0, tzinfo=UTC),
                    day=day, kind=ActivityKind.strength, name="strength",
                    exercise_sets=[],
                )]

            def pull_recovery(self, day):
                return RecoverySnapshot(
                    provider="garmin", day=day, hrv_ms=42.0, resting_hr=55,
                )

        cont = get_container()
        cont.settings.garmin_personal_api_key = "test-key"
        cont.garmin = FakeAdapter(cont.settings, cont.catalog, repo=cont.repo)

        r = client.post("/sync/garmin/ingest", params={"days": 30})
        assert r.status_code == 200, r.text
        assert "profile updated" in r.json()["detail"]
        assert cont.repo.list_traits(SINGLE_USER_ID)

    def test_manual_session_log_feeds_profile(self, client):
        """A logged workout is profile evidence: per-set manual observations are stored
        (manual wins) and the persisted profile updates immediately."""
        from app.coach.planner import generate_plan
        from app.container import get_container

        cont = get_container()
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["build muscle"],
            experience_level=ExperienceLevel.intermediate,
            days_per_week=3,
            session_minutes=45,
            equipment=["barbell", "dumbbell", "machine", "cable"],
            constraints_asked=True,
        )
        plan = generate_plan(user, cont.catalog, weeks=4)
        cont.repo.save_plan(plan)
        session = plan.all_sessions()[0]
        presc = session.prescriptions[0]

        r = client.post(
            f"/plans/{plan.id}/sessions/{session.id}/log",
            json={
                "entries": [{
                    "prescription_id": presc.id,
                    "sets": 3, "reps": 5, "weight_kg": 100.0, "rpe": 8.0,
                }],
                "mark_done": True,
            },
        )
        assert r.status_code == 200, r.text

        obs = cont.repo.query_observations(
            ObservationQuery(user_id=SINGLE_USER_ID, source="manual")
        )
        assert len(obs) == 3  # one observation per performed set
        traits = {t.key: t for t in cont.repo.list_traits(SINGLE_USER_ID)}
        assert any(k.startswith("e1rm:") for k in traits), traits.keys()
        e1rm = next(t for t in traits.values() if t.key.startswith("e1rm:"))
        assert e1rm.source in (TraitSource.derived, TraitSource.inferred_activity)
