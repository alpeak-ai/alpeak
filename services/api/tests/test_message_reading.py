"""The short reading the model writes for a chat message (MessageReading), and the full
analysis built from it in code (app/coach/conversation_analyzer.py)."""

from __future__ import annotations

import json

from app.coach.conversation_analyzer import ANALYSIS_SYSTEM_PROMPT, MessageReading

SAID = "My knee hurts when I squat, and I run twice a week"


def test_the_reading_becomes_the_full_analysis():
    reading = MessageReading.model_validate({
        "heard": [{"kind": "pain", "quote": "My knee hurts when I squat", "region": "knee"},
                  {"kind": "other_activity", "quote": "I run twice a week",
                   "note": "Runs twice a week"}],
        "plan_request": "change_plan",
        "intent": "report_injury",
        "entities": [{"value": "squat", "type": "exercise"},
                     {"value": "knee", "type": "body_part"}],
        "traits": [{"key": "constraints", "value": ["knee"], "confidence": 0.9}],
    })
    a = reading.analysis(SAID)
    assert a.raw_text == SAID and a.intent == "report_injury"
    assert [h.kind for h in a.heard] == ["pain", "other_activity"]
    assert [e.value for e in a.get_exercises()] == ["squat"]
    assert a.potential_traits[0].key == "constraints"
    assert a.potential_traits[0].evidence == [SAID]
    assert a.plan_request == "change_plan" and a.health_concern == "none"


def test_one_odd_item_drops_that_item_not_the_reading():
    reading = MessageReading.model_validate({
        "intent": "something new",
        "entities": [{"value": "squat", "type": "exercise"}, {"value": "x", "type": "mood"},
                     "squat"],
        "traits": [{"key": "goals", "value": "strength", "confidence": 7},
                   {"value": "no key"}],
    })
    assert reading.intent == "unclear"
    assert [e.value for e in reading.entities] == ["squat"]
    assert [(t.key, t.confidence) for t in reading.traits] == [("goals", 0.7)]


def test_the_model_is_not_asked_for_what_nothing_reads():
    """Each field the model writes costs time before the reply: no echo of the message,
    no positions, contexts, sentiment or suggested actions."""
    fields = set(MessageReading.model_json_schema()["properties"])
    assert fields == {"heard", "plan_request", "health_concern", "health_quote", "intent",
                      "traits", "entities"}
    schema = json.dumps(MessageReading.model_json_schema())
    for unused in ("raw_text", "sentiment", "actions", "start", "requires_confirmation"):
        assert unused not in schema
    assert "never\nrepeat the message back" in ANALYSIS_SYSTEM_PROMPT
