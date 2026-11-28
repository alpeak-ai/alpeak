"""Bounded periodic synthesis → curation gate → chat (DESIGN.md §9 long loop, §16 step 7).

Real objects only: the in-memory app repository, the real knowledge repository with the
bundled packs, the deterministic synthesizer (a real deterministic component, not a model
stand-in), the persistent curation gate writing a real JSON file, and the HTTP app via
TestClient. The LLM synthesizer path is exercised by the live integration tests.

Contract pinned here:
- Cadence: one run per `cadence_days`; the last run is a durable sync cursor; `force`
  (manual trigger) skips only the cadence. No observations ⇒ no run, cursor untouched.
- Bounds: only observations since the last run, capped to `max_observations`; skipped at
  the monthly budget cap.
- Nothing synthesized reaches chat without manual review AND pack promotion; no
  auto-approval; insight ids are unique per run.
- The queue + synthesized packs survive a restart; wipe forgets them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.config import Settings
from app.data.repository import InMemoryRepository
from app.knowledge.chat_context import BUNDLED_PACKS_DIR, ChatKnowledge
from app.knowledge.models import SynthesisConfig
from app.knowledge.periodic import (
    SYNTHESIS_SOURCE,
    SYNTHESIS_STREAM,
    PersistentCurationGate,
    last_synthesis_run,
    run_periodic_synthesis,
)
from app.knowledge.repository import InMemoryKnowledgeRepository
from app.knowledge.retriever import KnowledgeRetriever
from app.knowledge.synthesizer import DeterministicSynthesizer
from app.models import SINGLE_USER_ID
from app.models.knowledge import CurationStatus, PackStatus, ReviewAction
from app.models.observation import Observation, ObservationKind
from app.models.usage import Feature, UsageEvent

NOW = datetime(2026, 11, 24, 7, 0, tzinfo=UTC)
UID = SINGLE_USER_ID


def _settings(**kw) -> Settings:
    return Settings(
        database_url="memory://", anthropic_api_key="", google_api_key="",
        mistral_api_key="", **kw,
    )


def _obs(n: int, end: datetime = NOW, kind=ObservationKind.activity) -> list[Observation]:
    out = []
    for i in range(n):
        ts = end - timedelta(hours=6 * (n - i))
        out.append(
            Observation(
                user_id=UID, kind=kind, source="garmin", external_id=f"{kind.value}-{ts:%Y%m%d%H}",
                timestamp=ts, day=ts.date(), payload={"duration_min": 45},
            )
        )
    return out


def _synth_hits(chat: ChatKnowledge, query: str, user_id: str = UID):
    return [h for h in chat.retrieve(query, limit=50, user_id=user_id)
            if h.pack.curator == "synthesizer"]


class World:
    def __init__(self, tmp_path, max_observations: int = 100):
        self.path = tmp_path / "knowledge" / "curation.json"
        self.repo = InMemoryRepository()
        self.krepo = InMemoryKnowledgeRepository()
        self.krepo.load_packs_from_directory(BUNDLED_PACKS_DIR)
        self.gate = PersistentCurationGate(self.krepo, self.path, get_now=lambda: NOW)
        self.synth = DeterministicSynthesizer(
            KnowledgeRetriever(self.krepo), config=SynthesisConfig(max_observations=max_observations)
        )
        self.chat = ChatKnowledge(self.krepo)
        self.settings = _settings()

    def run(self, now=NOW, force=False, settings=None, user_id=UID):
        return run_periodic_synthesis(
            repo=self.repo, synthesizer=self.synth, gate=self.gate, user_id=user_id,
            settings=settings or self.settings, now=now, force=force,
        )


@pytest.fixture
def world(tmp_path) -> World:
    return World(tmp_path)


class TestCadenceAndBounds:
    def test_no_observations_means_no_run_and_no_cursor(self, world):
        r = world.run()
        assert (r.ran, r.reason) == (False, "no_new_observations")
        assert world.repo.get_sync_cursor(UID, SYNTHESIS_SOURCE, SYNTHESIS_STREAM) is None

    def test_first_run_queues_insights_and_records_the_run(self, world):
        world.repo.add_observations(_obs(8) + _obs(4, kind=ObservationKind.health))
        r = world.run()
        assert r.ran and r.reason == "ok"
        assert r.observations == 12
        assert r.insights >= 2 and r.queued == r.insights
        assert r.auto_approved == 0
        assert last_synthesis_run(world.repo, UID) == NOW
        assert len(world.gate.list_pending()) == r.insights

    def test_runs_once_per_cadence(self, world):
        world.repo.add_observations(_obs(8))
        assert world.run().ran
        world.repo.add_observations(_obs(8, end=NOW + timedelta(days=3)))
        assert world.run(now=NOW + timedelta(days=3)).reason == "not_due"
        later = NOW + timedelta(days=7)
        world.repo.add_observations(_obs(8, end=later))
        r = world.run(now=later)
        assert r.ran
        assert last_synthesis_run(world.repo, UID) == later

    def test_force_skips_only_the_cadence(self, world):
        world.repo.add_observations(_obs(8))
        assert world.run().ran
        world.repo.add_observations(_obs(2, end=NOW + timedelta(hours=13)))
        assert world.run(force=True).ran
        capped = _settings(llm_monthly_budget_usd=0.01)
        world.repo.record_usage(
            UsageEvent(user_id=UID, created_at=NOW, feature=Feature.chat, cost_usd=0.02)
        )
        assert world.run(force=True, settings=capped).reason == "budget_reached"

    def test_only_new_observations_capped_to_max(self, tmp_path):
        w = World(tmp_path, max_observations=5)
        w.repo.add_observations(_obs(20))
        assert w.run().observations == 5
        # observations from before the last run are not re-synthesized
        later = NOW + timedelta(days=8)
        w.repo.add_observations(_obs(2, end=later))
        assert w.run(now=later).observations == 2

    def test_insight_ids_are_unique_per_run(self, world):
        world.repo.add_observations(_obs(8))
        world.run()
        later = NOW + timedelta(days=7)
        world.repo.add_observations(_obs(8, end=later))
        world.run(now=later)
        ids = [i.insight.id for i in world.gate.list_pending()]
        assert len(ids) == len(set(ids)) == 2
        assert all(i.endswith(("20261124", "20261201")) for i in ids)


class TestReviewGatesChat:
    def _activity_item(self, world):
        world.repo.add_observations(_obs(8))
        world.run()
        (item,) = [
            i for i in world.gate.list_pending() if "activity_pattern" in i.insight.id
        ]
        return item

    def test_unreviewed_insights_never_reach_chat(self, world):
        self._activity_item(world)
        world.chat.reindex()
        assert _synth_hits(world.chat, "consistent training activity adherence") == []

    def test_approve_then_promote_makes_it_citable(self, world):
        item = self._activity_item(world)
        reviewed = world.gate.review(item.id, ReviewAction.approve, reviewer="owner")
        assert reviewed is not None and reviewed.status == CurationStatus.approved
        (pack,) = world.gate.synthesized_packs()
        assert pack.status == PackStatus.pending_review
        world.chat.reindex()
        assert _synth_hits(world.chat, "consistent training activity adherence") == []

        promoted = world.gate.promote_pack(pack.id, reviewer="owner")
        assert promoted.status == PackStatus.approved
        world.chat.reindex()
        hits = _synth_hits(world.chat, "consistent training activity adherence")
        assert hits and hits[0].pack.id == pack.id
        text, cites = world.chat.resolve_citations(f"You show up {hits[0].tag}.", UID)
        assert text == "You show up [1]."
        assert cites[0].entry_id == hits[0].entry.id

    def test_reject_removes_from_queue_without_applying(self, world):
        item = self._activity_item(world)
        out = world.gate.review(item.id, ReviewAction.reject, reviewer="owner", notes="meh")
        assert out is not None and out.status == CurationStatus.rejected
        assert world.gate.list_pending() == []
        assert world.gate.synthesized_packs() == []

    def test_promote_rejects_bundled_and_already_approved_packs(self, world):
        with pytest.raises(KeyError):
            world.gate.promote_pack("evidence-recovery-v1", reviewer="owner")
        item = self._activity_item(world)
        world.gate.review(item.id, ReviewAction.approve, reviewer="owner")
        (pack,) = world.gate.synthesized_packs()
        world.gate.promote_pack(pack.id, reviewer="owner")
        with pytest.raises(ValueError):
            world.gate.promote_pack(pack.id, reviewer="owner")

    def test_high_confidence_is_not_auto_approved(self, world):
        world.repo.add_observations(_obs(8))
        r = world.run()
        assert r.auto_approved == 0
        assert world.gate.synthesized_packs() == []


class TestPersistence:
    def test_queue_and_packs_survive_a_restart(self, world):
        world.repo.add_observations(_obs(8) + _obs(4, kind=ObservationKind.health))
        world.run()
        first = world.gate.list_pending()[0]
        world.gate.review(first.id, ReviewAction.approve, reviewer="owner")
        (pack,) = world.gate.synthesized_packs()
        world.gate.promote_pack(pack.id, reviewer="owner")
        assert world.path.exists()

        krepo = InMemoryKnowledgeRepository()
        krepo.load_packs_from_directory(BUNDLED_PACKS_DIR)
        gate2 = PersistentCurationGate(krepo, world.path)
        assert [i.id for i in gate2.list_pending()] == [
            i.id for i in world.gate.list_pending()
        ]
        restored = krepo.get(pack.id)
        assert restored is not None and restored.status == PackStatus.approved
        restored_chat = ChatKnowledge(krepo)
        assert _synth_hits(restored_chat, "consistent training activity adherence") or (
            _synth_hits(restored_chat, "regular health monitoring recovery tracking")
        )
        assert gate2.get_audit_log()

    def test_no_path_stays_in_memory(self, tmp_path):
        krepo = InMemoryKnowledgeRepository()
        gate = PersistentCurationGate(krepo, None)
        gate.forget_athlete(UID)  # no file written, no error
        assert list(tmp_path.iterdir()) == []

    def test_forget_athlete_drops_queue_and_synthesized_packs(self, world):
        world.repo.add_observations(_obs(8) + _obs(4, kind=ObservationKind.health))
        world.run()
        world.gate.review(world.gate.list_pending()[0].id, ReviewAction.approve, reviewer="t")
        assert world.gate.synthesized_packs()
        world.gate.forget_athlete(UID)
        assert world.gate.list_pending() == []
        assert world.gate.synthesized_packs() == []
        assert world.krepo.get("evidence-recovery-v1") is not None  # bundled packs untouched
        assert PersistentCurationGate(InMemoryKnowledgeRepository(), world.path).list_pending() == []


class TestKnowledgeApi:
    @pytest.fixture
    def client(self, tmp_path):
        import os

        env = {
            "DATABASE_URL": "memory://", "APP_TOKEN": "test-token", "LLM_PROVIDER": "anthropic",
            "ANTHROPIC_API_KEY": "", "GOOGLE_API_KEY": "", "MISTRAL_API_KEY": "",
            "KNOWLEDGE_STATE_PATH": str(tmp_path / "curation.json"),
        }
        os.environ.update(env)
        import app.auth as auth_mod
        from app.config import get_settings
        from app.container import get_container

        get_settings.cache_clear()
        get_container.cache_clear()
        auth_mod._auth_provider = None
        from fastapi.testclient import TestClient

        from app.main import create_app

        client = TestClient(create_app())
        client.headers["Authorization"] = "Bearer test-token"
        yield client
        for k in env:
            os.environ.pop(k, None)
        get_settings.cache_clear()
        get_container.cache_clear()
        auth_mod._auth_provider = None

    def test_review_flow_over_http(self, client):
        from app.container import get_container

        c = get_container()
        body = client.get("/knowledge/curation").json()
        assert body["pending"] == [] and body["last_synthesis"] is None

        # Stage a run with the deterministic synthesizer (keyless deployments never
        # schedule one; the manual trigger needs a key — pinned below).
        c.repo.add_observations(_obs(8))
        run_periodic_synthesis(
            repo=c.repo, synthesizer=DeterministicSynthesizer(KnowledgeRetriever(c.knowledge_repo)),
            gate=c.curation, user_id=UID, settings=c.settings, now=NOW,
        )
        body = client.get("/knowledge/curation").json()
        assert len(body["pending"]) == 1 and body["last_synthesis"]
        item_id = body["pending"][0]["id"]

        r = client.post("/knowledge/curation/review", json={"item_id": item_id, "action": "approve"})
        assert r.status_code == 200 and r.json()["status"] == "approved"
        assert client.post(
            "/knowledge/curation/review", json={"item_id": item_id, "action": "approve"}
        ).status_code == 404
        (pack,) = client.get("/knowledge/curation").json()["synthesized_packs"]
        assert pack["status"] == "pending_review"

        r = client.post(f"/knowledge/packs/{pack['id']}/promote")
        assert r.status_code == 200 and r.json()["status"] == "approved"
        assert client.post(f"/knowledge/packs/{pack['id']}/promote").status_code == 409
        assert client.post("/knowledge/packs/evidence-recovery-v1/promote").status_code == 404
        # chat re-indexed on promotion
        assert _synth_hits(c.knowledge, "consistent training activity adherence")

    def test_manual_run_needs_a_key(self, client):
        r = client.post("/knowledge/synthesis/run")
        assert r.status_code == 503
        assert r.json()["detail"]["reason"] == "no_llm_key"


class TestPerAthletePacks:
    """Security review M10: insights made from one athlete's data stay theirs."""

    MEMBER = "member-b"

    def _approve_all_for(self, world, user_id):
        obs = [o.model_copy(update={"user_id": user_id, "external_id": f"{user_id}-{o.external_id}"})
               for o in _obs(8) + _obs(4, kind=ObservationKind.health)]
        world.repo.add_observations(obs)
        assert world.run(user_id=user_id).ran
        for item in world.gate.list_pending():
            world.gate.review(item.id, ReviewAction.approve, reviewer="t")
        pack = world.krepo.get(f"athlete-{user_id}")
        assert pack is not None and pack.metadata["athlete_id"] == user_id
        world.gate.promote_pack(pack.id, reviewer="t")
        world.chat.reindex()
        return pack

    def test_a_members_insights_never_reach_another_athletes_chat(self, world):
        pack = self._approve_all_for(world, self.MEMBER)
        assert not [p for p in world.krepo.list() if p.id.startswith("synthesized-")]
        entry = pack.entries[0]
        assert _synth_hits(world.chat, entry.title, user_id=self.MEMBER)
        assert _synth_hits(world.chat, entry.title, user_id=UID) == []
        assert _synth_hits(world.chat, entry.title, user_id=None) == []
        tag = f"[source:{pack.id}:{entry.id}]"
        assert world.chat.resolve_citations(f"x {tag}", UID)[1] == []
        assert world.chat.resolve_citations(f"x {tag}", self.MEMBER)[1]

    def test_deleting_one_athlete_leaves_the_others_packs(self, world):
        self._approve_all_for(world, UID)
        self._approve_all_for(world, self.MEMBER)
        world.gate.forget_athlete(self.MEMBER)
        assert world.krepo.get(f"athlete-{self.MEMBER}") is None
        assert world.krepo.get(f"athlete-{UID}") is not None
