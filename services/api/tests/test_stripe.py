"""Stripe as the payment provider (app/billing/stripe.py, app/routers/billing.py).

No mocks: the real app with account sign-in against a local OIDC issuer, and a local
stand-in for Stripe's API served over real HTTP (`StripeApi`) that answers the calls we
make the way Stripe's API reference describes (form-encoded requests, JSON answers).
Webhooks are signed exactly as Stripe signs them (HMAC-SHA256 of "t.raw body" with the
endpoint secret).

Pinned:
1. starting a purchase creates a Checkout Session with Managed Payments on, carrying our
   user id (set by the server), and answers Stripe's checkout address; a second
   subscription is refused; payments off = 404;
2. only correctly signed, fresh webhooks change anything; a rotated secret's second v1 is
   accepted;
3. a subscription's events make the person Coach, unpaid drops them to Free, a cancel
   keeps the paid month; events arriving out of order or twice change nothing;
4. a paid 3, 6 or 12-month checkout gives that many calendar months, and a second one
   starts when the first ends; a subscription's checkout doesn't count as an offer;
5. a full refund ends what it paid for (an offer now; a monthly payment ends Coach now and
   cancels at Stripe first); a partial refund changes nothing;
6. the manage link comes from Stripe's customer portal; deleting the account cancels at
   Stripe first;
7. the public config holds no secret;
8. admins can pay through the sandbox on the live server (test payments): its own key and
   lookup-key prices, its events told apart by their secret and stored as test purchases;
   nobody else can, and an event signed with one secret but from the other mode is ignored;
9. the New Year offer: someone who joined by 31 January and never subscribed sees it on
   /me/plan and their monthly checkout carries the coupon (made once at Stripe); fixed
   offers keep their price; after the claim date, or for a later account, nothing.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

import pytest
from fastapi.testclient import TestClient

from app import billing, clock
from app.billing import new_year
from app.billing.stripe import API_VERSION, StripeProvider, form
from app.config import Settings
from app.models import JoinMode, SubscriptionState
from tests.test_auth_oidc import Issuer, signed_in_client

SECRET = "whsec_test_secret"
API_KEY = "rk_test_apikey"
TEST_SECRET = "whsec_sandbox_secret"
TEST_KEY = "sk_test_sandbox"
PUBLIC = "https://app.example.test"


class StripeApi:
    """The few Stripe API calls we make, over real HTTP."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, str]]] = []
        self.versions: set[str] = set()
        self.fail = False  # answer every call with a 500
        self.coupons: dict[str, dict[str, str]] = {}
        self.subs: dict[str, dict] = {}  # the subscriptions Stripe holds, by path
        api = self

        class Handler(BaseHTTPRequestHandler):
            def _record(self, method: str) -> tuple[str, dict[str, str]] | None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode() if length else ""
                parts = urlsplit(self.path)
                body = dict(parse_qsl(raw or parts.query))
                api.calls.append((f"{method} {parts.path}", self.headers.get("Authorization", ""),
                                  body))
                api.versions.add(self.headers.get("Stripe-Version", ""))
                if api.fail:
                    self._send(500, {"error": {"type": "api_error"}})
                    return None
                if self.headers.get("Authorization") not in (f"Bearer {API_KEY}",
                                                             f"Bearer {TEST_KEY}"):
                    self._send(401, {"error": {"type": "invalid_request_error"}})
                    return None
                return parts.path, body

            def do_POST(self):
                got = self._record("POST")
                if got is None:
                    return
                path, body = got
                if path == "/v1/checkout/sessions":
                    return self._send(200, {"id": "cs_test_1", "object": "checkout.session",
                                            "url": "https://checkout.stripe.com/c/pay/cs_test_1"})
                if path == "/v1/coupons":
                    api.coupons[body["id"]] = body
                    return self._send(200, {"id": body["id"], "object": "coupon"})
                if path in api.subs:
                    sub = api.subs[path]
                    sub["discounts"] = [v for k, v in body.items() if k.startswith("discounts[")]
                    sub["metadata"] = {**sub.get("metadata", {}), **{
                        k[9:-1]: v for k, v in body.items() if k.startswith("metadata[")}}
                    return self._send(200, sub)
                if path == "/v1/billing_portal/sessions":
                    return self._send(200, {"id": "bps_1",
                                            "url": "https://billing.stripe.com/p/session/test_1"})
                return self._send(404, {"error": {"type": "invalid_request_error"}})

            def do_DELETE(self):
                got = self._record("DELETE")
                if got is None:
                    return
                if got[0].startswith("/v1/subscriptions/"):
                    return self._send(200, {"id": got[0].rsplit("/", 1)[1], "status": "canceled"})
                return self._send(404, {"error": {"type": "invalid_request_error"}})

            def do_GET(self):
                got = self._record("GET")
                if got is None:
                    return
                amounts = {"/v1/prices/price_monthly": 800, "/v1/prices/price_3": 2100,
                           "/v1/prices/price_6": 3600, "/v1/prices/price_12": 6000}
                if got[0] == "/v1/prices" and self.headers.get("Authorization") == f"Bearer {TEST_KEY}":
                    found = {"alpeak_monthly": "price_t_monthly", "alpeak_pass_3_months": "price_t_3",
                             "alpeak_pass_6_months": "price_t_6",
                             "alpeak_pass_12_months": "price_t_12"}.get(got[1].get("lookup_keys[0]", ""))
                    return self._send(200, {"object": "list",
                                            "data": [{"id": found, "object": "price"}] if found else []})
                if got[0].startswith("/v1/coupons/") and got[0].rsplit("/", 1)[1] in api.coupons:
                    return self._send(200, {"id": got[0].rsplit("/", 1)[1], "object": "coupon"})
                if got[0] in api.subs:
                    return self._send(200, api.subs[got[0]])
                if got[0] in amounts:
                    return self._send(200, {"id": got[0].rsplit("/", 1)[1], "object": "price",
                                            "unit_amount": amounts[got[0]], "currency": "eur"})
                return self._send(404, {"error": {"type": "invalid_request_error"}})

            def _send(self, code: int, body: dict) -> None:
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _sign(raw: bytes, ts: int | None = None, secret: str = SECRET) -> str:
    ts = int(time.time()) if ts is None else ts
    v1 = hmac.new(secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
    return f"t={ts},v1={v1}"


def _event(event_id: str, event_type: str, obj: dict, occurred: datetime | None = None) -> dict:
    return {"id": event_id, "object": "event", "type": event_type, "api_version": API_VERSION,
            "created": int((occurred or clock.now()).timestamp()),
            "data": {"object": obj}}


def _subscription(uid: str | None, status: str, ends: datetime | None = None,
                  sub_id: str = "sub_1") -> dict:
    item = {"id": "si_1", "object": "subscription_item"}
    if ends is not None:
        item["current_period_end"] = int(ends.timestamp())
    return {"id": sub_id, "object": "subscription", "status": status, "customer": "cus_1",
            "metadata": {} if uid is None else {"user_id": uid, "kind": "monthly"},
            "items": {"object": "list", "data": [item]}}


def _offer_checkout(uid: str, kind: str, pi: str = "pi_1", paid: str = "paid") -> dict:
    return {"id": "cs_" + pi, "object": "checkout.session", "mode": "payment",
            "payment_status": paid, "payment_intent": pi, "customer": None,
            "client_reference_id": uid, "metadata": {"user_id": uid, "kind": kind}}


def _charge(pi: str, customer: str | None, refunded: bool, amount_refunded: int = 800) -> dict:
    return {"id": "ch_" + pi, "object": "charge", "amount": 800, "payment_intent": pi,
            "customer": customer, "refunded": refunded, "amount_refunded": amount_refunded}


@pytest.fixture
def stripe() -> Iterator[StripeApi]:
    # Prices are kept for an hour by Stripe's address, and a port freed by one test can be the
    # next one's.
    billing._price_cache.clear()
    api = StripeApi()
    yield api
    api.close()


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


def _env(stripe: StripeApi) -> dict[str, str]:
    return {
        "BILLING_PROVIDER": "stripe", "STRIPE_API_KEY": API_KEY, "STRIPE_WEBHOOK_SECRET": SECRET,
        "STRIPE_PRICE_MONTHLY": "price_monthly", "STRIPE_PRICE_3_MONTHS": "price_3",
        "STRIPE_PRICE_6_MONTHS": "price_6", "STRIPE_PRICE_12_MONTHS": "price_12",
        "STRIPE_API_URL": stripe.url, "PUBLIC_URL": PUBLIC,
    }


@pytest.fixture
def app_client(issuer, stripe) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token, join=JoinMode.anyone,
                                extra_env=_env(stripe))


