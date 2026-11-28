"""Rolling-summary compaction (DESIGN.md §8 context discipline).

Pinned here: compaction triggers on the threshold, is incremental (the stored summary
records its cutoff and a pass runs only once a batch of older turns is uncovered), stays
bounded, never drops turns from the working set between passes, and keeps the previous
summary when the model can't be reached. The prompt/normalization helpers are pure.

No mocks: real InMemoryRepository, real Settings, real (keyless or SDK-less) LLMGateway.
The live summarization call is covered in tests/integration/test_llm_live.py (marker `llm`).
"""

from __future__ import annotations

import importlib.util

import pytest

from app.coach.memory.store import (
    DefaultMemoryStore,
    _index_after,
    finalize_summary,
    summary_prompt,
)
from app.config import Settings
from app.data.repository import InMemoryRepository
from app.llm.gateway import LLMGateway
from app.models import SINGLE_USER_ID, ChatMessage, ChatRole, ConversationSummary
from app.models.usage import Feature

CONVO = "c-compact"


def _settings(**over) -> Settings:
    base = {
        "database_url": "memory://",
        "llm_provider": "anthropic",
        "anthropic_api_key": "", "google_api_key": "", "mistral_api_key": "",
        "context_token_budget": 12_000,
        "compaction_turn_threshold": 8,
        "recent_turns_verbatim": 4,
        "compaction_batch_messages": 4,
        "rolling_summary_max_tokens": 200,
    }
    base.update(over)
    return Settings(**base)


def _add(store: DefaultMemoryStore, n: int, start: int = 0, words: int = 5) -> None:
    for i in range(start, start + n):
        role = ChatRole.user if i % 2 == 0 else ChatRole.assistant
        store.append_episodic(ChatMessage(
            conversation_id=CONVO, role=role, content=f"msg {i} " + "squat " * words,
        ))


class TestCompactionTrigger:
    def test_below_threshold_does_nothing(self):
        repo = InMemoryRepository()
        store = DefaultMemoryStore(repo, _settings())
        _add(store, 8)
        assert store.maybe_compact(CONVO) is False
        assert repo.get_summary(CONVO) is None

    def test_keyless_falls_back_to_bounded_digest_with_cutoff(self):
        s = _settings()
        repo = InMemoryRepository()
        # a real keyless gateway: is_offline() → deterministic digest, no model call
        store = DefaultMemoryStore(repo, s, gateway=LLMGateway(s))
        _add(store, 12, words=200)
        assert store.maybe_compact(CONVO) is True
        summary = repo.get_summary(CONVO)
        msgs = repo.get_messages(CONVO)
        assert summary is not None
        assert summary.covers_through_message_id == msgs[-5].id  # all but the last 4
        assert summary.summary.startswith("Earlier conversation (compacted):")
        assert len(summary.summary) <= s.rolling_summary_max_tokens * 4 + 20

    def test_no_gateway_uses_digest(self):
        repo = InMemoryRepository()
        store = DefaultMemoryStore(repo, _settings())
        _add(store, 10)
        assert store.maybe_compact(CONVO) is True
        assert "msg 0" in repo.get_summary(CONVO).summary


