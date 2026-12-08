"""Purchases in the phone app, as RevenueCat reports them (app/billing/revenuecat.py,
POST /billing/webhooks/revenuecat).

No mocks: the real app with account sign-in against a local OIDC issuer; webhook bodies
are shaped like RevenueCat's documented events (integrations/webhooks/event-types-and-
fields): `event.type`, `id`, `app_user_id`, `store`, `product_id`, `transaction_id`,
`original_transaction_id`, `expiration_at_ms`, `event_timestamp_ms`, `cancel_reason`.

Pinned:
1. off unless REVENUECAT_WEBHOOK_SECRET is set (404); only the right Authorization changes
   anything (401 otherwise);
2. the monthly subscription: bought = Coach to its expiry; a failed charge keeps Coach;
   auto-renew off keeps the paid month; a refund ends it now; an expiry ends it; each
   store's subscription is its own; the same event twice changes nothing;
3. a 3, 6 or 12-month offer (Apple non-renewing, Google prepaid) gives its months once, and
   a refund takes them back;
4. what isn't ours changes nothing: other products, stores, anonymous buyers, test events,
   transfers, unknown event types.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.billing import revenuecat
from app.config import Settings
from app.models import JoinMode
from tests.test_auth_oidc import Issuer, signed_in_client

SECRET = "rc-test-authorization-value"


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


@pytest.fixture
def app_client(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token, join=JoinMode.anyone,
                                extra_env={"REVENUECAT_WEBHOOK_SECRET": SECRET})


def _member(client: TestClient, issuer: Issuer, sub: str) -> tuple[str, dict[str, str]]:
    from app.container import get_container

    h = {"Authorization": f"Bearer {issuer.token(sub)}"}
    client.get("/auth/me", headers=h)
    version = client.get("/me/consent", headers=h).json()["version"]
    client.post("/me/consent", json={"version": version, "adult": True}, headers=h)
    (acct,) = [a for a in get_container().repo.list_accounts() if a.subject.endswith(f"|{sub}")]
    return acct.user_id, h


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def _event(etype: str, eid: str, uid: str, *, product: str = "alpeak_monthly",
           store: str = "APP_STORE", txn: str = "1000", original: str = "1000",
           expires: datetime | None = None, at: datetime | None = None,
           **extra: object) -> dict:
    at = at or datetime.now(UTC)
    return {"api_version": "1.0", "event": {
        "type": etype, "id": eid, "app_user_id": uid, "original_app_user_id": uid,
        "aliases": [uid], "store": store, "environment": "SANDBOX", "product_id": product,
        "transaction_id": txn, "original_transaction_id": original,
        "purchased_at_ms": _ms(at), "event_timestamp_ms": _ms(at),
        "expiration_at_ms": None if expires is None else _ms(expires),
        "period_type": "NORMAL", **extra}}


def _post(client: TestClient, body: dict, auth: str | None = SECRET):
    headers = {"Content-Type": "application/json"}
    if auth is not None:
        headers["Authorization"] = auth
    return client.post("/billing/webhooks/revenuecat", content=json.dumps(body), headers=headers)


def _plan(client: TestClient, h: dict[str, str]) -> dict:
    return client.get("/me/plan", headers=h).json()


def _expire_trial(uid: str) -> None:
    from app.container import get_container

    repo = get_container().repo
    m = repo.get_membership(uid)
    m.trial_ends_at = datetime.now(UTC) - timedelta(days=1)
    repo.save_membership(m)


# --- 1. the switch and the proof ----------------------------------------------------------


def test_off_without_a_secret_and_refused_without_the_right_authorization(app_client, issuer):
    uid, h = _member(app_client, issuer, "ann")
    body = _event("INITIAL_PURCHASE", "e1", uid, expires=datetime.now(UTC) + timedelta(days=30))
    assert _post(app_client, body, auth=None).status_code == 401
    assert _post(app_client, body, auth="wrong").status_code == 401
    assert _plan(app_client, h)["store_subscription"] is None
    assert _post(app_client, body, auth=f"Bearer {SECRET}").json() == {"ok": True, "applied": True}
    assert not revenuecat.verify(Settings(revenuecat_webhook_secret=""), SECRET)


def test_with_no_secret_the_webhook_is_not_there(issuer):
    for client in signed_in_client(issuer, join=JoinMode.anyone):
        assert _post(client, {"event": {"type": "TEST"}}).status_code == 404


# --- 2. the monthly subscription ----------------------------------------------------------


def test_a_monthly_subscription_from_purchase_to_expiry(app_client, issuer):
    uid, h = _member(app_client, issuer, "bob")
    _expire_trial(uid)
    assert _plan(app_client, h)["tier"] == "free"
    now = datetime.now(UTC)
    month = now + timedelta(days=30)
    assert _post(app_client, _event("INITIAL_PURCHASE", "e1", uid, expires=month)).json()["applied"]
    plan = _plan(app_client, h)
    assert plan["tier"] == "coach" and plan["subscription"] is None
    store = plan["store_subscription"]
    assert store["store"] == "app_store" and store["state"] == "active"
    assert store["current_period_end"].startswith(month.date().isoformat())
    # The same event again changes nothing.
    assert not _post(app_client, _event("INITIAL_PURCHASE", "e1", uid, expires=month)).json()["applied"]
    # A failed renewal: the store keeps trying, the person keeps the coach.
    _post(app_client, _event("BILLING_ISSUE", "e2", uid, expires=month, txn="1001"))
    assert _plan(app_client, h)["tier"] == "coach"
    # Auto-renew turned off: the paid month still counts.
    _post(app_client, _event("CANCELLATION", "e3", uid, expires=month,
                             cancel_reason="UNSUBSCRIBE"))
    plan = _plan(app_client, h)
    assert plan["tier"] == "coach" and plan["store_subscription"]["state"] == "cancelled"
    # It ran out: Free again.
    _post(app_client, _event("EXPIRATION", "e4", uid, expires=now - timedelta(minutes=1),
                             expiration_reason="UNSUBSCRIBE"))
    plan = _plan(app_client, h)
    assert plan["tier"] == "free" and plan["store_subscription"] is None


def test_a_refunded_subscription_ends_now(app_client, issuer):
    uid, h = _member(app_client, issuer, "cy")
    _expire_trial(uid)
    month = datetime.now(UTC) + timedelta(days=30)
    _post(app_client, _event("INITIAL_PURCHASE", "e1", uid, store="PLAY_STORE",
                             product="alpeak_monthly:monthly", txn="GPA.1", original="GPA.1",
                             expires=month))
    assert _plan(app_client, h)["store_subscription"]["store"] == "play_store"
    _post(app_client, _event("CANCELLATION", "e2", uid, store="PLAY_STORE",
                             product="alpeak_monthly:monthly", txn="GPA.1", original="GPA.1",
                             expires=month, cancel_reason="CUSTOMER_SUPPORT"))
    assert _plan(app_client, h)["tier"] == "free"


def test_each_stores_subscription_is_its_own(app_client, issuer):
    from app.container import get_container

    uid, _h = _member(app_client, issuer, "dot")
    month = datetime.now(UTC) + timedelta(days=30)
    _post(app_client, _event("INITIAL_PURCHASE", "a1", uid, expires=month))
    _post(app_client, _event("INITIAL_PURCHASE", "g1", uid, store="PLAY_STORE",
                             txn="GPA.2", original="GPA.2", expires=month))
    subs = get_container().repo.list_store_subscriptions(uid)
    assert sorted(s.provider for s in subs) == ["app_store", "play_store"]


# --- 3. fixed offers ----------------------------------------------------------------------


def test_a_fixed_offer_gives_its_months_once_and_a_refund_takes_them_back(app_client, issuer):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "eve")
    _expire_trial(uid)
    # Apple: a non-renewing subscription.
    body = _event("NON_RENEWING_PURCHASE", "e1", uid, product="alpeak_3_months", txn="2000",
                  original="2000")
    assert _post(app_client, body).json()["applied"]
    # The same purchase in a second event adds no months.
    _post(app_client, {"event": {**body["event"], "id": "e1-again"}})
    (p,) = get_container().repo.list_passes(uid)
    assert p.months == 3 and p.provider == "app_store" and p.order_id == "2000"
    plan = _plan(app_client, h)
    assert plan["tier"] == "coach" and plan["pass_ends_on"] == p.ends_at.date().isoformat()
    # Google: a prepaid plan, queued after the first.
    _post(app_client, _event("INITIAL_PURCHASE", "e2", uid, store="PLAY_STORE",
                             product="alpeak_12_months:prepaid", txn="GPA.3", original="GPA.3",
                             period_type="PREPAID"))
    passes = get_container().repo.list_passes(uid)
    assert [q.months for q in passes] == [3, 12]
    assert passes[1].starts_at == passes[0].ends_at
    # The first is refunded: it ends now and the second moves up to start now.
    _post(app_client, _event("CANCELLATION", "e3", uid, product="alpeak_3_months", txn="2000",
                             original="2000", cancel_reason="CUSTOMER_SUPPORT"))
    first, second = get_container().repo.list_passes(uid)
    assert first.ends_at <= datetime.now(UTC)
    assert abs((second.starts_at - first.ends_at).total_seconds()) < 5
    assert _plan(app_client, h)["tier"] == "coach"
    # A refund of the second leaves nothing.
    _post(app_client, _event("CANCELLATION", "e4", uid, store="PLAY_STORE",
                             product="alpeak_12_months:prepaid", txn="GPA.3", original="GPA.3",
                             cancel_reason="CUSTOMER_SUPPORT"))
    assert _plan(app_client, h)["tier"] == "free"


# --- 4. what isn't ours -------------------------------------------------------------------


def test_the_app_stores_remade_3_months_counts_as_the_3_months(app_client, issuer):
    from app.container import get_container

    uid, _h = _member(app_client, issuer, "remade")
    _expire_trial(uid)
    _post(app_client, _event("NON_RENEWING_PURCHASE", "r1", uid, product="alpeak_3_months_2",
                             txn="3000", original="3000"))
    (p,) = get_container().repo.list_passes(uid)
    assert p.months == 3 and p.provider == "app_store"


@pytest.mark.parametrize("change", [
    {"type": "TEST"},
    {"type": "TRANSFER", "transferred_from": ["x"], "transferred_to": ["y"]},
    {"type": "EXPERIMENT_ENROLLMENT"},
    {"type": "SOMETHING_NEW"},
    {"product_id": "someone_elses_product"},
    {"store": "STRIPE"},
    {"app_user_id": "$RCAnonymousID:abc"},
    {"transaction_id": "", "original_transaction_id": ""},
])
def test_what_isnt_ours_changes_nothing(app_client, issuer, change):
    uid, h = _member(app_client, issuer, "fin")
    _expire_trial(uid)
    body = _event("INITIAL_PURCHASE", "e1", uid, expires=datetime.now(UTC) + timedelta(days=30))
    body["event"].update(change)
    res = _post(app_client, body)
    assert res.status_code == 200 and res.json()["applied"] is False
    assert _plan(app_client, h)["tier"] == "free"


def test_a_body_that_isnt_json_is_refused(app_client):
    res = app_client.post("/billing/webhooks/revenuecat", content=b"not json",
                          headers={"Authorization": SECRET})
    assert res.status_code == 400


# --- 5. what the phone app reads --------------------------------------------------------


def test_the_app_reads_the_public_keys_and_the_id_it_buys_under(issuer):
    env = {"REVENUECAT_WEBHOOK_SECRET": SECRET, "REVENUECAT_APPLE_KEY": "appl_public",
           "REVENUECAT_GOOGLE_KEY": "goog_public"}
    for client in signed_in_client(issuer, join=JoinMode.anyone, extra_env=env):
        uid, h = _member(client, issuer, "gus")
        cfg = client.get("/billing/config").json()
        assert cfg["store_keys"] == {"ios": "appl_public", "android": "goog_public"}
        assert SECRET not in json.dumps(cfg)
        assert _plan(client, h)["store_user_id"] == uid


def test_without_the_webhook_the_app_gets_no_keys(issuer):
    env = {"REVENUECAT_APPLE_KEY": "appl_public", "REVENUECAT_GOOGLE_KEY": "goog_public"}
    for client in signed_in_client(issuer, join=JoinMode.anyone, extra_env=env):
        _, h = _member(client, issuer, "hal")
        assert client.get("/billing/config").json()["store_keys"] == {"ios": "", "android": ""}
        assert _plan(client, h)["store_user_id"] == ""