def _member(client: TestClient, issuer: Issuer, sub: str) -> tuple[str, dict[str, str]]:
    from app.container import get_container

    h = {"Authorization": f"Bearer {issuer.token(sub)}"}
    client.get("/auth/me", headers=h)
    version = client.get("/me/consent", headers=h).json()["version"]
    client.post("/me/consent", json={"version": version, "adult": True}, headers=h)
    (acct,) = [a for a in get_container().repo.list_accounts() if a.subject.endswith(f"|{sub}")]
    return acct.user_id, h


def _end_trial(uid: str) -> None:
    from app.container import get_container

    repo = get_container().repo
    m = repo.get_membership(uid)
    m.trial_ends_at = clock.now() - timedelta(days=1)
    repo.save_membership(m)


def _post(client: TestClient, event: dict, signature: str | None = None):
    raw = json.dumps(event).encode()
    headers = {"Content-Type": "application/json"}
    headers["Stripe-Signature"] = signature if signature is not None else _sign(raw)
    return client.post("/billing/webhooks/stripe", content=raw, headers=headers)


def _tier(client: TestClient, h: dict[str, str]) -> str:
    return client.get("/me/plan", headers=h).json()["tier"]


# --- 1. starting a purchase ---------------------------------------------------------------


def test_starting_a_purchase_creates_a_managed_checkout_for_this_person(app_client, issuer, stripe,
                                                                      monkeypatch):
    uid, h = _member(app_client, issuer, "amy")
    # After the New Year offer: the plain checkout.
    monkeypatch.setattr(billing, "now", lambda: new_year.CLAIM_BY + timedelta(days=1))
    res = app_client.post("/billing/checkout", json={"kind": "monthly"}, headers=h)
    assert res.status_code == 200, res.text
    assert res.json() == {"pay_url": "https://checkout.stripe.com/c/pay/cs_test_1"}
    path, auth, body = stripe.calls[-1]
    assert path == "POST /v1/checkout/sessions" and auth == f"Bearer {API_KEY}"
    assert body == {
        "mode": "subscription", "line_items[0][price]": "price_monthly",
        "line_items[0][quantity]": "1", "managed_payments[enabled]": "true",
        "client_reference_id": uid, "metadata[user_id]": uid, "metadata[kind]": "monthly",
        "subscription_data[metadata][user_id]": uid,
        "subscription_data[metadata][kind]": "monthly",
        "success_url": f"{PUBLIC}/settings?paid=1", "cancel_url": f"{PUBLIC}/settings",
        "locale": "en",
    }
    # Stripe's page in the app's language, not the browser's.
    app_client.post("/billing/checkout", json={"kind": "monthly"},
                    headers={**h, "Accept-Language": "fr"})
    assert stripe.calls[-1][2]["locale"] == "fr"
    for kind, price in (("months_3", "price_3"), ("months_6", "price_6"),
                        ("months_12", "price_12")):
        app_client.post("/billing/checkout", json={"kind": kind}, headers=h)
        body = stripe.calls[-1][2]
        assert body["mode"] == "payment" and body["line_items[0][price]"] == price
        assert body["metadata[user_id]"] == uid and body["metadata[kind]"] == kind
        assert body["payment_intent_data[metadata][user_id]"] == uid
        assert body["managed_payments[enabled]"] == "true"
    assert stripe.versions == {API_VERSION}
    assert app_client.post("/billing/checkout", json={"kind": "lifetime"},
                           headers=h).status_code == 422


