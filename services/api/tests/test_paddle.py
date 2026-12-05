"""Paddle as the payment provider (app/billing/paddle.py, app/routers/billing.py).

No mocks: the real app with account sign-in against a local OIDC issuer, and a local
stand-in for Paddle's API served over real HTTP (`PaddleApi`) that answers the calls we
make the way Paddle's API reference describes. Webhooks are signed exactly as Paddle signs
them (HMAC-SHA256 of "ts:raw body" with the endpoint secret).

Pinned:
1. starting a purchase creates a Paddle transaction carrying our user id (set by the server)
   and answers our pay page's address; a second subscription is refused; payments off = 404;
2. only correctly signed, fresh webhooks change anything; a rotated secret's second h1 is
   accepted;
3. a checkout's events make the person Coach, a pause drops them to Free, a cancel keeps
   the paid month; events arriving out of order or twice change nothing;
4. a paid 3, 6 or 12-month offer gives that many calendar months, and a second one starts
   when the first ends; a subscription's own payments don't count as an offer;
5. the manage link comes from Paddle's customer page; deleting the account cancels at
   Paddle first;
6. the pay page's config is public and holds only the client-side token.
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

import pytest
from fastapi.testclient import TestClient

from app.billing.paddle import PaddleProvider
from app.config import Settings
from app.models import JoinMode, SubscriptionState
from tests.test_auth_oidc import Issuer, signed_in_client

SECRET = "pdl_ntfset_test_secret"
API_KEY = "pdl_sdbx_apikey_test"


class PaddleApi:
    """The few Paddle API calls we make, over real HTTP."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.fail = False  # answer every call with a 500
        api = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                api.calls.append((self.path, self.headers.get("Authorization", ""), body))
                if api.fail:
                    return self._send(500, {"error": {"code": "internal_error"}})
                if self.headers.get("Authorization") != f"Bearer {API_KEY}":
                    return self._send(403, {"error": {"code": "forbidden"}})
                if self.path == "/transactions":
                    return self._send(201, {"data": {"id": "txn_01test", "status": "draft"}})
                if self.path.startswith("/customers/") and self.path.endswith("/portal-sessions"):
                    return self._send(201, {"data": {"id": "cpls_1", "urls": {"general": {
                        "overview": "https://sandbox-customer-portal.paddle.com/cpl_1?token=t"}}}})
                if self.path.startswith("/subscriptions/") and self.path.endswith("/cancel"):
                    return self._send(200, {"data": {"id": "sub_1", "status": "canceled"}})
                return self._send(404, {"error": {"code": "not_found"}})

            def do_GET(self):
                api.calls.append((self.path, self.headers.get("Authorization", ""), {}))
                if api.fail:
                    return self._send(500, {"error": {"code": "internal_error"}})
                if self.headers.get("Authorization") != f"Bearer {API_KEY}":
                    return self._send(403, {"error": {"code": "forbidden"}})
                amounts = {"/prices/pri_monthly": "800", "/prices/pri_3": "2100",
                           "/prices/pri_6": "3600", "/prices/pri_12": "6000"}
                if self.path in amounts:
                    return self._send(200, {"data": {"id": self.path.rsplit("/", 1)[1],
                        "unit_price": {"amount": amounts[self.path], "currency_code": "CHF"}}})
                return self._send(404, {"error": {"code": "not_found"}})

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
    h1 = hmac.new(secret.encode(), f"{ts}:".encode() + raw, hashlib.sha256).hexdigest()
    return f"ts={ts};h1={h1}"


def _event(event_id: str, event_type: str, data: dict, occurred: datetime | None = None) -> dict:
    return {"event_id": event_id, "event_type": event_type, "notification_id": "ntf_" + event_id,
            "occurred_at": (occurred or datetime.now(UTC)).isoformat(), "data": data}


def _custom(uid: str, kind: str) -> dict:
    """The custom data our checkout puts on a purchase (with the server's proof)."""
    from app.billing.paddle import PaddleProvider
    from app.container import get_container

    return {"user_id": uid, "kind": kind,
            "proof": PaddleProvider(get_container().settings).proof(uid, kind)}


