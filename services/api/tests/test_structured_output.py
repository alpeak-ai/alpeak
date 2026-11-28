"""complete_json: one corrective retry when the model's structured reply is unusable.

In the coach evals (2026-11-26) Claude answered the second onboarding turn in prose,
copying the plain-text assistant turns in the history, and intake crashed with
"the coach model returned unusable intake output". The gateway now shows the model its
reply plus what was wrong and asks once more; both calls are metered and summed.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.config import Settings
from app.llm.gateway import LLMGateway, LLMResult
from app.models import Feature


class Out(BaseModel):
    reply: str = ""
    days: int | None = None


def _gateway(replies: list[str]) -> tuple[LLMGateway, list[dict]]:
    gw = LLMGateway(Settings(llm_provider="anthropic", anthropic_api_key="", google_api_key="",
                             mistral_api_key=""))
    calls: list[dict] = []

    def fake_complete(**kwargs):
        calls.append(kwargs)
        return LLMResult(text=replies[len(calls) - 1], model="m", feature=Feature.intake,
                         tokens_in=10, tokens_out=5, cost_usd=0.01)

    gw.complete = fake_complete  # type: ignore[method-assign]
    return gw, calls


def test_valid_json_needs_one_call():
    gw, calls = _gateway(['{"reply": "hi", "days": 3}'])
    out, res = gw.complete_json(schema=Out, messages=[{"role": "user", "content": "3 days"}])
    assert out == Out(reply="hi", days=3) and len(calls) == 1 and res.cost_usd == 0.01
    assert "Earlier assistant turns" in calls[0]["system"]


def test_prose_reply_is_retried_with_the_reply_and_the_reason():
    gw, calls = _gateway(["Great, some experience it is! How many days?",
                          '{"reply": "How many days?", "days": null}'])
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Welcome!"},
               {"role": "user", "content": "some experience"}]
    out, res = gw.complete_json(schema=Out, messages=history)
    assert out == Out(reply="How many days?")
    retry = calls[1]["messages"]
    assert retry[:3] == history
    assert retry[3] == {"role": "assistant",
                        "content": "Great, some experience it is! How many days?"}
    assert retry[4]["role"] == "user" and "no JSON object found" in retry[4]["content"]
    assert (res.tokens_in, res.tokens_out, round(res.cost_usd, 4)) == (20, 10, 0.02)


def test_schema_mismatch_names_the_field_and_empty_reply_retries_without_echo():
    gw, calls = _gateway(['{"reply": "ok", "days": "three"}', '{"reply": "ok", "days": 3}'])
    out, _ = gw.complete_json(schema=Out, messages=[{"role": "user", "content": "x"}])
    assert out == Out(reply="ok", days=3) and "schema mismatch at days" in calls[1]["messages"][-1]["content"]

    gw, calls = _gateway(["", '{"reply": "ok"}'])
    out, _ = gw.complete_json(schema=Out, messages=[{"role": "user", "content": "x"}])
    assert out == Out(reply="ok")
    assert calls[1]["messages"] == [{"role": "user", "content": "x"}]
    assert "empty reply" in calls[1]["system"]


def test_still_unusable_after_one_retry_returns_none():
    gw, calls = _gateway(["prose", "more prose"])
    out, res = gw.complete_json(schema=Out, messages=[{"role": "user", "content": "x"}])
    assert out is None and len(calls) == 2 and res.text == "more prose"