def test_the_new_year_offer_lowers_the_first_three_months(app_client, issuer, stripe,
                                                          monkeypatch):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "noa")
    repo = get_container().repo
    (acct,) = repo.accounts_for_user(uid)
    acct.created_at = datetime(2027, 1, 20, 12, tzinfo=UTC)
    repo.save_account(acct)
    monkeypatch.setattr(billing, "now", lambda: datetime(2027, 2, 15, tzinfo=UTC))
    assert app_client.get("/me/plan", headers=h).json()["offer"] == {
        "amount_off_minor": 300, "months": 3, "join_by": "2027-01-31"}

    for _ in range(2):
        res = app_client.post("/billing/checkout", json={"kind": "monthly"}, headers=h)
        assert res.status_code == 200, res.text
        assert stripe.calls[-1][2]["discounts[0][coupon]"] == new_year.COUPON_ID
    made = [c for c in stripe.calls if c[0] == "POST /v1/coupons"]
    assert len(made) == 1  # the second checkout found it
    assert made[0][2] | {} == {
        "id": "new-year-2027", "name": "New Year", "amount_off": "300", "currency": "eur",
        "currency_options[chf][amount_off]": "300", "duration": "repeating",
        "duration_in_months": "3", "redeem_by": str(int(new_year.CLAIM_BY.timestamp()))}

    app_client.post("/billing/checkout", json={"kind": "months_12"}, headers=h)
    assert not any(k.startswith("discounts") for k in stripe.calls[-1][2])

    # Past the claim date: no offer, plain checkout.
    monkeypatch.setattr(billing, "now", lambda: new_year.CLAIM_BY)
    assert app_client.get("/me/plan", headers=h).json()["offer"] is None
    app_client.post("/billing/checkout", json={"kind": "monthly"}, headers=h)
    assert not any(k.startswith("discounts") for k in stripe.calls[-1][2])


def test_the_new_year_offer_is_for_people_who_joined_by_31_january(app_client, issuer,
                                                                     monkeypatch):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "lou")
    repo = get_container().repo
    (acct,) = repo.accounts_for_user(uid)
    acct.created_at = datetime(2027, 2, 1, 0, 30, tzinfo=UTC)  # 1 February in Zurich
    repo.save_account(acct)
    monkeypatch.setattr(billing, "now", lambda: datetime(2027, 2, 2, tzinfo=UTC))
    assert app_client.get("/me/plan", headers=h).json()["offer"] is None
    app_client.post("/billing/checkout", json={"kind": "monthly"}, headers=h)