def _subscription(uid: str, status: str, ends: datetime | None = None) -> dict:
    period = None if ends is None else {
        "starts_at": (ends - timedelta(days=30)).isoformat(), "ends_at": ends.isoformat()}
    return {"id": "sub_1", "status": status, "customer_id": "ctm_1",
            "custom_data": _custom(uid, "monthly"), "current_billing_period": period}


@pytest.fixture
def paddle() -> Iterator[PaddleApi]:
    api = PaddleApi()
    yield api
    api.close()


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


def _env(paddle: PaddleApi) -> dict[str, str]:
    return {
        "BILLING_PROVIDER": "paddle", "PADDLE_ENVIRONMENT": "sandbox", "PADDLE_API_KEY": API_KEY,
        "PADDLE_WEBHOOK_SECRET": SECRET, "PADDLE_CLIENT_TOKEN": "test_client_token",
        "PADDLE_PRICE_MONTHLY": "pri_monthly", "PADDLE_PRICE_3_MONTHS": "pri_3",
        "PADDLE_PRICE_6_MONTHS": "pri_6", "PADDLE_PRICE_12_MONTHS": "pri_12",
        "PADDLE_API_URL": paddle.url,
    }


@pytest.fixture
def app_client(issuer, paddle) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token, join=JoinMode.anyone,
                                extra_env=_env(paddle))


def _member(client: TestClient, issuer: Issuer, sub: str) -> tuple[str, dict[str, str]]:
    from app.container import get_container

    h = {"Authorization": f"Bearer {issuer.token(sub)}"}
    client.get("/auth/me", headers=h)
    version = client.get("/me/consent", headers=h).json()["version"]
    client.post("/me/consent", json={"version": version, "adult": True}, headers=h)
    (acct,) = [a for a in get_container().repo.list_accounts() if a.subject.endswith(f"|{sub}")]
    return acct.user_id, h


def _post(client: TestClient, event: dict, signature: str | None = None):
    raw = json.dumps(event).encode()
    headers = {"Content-Type": "application/json"}
    headers["Paddle-Signature"] = signature if signature is not None else _sign(raw)
    return client.post("/billing/webhooks/paddle", content=raw, headers=headers)


def _tier(client: TestClient, h: dict[str, str]) -> str:
    return client.get("/me/plan", headers=h).json()["tier"]


# --- 1. starting a purchase ---------------------------------------------------------------


def test_starting_a_purchase_creates_a_paddle_transaction_for_this_person(app_client, issuer, paddle):
    uid, h = _member(app_client, issuer, "amy")
    res = app_client.post("/billing/checkout", json={"kind": "monthly"}, headers=h)
    assert res.status_code == 200, res.text
    assert res.json() == {"pay_url": "/pay?_ptxn=txn_01test"}
    path, auth, body = paddle.calls[-1]
    assert path == "/transactions" and auth == f"Bearer {API_KEY}"
    assert body == {"items": [{"price_id": "pri_monthly", "quantity": 1}],
                    "custom_data": _custom(uid, "monthly")}
    for kind, price in (("months_3", "pri_3"), ("months_6", "pri_6"), ("months_12", "pri_12")):
        app_client.post("/billing/checkout", json={"kind": kind}, headers=h)
        assert paddle.calls[-1][2]["items"][0]["price_id"] == price
        assert paddle.calls[-1][2]["custom_data"] == _custom(uid, kind)
    assert app_client.post("/billing/checkout", json={"kind": "pass"}, headers=h).status_code == 422
    assert app_client.post("/billing/checkout", json={"kind": "lifetime"},
                           headers=h).status_code == 422


def test_a_second_subscription_is_refused(app_client, issuer):
    uid, h = _member(app_client, issuer, "ben")
    assert _post(app_client, _event("evt_1", "subscription.created", _subscription(
        uid, "active", datetime.now(UTC) + timedelta(days=30)))).status_code == 200
    res = app_client.post("/billing/checkout", json={"kind": "monthly"}, headers=h)
    assert res.status_code == 409 and res.json()["detail"]["reason"] == "already_subscribed"


