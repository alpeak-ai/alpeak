"""Payments groundwork (app/billing): off by default, the tier rule, what a provider's
webhook stores, and account deletion. No provider adapter ships yet, so updates are fed to
`billing.apply` as an adapter will; everything else is the real app and repositories.

Pinned:
1. off by default: no provider, `/me/plan` says payments are off, a typo'd provider name
   stops the start;
2. a subscription that is on (or retrying a failed renewal) makes the person Coach; a
   paused one doesn't; a cancelled one lasts to the end of the paid month;
3. a fixed offer gives its months of Coach; a second one extends it; the same purchase
   twice adds nothing;
4. each provider event applies once; events about a known subscription find their person;
5. deleting the account drops the rows, and a late event doesn't bring them back;
6. a subscription bought in the phone app (Apple or Google) is kept next to the website's,
   each store's apart, and counts the same; /me/plan, export and delete cover it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import billing
from app.billing import BillingUpdate, UpdateKind
from app.coach import allowance
from app.config import Settings
from app.data.repository import InMemoryRepository
from app.models import Account, JoinMode, Membership, SubscriptionState, Tier
from tests.test_auth_oidc import Issuer, signed_in_client

NOW = datetime(2026, 12, 1, 9, tzinfo=UTC)
P = "testpay"


def _expired_trial(repo, uid: str = "u1") -> None:
    repo.save_membership(Membership(user_id=uid, tier=Tier.trial,
                                    trial_ends_at=NOW - timedelta(days=1)))


def _sub(event: str, state: SubscriptionState, *, uid: str | None = "u1",
         period_end: datetime | None = None) -> BillingUpdate:
    return BillingUpdate(provider=P, event_id=event, kind=UpdateKind.subscription, user_id=uid,
                         customer_id="cus_1", subscription_id="sub_1", state=state,
                         current_period_end=period_end)


def _tier(repo, uid: str = "u1", now: datetime = NOW) -> Tier:
    return allowance.status(repo, uid, Settings(), now).tier


# --- 1. off by default --------------------------------------------------------------------


def test_payments_are_off_unless_a_provider_is_named():
    assert not billing.enabled(Settings())
    assert not billing.enabled(Settings(billing_provider="none"))
    assert billing.provider(Settings()) is None
    with pytest.raises(billing.BillingConfigError):
        billing.provider_name(Settings(billing_provider="padle"))


# --- 2. subscriptions ---------------------------------------------------------------------


def test_a_subscription_makes_the_person_coach_until_it_pauses():
    repo = InMemoryRepository()
    _expired_trial(repo)
    assert _tier(repo) is Tier.free
    assert billing.apply(repo, _sub("e1", SubscriptionState.active,
                                    period_end=NOW + timedelta(days=30)), NOW)
    assert _tier(repo) is Tier.coach
    # A failed renewal the provider is retrying keeps Coach.
    billing.apply(repo, _sub("e2", SubscriptionState.past_due, uid=None), NOW)
    assert _tier(repo) is Tier.coach
    # A month without use pauses it: Free until they're back.
    billing.apply(repo, _sub("e3", SubscriptionState.paused, uid=None), NOW)
    sub = repo.get_subscription("u1")
    assert sub.paused_at == NOW and _tier(repo) is Tier.free
    billing.apply(repo, _sub("e4", SubscriptionState.active, uid=None), NOW)
    assert repo.get_subscription("u1").paused_at is None and _tier(repo) is Tier.coach


def test_a_cancelled_subscription_lasts_to_the_end_of_the_paid_month():
    repo = InMemoryRepository()
    _expired_trial(repo)
    end = NOW + timedelta(days=10)
    billing.apply(repo, _sub("e1", SubscriptionState.cancelled, period_end=end), NOW)
    assert _tier(repo) is Tier.coach
    assert _tier(repo, now=end + timedelta(seconds=1)) is Tier.free


def test_paying_during_the_trial_counts_as_coach_not_trial():
    repo = InMemoryRepository()
    repo.save_membership(Membership(user_id="u1", tier=Tier.trial,
                                    trial_ends_at=NOW + timedelta(days=5)))
    assert _tier(repo) is Tier.trial
    billing.apply(repo, _sub("e1", SubscriptionState.active), NOW)
    assert _tier(repo) is Tier.coach


def test_the_owners_hand_grant_still_works_without_payments():
    repo = InMemoryRepository()
    repo.save_membership(Membership(user_id="u1", tier=Tier.coach))
    assert _tier(repo) is Tier.coach


# --- 3. passes ----------------------------------------------------------------------------


def test_a_fixed_offer_gives_its_months_and_a_second_one_extends_it():
    repo = InMemoryRepository()
    _expired_trial(repo)

    def bought(event: str, order: str, months: int, at: datetime) -> bool:
        return billing.apply(repo, BillingUpdate(provider=P, event_id=event, user_id="u1",
                                                 kind=UpdateKind.pass_bought, order_id=order,
                                                 months=months), at)

    three = billing.add_months(NOW, 3)
    assert bought("p1", "ord_1", 3, NOW)
    assert _tier(repo) is Tier.coach
    assert billing.pass_ends_at(repo, "u1", NOW) == three
    # Same purchase, new delivery id: still one.
    bought("p1-again", "ord_1", 3, NOW)
    assert len(repo.list_passes("u1")) == 1
    # Six more months bought a month in start when the three end.
    bought("p2", "ord_2", 6, NOW + timedelta(days=30))
    nine = billing.add_months(three, 6)
    assert billing.pass_ends_at(repo, "u1", NOW + timedelta(days=30)) == nine
    assert _tier(repo, now=three + timedelta(days=1)) is Tier.coach
    assert _tier(repo, now=nine + timedelta(days=1)) is Tier.free


# --- 4. events ----------------------------------------------------------------------------


def test_each_event_applies_once_and_an_unknown_one_is_dropped():
    repo = InMemoryRepository()
    assert billing.apply(repo, _sub("e1", SubscriptionState.active), NOW)
    assert not billing.apply(repo, _sub("e1", SubscriptionState.cancelled), NOW)
    assert repo.get_subscription("u1").state is SubscriptionState.active
    stranger = BillingUpdate(provider=P, event_id="e9", kind=UpdateKind.subscription,
                             subscription_id="sub_unknown", state=SubscriptionState.active)
    assert not billing.apply(repo, stranger, NOW)


def test_sql_repository_stores_billing_rows(tmp_path):
    from app.data.repository_sql import SqliteRepository

    repo = SqliteRepository(str(tmp_path / "b.db"))
    billing.apply(repo, _sub("e1", SubscriptionState.active, period_end=NOW), NOW)
    billing.apply(repo, BillingUpdate(provider=P, event_id="p1", user_id="u1",
                                      kind=UpdateKind.pass_bought, order_id="o1"), NOW)
    assert repo.get_subscription("u1").current_period_end == NOW
    assert [p.order_id for p in repo.list_passes("u1")] == ["o1"]
    assert repo.get_billing_event(P, "e1") is not None
    assert not billing.apply(repo, _sub("e1", SubscriptionState.active), NOW)
    repo.delete_subscription("u1")
    repo.delete_passes("u1")
    assert repo.get_subscription("u1") is None and repo.list_passes("u1") == []


# --- 5. the real app: /me/plan, export, delete -------------------------------------------


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


@pytest.fixture
def app_client(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token, join=JoinMode.anyone)


def _member(client: TestClient, issuer: Issuer, sub: str) -> tuple[str, dict[str, str]]:
    from app.container import get_container

    h = {"Authorization": f"Bearer {issuer.token(sub)}"}
    client.get("/auth/me", headers=h)
    version = client.get("/me/consent", headers=h).json()["version"]
    client.post("/me/consent", json={"version": version, "adult": True}, headers=h)
    (acct,) = [a for a in get_container().repo.list_accounts() if a.subject.endswith(f"|{sub}")]
    return acct.user_id, h


def test_my_plan_shows_trial_then_what_they_pay_for(app_client, issuer):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "dee")
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["payments"] is False and plan["tier"] == "trial" and plan["trial_ends_on"]
    assert plan["subscription"] is None and plan["pass_ends_on"] is None

    repo = get_container().repo
    now = datetime.now(UTC)
    billing.apply(repo, _sub("e1", SubscriptionState.active, uid=uid,
                             period_end=now + timedelta(days=30)), now)
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["tier"] == "coach" and plan["subscription"]["state"] == "active"
    export = app_client.get("/me/export", headers=h).json()
    assert export["subscription"]["subscription_id"] == "sub_1"


def test_deleting_the_account_drops_billing_rows_and_late_events(app_client, issuer):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "eli")
    repo = get_container().repo
    now = datetime.now(UTC)
    billing.apply(repo, _sub("e1", SubscriptionState.active, uid=uid), now)
    billing.apply(repo, BillingUpdate(provider=P, event_id="p1", user_id=uid,
                                      kind=UpdateKind.pass_bought, order_id="o1"), now)
    assert app_client.delete("/me", headers=h).status_code == 200
    assert repo.get_subscription(uid) is None and repo.list_passes(uid) == []
    # The provider's confirmation of the cancel arrives after: nothing comes back.
    assert not billing.apply(repo, _sub("e2", SubscriptionState.cancelled, uid=uid), now)
    assert repo.get_subscription(uid) is None


def test_an_account_row_alone_does_not_block_events():
    repo = InMemoryRepository()
    repo.save_account(Account(subject="iss|u1", user_id="u1"))
    assert billing.apply(repo, _sub("e1", SubscriptionState.active), NOW)


# --- 6. bought in the phone app -----------------------------------------------------------


def _store_sub(store: str, event: str, state: SubscriptionState, *, sub_id: str = "store_1",
               uid: str | None = "u1", period_end: datetime | None = None) -> BillingUpdate:
    return BillingUpdate(provider=store, event_id=event, kind=UpdateKind.subscription,
                         user_id=uid, subscription_id=sub_id, state=state,
                         current_period_end=period_end)


def test_a_store_subscription_counts_next_to_the_websites():
    """Someone can pay on the website and in the phone app at once: neither replaces the
    other, and the person stays Coach while either pays."""
    repo = InMemoryRepository()
    _expired_trial(repo)
    billing.apply(repo, _sub("w1", SubscriptionState.active), NOW)
    billing.apply(repo, _store_sub("app_store", "a1", SubscriptionState.active), NOW)
    assert repo.get_subscription("u1").subscription_id == "sub_1"
    assert [s.provider for s in repo.list_store_subscriptions("u1")] == ["app_store"]
    # The website one ends: the store one still pays.
    billing.apply(repo, _sub("w2", SubscriptionState.cancelled, period_end=NOW), NOW)
    assert _tier(repo, now=NOW + timedelta(hours=1)) is Tier.coach
    # A later store event without the person finds them by the store's subscription id.
    assert billing.apply(repo, _store_sub("app_store", "a2", SubscriptionState.paused, uid=None),
                         NOW)
    assert _tier(repo, now=NOW + timedelta(hours=1)) is Tier.free
    assert billing.store_subscription(repo, "u1", NOW) is None


def test_subscriptions_at_both_stores_are_kept_apart():
    repo = InMemoryRepository()
    billing.apply(repo, _store_sub("app_store", "a1", SubscriptionState.active), NOW)
    billing.apply(repo, _store_sub("play_store", "g1", SubscriptionState.active, sub_id="gpa.1"),
                  NOW)
    billing.apply(repo, _store_sub("app_store", "a2", SubscriptionState.cancelled, period_end=NOW),
                  NOW)
    states = {s.provider: s.state for s in repo.list_store_subscriptions("u1")}
    assert states == {"app_store": SubscriptionState.cancelled,
                      "play_store": SubscriptionState.active}
    assert billing.store_subscription(repo, "u1", NOW).provider == "play_store"


def test_sql_repository_stores_store_subscriptions(tmp_path):
    from app.data.repository_sql import SqliteRepository

    repo = SqliteRepository(str(tmp_path / "s.db"))
    billing.apply(repo, _store_sub("play_store", "g1", SubscriptionState.active, period_end=NOW),
                  NOW)
    billing.apply(repo, _store_sub("play_store", "g2", SubscriptionState.cancelled, uid=None),
                  NOW)
    (sub,) = repo.list_store_subscriptions("u1")
    assert sub.state is SubscriptionState.cancelled and sub.current_period_end == NOW
    assert repo.list_store_subscriptions() == [sub]
    repo.delete_store_subscriptions("u1")
    assert repo.list_store_subscriptions("u1") == []


def test_a_store_subscription_moved_to_another_account_pays_for_that_one_only(tmp_path):
    """The store can move a subscription to another account (a restore on a second
    account): it then pays for that account, not for both."""
    from app.data.repository_sql import SqliteRepository

    for repo in (InMemoryRepository(), SqliteRepository(str(tmp_path / "m.db"))):
        billing.apply(repo, _store_sub("app_store", "a1", SubscriptionState.active), NOW)
        billing.apply(repo, _store_sub("app_store", "a2", SubscriptionState.active, uid="u2"),
                      NOW)
        assert repo.list_store_subscriptions("u1") == []
        (moved,) = repo.list_store_subscriptions("u2")
        assert moved.user_id == "u2"
        assert not billing.pays(repo, "u1", NOW) and billing.pays(repo, "u2", NOW)


def test_a_fixed_offer_is_stored_under_its_purchase():
    """The purchase is the row's key, so the same purchase handled twice at the same
    moment (both past the "already have it" look) still leaves one offer, not two."""
    repo = InMemoryRepository()
    billing.apply(repo, BillingUpdate(provider=P, event_id="p1", kind=UpdateKind.pass_bought,
                                      user_id="u1", order_id="ord_1", months=3), NOW)
    assert [p.id for p in repo.list_passes("u1")] == [f"{P}:ord_1"]


def test_the_app_shows_and_deletes_a_store_subscription(app_client, issuer):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "fay")
    repo = get_container().repo
    now = datetime.now(UTC)
    billing.apply(repo, _store_sub("app_store", "a1", SubscriptionState.active, uid=uid,
                                   period_end=now + timedelta(days=30)), now)
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["tier"] == "coach" and plan["subscription"] is None
    assert plan["store_subscription"]["store"] == "app_store"
    export = app_client.get("/me/export", headers=h).json()
    assert [s["provider"] for s in export["store_subscriptions"]] == ["app_store"]
    assert app_client.delete("/me", headers=h).status_code == 200
    assert repo.list_store_subscriptions(uid) == []


def test_my_plan_says_when_the_trial_ended(app_client, issuer):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "fay")
    assert app_client.get("/me/plan", headers=h).json()["trial_ended_on"] is None
    repo = get_container().repo
    ended = datetime.now(UTC) - timedelta(days=2)
    repo.save_membership(repo.get_membership(uid).model_copy(update={"trial_ends_at": ended}))
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["tier"] == "free" and plan["trial_ends_on"] is None
    assert plan["trial_ended_on"] == ended.date().isoformat()
    # Paying again: no longer on Free, so nothing about the trial.
    billing.apply(repo, _sub("e1", SubscriptionState.active, uid=uid,
                             period_end=datetime.now(UTC) + timedelta(days=30)), datetime.now(UTC))
    assert app_client.get("/me/plan", headers=h).json()["trial_ended_on"] is None
