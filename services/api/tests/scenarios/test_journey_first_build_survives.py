"""Journey — the first plan is built whatever the model does.

The model writes the programme around them after the build (app/coach/programme_jobs.py).
A provider that never answers leaves the programme they have. The build tap runs inside the
one-at-a-time guard every typed message has.
"""

from __future__ import annotations

import pytest

from app.coach import programme_jobs, week_jobs
from app.config import Settings
from app.llm.gateway import LLMGateway
from app.models import SINGLE_USER_ID, ChatMessage, ChatRole
from app.routers.adapt import known_injury_regions
from app.tenancy import conversation_key

from .harness import Scenario

WORDS = "I'd love a short core finisher at the end of my workouts"


@pytest.mark.logged_errors_expected
def test_a_provider_that_never_answers_leaves_a_sound_programme(scenario, monkeypatch):
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")  # nothing listens there
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    c = s.container
    key = conversation_key(SINGLE_USER_ID, "main")
    c.memory.append_episodic(
        ChatMessage(conversation_id=key, role=ChatRole.user, content=WORDS))
    monkeypatch.setattr(c, "gateway", LLMGateway(Settings(
        llm_provider="mistral", mistral_api_key="set-but-never-answered",
        llm_timeout_seconds=0.2)))
    monkeypatch.setattr(programme_jobs, "available", lambda _c: True)
    resp = c.orchestrator._build_first_plan(c.repo.get_user_model(SINGLE_USER_ID), key)
    assert "I'm adjusting a few details" in resp.reply and "First workout" not in resp.reply
    week_jobs.wait()
    (plan,) = c.repo.list_plans(SINGLE_USER_ID)
    assert plan.version == 1 and plan.blocks[0].asked == WORDS
    # Told to wait for word, so they get it even when nothing could be written.
    said, last = c.repo.get_messages(key)[-2:]
    assert said.content == resp.reply and last.content.startswith("Done, here's your plan.")
    assert s.report(plan.id)["issues"] == []


def test_a_second_build_tap_waits_for_the_first(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    with s.container.turns.turn(SINGLE_USER_ID):
        r = s.client.post("/chat", json={
            "message": "Build my plan", "onboarding": {"kind": "build"}})
    assert r.status_code == 409, r.text
    assert not s.container.repo.list_plans(SINGLE_USER_ID)
    # An answer tap is still free while a turn runs: only the build asks the model.
    with s.container.turns.turn(SINGLE_USER_ID):
        r = s.client.get("/onboarding")
        assert r.status_code == 200


def test_an_injury_in_the_athletes_words_is_protected_on_the_preview_path():
    assert known_injury_regions(["stiff lower back after long desk days"]) == ["lower back"]
    assert known_injury_regions(["knee"]) == ["knee"]
    assert known_injury_regions(["something vague"]) == []
