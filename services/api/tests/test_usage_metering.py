"""DESIGN.md §2.10 / §8: every real LLM call is metered per request, per user, with a valid
`Feature` label — metering must never raise inside a request path. The `Feature` enum
is the single source of truth for the cost-dashboard dimension (adapter-seam §2.8), and
the routing table maps every feature to a model tier.

Regression pin for the reported crash: `feature="conversation_analysis"` (a raw string,
not an enum member) reached `UsageEvent` in `LLMGateway._meter` and raised
pydantic ValidationError mid-request.

These are pure/static tests — no provider calls. Metering of a REAL LLM call (tokens and
cost recorded from the provider response) is covered by the live integration tests in
tests/integration/test_llm_live.py (marker `llm`).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.config import Settings
from app.llm.gateway import LLMGateway, LLMNotConfiguredError, LLMResult
from app.llm.routing import FEATURE_TIER, model_for
from app.models import Feature, UsageEvent
from app.models.common import SINGLE_USER_ID


class TestFeatureEnumIsSingleSourceOfTruth:
    """Invariant: every feature label used anywhere validates into UsageEvent (§2.10)."""

    def test_every_feature_member_validates_into_usage_event(self):
        for f in Feature:
            ev = UsageEvent(user_id=SINGLE_USER_ID, feature=f, model="m", cost_usd=0.0)
            assert ev.feature is f

    def test_conversation_analysis_and_synthesis_are_enum_members(self):
        # The two call sites that crashed: conversation_analyzer.py (raw string) and
        # synthesizer.py (Feature.synthesis did not exist).
        assert Feature("conversation_analysis") is Feature.conversation_analysis
        assert Feature("synthesis") is Feature.synthesis

    def test_routing_table_covers_every_feature(self):
        # §8: routing is data; every feature maps to a tier, model_for never raises.
        for f in Feature:
            assert f in FEATURE_TIER, f"no tier for {f}"
            assert model_for(f, "anthropic")
            assert model_for(f, "google")
            assert model_for(f, "mistral")

    def test_no_raw_feature_string_literals_at_call_sites(self):
        """Call sites must pass `Feature` members, not strings — an unlisted string
        crashes `_meter` with a ValidationError mid-request (the reported bug)."""
        app_dir = Path(__file__).resolve().parent.parent / "app"
        pattern = re.compile(r"""feature\s*=\s*["']([^"']+)["']""")
        valid = {f.value for f in Feature}
        offenders = []
        for path in app_dir.rglob("*.py"):
            for lineno, line in enumerate(path.read_text().splitlines(), 1):
                m = pattern.search(line)
                if m and m.group(1) not in valid:
                    offenders.append(f"{path.name}:{lineno}: feature={m.group(1)!r}")
        assert not offenders


def _keyless_settings() -> Settings:
    return Settings(
        app_token="t",
        anthropic_api_key="",
        google_api_key="",
        mistral_api_key="",
    )


class TestMeteringNeverRaises:
    """Invariant §2.10: metering is per request per user and never raises."""

    def test_meter_records_every_feature(self):
        recorded: list[UsageEvent] = []
        gw = LLMGateway(_keyless_settings(), record_usage=recorded.append)
        for f in Feature:
            gw._meter(LLMResult(text="x", model="m", feature=f))
        assert [e.feature for e in recorded] == list(Feature)


class TestNoStubLLM:
    """The gateway has no offline stub: keyless it refuses to answer (clear error) and
    meters nothing. Real provider calls are exercised in tests/integration (marker `llm`)."""

    def test_keyless_complete_raises_and_meters_nothing(self):
        recorded: list[UsageEvent] = []
        gw = LLMGateway(_keyless_settings(), record_usage=recorded.append)
        assert gw.is_offline()
        with pytest.raises(LLMNotConfiguredError):
            gw.complete(messages=[{"role": "user", "content": "hi"}])
        with pytest.raises(LLMNotConfiguredError):
            gw.complete_with_tools(messages=[{"role": "user", "content": "hi"}], tools=[])
        assert recorded == []

    def test_keyless_complete_json_raises_too(self):
        from pydantic import BaseModel

        class Out(BaseModel):
            x: int = 0

        recorded: list[UsageEvent] = []
        gw = LLMGateway(_keyless_settings(), record_usage=recorded.append)
        with pytest.raises(LLMNotConfiguredError):
            gw.complete_json(schema=Out, messages=[{"role": "user", "content": "hi"}])
        assert recorded == []


def test_chat_tier_can_be_configured(monkeypatch):
    """LLM_CHAT_TIER moves only the chat coach (eval comparisons of tiers)."""
    from app.config import get_settings
    from app.llm.routing import model_for
    from app.models import Feature

    monkeypatch.setenv("LLM_CHAT_TIER", "mid")
    get_settings.cache_clear()
    try:
        assert model_for(Feature.chat, "mistral") == "mistral-large-latest"
        assert model_for(Feature.summarization, "mistral") == "mistral-small-latest"
    finally:
        monkeypatch.delenv("LLM_CHAT_TIER")
        get_settings.cache_clear()
    assert model_for(Feature.chat, "mistral") == "mistral-small-latest"


def test_reading_the_athletes_words_runs_on_the_fast_model_unless_configured(monkeypatch):
    """The reply waits on the setup turn and the reading of each message; on Large its
    thinking made them 5-22 s (2026-11-30). They run on Small; LLM_READING_TIER=mid moves
    them back without a code change, and nothing else moves with them."""
    from app.config import get_settings
    from app.llm.routing import model_for
    from app.models import Feature

    assert model_for(Feature.intake, "mistral") == "mistral-small-latest"
    assert model_for(Feature.conversation_analysis, "mistral") == "mistral-small-latest"
    assert model_for(Feature.plan_generation, "mistral") == "mistral-large-latest"
    monkeypatch.setenv("LLM_READING_TIER", "mid")
    get_settings.cache_clear()
    try:
        assert model_for(Feature.intake, "mistral") == "mistral-large-latest"
        assert model_for(Feature.conversation_analysis, "mistral") == "mistral-large-latest"
        assert model_for(Feature.chat, "mistral") == "mistral-small-latest"
    finally:
        monkeypatch.delenv("LLM_READING_TIER")
        get_settings.cache_clear()


def test_mistral_mid_tier_is_large_with_low_reasoning():
    """Medium 3.5 is deprecated and pricier than Large 4 (2026-11-27): plan work runs on
    Large, with its reasoning at the lowest effort it accepts."""
    from app.llm.gateway import _mistral_reasoning
    from app.llm.pricing import PRICING
    from app.llm.routing import model_for
    from app.models import Feature

    assert model_for(Feature.plan_generation, "mistral") == "mistral-large-latest"
    assert _mistral_reasoning("mistral-large-latest") == {"reasoning_effort": "low"}
    assert _mistral_reasoning("mistral-small-latest") == {}
    large, small = PRICING["mistral-large-latest"], PRICING["mistral-small-latest"]
    assert (small.input, small.output) == (0.15, 0.60)
    assert (large.input, large.output) == (0.70, 2.10)
