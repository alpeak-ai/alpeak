"""HTTP-level tests for the chat spine + adapt endpoints (DESIGN.md §8, §2.9–2.10, §4).

These run the REAL app via FastAPI TestClient with DATABASE_URL=memory:// and no LLM
key. Chat is LLM-only: keyless, POST /chat is refused with 503 `no_llm_key` — there is
no deterministic answer. The tests here pin exactly that, plus the endpoints that never
touch the LLM (status, budget cap, version-checked apply, medium-loop preview, sync
wiring). LLM-driven chat turns are covered by the real-API integration tests in
tests/integration/ (marker `llm`). No mocks anywhere.

Contract pinned here:
- No key ⇒ GET /chat/status reports available=false / reason "no_llm_key", and POST /chat
  returns 503 with reason "no_llm_key"; nothing is metered (§2.9, §8).
- Hard monthly budget LLM_MONTHLY_BUDGET_USD per user: at the cap POST /chat returns 429
  budget-reached and non-chat features are unaffected; 0 = no cap (§2.10, §8).
- POST /plans/{id}/adapt/apply persists a client-supplied typed PlanDiff only if it
  introduces no new hard violation, behind a version check (§4): stale expected_version →
  409, unsafe diff → 422, success → version bump. Message-driven short-loop *preview*
  needs the LLM (503 keyless); the medium-loop preview is pure computation and works keyless.
- Versioned writes: save_plan_versioned is compare-and-set on both memory and sqlite.
- Context discipline: working set bounded by CONTEXT_TOKEN_BUDGET with a stable prefix,
  rolling summary on threshold, full transcript retrievable from the episodic store (§8).
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from app import clock

BASE_ENV = {
    "DATABASE_URL": "memory://",
    "APP_TOKEN": "test-token",
    "LLM_PROVIDER": "anthropic",
    "ANTHROPIC_API_KEY": "",
    "GOOGLE_API_KEY": "",
    "MISTRAL_API_KEY": "",
}


@pytest.fixture
def client_factory():
    """Build a keyless TestClient with a fresh container per test."""
    made_keys: set[str] = set()

    def _make(**extra: str) -> TestClient:
        env = {**BASE_ENV, **extra}
        for k, v in env.items():
            os.environ[k] = v
            made_keys.add(k)
        import app.auth as auth_mod
        from app.config import get_settings
        from app.container import get_container

        get_settings.cache_clear()
        get_container.cache_clear()
        auth_mod._auth_provider = None
        from app.main import create_app

        app = create_app()
        client = TestClient(app)
        client.headers["Authorization"] = f"Bearer {os.environ['APP_TOKEN']}"
        return client

    yield _make
    for k in made_keys:
        os.environ.pop(k, None)
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def _seed_plan(client: TestClient):
    """Persist a valid 4-week plan via the deterministic planner."""
    from app.coach.planner import generate_plan
    from app.container import get_container
    from app.data.exercise_db import get_catalog
    from app.models import UserModel
    from app.models.common import SINGLE_USER_ID
    from app.models.user import ExperienceLevel

    c = get_container()
    user = UserModel(
        user_id=SINGLE_USER_ID,
        goals=["build muscle"],
        experience_level=ExperienceLevel.intermediate,
        days_per_week=3,
        session_minutes=45,
        equipment=["barbell", "dumbbell", "machine", "cable"],
        constraints_asked=True,
    )
    plan = generate_plan(user, get_catalog(), weeks=4)
    c.repo.save_plan(plan)
    return plan


def _swap_op(plan) -> dict:
    """A valid swap op: replace the first prescription with another exercise of the same
    movement pattern available with the user's equipment (built from the real catalog)."""
    from app.container import get_container

    catalog = get_container().catalog
    sess = plan.all_sessions()[0]
    presc = sess.prescriptions[0]
    orig = catalog.get(presc.exercise_id)
    substitute = next(
        e for e in catalog.by_pattern(orig.movement_pattern, equipment=["barbell", "dumbbell", "machine", "cable"])
        if e.id != orig.id
    )
    return {
        "op": "swap_exercise",
        "session_id": sess.id,
        "prescription_id": presc.id,
        "new_exercise_id": substitute.id,
        "rationale": "swap to a same-pattern alternative",
    }


