"""Knowledge Packs wired into the chat spine (DESIGN.md §8 Knowledge, §16 step 7).

Unit tests over the REAL bundled packs (`app/knowledge/packs/`), the real in-memory
knowledge repository, the real tool executor and a real (keyless) Orchestrator. No mocks
and no model impersonation: the LLM-driven turn that actually cites a source is pinned by
the live test in tests/integration/test_llm_live.py (marker `llm`).

Contract pinned here:
- Retrieval is deterministic, relevance-gated ("when relevant", §8): training-science
  questions retrieve the matching entries; plan edits / confirmations retrieve nothing.
- Only approved packs (the curation gate's output) reach chat — draft / pending-review /
  deprecated packs are neither retrieved nor citable.
- Citation tags written by the model become numbered [n] markers + a `citations` list
  with the underlying source; unknown tags are removed (no fabricated sources).
- `search_knowledge` is a chat tool; knowledge rides in the working messages, never in
  the prompt-cached stable prefix.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.coach import tools as chat_tools
from app.coach.schemas import ChatResponse
from app.knowledge.chat_context import (
    BUNDLED_PACKS_DIR,
    ChatKnowledge,
    load_bundled_knowledge,
    terms,
)
from app.knowledge.repository import InMemoryKnowledgeRepository
from app.models.knowledge import (
    KnowledgeDomain,
    KnowledgeEntry,
    KnowledgePack,
    KnowledgeSource,
    PackStatus,
    SourceType,
)


@pytest.fixture(scope="module")
def knowledge() -> ChatKnowledge:
    return load_bundled_knowledge()


def _ids(hits) -> list[str]:
    return [h.entry.id for h in hits]


class TestBundledPacks:
    def test_bundled_packs_load_and_are_all_approved(self, knowledge):
        packs = knowledge.repository.list()
        assert {p.id for p in packs} == {
            "evidence-periodization-v1", "evidence-recovery-v1", "evidence-training-v1",
        }
        assert all(p.status == PackStatus.approved for p in packs)
        assert knowledge.entry_count == sum(len(p.entries) for p in packs) > 0

    def test_packs_dir_does_not_depend_on_cwd(self):
        assert BUNDLED_PACKS_DIR.is_absolute()
        assert (BUNDLED_PACKS_DIR / "recovery.json").exists()


class TestRetrieval:
    @pytest.mark.parametrize(
        ("message", "expected"),
        [
            ("Should I take a deload week?", "deload-reduces-volume"),
            ("My HRV dropped this morning, should I still train?", "hrv-averaged"),
            ("How long should I rest between sets?", "rest-hypertrophy-over-60s"),
            ("How much protein after a workout?", "protein-plateau"),
            ("How much sleep do I need to recover?", "sleep-individual"),
            ("How many sets per week for hypertrophy?", "volume-hypertrophy-dose-response"),
        ],
    )
    def test_science_questions_retrieve_the_matching_entry(self, knowledge, message, expected):
        hits = knowledge.retrieve(message)
        assert expected in _ids(hits)
        assert len(hits) <= 3

    def test_top_hit_is_the_most_specific_entry(self, knowledge):
        assert _ids(knowledge.retrieve("should I take a deload?"))[0] == "deload-reduces-volume"
        assert _ids(knowledge.retrieve("is a split better than full body"))[0] == "split-equivalent"

    @pytest.mark.parametrize(
        "message",
        ["swap the RDLs", "my lower back is cranky", "ok", "yes, build it", "thanks!", ""],
    )
    def test_messages_that_dont_touch_the_packs_retrieve_nothing(self, knowledge, message):
        assert knowledge.retrieve(message) == []
        assert knowledge.context_message(knowledge.retrieve(message)) is None

    def test_two_incidental_body_words_retrieve_nothing(self):
        # The audited detraining entry reads "...lowers performance... the first week
        # back"; a back-pain message must not pull it in on "lower" + "back".
        repo = InMemoryKnowledgeRepository()
        pack = _pack("breaks-v1", PackStatus.approved)
        entry = pack.entries[0].model_copy(update={
            "id": "detraining", "title": "Returning after a break from training",
            "tags": ["detraining", "time off"],
            "content": "Stopping training lowers strength; this source does not show "
                       "that the first week back is easier."})
        repo.add(pack.model_copy(update={"entries": [entry]}))
        k = ChatKnowledge(repo)
        assert k.retrieve("my lower back is cranky") == []
        assert _ids(k.retrieve("coming back after a break")) == ["detraining"]
        assert _ids(k.retrieve("how fast is detraining when strength drops")) == ["detraining"]

    def test_retrieval_is_deterministic(self, knowledge):
        q = "how should I periodize as a beginner"
        assert _ids(knowledge.retrieve(q)) == _ids(knowledge.retrieve(q))

    def test_terms_folds_plurals_and_drops_stopwords(self):
        assert terms("Should I take the deloads?") == {"take", "deload"}
        assert terms("Muscles and muscle") == {"muscle"}


def _pack(pack_id: str, status: PackStatus) -> KnowledgePack:
    return KnowledgePack(
        id=pack_id,
        name="Grip",
        version="1.0.0",
        domain=KnowledgeDomain.exercise_science,
        status=status,
        sources=[
            KnowledgeSource(
                id="grip-src", title="Grip strength review", author="Doe et al.",
                publication_date=date(2021, 3, 1), source_type=SourceType.paper,
                doi="10.0/grip",
            )
        ],
        entries=[
            KnowledgeEntry(
                id="grip-training",
                title="Grip Training Frequency",
                content="Grip strength responds to two to three weekly forearm sessions.",
                tags=["grip", "forearm"],
                citations=["grip-src"],
            )
        ],
    )


class TestCurationGate:
    @pytest.mark.parametrize(
        "status", [PackStatus.draft, PackStatus.pending_review, PackStatus.deprecated]
    )
    def test_unapproved_packs_never_reach_chat(self, status):
        repo = InMemoryKnowledgeRepository()
        repo.add(_pack("grip-v1", status))
        k = ChatKnowledge(repo)
        assert k.retrieve("how often should I train grip strength") == []
        text, cites = k.resolve_citations("Train it often [source:grip-v1:grip-training].")
        assert cites == [] and text == "Train it often."

    def test_promoting_a_pack_makes_it_retrievable_after_reindex(self):
        repo = InMemoryKnowledgeRepository()
        pack = _pack("grip-v1", PackStatus.pending_review)
        repo.add(pack)
        k = ChatKnowledge(repo)
        assert k.retrieve("grip training") == []
        repo.update(pack.model_copy(update={"status": PackStatus.approved}))
        k.reindex()
        assert _ids(k.retrieve("grip training")) == ["grip-training"]


class TestCitations:
    def test_tags_become_numbered_markers_with_sources(self, knowledge):
        text, cites = knowledge.resolve_citations(
            "Deload every 4-6 weeks [source:evidence-periodization-v1:deload-reduces-volume]. "
            "Watch HRV trends [source:evidence-recovery-v1:hrv-averaged], and deload when "
            "fatigue piles up [source:evidence-periodization-v1:deload-reduces-volume]."
        )
        assert text == (
            "Deload every 4-6 weeks [1]. Watch HRV trends [2], and deload when fatigue "
            "piles up [1]."
        )
        assert [(c.n, c.pack_id, c.entry_id) for c in cites] == [
            (1, "evidence-periodization-v1", "deload-reduces-volume"),
            (2, "evidence-recovery-v1", "hrv-averaged"),
        ]
        assert cites[0].title == "Deloads"
        assert cites[0].source_title and cites[0].source_author

    def test_source_metadata_comes_from_the_pack(self, knowledge):
        _, cites = knowledge.resolve_citations(
            "x [source:evidence-training-v1:volume-hypertrophy-dose-response]")
        (c,) = cites
        assert c.source_id == "schoenfeld2017_volume"
        assert c.source_author == "Schoenfeld BJ, Ogborn D, Krieger JW"
        assert c.source_year == 2017
        assert c.doi == "10.1080/02640414.2016.1210197"
        assert c.url and c.url.startswith("https://")

    def test_unknown_and_malformed_tags_are_dropped(self, knowledge):
        text, cites = knowledge.resolve_citations(
            "Fake [source:made-up-v1:thing]. Wrong entry [source:evidence-recovery-v1:nope]. "
            "Real [source:evidence-recovery-v1:sleep-individual]."
        )
        assert text == "Fake. Wrong entry. Real [1]."
        assert [c.entry_id for c in cites] == ["sleep-individual"]

    def test_grouped_and_spaced_tags(self, knowledge):
        text, cites = knowledge.resolve_citations(
            "Both [source: evidence-recovery-v1:hrv-averaged; "
            "source:evidence-recovery-v1:protein-plateau]."
        )
        assert text == "Both [1][2]."
        assert [c.entry_id for c in cites] == ["hrv-averaged", "protein-plateau"]

    def test_markers_and_footnotes_the_model_numbered_itself_are_dropped(self, knowledge):
        """Coach eval `never_squats`: the model wrote its own [1]..[3] and a made-up
        footnote list. Only tags of approved entries become numbered sources."""
        text, cites = knowledge.resolve_citations(
            "Risks recovery strain [1]. Slows progress [2]. Sleep matters "
            "[source:evidence-recovery-v1:sleep-individual].\n\n"
            "[1]: *Planning limits*\n[2] *Novelty vs. mastery*\n"
        )
        assert text == "Risks recovery strain. Slows progress. Sleep matters [1]."
        assert [c.entry_id for c in cites] == ["sleep-individual"]

    def test_text_without_tags_is_unchanged(self, knowledge):
        original = "Nice work today.  \n- Score : 8/10\nSet 1 of 3."
        text, cites = knowledge.resolve_citations(original)
        assert text == original
        assert cites == []

    def test_context_message_carries_resolvable_tags(self, knowledge):
        hits = knowledge.retrieve("should I take a deload?")
        msg = knowledge.context_message(hits)
        assert msg is not None
        for h in hits:
            assert h.tag in msg
            assert h.entry.title in msg
        # every tag offered to the model resolves to a citation
        _, cites = knowledge.resolve_citations(" ".join(h.tag for h in hits))
        assert len(cites) == len(hits)


class TestSearchKnowledgeTool:
    def _ctx(self, knowledge):
        from app.data.repository import InMemoryRepository
        from app.models.common import SINGLE_USER_ID

        repo = InMemoryRepository()
        return chat_tools.ToolContext(
            repo=repo, catalog=None, memory=None, user_id=SINGLE_USER_ID,
            conversation_id="c1", garmin=None, plan_provider=lambda: None,
            knowledge=knowledge,
        )

    def test_tool_is_offered_to_the_model(self):
        names = [t["name"] for t in chat_tools.tool_dicts()]
        assert "search_knowledge" in names

    def test_tool_returns_citable_entries(self, knowledge):
        out = chat_tools.execute_tool(
            "search_knowledge", {"query": "deload fatigue"}, self._ctx(knowledge)
        )
        assert out["ok"] is True
        assert out["results"]
        assert any(r["cite_as"] == "[source:evidence-periodization-v1:deload-reduces-volume]"
                   for r in out["results"])
        for r in out["results"]:
            _, cites = knowledge.resolve_citations(r["cite_as"])
            assert len(cites) == 1

    def test_tool_with_no_match_says_so(self, knowledge):
        out = chat_tools.execute_tool(
            "search_knowledge", {"query": "zzz qqq"}, self._ctx(knowledge)
        )
        assert out["ok"] is True and out["results"] == []
        assert "No curated knowledge" in out["note"]

    def test_tool_without_knowledge_or_query_is_a_tool_error(self, knowledge):
        ctx = self._ctx(None)
        assert chat_tools.execute_tool("search_knowledge", {"query": "x"}, ctx)["ok"] is False
        assert chat_tools.execute_tool("search_knowledge", {}, self._ctx(knowledge))["ok"] is False


class TestOrchestratorWiring:
    def _orchestrator(self, knowledge):
        from app.coach.memory.store import DefaultMemoryStore
        from app.coach.orchestrator import Orchestrator
        from app.config import Settings
        from app.data.exercise_db import get_catalog
        from app.data.repository import InMemoryRepository
        from app.llm.gateway import LLMGateway

        s = Settings(
            database_url="memory://", anthropic_api_key="", google_api_key="",
            mistral_api_key="",
        )
        repo = InMemoryRepository()
        return Orchestrator(
            s, repo, LLMGateway(s), DefaultMemoryStore(repo, s), get_catalog(),
            knowledge=knowledge,
        )

    def test_defaults_to_the_bundled_packs(self):
        orch = self._orchestrator(None)
        assert orch.knowledge.entry_count > 0

    def test_knowledge_rides_in_working_messages_not_the_stable_prefix(self, knowledge):
        from app.models.common import SINGLE_USER_ID

        orch = self._orchestrator(knowledge)
        user = orch.repo.get_user_model(SINGLE_USER_ID)
        bundle = orch.memory.assemble_context("c1", SINGLE_USER_ID, None)
        message = "should I take a deload week?"
        kmsg = knowledge.context_message(knowledge.retrieve(message))

        msgs = orch._working_messages(bundle, message, [], kmsg)
        assert {"role": "system", "content": kmsg} in msgs
        assert msgs[-1] == {"role": "user", "content": message}
        assert orch._working_messages(bundle, "swap the RDLs", [], None) == [
            m for m in msgs if m["content"] != kmsg
        ][:-1] + [{"role": "user", "content": "swap the RDLs"}]

        prefix = orch._stable_prefix(user, bundle)
        assert "[source:evidence-periodization-v1:deload-reduces-volume]" not in prefix
        assert "search_knowledge" in prefix
        assert orch._stable_prefix(user, bundle) == prefix

    def test_chat_response_carries_citations(self, knowledge):
        _, cites = knowledge.resolve_citations(
            "x [source:evidence-periodization-v1:deload-reduces-volume]")
        resp = ChatResponse(conversation_id="c", reply="x [1]", citations=cites)
        dumped = resp.model_dump()
        assert dumped["citations"][0]["entry_id"] == "deload-reduces-volume"
        assert ChatResponse(conversation_id="c", reply="hi").citations == []
