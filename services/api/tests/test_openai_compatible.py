"""LLM_PROVIDER=openai_compatible: any OpenAI-compatible Chat Completions service (a local
Ollama or vLLM, a hosted one). Keyless unit tests of what the app decides on its own: which
model serves each tier, what each costs, when the coach is offline, and how a streamed
reply's events become text, tool calls and metered tokens. The events below are the shapes
the OpenAI Chat Completions streaming format documents (and DeepSeek's cache field); the
live suite runs the real thing when LLM_PROVIDER=openai_compatible is configured.
"""

from __future__ import annotations

import pytest

from app.auth import production_warnings
from app.config import Settings, get_settings
from app.llm import pricing, streaming
from app.llm.gateway import _openai_chunk, _parsed_tool_calls
from app.llm.routing import ModelTier, model_for, parse_tier_models
from app.models import Feature


@pytest.fixture
def compatible(monkeypatch):
    """The process settings switched to an OpenAI-compatible service, then restored."""
    def use(models: str, prices: str = "", base_url: str = "http://localhost:11434/v1"):
        monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
        monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", base_url)
        monkeypatch.setenv("OPENAI_COMPATIBLE_MODELS", models)
        monkeypatch.setenv("OPENAI_COMPATIBLE_PRICES", prices)
        get_settings.cache_clear()
        return get_settings()
    yield use
    get_settings.cache_clear()


# --- which model serves each tier --------------------------------------------------------


def test_one_model_serves_every_tier():
    assert parse_tier_models("qwen3:8b") == dict.fromkeys(ModelTier, "qwen3:8b")


def test_tiers_left_out_take_the_next_cheaper_model():
    assert parse_tier_models("cheap=small, mid=big") == {
        ModelTier.cheap: "small", ModelTier.mid: "big", ModelTier.premium: "big"}
    assert parse_tier_models("cheap=a") == dict.fromkeys(ModelTier, "a")


def test_a_bad_model_list_is_refused_with_the_setting_named():
    with pytest.raises(ValueError, match="OPENAI_COMPATIBLE_MODELS"):
        parse_tier_models("mid=big")  # no cheap model
    with pytest.raises(ValueError, match="unknown tier"):
        parse_tier_models("cheap=a,fast=b")


def test_routing_follows_the_settings(compatible):
    compatible("cheap=small,mid=big", prices="small=0/0,big=0/0")
    assert model_for(Feature.chat, "openai_compatible") == "small"
    assert model_for(Feature.plan_generation, "openai_compatible") == "big"


# --- what each call costs --------------------------------------------------------------


def test_prices_read_in_and_out_and_cached():
    prices = pricing.parse_prices("flash=0.30/1.20/0.006, local=0/0")
    assert prices["flash"] == pricing.ModelPricing(0.30, 1.20, 0.006)
    assert prices["local"] == pricing.ModelPricing(0.0, 0.0, 0.0)  # cached = input price


def test_a_bad_price_is_refused():
    for spec in ("flash=0.3", "flash=a/b", "flash=-1/1"):
        with pytest.raises(ValueError, match="OPENAI_COMPATIBLE_PRICES"):
            pricing.parse_prices(spec)


def test_a_priced_model_is_metered_with_its_cached_reads(compatible):
    compatible("flash", prices="flash=0.30/1.20/0.006")
    # 1M prompt tokens of which 800k cached, 100k out: 0.2*0.30 + 0.8*0.006 + 0.1*1.20
    assert pricing.cost_usd("flash", 1_000_000, 100_000, 800_000) == pytest.approx(0.1848)


def test_a_model_with_no_price_stops_the_server_from_starting(compatible):
    from app.container import _require_prices

    compatible("cheap=small,mid=big", prices="small=0.1/0.2")
    with pytest.raises(pricing.UnpricedModelError, match="OPENAI_COMPATIBLE_PRICES"):
        _require_prices("openai_compatible")
    compatible("cheap=small,mid=big", prices="small=0.1/0.2,big=1/2")
    _require_prices("openai_compatible")


# --- when the coach is offline -----------------------------------------------------------


def test_the_coach_needs_an_address_and_a_model_but_not_a_key():
    base = {"llm_provider": "openai_compatible", "openai_compatible_api_key": ""}
    assert Settings(**base, openai_compatible_base_url="", openai_compatible_models="m").llm_offline
    assert Settings(**base, openai_compatible_base_url="http://x/v1",
                    openai_compatible_models="").llm_offline
    assert not Settings(**base, openai_compatible_base_url="http://x/v1",
                        openai_compatible_models="m").llm_offline