def test_a_second_subscription_is_refused(app_client, issuer):
    uid, h = _member(app_client, issuer, "ben")
    assert _post(app_client, _event("evt_1", "customer.subscription.created", _subscription(
        uid, "active", clock.now() + timedelta(days=30)))).status_code == 200
    res = app_client.post("/billing/checkout", json={"kind": "monthly"}, headers=h)
    assert res.status_code == 409 and res.json()["detail"]["reason"] == "already_subscribed"


@pytest.mark.logged_errors_expected
def test_stripe_refusing_the_call_is_a_plain_message(issuer, stripe):
    env = {**_env(stripe), "STRIPE_API_KEY": "rk_test_wrong"}
    for client in signed_in_client(issuer, join=JoinMode.anyone, extra_env=env):
        _, h = _member(client, issuer, "cat")
        res = client.post("/billing/checkout", json={"kind": "monthly"}, headers=h)
        assert res.status_code == 502
        assert res.json()["detail"]["reason"] == "payments_unavailable"


def test_with_payments_off_there_is_nothing_to_buy(issuer):
    for client in signed_in_client(issuer, join=JoinMode.anyone):
        _, h = _member(client, issuer, "dan")
        assert client.post("/billing/checkout", json={"kind": "monthly"},
                           headers=h).status_code == 404
        assert client.get("/billing/config").json()["payments"] is False
        assert client.post("/billing/webhooks/stripe", content=b"{}").status_code == 404


def test_the_plan_shows_the_prices_stripe_has_and_keeps_them_an_hour(app_client, issuer, stripe):
    _, h = _member(app_client, issuer, "pia")
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["payments"] is True
    assert plan["prices"] == {"monthly": {"amount_minor": 800, "currency": "EUR"},
                              "months_3": {"amount_minor": 2100, "currency": "EUR"},
                              "months_6": {"amount_minor": 3600, "currency": "EUR"},
                              "months_12": {"amount_minor": 6000, "currency": "EUR"}}
    asked = [c for c in stripe.calls if c[0].startswith("GET /v1/prices/")]
    assert len(asked) == 4 and all(c[1] == f"Bearer {API_KEY}" for c in asked)
    app_client.get("/me/plan", headers=h)
    assert len([c for c in stripe.calls if c[0].startswith("GET /v1/prices/")]) == 4


def test_without_stripe_the_plan_still_answers_with_no_prices(issuer, stripe):
    env = {**_env(stripe), "STRIPE_API_KEY": "rk_test_wrong"}
    for client in signed_in_client(issuer, join=JoinMode.anyone, extra_env=env):
        _, h = _member(client, issuer, "quinn")
        res = client.get("/me/plan", headers=h)
        assert res.status_code == 200
        assert res.json()["payments"] is True and res.json()["prices"] == {}


def test_form_encoding_matches_stripes():
    assert form({"a": 1, "b": {"c": True, "d": [{"e": "x"}, "y"]}, "n": None}) == [
        ("a", "1"), ("b[c]", "true"), ("b[d][0][e]", "x"), ("b[d][1]", "y")]


# --- 2. signatures ------------------------------------------------------------------------


def test_only_signed_fresh_webhooks_are_accepted(app_client, issuer):
    uid, h = _member(app_client, issuer, "eve")
    event = _event("evt_2", "customer.subscription.created", _subscription(uid, "active"))
    raw = json.dumps(event).encode()
    assert _post(app_client, event, signature="").status_code == 400
    assert _post(app_client, event, signature=_sign(raw, secret="wrong")).status_code == 400
    assert _post(app_client, event, signature=_sign(raw, ts=int(time.time()) - 3600)).status_code == 400
    # The body was changed after signing.
    other = json.dumps({**event, "id": "evt_x"}).encode()
    assert app_client.post("/billing/webhooks/stripe", content=other,
                           headers={"Stripe-Signature": _sign(raw)}).status_code == 400
    assert _tier(app_client, h) == "trial"
    # During a secret rotation Stripe sends two v1 values: the right one may come second.
    good = _sign(raw)
    ts, v1 = good.split(",")
    assert _post(app_client, event, signature=f"{ts},v1=deadbeef,{v1}").status_code == 200
    assert _tier(app_client, h) == "coach"


def test_signature_check_without_a_secret_refuses_everything():
    p = StripeProvider(Settings(billing_provider="stripe", stripe_webhook_secret=""))
    assert not p.verify(_sign(b"{}"), b"{}")


# --- 3. subscription life ------------------------------------------------------------------