class TestIncrementalBatching:
    def test_reruns_only_after_a_full_batch_of_uncovered_turns(self):
        repo = InMemoryRepository()
        store = DefaultMemoryStore(repo, _settings())
        _add(store, 10)
        assert store.maybe_compact(CONVO) is True
        first = repo.get_summary(CONVO).covers_through_message_id

        _add(store, 2, start=10)  # 2 newly-old messages < batch of 4
        assert store.maybe_compact(CONVO) is False
        assert repo.get_summary(CONVO).covers_through_message_id == first

        _add(store, 2, start=12)  # now 4 uncovered → re-summarize
        assert store.maybe_compact(CONVO) is True
        msgs = repo.get_messages(CONVO)
        assert repo.get_summary(CONVO).covers_through_message_id == msgs[-5].id

    def test_nothing_new_is_a_noop(self):
        repo = InMemoryRepository()
        store = DefaultMemoryStore(repo, _settings())
        _add(store, 10)
        assert store.maybe_compact(CONVO) is True
        assert store.maybe_compact(CONVO) is False

    def test_working_set_keeps_uncovered_turns_verbatim_between_passes(self):
        repo = InMemoryRepository()
        store = DefaultMemoryStore(repo, _settings())
        _add(store, 10)
        store.maybe_compact(CONVO)  # covers msgs 0..5
        _add(store, 2, start=10)
        store.maybe_compact(CONVO)  # below batch → no pass
        bundle = store.assemble_context(CONVO, SINGLE_USER_ID, None)
        # last-4 window extended back to the cutoff: msgs 6..11, nothing dropped
        assert [m.content.split()[1] for m in bundle.recent_turns] == [
            "6", "7", "8", "9", "10", "11",
        ]
        assert bundle.rolling_summary

    def test_working_set_still_fits_budget(self):
        s = _settings(context_token_budget=600)
        repo = InMemoryRepository()
        store = DefaultMemoryStore(repo, s)
        _add(store, 10, words=40)
        store.maybe_compact(CONVO)
        _add(store, 3, start=10, words=40)
        bundle = store.assemble_context(CONVO, SINGLE_USER_ID, None)
        assert bundle.token_estimate <= s.context_token_budget

    def test_unknown_cutoff_recovers_whole_range(self):
        repo = InMemoryRepository()
        store = DefaultMemoryStore(repo, _settings())
        _add(store, 10)
        repo.save_summary(ConversationSummary(
            conversation_id=CONVO, summary="old", covers_through_message_id="gone",
        ))
        assert _index_after(repo.get_messages(CONVO), "gone") == 0
        assert store.maybe_compact(CONVO) is True
        assert repo.get_summary(CONVO).covers_through_message_id == repo.get_messages(CONVO)[-5].id


@pytest.mark.skipif(
    importlib.util.find_spec("anthropic") is not None,
    reason="needs the anthropic SDK absent to exercise a real gateway failure offline",
)
class TestModelUnavailable:
    def test_failed_model_call_keeps_previous_summary(self):
        # Key set (so the gateway is "online") but the provider SDK isn't installed: the
        # real gateway raises LLMNotConfiguredError — compaction must not erase or
        # downgrade the existing summary, and must not raise into the chat turn.
        s = _settings(anthropic_api_key="sk-test-not-used")
        repo = InMemoryRepository()
        store = DefaultMemoryStore(repo, s, gateway=LLMGateway(s))
        _add(store, 10)
        repo.save_summary(ConversationSummary(
            conversation_id=CONVO, summary="Earlier conversation (summary):\n- knee pain",
            covers_through_message_id=repo.get_messages(CONVO)[1].id,
        ))
        assert store.maybe_compact(CONVO) is False
        kept = repo.get_summary(CONVO)
        assert kept.summary.endswith("- knee pain")
        assert kept.covers_through_message_id == repo.get_messages(CONVO)[1].id


class TestPromptAndNormalization:
    def _msgs(self) -> list[ChatMessage]:
        return [
            ChatMessage(conversation_id=CONVO, role=ChatRole.user, content="My left knee hurts on squats"),
            ChatMessage(conversation_id=CONVO, role=ChatRole.assistant, content="x" * 5000),
        ]

    def test_prompt_carries_prior_summary_new_turns_and_bound(self):
        p = summary_prompt("Earlier conversation (summary):\n- goal: hypertrophy", self._msgs(), 200)
        assert "- goal: hypertrophy" in p
        assert "Earlier conversation (summary):" not in p  # header stripped from prior
        assert "[user] My left knee hurts on squats" in p
        assert "…[clipped]" in p and "x" * 2001 not in p  # long turns clipped
        assert "at most 140 words" in p

    def test_prompt_marks_empty_prior(self):
        assert "(empty" in summary_prompt("", self._msgs(), 200)

    def test_finalize_rejects_empty_and_strips_fences_and_header(self):
        assert finalize_summary("", 100) is None
        assert finalize_summary("   ", 100) is None
        out = finalize_summary("```\nEarlier conversation (summary):\n- knee pain\n```", 100)
        assert out == "Earlier conversation (summary):\n- knee pain"

    def test_finalize_enforces_hard_token_bound(self):
        out = finalize_summary("- " + "deadlift " * 1000, 50)
        assert out is not None
        assert len(out) <= 50 * 4 + len("\n…[truncated]")
        assert out.endswith("…[truncated]")

    def test_summarization_is_its_own_metered_feature(self):
        from app.llm.routing import ModelTier, model_for

        assert Feature.summarization.value == "summarization"
        assert model_for(Feature.summarization, "anthropic") == model_for(
            Feature.chat, "anthropic", ModelTier.cheap
        )
