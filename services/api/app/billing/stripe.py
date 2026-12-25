"""Stripe as the payment provider (BILLING_PROVIDER=stripe), with Managed Payments.

With Managed Payments, Stripe is the merchant of record: purchases are "sold through
Link", Stripe's checkout and wallet, which charges, files the VAT, sends the receipts and
answers payment questions, then pays the owner out. What we do with it:

* **Checkout** (`create_checkout`): our API creates a Stripe Checkout Session for the
  monthly price (mode=subscription) or a fixed offer (3, 6 or 12 months, one-time prices,
  mode=payment) with `managed_payments[enabled]=true`, and the app sends the person to the
  session's address on checkout.stripe.com. Back on /settings?paid=1 when paid, /settings
  when they leave. Our user id and what they bought ride in the session's `metadata` and,
  for a subscription, in the subscription's own (`subscription_data[metadata]`), so every
  later event about it names our user. Only our server (with the secret key) can create a
  session, so a buyer can't write that metadata.
* **Prices** (`prices`): each configured price as Stripe has it (GET /v1/prices/{id}),
  for the Plan screen. Swiss and Liechtenstein buyers see the price's CHF option at
  checkout; the Plan screen shows the price's own currency.
* **Webhooks** (`verify` + `parse`): Stripe signs each delivery (`Stripe-Signature:
  t=...,v1=...`, HMAC-SHA256 of "t.raw body" with the endpoint secret; several v1 values
  during a secret rotation). Unsigned, wrongly signed or stale (over `MAX_AGE_SECONDS`)
  deliveries are refused. `customer.subscription.*` becomes a `BillingUpdate` with the
  state and the end of the paid month; a paid one-time checkout
  (`checkout.session.completed`, or `.async_payment_succeeded` for slower payment methods)
  becomes a fixed offer of that many months. A payment refunded in full
  (`charge.refunded`, whoever refunded it: us in the Dashboard, or Link's support) ends
  what it paid for (refund policy, apps/web/public/refunds.html): a fixed offer ends now;
  a monthly payment ends Coach now and the subscription is cancelled at Stripe, so nothing
  renews. A partial refund is a goodwill gesture and changes nothing. Stripe may deliver
  late, twice or out of order: `apply()` skips repeats by event id and older news by the
  event's time.
* **Manage** (`manage_url`): a one-time link to Stripe's customer portal (card,
  receipts, cancel). People can also do all of that on link.com.
* **Cancel** (`cancel`): when the account is deleted, at once.
* **Test payments** (`StripeProvider(settings, test=True)`, provider name "stripe_test"):
  with STRIPE_TEST_API_KEY and STRIPE_TEST_WEBHOOK_SECRET set, an admin can buy through
  a Stripe sandbox on the live server, with a test card. Its prices are found by their
  lookup keys (`LOOKUP_KEYS`), its webhook uses the same address (an event signed with
  the test secret is a test event), and what it buys is stored under "stripe_test", so
  test purchases are never mistaken for real ones.

Calls use plain HTTPS (form-encoded, as Stripe's API takes them) with a pinned API
version, so no Stripe library is needed. Docs: docs.stripe.com/payments/managed-payments,
api/checkout/sessions/create, webhooks#verify-manually, customer-management.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from app import clock, i18n
from app.billing import KINDS, OFFERS, BillingUpdate, Price, UpdateKind
from app.billing.gifts import Order, order_from
from app.config import Settings
from app.models import Subscription, SubscriptionState

logger = logging.getLogger("alpeak.billing.stripe")

NAME = "stripe"
TEST_NAME = "stripe_test"
# The sandbox's prices, by lookup key (set on each price in the Stripe Dashboard).
LOOKUP_KEYS = {"monthly": "alpeak_monthly", "months_3": "alpeak_pass_3_months",
               "months_6": "alpeak_pass_6_months", "months_12": "alpeak_pass_12_months"}
API_URL = "https://api.stripe.com"
# Managed Payments needs this version or later; pinned so Stripe's answers keep their shape.
API_VERSION = "2025-03-31.basil"
# Stripe's own libraries refuse a signature older than this.
MAX_AGE_SECONDS = 300
TIMEOUT_SECONDS = 10.0
FREE_MONTH_COUPON = "free-month"

STATES = {
    "active": SubscriptionState.active,
    "trialing": SubscriptionState.active,
    "past_due": SubscriptionState.past_due,
    # Every retry failed: no more Coach until a payment goes through.
    "unpaid": SubscriptionState.paused,
    "paused": SubscriptionState.paused,
    "canceled": SubscriptionState.cancelled,
    "incomplete_expired": SubscriptionState.cancelled,
    # "incomplete" (the first payment isn't through yet) changes nothing.
}
SUBSCRIPTION_EVENTS = ("customer.subscription.created", "customer.subscription.updated",
                       "customer.subscription.deleted", "customer.subscription.paused",
                       "customer.subscription.resumed")
PAID_CHECKOUT_EVENTS = ("checkout.session.completed", "checkout.session.async_payment_succeeded")


class StripeError(RuntimeError):
    """Stripe refused a call or couldn't be reached."""


