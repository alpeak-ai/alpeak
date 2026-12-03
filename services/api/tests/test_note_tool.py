"""The coach's note of what the athlete said (note_what_they_said): it replaces the separate
reading call on every message. Code still routes each statement (heard.py), and a quote
must be the athlete's own words."""

from __future__ import annotations

from app.coach import tools
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository


def _ctx(message: str) -> tools.ToolContext:
    return tools.ToolContext(repo=InMemoryRepository(), catalog=get_catalog(), memory=None,
                             user_id="u", conversation_id="c", garmin=None,
                             plan_provider=lambda: None, message=message)


def test_the_note_becomes_the_reading_code_routes():
    ctx = _ctx("I can't stand lunges, and I feel great this week")
    out = tools.execute_tool("note_what_they_said", {
        "heard": [{"kind": "never", "quote": "I can't stand lunges", "exercise": "lunge"}],
        "plan_request": "change_plan",
        "check_in": {"feeling": "great", "difficulty": "made-up"},
    }, ctx)
    assert out["ok"]
    a = ctx.reading
    assert a.read_ok and a.plan_request == "change_plan"
    assert [h.kind for h in a.heard] == ["never"] and a.heard[0].exercise == "lunge"
    assert a.check_in == {"feeling": "great"}  # values off the list are dropped
    assert a.health_concern == "none"  # red flags go through report_health_concern


def test_the_coach_sees_the_tool():
    names = [t["name"] for t in tools.tool_dicts()]
    assert "note_what_they_said" in names
