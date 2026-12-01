"""Fair pricing (app.billing.fair): nobody pays for a month they didn't use.

Real repository, real Paddle adapter over HTTP against the local stand-in from
tests/test_paddle.py, real app for the return-after-a-month path. Pinned:

1. a membership unused for a month is paused at Paddle; the latest charge is refunded
   only if it came after the last use, and only once;
2. coming back starts it again (the first request after the month away, and the hourly
   look as a safety net); a membership we didn't pause stays as it is;
3. Paddle failing changes nothing and is tried again at the next look;
4. Paddle's own later event (active again) clears the pause mark.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest

from app import billing
from app.billing import fair
from app.coach import use_clock
from app.config import Settings
from app.data.repository import InMemoryRepository
from app.models import Account, JoinMode, LastUse, Subscription, SubscriptionState
from tests.test_auth_oidc import Issuer, signed_in_client
from tests.test_paddle import API_KEY, PaddleApi, _env, _event, _member, _post, _subscription

NOW = datetime(2026, 12, 1, 10, tzinfo=UTC)


@pytest.fixture
def paddle() -> Iterator[PaddleApi]:
    api = PaddleApi()
    yield api
    api.close()


def _settings(paddle: PaddleApi) -> Settings:
    return Settings(billing_provider="paddle", paddle_environment="sandbox",
                    paddle_api_key=API_KEY, paddle_api_url=paddle.url,
                    paddle_price_monthly="pri_monthly", paddle_price_pass="pri_pass")


def _repo_with(last_use_days_ago: int, state=SubscriptionState.active, idle_paused=False):
    repo = InMemoryRepository()
    repo.save_account(Account(subject="iss|u1", user_id="u1", last_seen_at=NOW))
    repo.save_last_use(LastUse(user_id="u1", at=NOW - timedelta(days=last_use_days_ago)))
    repo.save_subscription(Subscription(user_id="u1", provider="paddle", customer_id="ctm_1",
                                        subscription_id="sub_1", state=state,
                                        idle_paused=idle_paused,
                                        current_period_end=NOW + timedelta(days=20)))
    return repo


def _posted(paddle: PaddleApi) -> list[tuple[str, dict]]:
    return [(path, body) for path, _, body in paddle.calls if not path.startswith(("/transactions?", "/prices/"))]


# --- 1. pause and refund ------------------------------------------------------------------


def test_a_month_unused_pauses_and_refunds_a_charge_made_after_the_last_use(paddle):
    repo = _repo_with(last_use_days_ago=31)
    paddle.charges["sub_1"] = [("txn_new", (NOW - timedelta(days=10)).isoformat()),
                               ("txn_old", (NOW - timedelta(days=40)).isoformat())]
    fair.upkeep(repo, _settings(paddle), NOW)

    assert _posted(paddle) == [
        ("/subscriptions/sub_1/pause", {"effective_from": "immediately"}),
        ("/adjustments", {"action": "refund", "type": "full", "transaction_id": "txn_new",
                          "reason": "Unused month refunded"}),
    ]
    sub = repo.get_subscription("u1")
    assert sub.state is SubscriptionState.paused and sub.idle_paused
    assert sub.refunded_charge == "txn_new"
    assert not billing.pays(repo, "u1", NOW)  # paused: on Free

    # The next hourly looks change nothing: no second pause, no second refund.
    paddle.calls.clear()
    fair.upkeep(repo, _settings(paddle), NOW + timedelta(hours=1))
    assert _posted(paddle) == []


def test_a_month_they_used_part_of_is_not_refunded(paddle):
    repo = _repo_with(last_use_days_ago=31)
    paddle.charges["sub_1"] = [("txn_1", (NOW - timedelta(days=35)).isoformat())]
    fair.upkeep(repo, _settings(paddle), NOW)
    assert [p for p, _ in _posted(paddle)] == ["/subscriptions/sub_1/pause"]
    assert repo.get_subscription("u1").refunded_charge == ""


def test_someone_still_using_the_app_is_left_alone(paddle):
    repo = _repo_with(last_use_days_ago=29)
    fair.upkeep(repo, _settings(paddle), NOW)
    assert paddle.calls == []
    assert repo.get_subscription("u1").state is SubscriptionState.active


# --- 2. coming back -----------------------------------------------------------------------


def test_the_hourly_look_resumes_a_membership_paused_while_away(paddle):
    repo = _repo_with(last_use_days_ago=0, state=SubscriptionState.paused, idle_paused=True)
    fair.upkeep(repo, _settings(paddle), NOW)
    assert _posted(paddle) == [("/subscriptions/sub_1/resume", {"effective_from": "immediately"})]
    sub = repo.get_subscription("u1")
    assert sub.state is SubscriptionState.active and not sub.idle_paused
    assert billing.pays(repo, "u1", NOW)


def test_a_membership_we_did_not_pause_does_not_resume_by_itself(paddle):
    repo = _repo_with(last_use_days_ago=0, state=SubscriptionState.paused, idle_paused=False)
    fair.upkeep(repo, _settings(paddle), NOW)
    assert fair.resume_if_back(repo, _settings(paddle), "u1", NOW) is False
    assert paddle.calls == []


def test_the_first_request_after_a_month_away_is_a_return():
    repo = InMemoryRepository()
    assert use_clock.touch(repo, "u1", "/plans", now=NOW) is False  # first ever: not a return
    assert use_clock.touch(repo, "u1", "/plans", now=NOW + timedelta(days=29)) is False
    assert use_clock.touch(repo, "u1", "/plans", now=NOW + timedelta(days=60)) is True
    assert use_clock.touch(repo, "u1", "/sync/jobs", now=NOW + timedelta(days=99)) is False


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


def test_opening_the_app_after_a_month_away_starts_the_membership_again(issuer, paddle):
    from app.container import get_container

    for client in signed_in_client(issuer, join=JoinMode.anyone, extra_env=_env(paddle)):
        uid, h = _member(client, issuer, "rae")
        repo = get_container().repo
        repo.save_last_use(LastUse(user_id=uid, at=datetime.now(UTC) - timedelta(days=40)))
        repo.save_subscription(Subscription(user_id=uid, provider="paddle", customer_id="ctm_1",
                                            subscription_id="sub_1", idle_paused=True,
                                            state=SubscriptionState.paused))
        assert client.get("/plans", headers=h).status_code == 200
        for _ in range(50):  # resumed in the background, not in the request
            if repo.get_subscription(uid).state is SubscriptionState.active:
                break
            time.sleep(0.05)
        assert repo.get_subscription(uid).state is SubscriptionState.active
        assert ("/subscriptions/sub_1/resume", {"effective_from": "immediately"}) in _posted(paddle)
        assert client.get("/me/plan", headers=h).json()["tier"] == "coach"


# --- 3. Paddle failing --------------------------------------------------------------------


def test_paddle_failing_changes_nothing_and_is_tried_again(paddle):
    repo = _repo_with(last_use_days_ago=31)
    paddle.fail = True
    fair.upkeep(repo, _settings(paddle), NOW)
    assert repo.get_subscription("u1").state is SubscriptionState.active

    paddle.fail = False
    paddle.charges["sub_1"] = [("txn_1", (NOW - timedelta(days=5)).isoformat())]
    fair.upkeep(repo, _settings(paddle), NOW + timedelta(hours=1))
    sub = repo.get_subscription("u1")
    assert sub.state is SubscriptionState.paused and sub.refunded_charge == "txn_1"


def test_a_refund_paddle_refused_is_tried_again_next_hour(paddle):
    repo = _repo_with(last_use_days_ago=31, state=SubscriptionState.paused, idle_paused=True)
    paddle.charges["sub_1"] = [("txn_1", (NOW - timedelta(days=5)).isoformat())]
    paddle.fail = True
    fair.upkeep(repo, _settings(paddle), NOW)
    assert repo.get_subscription("u1").refunded_charge == ""
    paddle.fail = False
    fair.upkeep(repo, _settings(paddle), NOW + timedelta(hours=1))
    assert repo.get_subscription("u1").refunded_charge == "txn_1"


# --- 4. Paddle's own events ---------------------------------------------------------------


def test_paddle_saying_active_again_clears_the_pause_mark(issuer, paddle):
    from app.container import get_container

    for client in signed_in_client(issuer, join=JoinMode.anyone, extra_env=_env(paddle)):
        uid, h = _member(client, issuer, "sol")
        repo = get_container().repo
        repo.save_subscription(Subscription(user_id=uid, provider="paddle", customer_id="ctm_1",
                                            subscription_id="sub_1", idle_paused=True,
                                            state=SubscriptionState.paused))
        # The Membership screen can say why it's paused.
        assert client.get("/me/plan", headers=h).json()["subscription"] == {
            "state": "paused", "current_period_end": None, "paused_while_away": True}
        assert _post(client, _event("evt_r", "subscription.resumed", _subscription(
            uid, "active", datetime.now(UTC) + timedelta(days=30)))).status_code == 200
        sub = repo.get_subscription(uid)
        assert sub.state is SubscriptionState.active and not sub.idle_paused