def test_a_subscription_from_checkout_to_unpaid_and_cancel(app_client, issuer):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "fay")
    _end_trial(uid)
    t0 = clock.now().replace(microsecond=0)
    ends = t0 + timedelta(days=30)
    assert _post(app_client, _event("evt_10", "customer.subscription.created",
                                    _subscription(uid, "active", ends), t0)).json()["applied"]
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["tier"] == "coach" and plan["subscription"]["state"] == "active"
    # Every retry failed: Free until a payment goes through.
    _post(app_client, _event("evt_11", "customer.subscription.updated",
                             _subscription(uid, "unpaid", ends), t0 + timedelta(seconds=10)))
    assert _tier(app_client, h) == "free"
    # An older "updated" arriving late changes nothing.
    _post(app_client, _event("evt_09", "customer.subscription.updated",
                             _subscription(uid, "active", ends), t0 + timedelta(seconds=5)))
    assert get_container().repo.get_subscription(uid).state is SubscriptionState.paused
    # Paid again, then cancelled: Coach until the end of the paid month.
    _post(app_client, _event("evt_12", "customer.subscription.updated",
                             _subscription(uid, "active", ends), t0 + timedelta(seconds=20)))
    assert _tier(app_client, h) == "coach"
    cancelled = _subscription(uid, "canceled", ends)
    _post(app_client, _event("evt_13", "customer.subscription.deleted", cancelled,
                             t0 + timedelta(seconds=30)))
    sub = get_container().repo.get_subscription(uid)
    assert sub.state is SubscriptionState.cancelled
    assert sub.current_period_end.replace(tzinfo=UTC) == ends
    assert _tier(app_client, h) == "coach"
    # The same delivery again: nothing new.
    assert _post(app_client, _event("evt_13", "customer.subscription.deleted", cancelled,
                                    t0 + timedelta(seconds=30))).json()["applied"] is False


def test_an_incomplete_first_payment_changes_nothing(app_client, issuer):
    uid, h = _member(app_client, issuer, "gil")
    _end_trial(uid)
    assert _post(app_client, _event("evt_14", "customer.subscription.created",
                                    _subscription(uid, "incomplete"))).json()["applied"] is False
    assert _tier(app_client, h) == "free"


def test_later_events_without_metadata_find_their_person(app_client, issuer):
    uid, h = _member(app_client, issuer, "gus")
    _post(app_client, _event("evt_20", "customer.subscription.created", _subscription(uid, "active")))
    later = _subscription(None, "past_due")
    assert _post(app_client, _event("evt_21", "customer.subscription.updated", later)).json()["applied"]
    assert app_client.get("/me/plan", headers=h).json()["subscription"]["state"] == "past_due"


def test_the_paid_month_is_read_from_the_subscription_on_older_api_versions():
    p = StripeProvider(Settings(billing_provider="stripe"))
    ends = datetime(2027, 1, 5, tzinfo=UTC)
    old = {**_subscription("u1", "active"), "items": {"data": []},
           "current_period_end": int(ends.timestamp())}
    update = p.parse(_event("evt_22", "customer.subscription.updated", old))
    assert update is not None and update.current_period_end == ends


# --- 4. fixed offers -----------------------------------------------------------------------


def test_a_paid_offer_gives_its_months_and_a_second_one_follows(app_client, issuer):
    from app.billing import add_months

    uid, h = _member(app_client, issuer, "hal")
    # A subscription's checkout is not an offer (its subscription events count instead).
    sub_checkout = {**_offer_checkout(uid, "monthly", "pi_s"), "mode": "subscription",
                    "payment_intent": None, "subscription": "sub_1"}
    assert _post(app_client, _event("evt_30", "checkout.session.completed",
                                    sub_checkout)).json()["applied"] is False
    # Not paid yet (a slower payment method): nothing until it succeeds.
    waiting = _offer_checkout(uid, "months_3", "pi_3", paid="unpaid")
    assert _post(app_client, _event("evt_31", "checkout.session.completed",
                                    waiting)).json()["applied"] is False
    now = clock.now()
    assert _post(app_client, _event("evt_32", "checkout.session.async_payment_succeeded",
                                    _offer_checkout(uid, "months_3", "pi_3"))).json()["applied"]
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["tier"] == "coach"
    assert plan["pass_ends_on"] == add_months(now, 3).date().isoformat()
    # A year bought on top starts when the three months end.
    assert _post(app_client, _event("evt_33", "checkout.session.completed",
                                    _offer_checkout(uid, "months_12", "pi_12"))).json()["applied"]
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["pass_ends_on"] == add_months(add_months(now, 3), 12).date().isoformat()


def test_a_checkout_without_our_metadata_gives_nothing(app_client, issuer):
    """A payment link made by hand in the Dashboard names nobody."""
    uid, h = _member(app_client, issuer, "ivy")
    _end_trial(uid)
    bare = {**_offer_checkout(uid, "months_12", "pi_x"), "metadata": {}}
    assert _post(app_client, _event("evt_40", "checkout.session.completed",
                                    bare)).json()["applied"] is False
    odd = {**_offer_checkout(uid, "months_12", "pi_y"),
           "metadata": {"user_id": uid, "kind": "lifetime"}}
    assert _post(app_client, _event("evt_41", "checkout.session.completed",
                                    odd)).json()["applied"] is False
    assert _tier(app_client, h) == "free"


