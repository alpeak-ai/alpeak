"""Tests for the profile REST surface, the coach feed, and the get_profile chat tool
(DESIGN.md §5, §13, §11, §3).

Pinned contract:
- GET /profile returns the assembled profile — every trait with governance fields — and
  never 404s on an empty profile ("no profile yet" is not a state, §5).
- POST /profile/traits declares a trait (source=declared, confidence 1.0, active).
- POST /profile/traits/{key}/confirm promotes a candidate to active.
- POST /profile/traits/{key}/correct stores the user's value as declared; a later
  observation-driven rebuild does NOT overwrite it (manual entries win, §2.6).
- POST /profile/traits/{key}/reject marks the trait rejected and rebuilds never
  resurrect it (§5). Unknown keys → 404.
- The get_profile chat tool answers "what's my profile?" from the persisted traits.
- The coach feed: POST /chat with no conversation_id lands in the main conversation;
  GET /chat/messages exposes it (including coach-posted messages); post_assistant_message
  dedupes exact repeats; the scheduler's daily pull and the ingest endpoint both post a
  Garmin analysis message after the first import, and never again once it has
  reported the strength history (daily re-syncs stay quiet).

No mocks: real repositories, real TestClient; the Garmin adapter subclass replaces only
the network pull (same pattern as test_profile_continuous.py / test_garmin_sync.py).
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.coach.feed import (
    MAIN_CONVERSATION_ID,
    analysis_done_message,
    is_analysis_message,
    post_assistant_message,
)
from app.coach.profile import ProfileService
from app.coach.tools import ToolContext, execute_tool
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import (
    SINGLE_USER_ID,
    Observation,
    ObservationKind,
    ProfileTrait,
    TraitSource,
    TraitStatus,
)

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


# ------------------------------------------------------------------ GET /profile
class TestGetProfile:
    def test_empty_profile_is_ok_not_404(self, client):
        r = client.get("/profile")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["user_id"] == SINGLE_USER_ID
        assert body["traits"] == []
        assert "updated_at" in body

    def test_returns_traits_with_governance_fields(self, client):
        from app.container import get_container

        repo = get_container().repo
        repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="avg_sessions_per_week", value=4,
            source=TraitSource.inferred_activity, confidence=0.8,
            status=TraitStatus.active, evidence=["obs_1", "obs_2"],
        ))
        r = client.get("/profile")
        assert r.status_code == 200
        traits = r.json()["traits"]
        assert len(traits) == 1
        t = traits[0]
        assert t["key"] == "avg_sessions_per_week"
        assert t["value"] == 4
        assert t["source"] == "inferred_activity"
        assert t["status"] == "active"
        assert t["confidence"] == 0.8
        assert t["evidence"] == ["obs_1", "obs_2"]

    def test_to_confirm_lists_only_steerable_candidates(self, client):
        """Only user-steerable preferences are queued for Yes/No; hard facts and data
        inferences (race history, body-battery notes) are kept silently (§5, §13)."""
        from app.container import get_container

        repo = get_container().repo
        for key, value, source, status in [
            ("session_minutes", 40, TraitSource.inferred_llm, TraitStatus.candidate),
            ("equipment_access", ["gym", "outdoor"], TraitSource.inferred_llm, TraitStatus.candidate),
            ("goals", ["endurance"], TraitSource.inferred_chat, TraitStatus.candidate),
            ("notes", "Body battery dips after poor sleep", TraitSource.inferred_llm, TraitStatus.candidate),
            ("race_history", "Half marathon, October", TraitSource.inferred_llm, TraitStatus.candidate),
            ("constraints", "recovery after intense cardio", TraitSource.inferred_llm, TraitStatus.candidate),
            ("primary_training_days", ["Monday"], TraitSource.inferred_llm, TraitStatus.active),
        ]:
            repo.save_trait(ProfileTrait(
                user_id=SINGLE_USER_ID, key=key, value=value, source=source,
                confidence=0.6, status=status,
            ))
        body = client.get("/profile").json()
        assert sorted(body["to_confirm"]) == ["equipment_access", "goals", "session_minutes"]
        # Non-steerable candidates are still part of the profile, just not asked about.
        assert {"notes", "race_history", "constraints"} <= {t["key"] for t in body["traits"]}

        r = client.post("/profile/traits/session_minutes/confirm")
        assert r.status_code == 200, r.text
        assert "session_minutes" not in client.get("/profile").json()["to_confirm"]

    def test_categories_and_history_tidied_for_display(self, client):
        """GET /profile classifies every trait (one source of truth for grouping) and shows
        history lists without raw workout titles, even for traits stored before (§5, §13)."""
        from app.container import get_container

        repo = get_container().repo
        for key, value in [
            ("preferred_exercises", ["running", "core (Abs 9 Min)"]),
            ("goals", ["endurance"]),
            ("session_minutes", 40),
            ("avg_sleep_hours", 7.9),
            ("constraints", "recovery after intense cardio"),
        ]:
            repo.save_trait(ProfileTrait(
                user_id=SINGLE_USER_ID, key=key, value=value, source=TraitSource.inferred_llm,
                confidence=0.6, status=TraitStatus.candidate,
            ))
        body = client.get("/profile").json()
        # Activity categories proposed as "preferred exercises" (lifts) are the activity mix.
        assert body["categories"] == {
            "activity_mix": "history",
            "goals": "about",
            "session_minutes": "preferences",
            "avg_sleep_hours": "recovery",
            "constraints": "other",
        }
        by_key = {t["key"]: t for t in body["traits"]}
        assert by_key["activity_mix"]["value"] == ["running", "core"]
        assert "activity_mix" not in body["to_confirm"]
        assert sorted(body["to_confirm"]) == ["goals", "session_minutes"]

    def test_other_facts_skip_what_the_categories_show(self, client):
        """The profile screen lists, under "Other details", only traits no category or
        read-out shows already, so nothing appears twice (§13)."""
        from app.container import get_container

        repo = get_container().repo
        for key, value in [
            ("session_minutes", 40),
            ("injuries", ["left knee"]),
            ("hrv_baseline_ms", 62),
            ("e1rm:bench_press", 80.0),
            ("coaching_push", "high"),
            ("notes", "Trains early mornings"),
        ]:
            repo.save_trait(ProfileTrait(
                user_id=SINGLE_USER_ID, key=key, value=value, source=TraitSource.declared,
                confidence=1.0, status=TraitStatus.active,
            ))
        body = client.get("/profile").json()
        assert body["other_facts"] == ["notes"]

    def test_profile_rebuilt_from_observations_on_read(self, client):
        from app.container import get_container

        repo = get_container().repo
        _seed_garmin_sets(repo)
        r = client.get("/profile")
        assert r.status_code == 200
        keys = [t["key"] for t in r.json()["traits"]]
        assert any(k.startswith("e1rm:") for k in keys), keys


# ------------------------------------------------------------------ mutations
class TestTraitMutations:
    def test_create_declared_trait(self, client):
        r = client.post("/profile/traits", json={"key": "goal", "value": "get stronger"})
        assert r.status_code == 200, r.text
        t = r.json()
        assert t["source"] == "declared"
        assert t["confidence"] == 1.0
        assert t["status"] == "active"
        assert t["value"] == "get stronger"
        # persisted
        r2 = client.get("/profile")
        assert any(x["key"] == "goal" for x in r2.json()["traits"])

    def test_create_rejects_empty_key(self, client):
        r = client.post("/profile/traits", json={"key": "  ", "value": "x"})
        assert r.status_code == 422

    def test_confirm_promotes_candidate(self, client):
        from app.container import get_container

        get_container().repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="motivation", value="high",
            source=TraitSource.inferred_chat, confidence=0.5,
            status=TraitStatus.candidate,
        ))
        r = client.post("/profile/traits/motivation/confirm")
        assert r.status_code == 200, r.text
        t = r.json()
        assert t["status"] == "active"
        assert t["confidence"] == pytest.approx(0.7)

    def test_correct_stores_declared_and_survives_rebuild(self, client):
        """Manual entries win (§2.6): after the user corrects an inferred trait, an
        observation-driven rebuild must not overwrite the correction."""
        from app.container import get_container

        repo = get_container().repo
        _seed_garmin_sets(repo)
        ProfileService(repo).build_profile(SINGLE_USER_ID)
        e1rm_key = next(t.key for t in repo.list_traits(SINGLE_USER_ID) if t.key.startswith("e1rm:"))

        r = client.post(f"/profile/traits/{e1rm_key}/correct", json={"value": 123.0})
        assert r.status_code == 200, r.text
        t = r.json()
        assert t["value"] == 123.0
        assert t["source"] == "declared"
        assert t["confidence"] == 1.0
        assert t["status"] == "active"

        # rebuild from the same observations — the correction must stick
        ProfileService(repo).build_profile(SINGLE_USER_ID)
        after = ProfileService(repo).get_trait(e1rm_key, SINGLE_USER_ID)
        assert after.value == 123.0
        assert after.source == TraitSource.declared

    def test_reject_marks_and_is_not_resurrected(self, client):
        from app.container import get_container

        repo = get_container().repo
        _seed_garmin_sets(repo)
        ProfileService(repo).build_profile(SINGLE_USER_ID)
        e1rm_key = next(t.key for t in repo.list_traits(SINGLE_USER_ID) if t.key.startswith("e1rm:"))

        r = client.post(f"/profile/traits/{e1rm_key}/reject", json={"reason": "wrong, I never lifted that"})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "rejected"

        # a rebuild re-derives the same e1rm from the observations — it must stay rejected
        ProfileService(repo).build_profile(SINGLE_USER_ID)
        after = ProfileService(repo).get_trait(e1rm_key, SINGLE_USER_ID)
        assert after.status == TraitStatus.rejected

    def test_rejecting_an_injury_trait_stops_protecting_it(self, client):
        """The planner reads UserModel.injuries: rejecting or correcting the injury trait on
        the profile page must take the region out there too (it used to stay forever)."""
        from app.container import get_container

        repo = get_container().repo
        user = repo.get_user_model(SINGLE_USER_ID)
        user.injuries = ["knee", "shoulder"]
        repo.save_user_model(user)
        repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="injuries", value=["knee", "shoulder"],
            source=TraitSource.inferred_chat, confidence=0.6, status=TraitStatus.active,
        ))
        r = client.post("/profile/traits/injuries/correct", json={"value": ["shoulder"]})
        assert r.status_code == 200, r.text
        assert repo.get_user_model(SINGLE_USER_ID).injuries == ["shoulder"]

        r = client.post("/profile/traits/injuries/reject", json={"reason": "healed"})
        assert r.status_code == 200, r.text
        assert repo.get_user_model(SINGLE_USER_ID).injuries == []

    def test_unknown_key_is_404(self, client):
        for suffix, body in (("confirm", None), ("correct", {"value": 1}), ("reject", {"reason": "x"})):
            r = client.post(f"/profile/traits/nope:{suffix}", json=body)
            assert r.status_code == 404, (suffix, r.text)


# ------------------------------------------------------------------ chat tool
class TestGetProfileTool:
    def test_get_profile_tool_returns_traits_and_declared(self):
        repo = InMemoryRepository()
        _seed_garmin_sets(repo)
        ProfileService(repo).build_profile(SINGLE_USER_ID)
        repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="primary_goal", value="build strength",
            source=TraitSource.inferred_chat, confidence=0.6,
            status=TraitStatus.candidate,
        ))
        from app.models.user import ExperienceLevel

        user = repo.get_user_model(SINGLE_USER_ID)
        user.goals = ["build muscle"]
        user.experience_level = ExperienceLevel.intermediate
        repo.save_user_model(user)

        ctx = ToolContext(
            repo=repo, catalog=get_catalog(), memory=None,
            user_id=SINGLE_USER_ID, conversation_id="conv-1",
            garmin=None, plan_provider=lambda: None,
        )
        out = execute_tool("get_profile", {}, ctx)
        assert out["ok"] is True
        keys = [t["key"] for t in out["traits"]]
        assert "primary_goal" in keys
        assert any(k.startswith("e1rm:") for k in keys)
        assert out["declared"]["goals"] == ["build muscle"]
        assert out["declared"]["experience_level"] == "intermediate"
        assert out["planning_inputs"] is not None

    def test_get_profile_tool_empty_profile(self):
        repo = InMemoryRepository()
        ctx = ToolContext(
            repo=repo, catalog=get_catalog(), memory=None,
            user_id=SINGLE_USER_ID, conversation_id="conv-1",
            garmin=None, plan_provider=lambda: None,
        )
        out = execute_tool("get_profile", {}, ctx)
        assert out["ok"] is True
        assert out["traits"] == []


# ------------------------------------------------------------------ coach feed
class TestCoachFeed:
    def test_post_assistant_message_dedupes_exact_repeat(self):
        repo = InMemoryRepository()
        first = post_assistant_message(repo, "hello there")
        assert first is not None
        assert post_assistant_message(repo, "hello there") is None
        assert len(repo.get_messages(MAIN_CONVERSATION_ID)) == 1
        other = post_assistant_message(repo, "something else")
        assert other is not None
        assert len(repo.get_messages(MAIN_CONVERSATION_ID)) == 2

    def test_analysis_done_message_none_when_nothing_new_and_announced(self):
        repo = InMemoryRepository()
        repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="x", value=1,
            source=TraitSource.derived, confidence=0.9, status=TraitStatus.active,
        ))
        post_assistant_message(repo, "Garmin analysis done — earlier run.")
        assert analysis_done_message(repo, SINGLE_USER_ID, observations_ingested=0) is None

    def test_analysis_done_message_is_posted_once_not_on_every_sync(self):
        repo = InMemoryRepository()
        repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="x", value=1,
            source=TraitSource.derived, confidence=0.9, status=TraitStatus.active,
        ))
        post_assistant_message(
            repo, "I've been through your Garmin history: 76 strength sessions. "
            "Here's what I see.",
        )
        # a daily sync always brings new observations; that is not news worth re-announcing
        assert analysis_done_message(repo, SINGLE_USER_ID, observations_ingested=12) is None
        # a database holding the old wording doesn't get a second announcement either
        old = InMemoryRepository()
        post_assistant_message(
            old, "Garmin analysis done — I went through 76 strength session(s) from your "
            "Garmin history.",
        )
        assert analysis_done_message(old, SINGLE_USER_ID, observations_ingested=12) is None
        # but a first-ever announcement still goes out even with 0 new observations
        repo2 = InMemoryRepository()
        assert analysis_done_message(repo2, SINGLE_USER_ID, observations_ingested=0) is not None

    def test_chat_messages_endpoint_returns_main_conversation(self, client):
        from app.container import get_container

        repo = get_container().repo
        post_assistant_message(repo, "Garmin analysis done — test.")
        r = client.get("/chat/messages")
        assert r.status_code == 200
        msgs = r.json()
        assert len(msgs) == 1
        assert msgs[0]["role"] == "assistant"
        assert msgs[0]["conversation_id"] == MAIN_CONVERSATION_ID
        assert "Garmin analysis done" in msgs[0]["content"]

    def test_scheduler_daily_pull_posts_analysis_done_message(self, client):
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
                    provider="garmin", day=day, hrv_ms=42.0, resting_hr=55, sleep_hours=7.5,
                )

        cont = get_container()
        cont.settings.garmin_personal_api_key = "test-key"
        cont.garmin = FakeAdapter(cont.settings, cont.catalog, repo=cont.repo)

        BackgroundScheduler(cont)._run_daily_pull()

        msgs = client.get("/chat/messages").json()
        analysis_msgs = [m for m in msgs if is_analysis_message(m["content"])]
        assert analysis_msgs, f"expected an analysis-done message in the main conversation, got {[m['content'][:60] for m in msgs]}"
        assert "trait" not in analysis_msgs[-1]["content"], "no app internals in coach messages"

    def test_ingest_endpoint_posts_analysis_done_message(self, client):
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

        msgs = client.get("/chat/messages").json()
        assert any(is_analysis_message(m["content"]) for m in msgs)

    def test_ingest_without_new_data_does_not_spam_the_feed(self, client):
        from app.container import get_container
        from app.integrations.garmin.adapter import GarminAdapter
        from app.models import RecoverySnapshot

        class FakeAdapter(GarminAdapter):
            def pull_activities(self, start, end):
                return []

            def pull_recovery(self, day):
                return RecoverySnapshot(provider="garmin", day=day)

        cont = get_container()
        cont.settings.garmin_personal_api_key = "test-key"
        cont.garmin = FakeAdapter(cont.settings, cont.catalog, repo=cont.repo)

        # first ingest: no observations, no traits yet -> one announcement (profile empty)
        r = client.post("/sync/garmin/ingest", params={"days": 30})
        assert r.status_code == 200
        first = client.get("/chat/messages").json()
        assert len(first) == 1
        # second identical ingest: nothing new, already announced, still no traits -> no new message
        r = client.post("/sync/garmin/ingest", params={"days": 30})
        assert r.status_code == 200
        assert client.get("/chat/messages").json() == first