def _seed_spend(client: TestClient, cost_usd: float) -> None:
    from app.container import get_container
    from app.models import Feature, UsageEvent
    from app.models.common import SINGLE_USER_ID, utcnow

    get_container().repo.record_usage(
        UsageEvent(
            user_id=SINGLE_USER_ID,
            feature=Feature.chat,
            model="claude-haiku-5-5",
            tokens_in=1000,
            tokens_out=100,
            cost_usd=cost_usd,
            created_at=utcnow(),
        )
    )


class TestChatStatusOffline:
    """§8/§2.9: no key ⇒ explicit offline state, and chat is refused — no LLM, no chat."""

    def test_status_reports_offline_when_keyless(self, client_factory):
        c = client_factory()
        r = c.get("/chat/status")
        assert r.status_code == 200
        body = r.json()
        assert body["available"] is False
        assert body["reason"] == "no_llm_key"
        assert body["llm_offline"] is True
        assert body["budget"]["reached"] is False
        assert body["budget"]["monthly_budget_usd"] == 0.0

    def test_keyless_chat_is_refused_with_503_and_meters_nothing(self, client_factory):
        c = client_factory()
        r = c.post("/chat", json={"message": "hello there"})
        assert r.status_code == 503
        assert r.json()["detail"]["reason"] == "no_llm_key"
        # no provider call happened ⇒ nothing metered, nothing spent
        u = c.get("/usage").json()
        assert u["event_count"] == 0
        assert u["total_usd"] == 0.0


class TestBudgetCap:
    """§2.10/§8: LLM_MONTHLY_BUDGET_USD is a hard per-user monthly cap on chat only."""

    def test_cap_pauses_chat_but_not_other_features(self, client_factory):
        c = client_factory(LLM_MONTHLY_BUDGET_USD="1.0")
        _seed_spend(c, 2.0)  # $2 this month > $1 cap
        s = c.get("/chat/status").json()
        assert s["available"] is False
        assert s["reason"] == "budget_reached"
        assert s["budget"]["reached"] is True
        assert s["budget"]["spent_usd"] == 2.0
        assert s["budget"]["monthly_budget_usd"] == 1.0
        r = c.post("/chat", json={"message": "hi"})
        assert r.status_code == 429
        assert r.json()["detail"]["reason"] == "budget_reached"
        # non-chat features keep working
        assert c.get("/plans").status_code == 200
        assert c.get("/usage").status_code == 200

    def test_zero_budget_means_no_cap(self, client_factory):
        c = client_factory(LLM_MONTHLY_BUDGET_USD="0")
        _seed_spend(c, 2.0)
        s = c.get("/chat/status").json()
        assert s["budget"]["reached"] is False
        # keyless: no cap, but still no LLM ⇒ 503 no_llm_key (not a 429)
        r = c.post("/chat", json={"message": "hi"})
        assert r.status_code == 503
        assert r.json()["detail"]["reason"] == "no_llm_key"

    def test_spend_from_other_months_does_not_count(self, client_factory):
        from datetime import timedelta

        from app.container import get_container
        from app.models import Feature, UsageEvent
        from app.models.common import SINGLE_USER_ID

        c = client_factory(LLM_MONTHLY_BUDGET_USD="1.0")
        old = clock.now() - timedelta(days=45)
        get_container().repo.record_usage(
            UsageEvent(
                user_id=SINGLE_USER_ID, feature=Feature.chat, model="m",
                cost_usd=5.0, created_at=old,
            )
        )
        s = c.get("/chat/status").json()
        assert s["budget"]["reached"] is False
        assert s["budget"]["spent_usd"] == 0.0
        r = c.post("/chat", json={"message": "hi"})
        assert r.status_code == 503  # keyless — refused before any LLM call