def form(params: dict[str, Any], prefix: str = "") -> list[tuple[str, str]]:
    """Stripe's form encoding: nested dicts and lists as a[b][0][c]=v."""
    out: list[tuple[str, str]] = []
    for key, value in params.items():
        name = f"{prefix}[{key}]" if prefix else str(key)
        if isinstance(value, dict):
            out += form(value, name)
        elif isinstance(value, list):
            for i, item in enumerate(value):
                out += form(item, f"{name}[{i}]") if isinstance(item, dict) \
                    else [(f"{name}[{i}]", _text(item))]
        elif value is not None:
            out.append((name, _text(value)))
    return out


def _text(value: Any) -> str:
    return ("true" if value else "false") if isinstance(value, bool) else str(value)


def test_enabled(settings: Settings) -> bool:
    """Can admins make test payments on this server?"""
    return (settings.billing_provider or "").strip().lower() == NAME and bool(
        settings.stripe_test_api_key and settings.stripe_test_webhook_secret)


class StripeProvider:
    def __init__(self, settings: Settings, client: httpx.Client | None = None,
                 test: bool = False) -> None:
        self.name = TEST_NAME if test else NAME
        self.test = test
        self.base_url = (settings.stripe_api_url or API_URL).rstrip("/")
        self.api_key = settings.stripe_test_api_key if test else settings.stripe_api_key
        self.webhook_secret = (settings.stripe_test_webhook_secret if test
                               else settings.stripe_webhook_secret)
        self.public_url = (settings.public_url or "").rstrip("/")
        self.price_ids = {k: "" for k in LOOKUP_KEYS} if test else {
            "monthly": settings.stripe_price_monthly,
            "months_3": settings.stripe_price_3_months,
            "months_6": settings.stripe_price_6_months,
            "months_12": settings.stripe_price_12_months,
        }
        self._client = client

    # --- calls to Stripe ---------------------------------------------------------------

    def _call(self, method: str, path: str, params: dict[str, Any] | None = None) -> Any:
        if not self.api_key:
            raise StripeError("STRIPE_API_KEY is not set")
        client = self._client or httpx.Client(timeout=TIMEOUT_SECONDS)
        headers = {"Authorization": f"Bearer {self.api_key}", "Stripe-Version": API_VERSION}
        try:
            if method == "GET":
                res = client.request(method, self.base_url + path, params=form(params or {}),
                                     headers=headers)
            else:
                res = client.request(method, self.base_url + path, data=dict(form(params or {})),
                                     headers=headers)
        except httpx.HTTPError as exc:
            raise StripeError(f"Stripe could not be reached ({type(exc).__name__})") from exc
        finally:
            if self._client is None:
                client.close()
        if res.status_code >= 400:
            code = ""
            try:
                err = res.json().get("error", {})
                code = err.get("code") or err.get("type") or ""
            except ValueError:
                pass
            raise StripeError(f"Stripe answered {res.status_code} {code}".strip())
        return res.json()

    def _price_id(self, kind: str) -> str:
        """The price to sell `kind` at: configured, or (test payments) the sandbox's
        price with that lookup key."""
        if not self.test:
            return self.price_ids.get(kind, "")
        key = LOOKUP_KEYS.get(kind, "")
        found = self._call("GET", "/v1/prices", {"lookup_keys": [key], "active": True}) \
            if key else {}
        data = found.get("data") if isinstance(found, dict) else None
        return str(data[0].get("id") or "") if isinstance(data, list) and data else ""

    def ensure_coupon(self, params: dict[str, Any]) -> str:
        """The coupon `params["id"]`, created the first time it is needed."""
        cid = str(params["id"])
        try:
            self._call("GET", f"/v1/coupons/{cid}")
        except StripeError as exc:
            if " 404" not in str(exc):
                raise
            self._call("POST", "/v1/coupons", params)
        return cid

    def create_checkout(self, user_id: str, kind: str, new_year: bool = False) -> str:
        """A Stripe Checkout Session for `kind` (one of `KINDS`) on behalf of `user_id`;
        returns its address on checkout.stripe.com. `new_year`: the monthly subscription
        carries the New Year coupon (app.billing.new_year)."""
        price = self._price_id(kind)
        if not price:
            raise StripeError(f"no Stripe price set for {kind}")
        if not self.public_url:
            raise StripeError("PUBLIC_URL is not set (Stripe sends people back there)")
        mine = {"user_id": user_id, "kind": kind}
        params: dict[str, Any] = {
            "mode": "subscription" if kind == "monthly" else "payment",
            "line_items": [{"price": price, "quantity": 1}],
            "managed_payments": {"enabled": True},
            "client_reference_id": user_id,
            "metadata": mine,
            "success_url": f"{self.public_url}/settings?paid=1",
            "cancel_url": f"{self.public_url}/settings",
            "locale": _stripe_locale(),
        }
        if kind == "monthly":
            params["subscription_data"] = {"metadata": mine}
            if new_year:
                from app.billing import new_year as offer

                params["discounts"] = [{"coupon": self.ensure_coupon(offer.coupon_params())}]
        else:
            params["payment_intent_data"] = {"metadata": mine}
        url = str(self._call("POST", "/v1/checkout/sessions", params).get("url") or "")
        if not url.startswith("https://"):
            raise StripeError("Stripe returned no checkout address")
        return url

    def create_gift_checkout(self, order: Order) -> str:
        """A Stripe Checkout Session for a gift (app/billing/gifts.py): the fixed offer's
        one-time price, nobody's account, the order in the metadata. Stripe asks for the
        buyer's email (the receipt and our email with the code go there)."""
        price = self._price_id(order.kind)
        if not price:
            raise StripeError(f"no Stripe price set for {order.kind}")
        if not self.public_url:
            raise StripeError("PUBLIC_URL is not set (Stripe sends people back there)")
        mine = order.metadata()
        params: dict[str, Any] = {
            "mode": "payment",
            "line_items": [{"price": price, "quantity": 1}],
            "managed_payments": {"enabled": True},
            "metadata": mine,
            "payment_intent_data": {"metadata": mine},
            "success_url": f"{self.public_url}/gift?bought=1",
            "cancel_url": f"{self.public_url}/gift",
            "locale": _stripe_locale(),
        }
        url = str(self._call("POST", "/v1/checkout/sessions", params).get("url") or "")
        if not url.startswith("https://"):
            raise StripeError("Stripe returned no checkout address")
        return url

    def gift_paid(self, event: dict[str, Any]) -> tuple[Order, str, str] | None:
        """(order, payment id, buyer email) for a verified event that is a paid gift
        checkout; None for anything else (also a sandbox event under the live secret)."""
        if "livemode" in event and bool(event.get("livemode")) == self.test:
            return None
        if str(event.get("type") or "") not in PAID_CHECKOUT_EVENTS:
            return None
        obj = (event.get("data") or {}).get("object") if isinstance(event.get("data"), dict) else None
        if not isinstance(obj, dict) or obj.get("mode") != "payment" \
                or obj.get("payment_status") != "paid":
            return None
        order, payment = order_from(obj.get("metadata")), _id(obj.get("payment_intent"))
        if order is None or not payment:
            return None
        details = obj.get("customer_details")
        buyer = str((details or {}).get("email") or "") if isinstance(details, dict) else ""
        return order, payment, buyer or str(obj.get("customer_email") or "")

    def manage_url(self, sub: Subscription) -> str:
        data = self._call("POST", "/v1/billing_portal/sessions", {
            "customer": sub.customer_id, "return_url": f"{self.public_url}/settings",
            "locale": _stripe_locale()})
        url = str(data.get("url") or "")
        if not url:
            raise StripeError("Stripe returned no customer page link")
        return url

    def cancel(self, sub: Subscription) -> None:
        self._call("DELETE", f"/v1/subscriptions/{sub.subscription_id}")

    def free_payment(self, sub: Subscription, month_id: str) -> bool:
        """The next payment free: a 100% coupon used once. Two coupons at a time would both
        go on the same payment, so it waits for any other to be used up."""
        path = f"/v1/subscriptions/{sub.subscription_id}"
        now = self._call("GET", path)
        if (now.get("metadata") or {}).get("free_month") == month_id:
            return True  # done before, but our record of it was lost
        if (now.get("status") != "active" or now.get("discounts")
                or now.get("cancel_at_period_end") or now.get("cancel_at")):
            return False
        coupon = self.ensure_coupon({"id": FREE_MONTH_COUPON, "name": "Free month",
                                     "percent_off": 100, "duration": "once"})
        self._call("POST", path, {"discounts": [{"coupon": coupon}],
                                  "metadata": {"free_month": month_id}})
        return True

    def prices(self) -> dict[str, Price]:
        out: dict[str, Price] = {}
        for kind, price_id in self.price_ids.items():
            if not price_id:
                continue
            data = self._call("GET", f"/v1/prices/{price_id}")
            try:
                out[kind] = Price(amount_minor=int(data["unit_amount"]),
                                  currency=str(data["currency"]).upper())
            except (KeyError, TypeError, ValueError) as exc:
                raise StripeError(f"Stripe returned no usable price for {kind}") from exc
        return out

    # --- webhooks ----------------------------------------------------------------------

    def verify(self, signature: str | None, raw_body: bytes, now: float | None = None) -> bool:
        """Is this delivery really from Stripe, and fresh?"""
        if not self.webhook_secret or not signature:
            return False
        parts: dict[str, list[str]] = {}
        for item in signature.split(","):
            key, _, value = item.partition("=")
            parts.setdefault(key.strip(), []).append(value.strip())
        ts = (parts.get("t") or [""])[0]
        if not ts.isdigit():
            return False
        now = time.time() if now is None else now
        if abs(now - int(ts)) > MAX_AGE_SECONDS:
            return False
        expected = hmac.new(self.webhook_secret.encode(), ts.encode() + b"." + raw_body,
                            hashlib.sha256).hexdigest()
        return any(hmac.compare_digest(expected, v1) for v1 in parts.get("v1", []))

    def parse(self, event: dict[str, Any]) -> BillingUpdate | None:
        """Our `BillingUpdate` for a verified Stripe event; None for events we don't use,
        and for a sandbox event under the live secret or a live one under the test secret."""
        if "livemode" in event and bool(event.get("livemode")) == self.test:
            return None
        kind = str(event.get("type") or "")
        event_id = str(event.get("id") or "")
        obj = (event.get("data") or {}).get("object") if isinstance(event.get("data"), dict) else None
        if not event_id or not isinstance(obj, dict):
            return None
        occurred = _when(event.get("created"))
        if kind in SUBSCRIPTION_EVENTS:
            return self._subscription(event_id, obj, occurred)
        if kind in PAID_CHECKOUT_EVENTS:
            return self._offer(event_id, obj, occurred)
        if kind == "charge.refunded":
            return self._refund(event_id, obj, occurred)
        return None

    def _subscription(self, event_id: str, obj: dict[str, Any],
                      occurred: datetime | None) -> BillingUpdate | None:
        state = STATES.get(str(obj.get("status") or ""))
        sub_id = str(obj.get("id") or "")
        if state is None or not sub_id.startswith("sub_"):
            return None
        user_id, _ = _whose(obj.get("metadata"))
        return BillingUpdate(
            provider=self.name, event_id=event_id, kind=UpdateKind.subscription, user_id=user_id,
            customer_id=_id(obj.get("customer")), subscription_id=sub_id, state=state,
            current_period_end=_period_end(obj), occurred_at=occurred)

    def _offer(self, event_id: str, obj: dict[str, Any],
               occurred: datetime | None) -> BillingUpdate | None:
        """A paid one-time checkout for a fixed offer."""
        user_id, bought = _whose(obj.get("metadata"))
        order = _id(obj.get("payment_intent"))
        if (obj.get("mode") != "payment" or obj.get("payment_status") != "paid"
                or not user_id or bought not in OFFERS or not order):
            return None
        return BillingUpdate(
            provider=self.name, event_id=event_id, kind=UpdateKind.pass_bought, user_id=user_id,
            customer_id=_id(obj.get("customer")), order_id=order, months=OFFERS[bought],
            occurred_at=occurred)

    def _refund(self, event_id: str, obj: dict[str, Any],
                occurred: datetime | None) -> BillingUpdate | None:
        """A payment refunded in full: `billing.apply` ends the fixed offer it paid for, or
        else the subscription of the customer who paid it."""
        if obj.get("refunded") is not True:
            return None  # partial: a goodwill gesture
        order, customer = _id(obj.get("payment_intent")), _id(obj.get("customer"))
        if not order and not customer:
            return None
        return BillingUpdate(provider=self.name, event_id=event_id, kind=UpdateKind.refunded,
                             customer_id=customer, order_id=order,
                             occurred_at=occurred or clock.now())


