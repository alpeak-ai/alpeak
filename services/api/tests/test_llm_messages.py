"""Tool-loop history → provider wire format (app/llm/messages.py).

Regression: on the second round of a plan-edit tool loop the neutral tool call
``{"id", "name", "input"}`` went to Mistral verbatim and the SDK rejected the request
("tool_calls.0.function: Field required"). These tests build a multi-round history the
way the orchestrator's `_tool_loop` does (same constructors) and check each provider's
translation — Mistral against its real SDK request model, offline (no network, no key).
"""

from __future__ import annotations

import itertools
import json

import pytest

from app.coach import tools as chat_tools
from app.llm import messages as wire


def _loop_history() -> list[dict]:
    """Two tool rounds (one with two parallel calls), as `_tool_loop` builds them, then
    the next model call would be made on this history."""
    msgs: list[dict] = [
        {"role": "system", "content": "Rolling summary: athlete prefers mornings."},
        {"role": "system", "content": "Plan summary: 3-day full body, week 2."},
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hey! What can I do for you?"},
        {"role": "user", "content": "I prefer dumbbell over barbell"},
    ]
    round1 = [{"id": "C1hw02HZU", "name": "get_plan", "input": {}}]
    msgs.append(wire.assistant_turn("", round1))
    msgs.append(wire.tool_result_turn(round1[0], json.dumps({"plan_id": "p1", "weeks": 4})))
    round2 = [
        {"id": "Xy7Kq01ab", "name": "get_profile", "input": {}},
        {
            "id": "Zp3Lm55cd",
            "name": "propose_plan_change",
            "input": {"instruction": "swap barbell lifts for dumbbell variants"},
        },
    ]
    msgs.append(wire.assistant_turn("Let me check your profile too.", round2))
    for call in round2:
        msgs.append(wire.tool_result_turn(call, json.dumps({"ok": True})))
    return msgs


# ------------------------------------------------------------------ Mistral
class TestMistral:
    def test_multi_round_history_validates_against_the_real_sdk_request(self):
        models = pytest.importorskip("mistralai.client.models")
        out = wire.to_mistral(_loop_history(), system="You are a coach.")
        # Exactly what `client.chat.complete` validates before sending.
        req = models.ChatCompletionRequest(
            model="mistral-large-latest",
            messages=out,
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("input_schema") or {"type": "object"},
                    },
                }
                for t in chat_tools.tool_dicts()
            ],
        )
        assert len(req.messages) == len(out)

    def test_tool_calls_are_function_shaped_with_json_arguments(self):
        out = wire.to_mistral(_loop_history(), system="You are a coach.")
        assert [m["role"] for m in out].count("system") == 1
        assert out[0]["role"] == "system"
        assert "You are a coach." in out[0]["content"]
        assert "Rolling summary" in out[0]["content"] and "Plan summary" in out[0]["content"]
        calls = [c for m in out if m["role"] == "assistant" for c in m.get("tool_calls", [])]
        assert [c["id"] for c in calls] == ["C1hw02HZU", "Xy7Kq01ab", "Zp3Lm55cd"]
        for c in calls:
            assert c["type"] == "function"
            assert set(c["function"]) == {"name", "arguments"}
            assert isinstance(json.loads(c["function"]["arguments"]), dict)
        assert json.loads(calls[2]["function"]["arguments"])["instruction"].startswith("swap")
        tool_msgs = [m for m in out if m["role"] == "tool"]
        assert [m["tool_call_id"] for m in tool_msgs] == ["C1hw02HZU", "Xy7Kq01ab", "Zp3Lm55cd"]
        assert out[-1]["role"] == "tool"

    def test_plain_turns_are_unchanged_and_carry_no_tool_calls(self):
        out = wire.to_mistral(
            [{"role": "user", "content": "hi"}, wire.assistant_turn("hello", [])], None
        )
        assert out == [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ]


# ---------------------------------------------------------------- Anthropic
class TestAnthropic:
    def test_multi_round_history_follows_messages_api_rules(self):
        systems, out = wire.to_anthropic(_loop_history())
        assert systems == [
            "Rolling summary: athlete prefers mornings.",
            "Plan summary: 3-day full body, week 2.",
        ]
        roles = [m["role"] for m in out]
        assert "system" not in roles and "tool" not in roles
        assert roles[0] == "user"
        assert all(a != b for a, b in itertools.pairwise(roles)), "roles must alternate"
        for m in out:
            for b in m["content"]:
                if b["type"] == "text":
                    assert b["text"].strip(), "no empty text blocks"
        # every tool_use is answered by a tool_result in the very next (user) message
        for i, m in enumerate(out):
            uses = [b["id"] for b in m["content"] if b["type"] == "tool_use"]
            if not uses:
                continue
            nxt = out[i + 1]
            assert nxt["role"] == "user"
            results = [b["tool_use_id"] for b in nxt["content"] if b["type"] == "tool_result"]
            assert results == uses
        tool_use = next(b for b in out[3]["content"] if b["type"] == "tool_use")
        assert tool_use == {"type": "tool_use", "id": "C1hw02HZU", "name": "get_plan", "input": {}}
        assert out[-1]["role"] == "user"

    def test_plain_dialogue(self):
        systems, out = wire.to_anthropic([{"role": "user", "content": "hi"}])
        assert systems == []
        assert out == [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]


# ------------------------------------------------------------------- Google
class TestGoogleTranscript:
    def test_multi_round_history_shows_calls_and_results(self):
        systems, prompt = wire.to_transcript(_loop_history())
        assert len(systems) == 2
        assert "User: I prefer dumbbell over barbell" in prompt
        assert "Assistant called tool get_plan with {}" in prompt
        assert 'Tool result (get_plan): {"plan_id": "p1", "weeks": 4}' in prompt
        assert "Assistant called tool propose_plan_change with" in prompt
        assert prompt.index("get_plan") < prompt.index("propose_plan_change")

    def test_one_shot_prompt_is_sent_as_is(self):
        assert wire.to_transcript([{"role": "user", "content": "ping"}]) == ([], "ping")