class TestAdaptApplyKeyless:
    """§4 + §8: apply persists a validated typed PlanDiff behind a version check — no LLM
    involved (the client supplies the ops). The message-driven short-loop *preview*
    is LLM-only and is refused keyless."""

    def test_apply_valid_diff_persists_with_version_bump(self, client_factory):
        c = client_factory()
        plan = _seed_plan(c)
        v0 = plan.version
        op = _swap_op(plan)
        r = c.post(
            f"/plans/{plan.id}/adapt/apply",
            json={"loop": "short", "scope": "session", "rationale": "swap", "ops": [op],
                  "expected_version": v0},
        )
        assert r.status_code == 200, r.text
        new_plan = r.json()
        assert new_plan["version"] == v0 + 1
        before = {p.id: p.exercise_id for s in plan.all_sessions() for p in s.prescriptions}
        after = {
            p["id"]: p["exercise_id"]
            for b in new_plan["blocks"]
            for w in b["weeks"]
            for s in w["sessions"]
            for p in s["prescriptions"]
        }
        assert before != after, "the applied diff should change the plan"

    def test_apply_with_stale_version_conflicts_and_keeps_plan(self, client_factory):
        c = client_factory()
        plan = _seed_plan(c)
        v0 = plan.version  # capture before any mutation (in-memory repo aliases objects)
        op = _swap_op(plan)
        from app.container import get_container

        repo = get_container().repo
        # a concurrent writer (scheduler / manual log) bumps the version first
        p = repo.get_plan(plan.id)
        p.version += 1
        repo.save_plan(p)
        r = c.post(
            f"/plans/{plan.id}/adapt/apply",
            json={"loop": "short", "scope": "session", "rationale": "swap", "ops": [op],
                  "expected_version": v0},
        )
        assert r.status_code == 409
        assert r.json()["detail"]["reason"] == "version_conflict"
        assert repo.get_plan(plan.id).version == v0 + 1

    def test_apply_rejects_diff_introducing_hard_violation(self, client_factory):
        c = client_factory()
        plan = _seed_plan(c)
        sess = plan.all_sessions()[0]
        presc = sess.prescriptions[0]
        ops = [
            {
                "op": "adjust_sets",
                "session_id": sess.id,
                "prescription_id": presc.id,
                "sets_delta": 100,
                "rationale": "way too much",
            }
        ]
        from app.container import get_container

        r = c.post(
            f"/plans/{plan.id}/adapt/apply",
            json={
                "loop": "short", "scope": "session", "rationale": "x",
                "ops": ops, "expected_version": plan.version,
            },
        )
        assert r.status_code == 422
        # plan untouched
        assert get_container().repo.get_plan(plan.id).version == plan.version

    def test_message_preview_keyless_is_refused_medium_preview_works(self, client_factory):
        c = client_factory()
        plan = _seed_plan(c)
        # message-driven short loop needs the LLM → 503 keyless
        r = c.post(f"/plans/{plan.id}/adapt/preview", json={"message": "my lower back is sore"})
        assert r.status_code == 503
        assert r.json()["detail"]["reason"] == "no_llm_key"
        # medium loop is pure computation over logged actuals → works keyless
        r = c.post(f"/plans/{plan.id}/adapt/preview", json={})
        assert r.status_code == 200
        assert "ops" in r.json()


class TestVersionedWrites:
    """The version check primitive itself (Repository seam)."""

    def test_save_plan_versioned_conflict_inmemory(self, client_factory):
        client_factory()
        from app.coach.planner import generate_plan
        from app.container import get_container
        from app.data.exercise_db import get_catalog
        from app.data.repository import PlanVersionConflict
        from app.models import UserModel
        from app.models.common import SINGLE_USER_ID
        from app.models.user import ExperienceLevel

        repo = get_container().repo
        user = UserModel(
            user_id=SINGLE_USER_ID, goals=["get stronger"],
            experience_level=ExperienceLevel.beginner, days_per_week=3,
            equipment=["dumbbell"], constraints_asked=True,
        )
        plan = generate_plan(user, get_catalog(), weeks=2)
        repo.save_plan(plan)
        p2 = plan.model_copy(deep=True)
        p2.version = plan.version + 1
        repo.save_plan_versioned(plan.id, plan.version, p2)
        assert repo.get_plan(plan.id).version == plan.version + 1
        with pytest.raises(PlanVersionConflict):
            repo.save_plan_versioned(plan.id, plan.version, plan)  # stale expected_version

    def test_save_plan_versioned_sqlite(self, tmp_path):
        from app.coach.planner import generate_plan
        from app.data.exercise_db import get_catalog
        from app.data.repository import PlanVersionConflict
        from app.data.repository_sql import SqliteRepository
        from app.models import UserModel
        from app.models.common import SINGLE_USER_ID
        from app.models.user import ExperienceLevel

        repo = SqliteRepository(str(tmp_path / "t.db"))
        user = UserModel(
            user_id=SINGLE_USER_ID, goals=["get stronger"],
            experience_level=ExperienceLevel.beginner, days_per_week=3,
            equipment=["dumbbell"], constraints_asked=True,
        )
        plan = generate_plan(user, get_catalog(), weeks=2)
        repo.save_plan(plan)
        p2 = plan.model_copy(deep=True)
        p2.version += 1
        repo.save_plan_versioned(plan.id, plan.version, p2)
        assert repo.get_plan(plan.id).version == plan.version + 1
        with pytest.raises(PlanVersionConflict):
            repo.save_plan_versioned(plan.id, plan.version, plan)


