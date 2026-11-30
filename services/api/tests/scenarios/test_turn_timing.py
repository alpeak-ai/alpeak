"""A chat turn says where its time went (app/coach/timing.py): a real POST /chat (a
setup tap, which needs no model) carries the breakdown as a Server-Timing header and logs
it once."""

from __future__ import annotations

import logging

from .harness import Scenario


def test_chat_answers_with_its_timing(scenario, caplog):
    s: Scenario = scenario("home_light_kit")
    q = s.onboarding()
    caplog.set_level(logging.INFO, logger="ai-gym-coach.timing")
    r = s.client.post("/chat", json={
        "message": "Here are my answers",
        "onboarding": {"kind": "form", "answers": {
            "goal": ["lose_fat"], "experience": ["returning"], "activity": ["light"],
            "age": ["30_44"], "sex": ["unsaid"], "body": ["172 cm, 81.5 kg"],
            "days_per_week": ["2"], "training_days": ["monday", "thursday"],
            "session_minutes": ["30"], "kit": ["bands", "dumbbells"],
            "injuries": ["none"]}},
    })
    assert q and r.status_code == 200, r.text
    header = r.headers["Server-Timing"]
    assert header.startswith("safety;dur=") and header.split(", ")[-1].startswith("total;dur=")
    lines = [rec for rec in caplog.records if rec.name == "ai-gym-coach.timing"]
    assert len(lines) == 1 and lines[0].turn_kind == "tap"
    assert "safety=" in lines[0].steps