# --- 5. refunds ----------------------------------------------------------------------------


def test_a_refunded_offer_ends_now_and_the_next_one_moves_up(app_client, issuer):
    from app.billing import add_months
    from app.container import get_container

    uid, h = _member(app_client, issuer, "jay")
    _end_trial(uid)
    now = clock.now()
    _post(app_client, _event("evt_50", "checkout.session.completed",
                             _offer_checkout(uid, "months_3", "pi_a")))
    _post(app_client, _event("evt_51", "checkout.session.completed",
                             _offer_checkout(uid, "months_6", "pi_b")))
    # A partial refund is a goodwill gesture: nothing changes.
    assert _post(app_client, _event("evt_52", "charge.refunded", _charge(
        "pi_a", None, refunded=False, amount_refunded=200))).json()["applied"] is False
    assert app_client.get("/me/plan", headers=h).json()["pass_ends_on"] == \
        add_months(add_months(now, 3), 6).date().isoformat()
    # The whole of the 3 months back: they end now, the 6 months start now.
    assert _post(app_client, _event("evt_53", "charge.refunded",
                                    _charge("pi_a", None, refunded=True))).json()["applied"]
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["tier"] == "coach"
    # The 6 months move up by the time the 3 months no longer cover (in days, so the
    # end can differ from 6 calendar months from now by a day or two).
    ends = datetime.fromisoformat(plan["pass_ends_on"]).date()
    assert abs((ends - add_months(now, 6).date()).days) <= 3
    # Then the 6 months back too: Free.
    assert _post(app_client, _event("evt_54", "charge.refunded",
                                    _charge("pi_b", None, refunded=True))).json()["applied"]
    assert _tier(app_client, h) == "free"
    assert get_container().repo.get_subscription(uid) is None


def test_a_refunded_monthly_payment_ends_coach_and_cancels_at_stripe(app_client, issuer, stripe):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "kay")
    _end_trial(uid)
    _post(app_client, _event("evt_60", "customer.subscription.created", _subscription(
        uid, "active", clock.now() + timedelta(days=30))))
    assert _tier(app_client, h) == "coach"
    res = _post(app_client, _event("evt_61", "charge.refunded",
                                   _charge("pi_inv", "cus_1", refunded=True)))
    assert res.json()["applied"]
    assert ("DELETE /v1/subscriptions/sub_1", f"Bearer {API_KEY}", {}) in stripe.calls
    sub = get_container().repo.get_subscription(uid)
    assert sub.state is SubscriptionState.cancelled
    assert _tier(app_client, h) == "free"
    # Stripe's own news of the cancel arrives after: still Free.
    _post(app_client, _event("evt_62", "customer.subscription.deleted",
                             _subscription(uid, "canceled", clock.now() + timedelta(days=30)),
                             clock.now() - timedelta(seconds=5)))
    assert _tier(app_client, h) == "free"


def test_a_refund_stripe_cannot_cancel_yet_is_retried(app_client, issuer, stripe):
    from app.container import get_container

    uid, _ = _member(app_client, issuer, "lou")
    _post(app_client, _event("evt_70", "customer.subscription.created",
                             _subscription(uid, "active", clock.now() + timedelta(days=30))))
    stripe.fail = True
    event = _event("evt_71", "charge.refunded", _charge("pi_inv", "cus_1", refunded=True))
    assert _post(app_client, event).status_code == 502
    assert get_container().repo.get_subscription(uid).state is SubscriptionState.active
    stripe.fail = False
    assert _post(app_client, event).json()["applied"]
    assert get_container().repo.get_subscription(uid).state is SubscriptionState.cancelled


def test_a_refund_naming_nobody_we_know_changes_nothing(app_client):
    assert _post(app_client, _event("evt_80", "charge.refunded",
                                    _charge("pi_zz", "cus_zz", refunded=True))).json() == {
        "ok": True, "applied": False}


# --- 6. manage and delete -----------------------------------------------------------------


def test_the_manage_link_comes_from_stripes_customer_portal(app_client, issuer, stripe):
    uid, h = _member(app_client, issuer, "ida")
    assert app_client.get("/me/plan", headers=h).json()["can_manage"] is False
    assert app_client.get("/billing/manage", headers=h).status_code == 404
    _post(app_client, _event("evt_90", "customer.subscription.created", _subscription(uid, "active")))
    assert app_client.get("/me/plan", headers=h).json()["can_manage"] is True
    res = app_client.get("/billing/manage", headers=h)
    assert res.json()["url"] == "https://billing.stripe.com/p/session/test_1"
    assert stripe.calls[-1][0] == "POST /v1/billing_portal/sessions"
    assert stripe.calls[-1][2] == {"customer": "cus_1", "return_url": f"{PUBLIC}/settings",
                                   "locale": "en"}