def _whose(metadata: Any) -> tuple[str | None, str | None]:
    """(user id, what was bought) from the metadata our checkout wrote."""
    if not isinstance(metadata, dict):
        return None, None
    user_id, kind = metadata.get("user_id"), metadata.get("kind")
    if not (isinstance(user_id, str) and user_id and kind in KINDS):
        return None, None
    return user_id, str(kind)


def _id(value: Any) -> str:
    """An object's id, whether Stripe sent the id or the expanded object."""
    if isinstance(value, dict):
        value = value.get("id")
    return str(value or "")


def _period_end(sub: dict[str, Any]) -> datetime | None:
    """The end of the paid month: on the subscription's item since API 2025-03-31, on the
    subscription itself before."""
    items = (sub.get("items") or {}).get("data") if isinstance(sub.get("items"), dict) else None
    ends = [i.get("current_period_end") for i in items or [] if isinstance(i, dict)]
    ends = [e for e in ends if isinstance(e, int)]
    if ends:
        return _when(max(ends))
    return _when(sub.get("current_period_end"))


def _when(value: Any) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return datetime.fromtimestamp(value, UTC)


def _stripe_locale() -> str:
    """Stripe's pages in the language the app is in (its `locale`: "en", "fr", "de",
    "it"), not the browser's, which can differ from the one picked in the app."""
    return i18n.current() or "auto"