@pytest.mark.logged_errors_expected
def test_paddle_refusing_the_call_is_a_plain_message(issuer, paddle):
    env = {**_env(paddle), "PADDLE_API_KEY": "pdl_sdbx_apikey_wrong"}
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
        assert client.post("/billing/webhooks/paddle", content=b"{}").status_code == 404


def test_the_plan_shows_the_prices_paddle_has_and_keeps_them_an_hour(app_client, issuer, paddle):
    _, h = _member(app_client, issuer, "pia")
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["payments"] is True
    assert plan["prices"] == {"monthly": {"amount_minor": 800, "currency": "CHF"},
                              "months_3": {"amount_minor": 2100, "currency": "CHF"},
                              "months_6": {"amount_minor": 3600, "currency": "CHF"},
                              "months_12": {"amount_minor": 6000, "currency": "CHF"}}
    asked = [c for c in paddle.calls if c[0].startswith("/prices/")]
    assert len(asked) == 4 and all(c[1] == f"Bearer {API_KEY}" for c in asked)
    app_client.get("/me/plan", headers=h)
    assert len([c for c in paddle.calls if c[0].startswith("/prices/")]) == 4


def test_without_paddle_the_plan_still_answers_with_no_prices(issuer, paddle):
    env = {**_env(paddle), "PADDLE_API_KEY": "pdl_sdbx_apikey_wrong"}
    for client in signed_in_client(issuer, join=JoinMode.anyone, extra_env=env):
        _, h = _member(client, issuer, "quinn")
        res = client.get("/me/plan", headers=h)
        assert res.status_code == 200
        assert res.json()["payments"] is True and res.json()["prices"] == {}


# --- 2. signatures ------------------------------------------------------------------------


def test_only_signed_fresh_webhooks_are_accepted(app_client, issuer):
    uid, h = _member(app_client, issuer, "eve")
    event = _event("evt_2", "subscription.created", _subscription(uid, "active"))
    raw = json.dumps(event).encode()
    assert _post(app_client, event, signature="").status_code == 400
    assert _post(app_client, event, signature=_sign(raw, secret="wrong")).status_code == 400
    assert _post(app_client, event, signature=_sign(raw, ts=int(time.time()) - 3600)).status_code == 400
    # The body was changed after signing.
    other = json.dumps({**event, "event_id": "evt_x"}).encode()
    assert app_client.post("/billing/webhooks/paddle", content=other,
                           headers={"Paddle-Signature": _sign(raw)}).status_code == 400
    assert _tier(app_client, h) == "trial"
    # During a secret rotation Paddle sends two h1 values: the right one may come second.
    good = _sign(raw)
    ts, h1 = good.split(";")
    assert _post(app_client, event, signature=f"{ts};h1=deadbeef;{h1}").status_code == 200
    assert _tier(app_client, h) == "coach"


def test_signature_check_without_a_secret_refuses_everything():
    p = PaddleProvider(Settings(billing_provider="paddle", paddle_webhook_secret=""))
    assert not p.verify(_sign(b"{}"), b"{}")


# --- 3. subscription life ------------------------------------------------------------------