def test_a_test_purchase_is_not_manageable_once_the_sandbox_is_gone(app_client, issuer, stripe):
    """An admin's test payment, kept after the sandbox keys left the server: there is no
    page to open, so the app offers none, and the refusal is a sentence, not a code."""
    from app.container import get_container
    from app.models import Subscription

    uid, h = _member(app_client, issuer, "ivy")
    _make_admin(uid)
    get_container().repo.save_subscription(Subscription(
        user_id=uid, provider="stripe_test", customer_id="cus_t", subscription_id="sub_t",
        current_period_end=clock.now() + timedelta(days=20)))
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["test_purchase"] is True and plan["can_manage"] is False
    res = app_client.get("/billing/manage", headers=h)
    assert res.status_code == 404 and res.json()["detail"]["reason"] == "no_subscription"
    assert res.json()["detail"]["message"] == "There's no subscription to manage here."
    assert not any(c[0] == "POST /v1/billing_portal/sessions" for c in stripe.calls)


def test_deleting_the_account_cancels_at_stripe_first(app_client, issuer, stripe):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "jon")
    _post(app_client, _event("evt_91", "customer.subscription.created", _subscription(uid, "active")))
    assert app_client.delete("/me", headers=h).status_code == 200
    assert ("DELETE /v1/subscriptions/sub_1", f"Bearer {API_KEY}", {}) in stripe.calls
    assert get_container().repo.get_subscription(uid) is None


def test_an_account_is_not_deleted_while_stripe_cannot_cancel(app_client, issuer, stripe):
    """Stripe down: the membership can't be cancelled, so the account stays (nobody is
    charged for an account that is gone) and the person is told to try again."""
    from app.container import get_container

    uid, h = _member(app_client, issuer, "kim")
    _post(app_client, _event("evt_92", "customer.subscription.created", _subscription(uid, "active")))
    stripe.fail = True
    res = app_client.delete("/me", headers=h)
    assert res.status_code == 502 and res.json()["detail"]["reason"] == "payments_unavailable"
    assert "try again" in res.json()["detail"]["message"]
    assert get_container().repo.get_subscription(uid) is not None
    assert app_client.get("/auth/me", headers=h).status_code == 200  # still their account
    stripe.fail = False
    assert app_client.delete("/me", headers=h).status_code == 200


# --- 7. public config -----------------------------------------------------------------------


def test_the_public_config_holds_no_secret(app_client):
    cfg = app_client.get("/billing/config").json()
    assert cfg == {"payments": True, "provider": "stripe",
                   "store_keys": {"ios": "", "android": ""}}
    assert API_KEY not in json.dumps(cfg) and SECRET not in json.dumps(cfg)


# --- 8. test payments for admins ------------------------------------------------------------


def _test_env(stripe: StripeApi) -> dict[str, str]:
    return {**_env(stripe), "STRIPE_TEST_API_KEY": TEST_KEY,
            "STRIPE_TEST_WEBHOOK_SECRET": TEST_SECRET}


def _make_admin(uid: str) -> None:
    from app.container import get_container
    from app.models import Role, UserRole

    get_container().repo.save_role(UserRole(user_id=uid, role=Role.admin))


def test_an_admin_can_pay_through_the_sandbox_and_nobody_else_can(issuer, stripe):
    for client in signed_in_client(issuer, join=JoinMode.anyone, extra_env=_test_env(stripe)):
        uid, h = _member(client, issuer, "ada")
        _, oh = _member(client, issuer, "bea")
        _make_admin(uid)
        assert client.get("/me/plan", headers=h).json()["test_payments"] is True
        assert client.get("/me/plan", headers=oh).json()["test_payments"] is False
        res = client.post("/billing/checkout", json={"kind": "months_3", "test": True}, headers=h)
        assert res.status_code == 200, res.text
        lookup, made = stripe.calls[-2], stripe.calls[-1]
        assert lookup[0] == "GET /v1/prices" and lookup[1] == f"Bearer {TEST_KEY}"
        assert lookup[2]["lookup_keys[0]"] == "alpeak_pass_3_months"
        assert made[0] == "POST /v1/checkout/sessions" and made[1] == f"Bearer {TEST_KEY}"
        assert made[2]["line_items[0][price]"] == "price_t_3"
        assert made[2]["managed_payments[enabled]"] == "true"
        # A member asking for a test payment is refused; their checkout is live.
        assert client.post("/billing/checkout", json={"kind": "monthly", "test": True},
                           headers=oh).status_code == 403
        client.post("/billing/checkout", json={"kind": "monthly"}, headers=oh)
        assert stripe.calls[-1][1] == f"Bearer {API_KEY}"


