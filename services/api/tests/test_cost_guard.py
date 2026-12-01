"""Guards on what the coach can cost (H3 and the metering Lows).

Real app, real repository, real gateway; no model is ever reached. Pinned:

1. a message is at most 4,000 characters (chat and message-driven adapt), and a tap label
   is stored short;
2. the allowance holds the most a call can cost before it starts, so parallel calls can't
   all pass on the same balance, and a call that wouldn't fit is refused up front;
3. trial accounts together use only their share of the members ceiling;
4. one model turn at a time per user, and a rolling window per member (owner exempt);
5. a model with no price is an error, never free; every routed model has a price;
6. the Mistral client has a timeout;
7. members never get dollars, models or the tool trace; a failed tool's exception text
   reaches neither the model nor the client;
8. a used-up allowance on message-driven adapt is a 429, not a 500.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.coach import allowance
from app.coach.schemas import MESSAGE_MAX_CHARS, ChatResponse, ToolCallOut, UsageOut
from app.coach.turn_limits import TurnLimiter, TurnRefusedError
from app.config import Settings
from app.data.repository import InMemoryRepository
from app.llm import pricing
from app.llm.gateway import AllowanceReachedError, LLMGateway
from app.llm.routing import TIER_MODEL
from app.models import SINGLE_USER_ID, Feature, Membership, Tier, UsageEvent
from app.tenancy import acting_as
from tests.test_tenancy import AS_BOB, BOB, OWNER, _seed_plan, two_user_client

SETTINGS = Settings(
    llm_provider="mistral", mistral_api_key="", allowance_trial_usd=1.5,
    allowance_coach_usd=1.5, members_monthly_ceiling_usd=10.0, allowance_background_share=0.8,
    trial_days=30, trial_ceiling_share=0.5,
)


@pytest.fixture
def app_client() -> Iterator[TestClient]:
    yield from two_user_client()


@pytest.fixture(autouse=True)
def _fresh_pools() -> Iterator[None]:
    allowance.CEILING.clear()
    allowance.RESERVED.clear()
    yield
    allowance.CEILING.clear()
    allowance.RESERVED.clear()


def _spend(repo, user_id: str, usd: float) -> None:
    repo.record_usage(UsageEvent(user_id=user_id, feature=Feature.chat, model="m",
                                 cost_usd=usd, created_at=datetime.now(UTC)))


def _on(repo, user_id: str, tier: Tier) -> None:
    repo.save_membership(Membership(
        user_id=user_id, tier=tier, updated_at=datetime.now(UTC),
        trial_ends_at=datetime.now(UTC) + timedelta(days=10) if tier is Tier.trial else None,
    ))


# --- 1. message length ---------------------------------------------------------------


def test_a_message_longer_than_the_cap_is_refused(app_client):
    long = "x" * (MESSAGE_MAX_CHARS + 1)
    assert app_client.post("/chat", json={"message": long}, headers=AS_BOB).status_code == 422
    plan = _seed_plan(BOB)
    r = app_client.post(f"/plans/{plan.id}/adapt/preview", json={"message": long},
                        headers=AS_BOB)
    assert r.status_code == 422
    # At the cap it is taken (keyless here, so the coach is offline: 503, not 422).
    ok = app_client.post("/chat", json={"message": "x" * MESSAGE_MAX_CHARS}, headers=AS_BOB)
    assert ok.status_code == 503


def test_an_onboarding_tap_label_is_stored_short(app_client):
    from app.container import get_container

    question = app_client.get("/onboarding", headers=AS_BOB).json()["question"]
    value = question["choices"][0]["value"]
    r = app_client.post("/chat", headers=AS_BOB, json={
        "message": "y" * 500,
        "onboarding": {"kind": "answer", "step": question["step"], "values": [value]},
    })
    assert r.status_code == 200, r.text
    from app.tenancy import conversation_key

    stored = get_container().repo.get_messages(conversation_key(BOB, "main"))
    assert stored and all(len(m.content) <= 400 for m in stored if m.role.value == "user")
    assert any(m.content == "y" * 80 for m in stored)


def test_chat_messages_are_always_paged(app_client):
    from app.coach.feed import post_assistant_message
    from app.container import get_container

    repo = get_container().repo
    for i in range(205):
        post_assistant_message(repo, f"note {i}", user_id=BOB)
    page = app_client.get("/chat/messages", headers=AS_BOB).json()
    assert len(page) == 200 and page[-1]["content"] == "note 204"


# --- 2. reservations -----------------------------------------------------------------


def test_a_call_in_flight_is_counted_so_a_parallel_one_cant_pass_on_the_same_balance():
    repo = InMemoryRepository()
    _on(repo, BOB, Tier.coach)
    _spend(repo, BOB, 1.40)
    release = allowance.reserve(repo, SETTINGS, BOB, Feature.chat, 0.06)
    # 1.40 spent + 0.06 in flight: another 0.06 would pass 1.50.
    with pytest.raises(AllowanceReachedError):
        allowance.reserve(repo, SETTINGS, BOB, Feature.chat, 0.06)
    assert allowance.status(repo, BOB, SETTINGS).reserved_usd == pytest.approx(0.06)
    release()
    release()  # twice is harmless
    allowance.reserve(repo, SETTINGS, BOB, Feature.chat, 0.06)()
    assert allowance.status(repo, BOB, SETTINGS).reserved_usd == 0


def test_a_call_that_would_not_fit_is_refused_in_plain_words():
    repo = InMemoryRepository()
    _on(repo, BOB, Tier.coach)
    _spend(repo, BOB, 1.49)
    st = allowance.status(repo, BOB, SETTINGS)
    assert st.allows(Feature.chat) and not st.allows(Feature.chat, 0.02)
    with pytest.raises(AllowanceReachedError) as exc:
        allowance.reserve(repo, SETTINGS, BOB, Feature.chat, 0.02)
    assert "$" not in str(exc.value) and "back on" in str(exc.value)


def test_included_is_never_held_or_refused():
    repo = InMemoryRepository()
    _on(repo, "ana", Tier.included)
    _spend(repo, "ana", 500.0)
    allowance.reserve(repo, SETTINGS, "ana", Feature.chat, 50.0)()
    assert allowance.RESERVED.pools() == (0.0, 0.0)


def test_calls_in_flight_count_toward_the_members_ceiling():
    repo = InMemoryRepository()
    for i in range(6):
        _on(repo, f"m{i}", Tier.coach)
        _spend(repo, f"m{i}", 1.45)  # 8.70 together
    _on(repo, BOB, Tier.coach)
    held = [allowance.reserve(repo, SETTINGS, f"m{i}", Feature.chat, 0.05) for i in range(6)]
    # 8.70 + 0.30 in flight: Bob's 1.10 would pass the 10.00 ceiling.
    with pytest.raises(AllowanceReachedError):
        allowance.reserve(repo, SETTINGS, BOB, Feature.chat, 1.10)
    for r in held:
        r()
    allowance.reserve(repo, SETTINGS, BOB, Feature.chat, 1.10)()


def test_the_gateway_refuses_a_call_that_cannot_fit_before_any_provider_call():
    repo = InMemoryRepository()
    settings = SETTINGS.model_copy(update={"mistral_api_key": "set-but-never-called"})
    gw = LLMGateway(settings, record_usage=repo.record_usage,
                    spend_guard=lambda u, f, c: allowance.reserve(repo, settings, u, f, c))
    _on(repo, BOB, Tier.coach)
    _spend(repo, BOB, 1.495)
    msgs = [{"role": "user", "content": "plan my week"}]
    # Mid tier (Mistral Large), up to 4,096 tokens out: about 0.9 cents, more than is left.
    assert gw.max_cost_usd(Feature.intake, messages=msgs, system=None,
                           max_tokens=4096) > 0.005
    with acting_as(BOB), pytest.raises(AllowanceReachedError):
        gw.complete(messages=msgs, feature=Feature.intake, max_tokens=4096)
    assert len(repo.list_usage(BOB)) == 1  # nothing new was metered
    assert allowance.RESERVED.of(BOB) == 0


def test_the_estimate_grows_with_the_prompt_and_the_reply_cap():
    gw = LLMGateway(SETTINGS)
    short = gw.max_cost_usd(Feature.chat, messages=[{"role": "user", "content": "hi"}],
                            system=None, max_tokens=100)
    long_prompt = gw.max_cost_usd(Feature.chat, messages=[{"role": "user", "content": "x" * 4000}],
                                  system=None, max_tokens=100)
    long_reply = gw.max_cost_usd(Feature.chat, messages=[{"role": "user", "content": "hi"}],
                                 system=None, max_tokens=2000)
    assert 0 < short < long_prompt and short < long_reply


# --- 3. the trials' share --------------------------------------------------------------


def test_trials_together_stop_at_their_share_of_the_ceiling_and_coach_members_go_on():
    repo = InMemoryRepository()
    for i in range(4):
        _on(repo, f"t{i}", Tier.trial)
        _spend(repo, f"t{i}", 1.25)  # 5.00 = half of the 10.00 ceiling
    _on(repo, BOB, Tier.trial)
    _on(repo, "carol", Tier.coach)
    trial = allowance.status(repo, BOB, SETTINGS)
    assert trial.ceiling_reached and trial.state == "reached" and not trial.allows(Feature.chat)
    assert allowance.status(repo, "carol", SETTINGS).allows(Feature.chat, 0.10)
    # No separate trial limit at a share of 1.
    whole = SETTINGS.model_copy(update={"trial_ceiling_share": 1.0})
    allowance.CEILING.clear()
    assert allowance.status(repo, BOB, whole).allows(Feature.chat)


def test_a_new_trial_spend_counts_toward_the_trials_share_right_away():
    repo = InMemoryRepository()
    _on(repo, BOB, Tier.trial)
    assert allowance.status(repo, BOB, SETTINGS).trials_spent_usd == 0  # seeds the cache
    event = UsageEvent(user_id=BOB, feature=Feature.chat, model="m", cost_usd=0.5)
    repo.record_usage(event)
    allowance.record_spend(repo, event)
    st = allowance.status(repo, BOB, SETTINGS)
    assert st.trials_spent_usd == pytest.approx(0.5)
    assert st.members_spent_usd == pytest.approx(0.5)


# --- 4. one turn at a time, and a window -----------------------------------------------


def test_one_model_turn_at_a_time_per_user():
    limiter = TurnLimiter(SETTINGS)
    with limiter.turn(BOB):
        with pytest.raises(TurnRefusedError) as exc, limiter.turn(BOB):
            pass
        assert exc.value.reason == "busy" and exc.value.status_code == 409
        with limiter.turn("carol"):  # someone else isn't held up
            pass
    with limiter.turn(BOB):  # done → free again
        pass


def test_a_member_gets_a_window_of_turns_and_included_does_not():
    limiter = TurnLimiter(SETTINGS.model_copy(update={"llm_rate_limit_turns": 3}),
                          exempt=lambda user_id: user_id == "ana")
    for _ in range(3):
        with limiter.turn(BOB):
            pass
    with pytest.raises(TurnRefusedError) as exc, limiter.turn(BOB):
        pass
    assert exc.value.reason == "slow_down" and exc.value.status_code == 429
    assert exc.value.headers() and int(exc.value.headers()["Retry-After"]) > 0
    for _ in range(10):
        with limiter.turn("ana"):
            pass


def test_the_chat_route_slows_a_member_down(app_client):
    from app.container import get_container

    get_container().settings.llm_rate_limit_turns = 2
    codes = [app_client.post("/chat", json={"message": "hi"}, headers=AS_BOB).status_code
             for _ in range(3)]
    assert codes == [503, 503, 429]  # keyless: the coach is offline, but the turn counted
    body = app_client.post("/chat", json={"message": "hi"}, headers=AS_BOB).json()
    assert body["detail"]["reason"] == "slow_down" and "$" not in body["detail"]["message"]
    assert app_client.post("/chat", json={"message": "hi"}, headers=OWNER).status_code == 503


# --- 5. prices -------------------------------------------------------------------------


def test_a_model_with_no_price_is_an_error_not_free():
    with pytest.raises(pricing.UnpricedModelError):
        pricing.cost_usd("some-new-model", 1000, 1000)
    assert pricing.cost_usd_if_priced("some-embedding-model", 1000, 1000) == 0.0


def test_every_routed_model_has_a_price():
    from app.container import _require_prices

    for provider, tiers in TIER_MODEL.items():
        _require_prices(provider)
        for model in tiers.values():
            assert pricing.cost_usd(model, 1_000_000, 0) > 0


# --- 6. Mistral timeout ------------------------------------------------------------------


def test_the_mistral_client_times_out():
    gw = LLMGateway(SETTINGS.model_copy(update={"mistral_api_key": "set-but-never-called",
                                                "llm_timeout_seconds": 12.0}))
    client = gw._mistral_client()
    assert client.sdk_configuration.timeout_ms == 12_000


def test_a_stalled_mistral_request_is_replaced_not_retried_after_a_timeout():
    """Live runs (2026-11-28, 2026-11-30) lost up to a minute to one stalled Mistral
    request: the SDK retried only after a whole timeout. Now the SDK doesn't retry; a
    silent request gets a second copy after `llm_hedge_after_seconds` (app/llm/streaming)."""
    gw = LLMGateway(SETTINGS.model_copy(update={"mistral_api_key": "set-but-never-called",
                                                "llm_timeout_seconds": 12.0}))
    retry = gw._mistral_client().sdk_configuration.retry_config
    assert not getattr(retry, "strategy", None)
    assert 0 < gw.settings.llm_hedge_after_seconds < gw.settings.llm_timeout_seconds


# --- 7. what clients and the model see ------------------------------------------------------


def test_a_member_gets_no_dollars_models_or_tool_trace():
    from app.routers.chat import for_client

    def resp() -> ChatResponse:
        return ChatResponse(
            conversation_id="main", reply="ok",
            usage=UsageOut(model="mistral-small-latest", feature="chat", tokens_in=10,
                           tokens_out=5, cost_usd=0.01),
            tool_calls=[ToolCallOut(name="get_plan", ok=False, error="KeyError: 'x'")],
        )

    member = for_client(resp(), admin=False)
    assert member.usage.cost_usd == 0 and member.usage.model == "" and member.tool_calls == []
    admin = for_client(resp(), admin=True)
    assert admin.usage.cost_usd == 0.01 and admin.tool_calls


def test_usage_and_status_carry_no_dollars_for_a_member(app_client):
    from app.container import get_container

    repo = get_container().repo
    _spend(repo, BOB, 0.42)
    _spend(repo, SINGLE_USER_ID, 0.42)
    bob = app_client.get("/usage", headers=AS_BOB).json()
    assert bob["total_usd"] == 0 and bob["by_model"] == {} and bob["month_usd"] == 0
    assert app_client.get("/usage", headers=OWNER).json()["total_usd"] == pytest.approx(0.42)
    budget = app_client.get("/chat/status", headers=AS_BOB).json()["budget"]
    assert budget["spent_usd"] == 0 and budget["monthly_budget_usd"] == 0
    owner = app_client.get("/chat/status", headers=OWNER).json()["budget"]
    assert owner["spent_usd"] == pytest.approx(0.42)


@pytest.mark.logged_errors_expected
def test_a_failed_tool_tells_the_model_nothing_internal(monkeypatch):
    from app.coach import reply_guard, tools

    def broken(args, ctx):
        raise KeyError("secret_internal_key")

    monkeypatch.setitem(tools._HANDLERS, "broken_tool", broken)
    out = tools.execute_tool("broken_tool", {}, None)  # type: ignore[arg-type]
    assert out["ok"] is False and "secret_internal_key" not in out["detail"]
    assert "KeyError" not in out["detail"]
    # …and the athlete isn't told the tool's internal words either.
    assert reply_guard.failure_reason([{"tool": "broken_tool", **out}]) == ""


def test_a_tool_input_error_names_the_field_not_the_value():
    from pydantic import BaseModel

    from app.coach import tools

    class _Args(BaseModel):
        weeks: int

    def strict(args, ctx):
        _Args.model_validate(args)
        return {"ok": True}

    tools._HANDLERS["strict_tool"] = strict
    try:
        out = tools.execute_tool("strict_tool", {"weeks": "lots-of-private-text"}, None)  # type: ignore[arg-type]
    finally:
        tools._HANDLERS.pop("strict_tool")
    assert out == {"ok": False, "detail": "invalid input at: weeks"}


# --- 8. adapt at a used-up allowance ---------------------------------------------------------


def test_message_driven_adapt_at_a_used_up_allowance_is_a_429(app_client):
    from app.container import get_container

    c = get_container()
    c.settings.llm_provider = "mistral"
    c.settings.mistral_api_key = "set-but-never-called"
    _on(c.repo, BOB, Tier.free)  # Free: no coaching allowance
    plan = _seed_plan(BOB)
    r = app_client.post(f"/plans/{plan.id}/adapt/preview", json={"message": "knee hurts"},
                        headers=AS_BOB)
    assert r.status_code == 429, r.text
    assert r.json()["detail"]["reason"] == "budget_reached"


def test_a_message_answered_again_keeps_one_cost_cap(monkeypatch):
    """When the reading of a message finds a body part the keywords missed, the answer is
    written again. What the dropped answer cost still counts in the turn's cap."""
    from app.coach import plan_service
    from app.coach.conversation_analyzer import MessageAnalysis
    from app.coach.memory.store import DefaultMemoryStore
    from app.coach.orchestrator import Orchestrator
    from app.coach.safety import Flag
    from app.coach.schemas import UsageOut
    from app.config import Settings
    from app.data.exercise_db import get_catalog
    from app.data.repository import InMemoryRepository
    from app.llm.gateway import LLMGateway
    from app.models import UserModel

    repo = InMemoryRepository()
    user = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=["barbell", "bench"])
    repo.save_user_model(user)
    plan_service.create_plan(repo, get_catalog(), user)
    s = Settings(database_url="memory://", anthropic_api_key="", google_api_key="",
                 mistral_api_key="")
    orch = Orchestrator(s, repo, LLMGateway(s), DefaultMemoryStore(repo, s), get_catalog())

    def reading(message, *args, **kwargs):
        analysis = MessageAnalysis(raw_text=message)
        analysis._cost_usd = 0.01
        return analysis

    knee = [Flag(level="caution", message="knee", kind="pain", body_parts=("knee",))]
    monkeypatch.setattr(orch.conversation_analyzer, "analyze", reading)
    monkeypatch.setattr(orch, "_read_turn", lambda *a, **k: (knee, False))
    seen: list[float] = []

    def loop(*args, spent_usd=0.0, gate=None, **kwargs):
        seen.append(spent_usd() if callable(spent_usd) else spent_usd)
        usage = UsageOut(feature="chat")
        usage.cost_usd = 0.03
        return "Noted.", None, usage, [], []

    monkeypatch.setattr(orch, "_tool_loop", loop)
    orch.handle_message(user.user_id, "Can we keep Monday as it is?", None)
    assert len(seen) == 2
    assert seen[1] == pytest.approx(0.04)  # the reading and the dropped answer


def test_mistral_is_called_on_its_eu_endpoint_by_default():
    """The privacy notice promises a European AI service: the EU endpoint processes in the
    EU/EFTA, the global one only stores there."""
    gw = LLMGateway(SETTINGS.model_copy(update={"mistral_api_key": "set-but-never-called"}))
    assert gw._mistral_client().sdk_configuration.server_url == "https://api.eu.mistral.ai"