def test_a_production_server_is_told_where_conversations_go():
    lines = production_warnings(Settings(
        llm_provider="openai_compatible", openai_compatible_base_url="https://llm.example/v1",
        garmin_unofficial_enabled=False, ops_token=""))
    assert len(lines) == 1 and "https://llm.example/v1" in lines[0] and "privacy" in lines[0]


# --- a streamed reply --------------------------------------------------------------------


def _run(events: list[dict]) -> tuple[streaming.Streamed, int]:
    thinking = [0]
    chunks = [_openai_chunk(e, thinking) for e in events]
    out = streaming.race(lambda: iter(chunks), hedge_after=5, stall_after=5)
    return out, thinking[0]


def test_a_text_reply_streams_and_meters_cached_reads_openai_style():
    out, _ = _run([
        {"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]},
        {"choices": [{"index": 0, "delta": {"content": "Keep the "}}]},
        {"choices": [{"index": 0, "delta": {"content": "squat light."}}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 1200, "completion_tokens": 9,
                                  "prompt_tokens_details": {"cached_tokens": 1024}}},
    ])
    assert out.text == "Keep the squat light." and out.finish_reason == "stop"
    assert (out.tokens_in, out.tokens_out, out.cached_tokens_in) == (1200, 9, 1024)


def test_deepseek_style_cache_hits_and_thinking_are_read():
    out, thought = _run([
        {"choices": [{"index": 0, "delta": {"reasoning_content": "They said knee..."}}]},
        {"choices": [{"index": 0, "delta": {"content": "Swap lunges for leg press."}}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "length"}],
         "usage": {"prompt_tokens": 900, "completion_tokens": 40,
                   "prompt_cache_hit_tokens": 640, "prompt_cache_miss_tokens": 260}},
    ])
    assert out.text == "Swap lunges for leg press." and thought == len("They said knee...")
    assert out.cached_tokens_in == 640 and out.finish_reason == "length"


def test_mistral_style_typed_blocks_keep_the_text_and_count_the_thinking():
    out, thought = _run([
        {"choices": [{"index": 0, "delta": {"content": [
            {"type": "thinking", "thinking": [{"type": "text", "text": "They want JSON."}]}]}}]},
        {"choices": [{"index": 0, "delta": {"content": [{"type": "text", "text": "{\"a\": "}]}}]},
        {"choices": [{"index": 0, "delta": {"content": "1}"}, "finish_reason": "stop"}]},
    ])
    assert out.text == '{"a": 1}' and thought == len("They want JSON.")


def test_tool_calls_come_together_from_their_pieces():
    out, _ = _run([
        {"choices": [{"index": 0, "delta": {"tool_calls": [{
            "index": 0, "id": "call_a", "type": "function",
            "function": {"name": "propose_plan_change", "arguments": ""}}]}}]},
        {"choices": [{"index": 0, "delta": {"tool_calls": [{
            "index": 0, "function": {"arguments": "{\"reason\": \"kn"}}]}}]},
        {"choices": [{"index": 0, "delta": {"tool_calls": [{
            "index": 0, "function": {"arguments": "ee\"}"}}]}}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
    ])
    assert _parsed_tool_calls(out.tool_calls) == [
        {"id": "call_a", "name": "propose_plan_change", "input": {"reason": "knee"}}]


def test_tool_arguments_that_are_not_an_object_become_empty_and_ids_are_filled():
    assert _parsed_tool_calls([{"id": "", "name": "t", "arguments": "[1, 2]"},
                               {"id": "", "name": "u", "arguments": "{oops"}]) == [
        {"id": "call_0", "name": "t", "input": {}}, {"id": "call_1", "name": "u", "input": {}}]


def test_extra_options_are_a_json_object_and_never_replace_the_request():
    from app.llm.gateway import LLMNotConfiguredError, _extra_body

    assert _extra_body("") == {}
    assert _extra_body('{"provider": {"order": ["deepseek"]}}') == {"provider": {"order": ["deepseek"]}}
    for bad in ("{oops", "[1]"):
        with pytest.raises(LLMNotConfiguredError, match="OPENAI_COMPATIBLE_EXTRA_BODY"):
            _extra_body(bad)