def test_without_a_sandbox_there_are_no_test_payments(app_client, issuer):
    uid, h = _member(app_client, issuer, "cy")
    _make_admin(uid)
    assert app_client.get("/me/plan", headers=h).json()["test_payments"] is False
    assert app_client.post("/billing/checkout", json={"kind": "monthly", "test": True},
                           headers=h).status_code == 403


def _post_with(client: TestClient, event: dict, secret: str):
    raw = json.dumps(event).encode()
    return client.post("/billing/webhooks/stripe", content=raw, headers={
        "Content-Type": "application/json", "Stripe-Signature": _sign(raw, secret=secret)})


def test_sandbox_events_are_test_purchases_and_modes_never_mix(issuer, stripe):
    from app.container import get_container

    for client in signed_in_client(issuer, join=JoinMode.anyone, extra_env=_test_env(stripe)):
        uid, h = _member(client, issuer, "dee")
        _make_admin(uid)
        _end_trial(uid)
        ends = clock.now() + timedelta(days=30)
        sandbox = {**_event("evt_t1", "customer.subscription.created",
                            _subscription(uid, "active", ends)), "livemode": False}
        # A sandbox event signed with the live secret, or a live one with the test
        # secret: nothing.
        assert _post_with(client, sandbox, SECRET).json()["applied"] is False
        live = {**sandbox, "id": "evt_t0", "livemode": True}
        assert _post_with(client, live, TEST_SECRET).json()["applied"] is False
        assert _tier(client, h) == "free"
        # Signed by the sandbox: stored as a test purchase.
        assert _post_with(client, sandbox, TEST_SECRET).json()["applied"]
        repo = get_container().repo
        assert repo.get_subscription(uid).provider == "stripe_test"
        plan = client.get("/me/plan", headers=h).json()
        assert plan["tier"] == "coach" and plan["test_purchase"] is True
        assert plan["can_manage"] is True
        # Managing and deleting go through the sandbox.
        assert client.get("/billing/manage", headers=h).status_code == 200
        assert stripe.calls[-1][:2] == ("POST /v1/billing_portal/sessions", f"Bearer {TEST_KEY}")
        # A sandbox refund ends it and cancels in the sandbox.
        refund = {**_event("evt_t2", "charge.refunded", _charge("pi_t", "cus_1", refunded=True)),
                  "livemode": False}
        assert _post_with(client, refund, TEST_SECRET).json()["applied"]
        assert ("DELETE /v1/subscriptions/sub_1", f"Bearer {TEST_KEY}", {}) in stripe.calls
        assert _tier(client, h) == "free"


def test_a_sandbox_purchase_stored_before_test_payments_becomes_a_test_purchase(issuer, stripe):
    from app.container import get_container

    for client in signed_in_client(issuer, join=JoinMode.anyone, extra_env=_test_env(stripe)):
        uid, _ = _member(client, issuer, "eve")
        _make_admin(uid)
        _end_trial(uid)
        ends = clock.now() + timedelta(days=30)
        # Bought while the server ran on sandbox keys: stored as a live one.
        _post(client, _event("evt_s0", "customer.subscription.created",
                             _subscription(uid, "active", ends)))
        repo = get_container().repo
        assert repo.get_subscription(uid).provider == "stripe"
        # The sandbox now tells us it was cancelled: same id, so the same subscription,
        # cancelled and marked as a test purchase.
        cancelled = {**_event("evt_s1", "customer.subscription.updated",
                              _subscription(uid, "canceled", ends)), "livemode": False}
        assert _post_with(client, cancelled, TEST_SECRET).json()["applied"]
        sub = repo.get_subscription(uid)
        assert sub.provider == "stripe_test" and sub.state.value == "cancelled"


def test_a_sandbox_purchase_counts_for_admins_only(issuer, stripe):
    """The sandbox's keys are not guarded like the live ones: whoever holds them can make
    Stripe sign a paid checkout for any account. It gives Coach to nobody but an admin."""
    for client in signed_in_client(issuer, join=JoinMode.anyone, extra_env=_test_env(stripe)):
        uid, h = _member(client, issuer, "eve")
        _end_trial(uid)
        ends = clock.now() + timedelta(days=30)
        sub = {**_event("evt_n1", "customer.subscription.created",
                        _subscription(uid, "active", ends)), "livemode": False}
        offer = {**_event("evt_n2", "checkout.session.completed",
                          _offer_checkout(uid, "months_12", pi="pi_n")), "livemode": False}
        for event in (sub, offer):
            res = _post_with(client, event, TEST_SECRET)
            assert res.status_code == 200 and res.json()["applied"] is False
        assert _tier(client, h) == "free"
        # The same events from the live account count as always.
        assert _post_with(client, {**offer, "livemode": True}, SECRET).json()["applied"]
        assert _tier(client, h) == "coach"