def test_a_subscription_from_checkout_to_pause_and_cancel(app_client, issuer):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "fay")
    repo = get_container().repo
    m = repo.get_membership(uid)
    m.trial_ends_at = datetime.now(UTC) - timedelta(days=1)  # the trial is over
    repo.save_membership(m)
    t0 = datetime.now(UTC)
    ends = t0 + timedelta(days=30)
    assert _post(app_client, _event("evt_10", "subscription.created",
                                    _subscription(uid, "active", ends), t0)).json()["applied"]
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["tier"] == "coach" and plan["subscription"]["state"] == "active"

    # Paused (a month without use): Free.
    paused = {**_subscription(uid, "paused"), "current_billing_period": None}
    _post(app_client, _event("evt_11", "subscription.paused", paused, t0 + timedelta(seconds=10)))
    assert _tier(app_client, h) == "free"
    # An older "updated" arriving late changes nothing.
    _post(app_client, _event("evt_09", "subscription.updated",
                             _subscription(uid, "active", ends), t0 + timedelta(seconds=5)))
    assert get_container().repo.get_subscription(uid).state is SubscriptionState.paused
    # Resumed, then cancelled: Coach until the end of the paid month.
    _post(app_client, _event("evt_12", "subscription.resumed",
                             _subscription(uid, "active", ends), t0 + timedelta(seconds=20)))
    assert _tier(app_client, h) == "coach"
    cancelled = {**_subscription(uid, "canceled"), "current_billing_period": None}
    _post(app_client, _event("evt_13", "subscription.canceled", cancelled, t0 + timedelta(seconds=30)))
    sub = get_container().repo.get_subscription(uid)
    assert sub.state is SubscriptionState.cancelled and sub.current_period_end == ends
    assert _tier(app_client, h) == "coach"
    # The same delivery again: nothing new.
    assert _post(app_client, _event("evt_13", "subscription.canceled", cancelled,
                                    t0 + timedelta(seconds=30))).json()["applied"] is False


def test_later_events_without_custom_data_find_their_person(app_client, issuer):
    uid, h = _member(app_client, issuer, "gus")
    _post(app_client, _event("evt_20", "subscription.created", _subscription(uid, "active")))
    later = {**_subscription(uid, "past_due"), "custom_data": None}
    assert _post(app_client, _event("evt_21", "subscription.past_due", later)).json()["applied"]
    assert app_client.get("/me/plan", headers=h).json()["subscription"]["state"] == "past_due"


# --- 4. passes -----------------------------------------------------------------------------


def test_a_paid_offer_gives_its_months_and_a_second_one_follows(app_client, issuer):
    from app.billing import add_months

    uid, h = _member(app_client, issuer, "hal")
    # A subscription's own payment is not a pass.
    renewal = {"id": "txn_r", "status": "completed", "subscription_id": "sub_1",
               "customer_id": "ctm_1", "custom_data": _custom(uid, "monthly")}
    assert _post(app_client, _event("evt_30", "transaction.completed", renewal)).json()["applied"] is False
    bought = {"id": "txn_p", "status": "completed", "subscription_id": None,
              "customer_id": "ctm_1", "custom_data": _custom(uid, "months_3"),
              "items": [{"price": {"id": "pri_3"}, "quantity": 1}]}
    now = datetime.now(UTC)
    assert _post(app_client, _event("evt_31", "transaction.completed", bought)).json()["applied"]
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["tier"] == "coach"
    assert plan["pass_ends_on"] == add_months(now, 3).date().isoformat()
    # A year bought on top starts when the three months end.
    year = {**bought, "id": "txn_y", "custom_data": _custom(uid, "months_12"),
            "items": [{"price": {"id": "pri_12"}, "quantity": 1}]}
    assert _post(app_client, _event("evt_32", "transaction.completed", year)).json()["applied"]
    plan = app_client.get("/me/plan", headers=h).json()
    assert plan["pass_ends_on"] == add_months(add_months(now, 3), 12).date().isoformat()


def test_months_are_calendar_months():
    from app.billing import add_months

    assert add_months(datetime(2026, 1, 31, tzinfo=UTC), 1) == datetime(2026, 2, 28, tzinfo=UTC)
    assert add_months(datetime(2026, 11, 15, tzinfo=UTC), 3) == datetime(2027, 2, 15, tzinfo=UTC)
    assert add_months(datetime(2026, 12, 5, tzinfo=UTC), 12) == datetime(2027, 12, 5, tzinfo=UTC)


