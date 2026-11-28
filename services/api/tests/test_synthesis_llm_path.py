"""The LLM synthesizer's code around the model call, keyless (DESIGN.md §16 step 7).

There is no stub LLM, so the keyless suite used to skip `Synthesizer` entirely and ran
only `DeterministicSynthesizer`. That hid the 2026-11-24 production crash: the weekly job
died in `_get_knowledge_context` (a config field that didn't exist) before ever reaching
the model. Both halves around the model call are deterministic, so they run here for real:

- `prepare` (observations → knowledge context → prompt) on real observations;
- `synthesize` with the real keyless gateway gets all the way to the model call and stops
  there with `LLMNotConfiguredError` — proof every line before the call ran;
- `finish` (parse → validate → enrich) on model reply shapes in tests/fixtures/llm/synthesis.

The live half (a real model reply going through all of it) is
tests/integration/test_llm_live.py::TestLivePeriodicSynthesis.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.config import Settings
from app.knowledge.chat_context import BUNDLED_PACKS_DIR
from app.knowledge.models import SynthesisConfig
from app.knowledge.repository import InMemoryKnowledgeRepository
from app.knowledge.retriever import KnowledgeRetriever
from app.knowledge.synthesizer import Synthesizer
from app.llm.gateway import LLMGateway, LLMNotConfiguredError, LLMResult
from app.models import SINGLE_USER_ID
from app.models.knowledge import EntryScope, InsightType
from app.models.observation import Observation, ObservationKind
from app.models.usage import Feature

FIXTURES = Path(__file__).parent / "fixtures" / "llm" / "synthesis"
NOW = datetime(2026, 11, 24, 7, 0, tzinfo=UTC)


def _synth(**config) -> Synthesizer:
    settings = Settings(
        database_url="memory://", anthropic_api_key="", google_api_key="", mistral_api_key="",
    )
    krepo = InMemoryKnowledgeRepository()
    krepo.load_packs_from_directory(BUNDLED_PACKS_DIR)
    return Synthesizer(
        LLMGateway(settings), KnowledgeRetriever(krepo), settings,
        config=SynthesisConfig(**config),
    )


def _observations() -> list[Observation]:
    """The shapes a Garmin sync stores: activity summaries, per-set rows, recovery."""
    out: list[Observation] = []
    for i in range(10):
        ts = NOW - timedelta(days=10 - i)
        out.append(Observation(
            user_id=SINGLE_USER_ID, kind=ObservationKind.health, source="garmin",
            external_id=f"hrv-{i}", timestamp=ts, day=ts.date(),
            payload={"hrv_ms": 70 - 3 * i, "sleep_hours": 7.5 - 0.2 * i},
        ))
        out.append(Observation(
            user_id=SINGLE_USER_ID, kind=ObservationKind.activity, source="garmin",
            external_id=f"act-{i}", timestamp=ts, day=ts.date(),
            payload={"name": "Strength", "kind": "strength", "duration_seconds": 3300,
                     "calories": None, "set_count": 1},
        ))
        out.append(Observation(
            user_id=SINGLE_USER_ID, kind=ObservationKind.activity, source="garmin",
            external_id=f"act-{i}_set_0", timestamp=ts, day=ts.date(),
            payload={"type": "set", "exercise_name": "Barbell Back Squat", "reps": 5,
                     "weight_kg": 100.0, "rpe": None, "rir": None,
                     "parent_external_id": f"act-{i}"},
        ))
    return out


def _reply(name: str) -> LLMResult:
    return LLMResult(
        text=(FIXTURES / name).read_text(), model="recorded", feature=Feature.synthesis,
        tokens_in=1200, tokens_out=300,
    )


# ------------------------------------------------------------------ before the call
class TestBeforeTheModelCall:
    def test_prepare_builds_a_prompt_from_synced_observations(self):
        synth = _synth()
        context, prompt = synth.prepare(SINGLE_USER_ID, _observations(), NOW)
        assert context.knowledge_context.strip()
        text = "\n".join(str(m.get("content", "")) for m in prompt)
        assert "act-3_set_0" in text, "observations are cited by their external id"

    def test_prepare_with_no_observations_uses_general_knowledge(self):
        context, _ = _synth().prepare(SINGLE_USER_ID, [], NOW)
        assert context.knowledge_context.strip()

    @pytest.mark.parametrize("budget", [1, 7, 2048])
    def test_prepare_splits_any_budget_across_keywords(self, budget):
        context, _ = _synth(max_context_tokens=budget).prepare(
            SINGLE_USER_ID, _observations(), NOW
        )
        assert context.knowledge_context.strip()

    def test_keyless_synthesize_reaches_the_model_call(self):
        """The production crash happened before the model call; keyless, the run must get
        exactly as far as the gateway and stop there."""
        with pytest.raises(LLMNotConfiguredError):
            _synth().synthesize(SINGLE_USER_ID, _observations(), NOW)


# ------------------------------------------------------------------- after the call
def _finish(name: str):
    synth = _synth()
    context, _ = synth.prepare(SINGLE_USER_ID, _observations(), NOW)
    return synth.finish(context, _reply(name))


def test_every_fixture_reply_parses_without_raising():
    names = sorted(p.name for p in FIXTURES.glob("*.txt"))
    assert names, "fixture replies missing"
    for name in names:
        result = _finish(name)
        assert result.model == "recorded" and result.tokens_in == 1200, name
        for insight in result.insights:
            assert insight.content.strip() and insight.title.strip(), name
            assert 0.0 <= insight.confidence <= 1.0, name


def test_fenced_json_reply():
    (insight,) = _finish("fenced_json.txt").insights
    assert insight.insight_type is InsightType.trend
    assert insight.citations == ["recovery-basics:hrv"]
    assert insight.metadata["model"] == "recorded"


def test_json_wrapped_in_prose():
    (insight,) = _finish("prose_wrapped.txt").insights
    assert insight.title == "Consistent Monday sessions"


def test_explicit_nulls_mean_defaults_and_empty_content_is_dropped():
    (insight,) = _finish("nulls_everywhere.txt").insights
    assert insight.insight_type is InsightType.pattern
    assert insight.title == "Untitled Insight"
    assert insight.confidence == 0.8
    assert insight.citations == [] and insight.evidence == []


def test_bare_array_percent_confidence_and_unknown_scope():
    (insight,) = _finish("bare_array_percent_confidence.txt").insights
    assert insight.confidence == pytest.approx(0.85)
    assert insight.scope is EntryScope.general


@pytest.mark.parametrize("name", ["no_insights.txt", "not_json.txt"])
def test_replies_without_insights_yield_none(name):
    assert _finish(name).insights == []
