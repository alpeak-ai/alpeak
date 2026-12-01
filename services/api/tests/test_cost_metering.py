"""Cost metering: failed calls, token counts shown to members, token estimates.

M8: a model call that failed (above all one that timed out) was never counted, so a turn
built to time out could be repeated for free. L12: members could read token counts.
L13: the prompt estimate assumed 4 characters a token.

Real gateway, repository and limiter; the one call that leaves the process goes to a
closed local port, so no provider is reached.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.coach.turn_limits import TROUBLE_MESSAGE, TurnLimiter, TurnRefusedError
from app.config import Settings
from app.data.repository import InMemoryRepository
from app.llm import pricing
from app.llm.gateway import LLMGateway, estimate_tokens, is_timeout, reserve_tokens
from app.llm.routing import model_for
from app.models import SINGLE_USER_ID, ChatMessage, ChatRole, Feature
from app.tenancy import acting_as, conversation_key
from tests.test_tenancy import AS_BOB, BOB, OWNER, two_user_client

SETTINGS = Settings(llm_provider="mistral", mistral_api_key="set-but-never-called",
                    llm_timeout_seconds=0.2)
MSGS = [{"role": "user", "content": "plan my week " * 50}]


@pytest.fixture
def app_client() -> Iterator[TestClient]:
    yield from two_user_client()


# ------------------------------------------------------------------ M8
def test_a_timed_out_call_is_counted_as_prompt_and_full_reply_for_each_try():
    repo = InMemoryRepository()
    failed: list[str] = []
    gw = LLMGateway(SETTINGS, record_usage=repo.record_usage, on_failure=failed.append)
    with acting_as(BOB):
        gw._meter_failed(TimeoutError("read timed out"), Feature.chat, messages=MSGS,
                         system="be brief", max_tokens=2048, tier=None)
    (event,) = repo.list_usage(BOB)
    model = model_for(Feature.chat, "mistral", None)
    assert event.model == model and event.feature is Feature.chat
    assert event.tokens_out == 3 * 2048  # up to three copies of a silent Mistral request
    assert event.tokens_in >= 3 * estimate_tokens(MSGS[0]["content"])
    assert event.cost_usd == pytest.approx(
        pricing.cost_usd(model, event.tokens_in, event.tokens_out))
    assert event.cost_usd > 0 and failed == [BOB]


def test_another_failure_is_counted_as_the_prompt_alone():
    repo = InMemoryRepository()
    gw = LLMGateway(SETTINGS, record_usage=repo.record_usage)
    with acting_as(BOB):
        gw._meter_failed(RuntimeError("provider said 500"), Feature.chat, messages=MSGS,
                         system=None, max_tokens=2048, tier=None)
    (event,) = repo.list_usage(BOB)
    assert event.tokens_out == 0 and event.tokens_in > 0 and event.cost_usd > 0


def test_timeouts_are_recognised_under_any_wrapper():
    class ReadTimeout(Exception):
        pass

    assert is_timeout(TimeoutError()) and is_timeout(ReadTimeout())
    try:
        try:
            raise ReadTimeout
        except ReadTimeout as inner:
            raise RuntimeError("request failed") from inner
    except RuntimeError as outer:
        assert is_timeout(outer)
    assert not is_timeout(ValueError("bad json"))


def test_a_call_the_provider_never_answers_is_metered(monkeypatch):
    """The whole path: the gateway's own call fails (nothing listens on the proxy port),
    the caller gets the error, and the failed call is on the member's record."""
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    repo = InMemoryRepository()
    failed: list[str] = []
    gw = LLMGateway(SETTINGS, record_usage=repo.record_usage, on_failure=failed.append)
    with acting_as(BOB), pytest.raises(Exception):  # noqa: B017 - any SDK error
        gw.complete(messages=MSGS, feature=Feature.chat, max_tokens=256)
    (event,) = repo.list_usage(BOB)
    assert event.cost_usd > 0 and event.tokens_in > 0
    assert failed == [BOB]


def test_repeated_failures_make_the_next_turn_wait():
    settings = SETTINGS.model_copy(update={"llm_failed_calls_limit": 3})
    turns = TurnLimiter(settings, exempt=lambda user_id: user_id == "ana")
    for _ in range(3):
        with turns.turn(BOB):
            turns.failed(BOB)
    with pytest.raises(TurnRefusedError) as refused, turns.turn(BOB):
        pass
    assert refused.value.reason == "slow_down" and refused.value.message == TROUBLE_MESSAGE
    assert refused.value.retry_after_seconds > 0
    # Included is not held, and neither is another member.
    for _ in range(5):
        turns.failed("ana")
    with turns.turn("ana"):
        pass
    with turns.turn("someone-else"):
        pass


def test_the_message_reading_has_a_short_reply_cap():
    import inspect

    from app.coach import conversation_analyzer

    source = inspect.getsource(conversation_analyzer)
    assert "max_tokens=1536" in source and "max_tokens=4096" not in source


# ------------------------------------------------------------------ L13
def test_the_held_estimate_is_safer_than_four_characters_a_token():
    english = "plan my week around two long runs " * 40
    other = "计划我的一周训练，包括两次长跑。" * 40
    numbers = '{"sets": 3, "reps": 8, "kg": 62.5}, ' * 40
    for text in (english, other, numbers):
        assert reserve_tokens(text) > estimate_tokens(text) * 1.3
    # Text in another script is held at a multiple of the old estimate.
    assert reserve_tokens(other) > estimate_tokens(other) * 3


# ------------------------------------------------------------------ L12
def test_a_member_does_not_see_token_counts(app_client):
    from app.container import get_container

    repo = get_container().repo
    for user in (BOB, SINGLE_USER_ID):
        repo.append_message(ChatMessage(
            conversation_id=conversation_key(user, "main"), role=ChatRole.assistant,
            content="Nice session.", tokens_in=1234, tokens_out=56,
            created_at=datetime.now(UTC)))
    mine = app_client.get("/chat/messages", headers=AS_BOB).json()
    assert mine and all(m["tokens_in"] is None and m["tokens_out"] is None for m in mine)
    owners = app_client.get("/chat/messages", headers=OWNER).json()
    assert any(m["tokens_in"] == 1234 for m in owners)