def test_a_checkout_someone_opened_themselves_gives_nothing(app_client, issuer):
    """The client-side token is public: anyone can open a checkout with it and write any
    custom data. Only data carrying the server's proof names a person, and an offer needs
    its own price among what was paid."""
    from app.container import get_container

    uid, h = _member(app_client, issuer, "ivy")
    other, oh = _member(app_client, issuer, "jon")
    repo = get_container().repo
    for person in (uid, other):
        m = repo.get_membership(person)
        m.trial_ends_at = datetime.now(UTC) - timedelta(days=1)  # the trial is over
        repo.save_membership(m)
    # A pass named in hand-written custom data: no proof, no pass.
    forged = {"id": "txn_f", "status": "completed", "subscription_id": None, "customer_id": "ctm_9",
              "custom_data": {"user_id": uid, "kind": "months_12"},
              "items": [{"price": {"id": "pri_12"}, "quantity": 1}]}
    assert _post(app_client, _event("evt_40", "transaction.completed", forged)).json()["applied"] is False
    # Our own custom data copied onto a purchase of something else: not a pass either.
    cheaper = {**forged, "id": "txn_c", "custom_data": _custom(uid, "months_12"),
               "items": [{"price": {"id": "pri_3"}, "quantity": 1}]}
    assert _post(app_client, _event("evt_41", "transaction.completed", cheaper)).json()["applied"] is False
    # A proof made for one person doesn't name another.
    borrowed = {**forged, "id": "txn_b",
                "custom_data": {**_custom(uid, "months_12"), "user_id": other}}
    assert _post(app_client, _event("evt_42", "transaction.completed", borrowed)).json()["applied"] is False
    assert _tier(app_client, h) == "free" and _tier(app_client, oh) == "free"

    # Someone's real subscription is not replaced by one a stranger attached to their id.
    ends = datetime.now(UTC) + timedelta(days=30)
    _post(app_client, _event("evt_43", "subscription.created", _subscription(uid, "active", ends)))
    strangers = {"id": "sub_x", "status": "canceled", "customer_id": "ctm_9",
                 "custom_data": {"user_id": uid, "kind": "monthly"}, "current_billing_period": None}
    assert _post(app_client, _event("evt_44", "subscription.canceled", strangers)).json()["applied"] is False
    sub = repo.get_subscription(uid)
    assert sub.subscription_id == "sub_1" and sub.state is SubscriptionState.active


# --- 5. manage and delete -----------------------------------------------------------------


def test_the_manage_link_comes_from_paddle(app_client, issuer, paddle):
    uid, h = _member(app_client, issuer, "ida")
    assert app_client.get("/billing/manage", headers=h).status_code == 404
    _post(app_client, _event("evt_40", "subscription.created", _subscription(uid, "active")))
    res = app_client.get("/billing/manage", headers=h)
    assert res.json()["url"].startswith("https://sandbox-customer-portal.paddle.com/")
    assert paddle.calls[-1][0] == "/customers/ctm_1/portal-sessions"
    assert paddle.calls[-1][2] == {"subscription_ids": ["sub_1"]}


def test_deleting_the_account_cancels_at_paddle_first(app_client, issuer, paddle):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "jon")
    _post(app_client, _event("evt_50", "subscription.created", _subscription(uid, "active")))
    assert app_client.delete("/me", headers=h).status_code == 200
    assert ("/subscriptions/sub_1/cancel", f"Bearer {API_KEY}",
            {"effective_from": "immediately"}) in paddle.calls
    assert get_container().repo.get_subscription(uid) is None


def test_an_account_is_not_deleted_while_paddle_cannot_cancel(app_client, issuer, paddle):
    """Paddle down: the membership can't be cancelled, so the account stays (nobody is
    charged for an account that is gone) and the person is told to try again."""
    from app.container import get_container

    uid, h = _member(app_client, issuer, "kim")
    _post(app_client, _event("evt_51", "subscription.created", _subscription(uid, "active")))
    paddle.fail = True
    res = app_client.delete("/me", headers=h)
    assert res.status_code == 502 and res.json()["detail"]["reason"] == "payments_unavailable"
    assert "try again" in res.json()["detail"]["message"]
    assert get_container().repo.get_subscription(uid) is not None
    assert app_client.get("/auth/me", headers=h).status_code == 200  # still their account
    paddle.fail = False
    assert app_client.delete("/me", headers=h).status_code == 200


# --- 6. the pay page's config -----------------------------------------------------------


