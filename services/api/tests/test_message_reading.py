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
        "traits": [{"key": "workout_frequency", "value": 3, "confidence": 0.9}],
    })
    a = reading.analysis(SAID)
    assert a.raw_text == SAID
    assert [h.kind for h in a.heard] == ["pain", "other_activity"]
    assert a.potential_traits[0].key == "workout_frequency"
    assert a.potential_traits[0].evidence == [SAID]
    assert a.plan_request == "change_plan" and a.health_concern == "none"


def test_one_odd_item_drops_that_item_not_the_reading():
    reading = MessageReading.model_validate({
        "traits": [{"key": "goals", "value": "strength", "confidence": 7},
                   {"value": "no key"}, "goals",
                   # Likes, dislikes and injuries are `heard` items, not traits.
                   {"key": "preferred_exercises", "value": ["squat"], "confidence": 0.9}],
    })
    assert [(t.key, t.confidence) for t in reading.traits] == [("goals", 0.7)]


def test_the_model_is_not_asked_for_what_nothing_reads():
    """Each field the model writes costs time and money before the reply: no echo of the
    message, no intent label, no list of every exercise or number named."""
    fields = set(MessageReading.model_json_schema()["properties"])
    assert fields == {"heard", "plan_request", "health_concern", "health_quote",
                      "outside_training", "traits"}
    schema = json.dumps(MessageReading.model_json_schema())
    for unused in ("raw_text", "sentiment", "actions", "start", "requires_confirmation",
                   "intent", "entities"):
        assert unused not in schema
    assert "never\nrepeat the message back" in ANALYSIS_SYSTEM_PROMPT
