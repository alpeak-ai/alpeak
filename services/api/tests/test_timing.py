"""Coach turn timing (app/coach/timing.py): where the time goes in one chat turn.

Real objects only. The HTTP side (Server-Timing on POST /chat) is in
tests/scenarios/test_turn_timing.py.
"""

from __future__ import annotations

import time

from app.coach import timing


def test_steps_and_model_calls_are_recorded_in_order():
    with timing.turn("message") as t:
        with timing.step("analysis"):
            started = time.perf_counter() - 0.25
            timing.model_call("conversation_analysis", "mistral-large-latest", started,
                              tokens_in=900, tokens_out=120)
        with timing.step("tools"):
            timing.model_call("chat", "mistral-small-latest", time.perf_counter(),
                              tokens_out=40)
            timing.model_call("chat", "mistral-small-latest", time.perf_counter(),
                              ok=False)
    names = [e.name for e in t.entries]
    # A model call is named after the step it ran in; the step ends after its calls.
    assert names == ["analysis/conversation_analysis", "analysis", "tools/chat",
                     "tools/chat", "tools"]
    assert t.entries[0].ms >= 250 and t.entries[0].tokens_out == 120
    assert t.model_ms() >= 250
    assert t.total_ms >= 0
    assert "failed" in timing.summary(t)


def test_server_timing_header_keeps_repeated_names_apart():
    with timing.turn() as t:
        with timing.step("tools"):
            for _ in range(3):
                timing.model_call("chat", "m", time.perf_counter())
        header = timing.server_timing(t)
    metrics = [m.split(";")[0] for m in header.split(", ")]
    assert metrics == ["llm-tools-chat", "llm-tools-chat-2", "llm-tools-chat-3",
                       "tools", "total"]
    assert 'desc="m out=0"' in header


def test_nothing_is_recorded_outside_a_turn():
    assert timing.current() is None
    with timing.step("analysis"):
        timing.model_call("chat", "m", time.perf_counter())
    assert timing.current() is None


def test_a_member_of_a_production_server_gets_no_timing_header():
    """The breakdown names the models and their token counts: the owner's, like the usage
    numbers. On a production server a member's POST /chat carries none (fifth audit L1);
    the owner's does, and so does anyone's outside production (the latency probe runs as
    a test member on a preview)."""
    from app.container import get_container
    from tests.test_auth_oidc import OWNER_SUB, Issuer, signed_in_client

    issuer = Issuer()
    gen = signed_in_client(issuer)
    client = next(gen)
    try:
        owner = {"Authorization": f"Bearer {issuer.token(OWNER_SUB)}"}
        member = {"Authorization": f"Bearer {issuer.token('member-1')}"}
        version = client.get("/me/consent", headers=member).json()["version"]
        assert client.post("/me/consent", json={"version": version, "adult": True},
                           headers=member).status_code == 200
        tap = {"message": "Here are my answers", "onboarding": {"kind": "form", "answers": {
            "goal": ["lose_fat"], "experience": ["returning"]}}}

        def header(who: dict[str, str]) -> str | None:
            r = client.post("/chat", json=tap, headers=who)
            assert r.status_code == 200, r.text
            return r.headers.get("Server-Timing")

        assert header(member) is not None  # dev: everyone
        get_container().settings.app_env = "production"
        assert header(member) is None
        assert header(owner) is not None
    finally:
        next(gen, None)
        issuer.close()