def test_the_pay_page_config_is_public_and_holds_no_secret(app_client):
    cfg = app_client.get("/billing/config").json()
    assert cfg == {"payments": True, "provider": "paddle", "environment": "sandbox",
                   "client_token": "test_client_token",
                   "store_keys": {"ios": "", "android": ""}}
    assert API_KEY not in json.dumps(cfg) and SECRET not in json.dumps(cfg)


def test_an_unknown_paddle_environment_is_refused():
    with pytest.raises(ValueError):
        PaddleProvider(Settings(billing_provider="paddle", paddle_environment="production"))


# --- 7. refunds (refund policy: 14 days after any payment) -------------------------------


def _adjustment(status: str, *, sub: str | None, txn: str, action: str = "refund",
                kind: str = "full") -> dict:
    return {"id": "adj_1", "action": action, "type": kind, "status": status,
            "transaction_id": txn, "subscription_id": sub, "customer_id": "ctm_1"}


def test_a_refunded_offer_ends_once_paddle_approves_it(app_client, issuer):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "liv")
    repo = get_container().repo
    m = repo.get_membership(uid)
    m.trial_ends_at = datetime.now(UTC) - timedelta(days=1)
    repo.save_membership(m)
    bought = {"id": "txn_p", "status": "completed", "subscription_id": None,
              "customer_id": "ctm_1", "custom_data": _custom(uid, "months_6"),
              "items": [{"price": {"id": "pri_6"}, "quantity": 1}]}
    assert _post(app_client, _event("evt_60", "transaction.completed", bought)).json()["applied"]
    assert _tier(app_client, h) == "coach"
    # Asked for, not yet approved; then only part of it: Coach stays.
    assert not _post(app_client, _event("evt_61", "adjustment.created",
                                        _adjustment("pending_approval", sub=None, txn="txn_p"))).json()["applied"]
    assert not _post(app_client, _event("evt_62", "adjustment.created",
                                        _adjustment("approved", sub=None, txn="txn_p", kind="partial"))).json()["applied"]
    assert _tier(app_client, h) == "coach"
    # Approved in full: the six months end now, though the refund names only the purchase.
    assert _post(app_client, _event("evt_63", "adjustment.updated",
                                    _adjustment("approved", sub=None, txn="txn_p"))).json()["applied"]
    assert _tier(app_client, h) == "free"


def test_a_refunded_monthly_payment_ends_coach_and_cancels_at_paddle(app_client, issuer, paddle):
    from app.container import get_container

    uid, h = _member(app_client, issuer, "max")
    repo = get_container().repo
    m = repo.get_membership(uid)
    m.trial_ends_at = datetime.now(UTC) - timedelta(days=1)
    repo.save_membership(m)
    t0 = datetime.now(UTC) - timedelta(minutes=5)
    _post(app_client, _event("evt_70", "subscription.created",
                             _subscription(uid, "active", t0 + timedelta(days=30)), t0))
    assert _tier(app_client, h) == "coach"
    # Paddle down: nothing is stored, Paddle sends the event again later.
    paddle.fail = True
    refund = _event("evt_71", "adjustment.updated",
                    _adjustment("approved", sub="sub_1", txn="txn_r"), t0 + timedelta(minutes=1))
    assert _post(app_client, refund).status_code == 502
    assert _tier(app_client, h) == "coach"
    paddle.fail = False
    assert _post(app_client, refund).json()["applied"]
    assert ("/subscriptions/sub_1/cancel", f"Bearer {API_KEY}",
            {"effective_from": "immediately"}) in paddle.calls
    assert repo.get_subscription(uid).state is SubscriptionState.cancelled
    assert _tier(app_client, h) == "free"
    # Paddle's own "canceled" that follows keeps it ended.
    cancelled = {**_subscription(uid, "canceled"), "current_billing_period": None}
    _post(app_client, _event("evt_72", "subscription.canceled", cancelled, t0 + timedelta(minutes=2)))
    assert _tier(app_client, h) == "free"
    # The refund delivered again: no second cancel.
    calls = len(paddle.calls)
    assert _post(app_client, refund).json()["applied"] is False
    assert len(paddle.calls) == calls