class TestContextDiscipline:
    """§8: bounded working set, stable prefix, episodic store + rolling summary."""

    def _store(self, budget: int = 600):
        from app.coach.memory.store import DefaultMemoryStore
        from app.config import Settings
        from app.data.repository import InMemoryRepository

        s = Settings(
            database_url="memory://",
            anthropic_api_key="", google_api_key="", mistral_api_key="",
            context_token_budget=budget,
            compaction_turn_threshold=8,
            recent_turns_verbatim=6,
        )
        repo = InMemoryRepository()
        return DefaultMemoryStore(repo, s), repo, s

    def test_working_set_bounded_prefix_stable_episodic_retrievable(self):
        from app.models import ChatMessage, ChatRole
        from app.models.common import SINGLE_USER_ID

        store, repo, s = self._store(budget=600)
        convo = "c1"
        user = repo.get_user_model(SINGLE_USER_ID)
        user.goals = ["build muscle"]
        repo.save_user_model(user)
        for i in range(30):
            store.append_episodic(ChatMessage(
                conversation_id=convo, role=ChatRole.user,
                content=f"message number {i} " + "word " * 40,
            ))
            store.append_episodic(ChatMessage(
                conversation_id=convo, role=ChatRole.assistant,
                content=f"reply {i} " + "word " * 40,
            ))
        b1 = store.assemble_context(convo, SINGLE_USER_ID, None)
        assert b1.token_estimate <= s.context_token_budget
        assert b1.prefix  # stable prefix present (profile narrative + traits)
        # compaction on threshold → rolling summary; full transcript retained
        assert store.maybe_compact(convo) is True
        assert repo.get_summary(convo) is not None
        assert len(repo.get_messages(convo)) == 60
        b2 = store.assemble_context(convo, SINGLE_USER_ID, None)
        assert b2.prefix == b1.prefix, "stable prefix must not change between turns"
        assert b2.rolling_summary
        assert b2.token_estimate <= s.context_token_budget
        # episodic retrieval from the verbatim store
        hits = store.search_episodic(convo, "message number 29")
        assert hits and "29" in hits[0].content


def test_stored_suggestions_come_back_in_the_language_read_now(client_factory):
    """A suggested reply is stored in the language of its day; someone who has switched
    since reads it in their language now, both ways. A model's own words stay as written."""
    from app.coach.feed import MAIN_CONVERSATION_ID
    from app.container import get_container
    from app.models import SINGLE_USER_ID, ChatMessage, ChatRole
    from app.tenancy import conversation_key

    client = client_factory()
    key = conversation_key(SINGLE_USER_ID, MAIN_CONVERSATION_ID)
    get_container().repo.append_message(ChatMessage(
        conversation_id=key, role=ChatRole.assistant, content="Your plan is ready",
        quick_replies=[{"label": "See my first workout", "action": "open_today"},
                       {"label": "Plus de variété", "action": "send"},
                       {"label": "Swap the squats for lunges", "action": "send"}]))

    def labels(lang: str) -> list[str]:
        (m,) = client.get("/chat/messages", headers={"Accept-Language": lang}).json()
        return [q["label"] for q in m["quick_replies"]]

    assert labels("fr") == ["Voir ma première séance", "Plus de variété", "Swap the squats for lunges"]
    assert labels("en") == ["See my first workout", "More variety", "Swap the squats for lunges"]
