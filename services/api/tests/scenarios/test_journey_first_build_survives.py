"""Journey — the first plan is built whatever the model does (fourth audit M1, L1, L2).

The tailoring pass asks the model once when the first plan is built. A provider that
never answers used to fail the whole build after the plan was saved: the athlete's first
plan ended in an error with no "ready" message. The build tap also ran outside the
one-at-a-time guard every typed message has.
"""

from __future__ import annotations

from app.coach import tailoring
from app.config import Settings
from app.llm.gateway import LLMGateway
from app.models import SINGLE_USER_ID, ChatMessage, ChatRole
from app.routers.adapt import known_injury_regions
from app.tenancy import conversation_key

from .harness import Scenario

WORDS = "I'd love a short core finisher at the end of my workouts"


def _said(s: Scenario) -> str:
    key = conversation_key(SINGLE_USER_ID, "main")
    s.container.memory.append_episodic(
        ChatMessage(conversation_id=key, role=ChatRole.user, content=WORDS))
    return key


def test_a_provider_that_never_answers_does_not_fail_the_build(scenario, monkeypatch, caplog):
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")  # nothing listens there
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    key = _said(s)
    c = s.container
    orch = c.orchestrator
    orch.gateway = LLMGateway(Settings(
        llm_provider="mistral", mistral_api_key="set-but-never-answered",
        llm_timeout_seconds=0.2))
    resp = orch._build_first_plan(c.repo.get_user_model(SINGLE_USER_ID), key)
    assert "tailoring pass failed" in caplog.text  # the model really was asked
    plans = c.repo.list_plans(SINGLE_USER_ID)
    assert len(plans) == 1
    assert "I also shaped it" not in resp.reply and resp.reply
    last = c.repo.get_messages(key)[-1]
    assert last.role == ChatRole.assistant and last.content == resp.reply
    assert s.report(plans[0].id)["issues"] == []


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


def test_a_change_line_with_health_advice_is_not_shown(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    session = next(x for x in s.sessions(plan))
    c = s.container
    user = c.repo.get_user_model(SINGLE_USER_ID)
    ctx = tailoring.context(c.repo, c.catalog, c.memory, c.garmin, user, "main",
                            plan["id"], WORDS)
    stored = c.repo.get_plan(plan["id"])
    assert stored is not None
    reply = tailoring.TailorReply.model_validate({"changes": [{
        "why": "Take 20 g of creatine before this finisher",
        "op": {"action": "add_exercise", "session_id": session["id"],
               "exercises": [{"exercise": "Plank", "work_seconds": 40, "sets": 2}]}}]})
    out = tailoring.apply_changes(ctx, c.repo, c.catalog, user, stored, reply)
    assert out.lines == []


def test_an_injury_in_the_athletes_words_is_protected_on_the_preview_path():
    assert known_injury_regions(["stiff lower back after long desk days"]) == ["lower back"]
    assert known_injury_regions(["knee"]) == ["knee"]
    assert known_injury_regions(["something vague"]) == []
