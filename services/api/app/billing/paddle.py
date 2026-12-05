"""Paddle as the payment provider (BILLING_PROVIDER=paddle; payments plan, PR 3).

Paddle is the merchant of record: it sells to the person, charges and files the VAT, and
pays the owner out. What we do with it:

* **Checkout** (`create_checkout`): our API creates a Paddle transaction for the monthly
  price or a fixed offer (3, 6 or 12 months, one-time prices), with our user id in its `custom_data`. The app sends the person to our
  own `/pay?_ptxn=<id>` page, Paddle's "default payment link", where Paddle.js opens the
  checkout. Paddle copies the custom data onto the subscription it creates, so every later
  event about it names our user.
* **Whose purchase** (`_whose`): the client-side token is public, and with it anyone can
  open a checkout of their own and write any `custom_data` on it. So ours carries a proof
  (an HMAC with a server key over the user id and what was bought), and an event's user id
  counts only with it. A fixed offer also needs that offer's price among the things paid for.
* **Webhooks** (`verify` + `parse`): Paddle signs each delivery (`Paddle-Signature:
  ts=...;h1=...`, HMAC-SHA256 of "ts:raw body" with the endpoint secret; several h1 values
  during a secret rotation). Unsigned, wrongly signed or stale (over `MAX_AGE_SECONDS`)
  deliveries are refused. Subscription events become a `BillingUpdate` with the state and
  the end of the paid month; a completed transaction for a fixed offer becomes a pass of
  that many months. A refund (or chargeback) of a whole payment, once Paddle approves it
  (`adjustment.created`/`.updated`, status approved), ends what it paid for: a fixed offer
  ends now; a monthly payment ends Coach now and the subscription is cancelled at Paddle,
  so nothing renews (refund policy, apps/web/public/refunds.html). A partial refund is a
  goodwill gesture and changes nothing. Paddle
  may deliver late, twice or out of order: `apply()` skips repeats by event id and older
  news by `occurred_at`.
* **Manage** (`manage_url`): a one-time link to Paddle's customer page for this
  subscription (card, receipts, cancel). Never cached: it carries a short-lived token.
* **Prices** (`prices`): each configured price as Paddle has it (GET /prices/{id}), for
  the Plan screen. Paddle's checkout shows the final amount with tax for the buyer's
  country.
* **Cancel** (`cancel`): when the account is deleted, at once (a paused subscription can
  only be cancelled that way, and nothing more may be charged).

Docs: developer.paddle.com (webhooks/about/signature-verification, api-reference
subscriptions, customer-portals, transactions).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from app.billing import KINDS, OFFERS, BillingUpdate, Price, UpdateKind
from app.config import Settings
from app.models import Subscription, SubscriptionState

logger = logging.getLogger("ai-gym-coach.billing.paddle")

NAME = "paddle"
BASE_URLS = {"sandbox": "https://sandbox-api.paddle.com", "live": "https://api.paddle.com"}
# Adjustments that mean the money for a whole payment went back to the buyer.
REFUND_ACTIONS = {"refund", "chargeback"}
# Paddle's own SDKs refuse a signature older than this.
MAX_AGE_SECONDS = 300
TIMEOUT_SECONDS = 10.0

STATES = {
    "active": SubscriptionState.active,
    "trialing": SubscriptionState.active,
    "past_due": SubscriptionState.past_due,
    "paused": SubscriptionState.paused,
    "canceled": SubscriptionState.cancelled,
}


class PaddleError(RuntimeError):
    """Paddle refused a call or couldn't be reached."""


class PaddleProvider:
    name = NAME

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        env = (settings.paddle_environment or "sandbox").strip().lower()
        if env not in BASE_URLS:
            raise ValueError(f"PADDLE_ENVIRONMENT must be sandbox or live, not {env!r}")
        self.environment = env
        self.base_url = (settings.paddle_api_url or BASE_URLS[env]).rstrip("/")
        self.api_key = settings.paddle_api_key
        self.webhook_secret = settings.paddle_webhook_secret
        self.client_token = settings.paddle_client_token
        self.price_ids = {
            "monthly": settings.paddle_price_monthly,
            "months_3": settings.paddle_price_3_months,
            "months_6": settings.paddle_price_6_months,
            "months_12": settings.paddle_price_12_months,
        }
        # Signs the user id we put on a checkout. The fingerprint key is the server's
        # long-lived one (production can't start without it); else the endpoint secret.
        self._proof_key = (settings.account_hash_key or settings.paddle_webhook_secret).encode()
        self._client = client

    # --- calls to Paddle ---------------------------------------------------------------

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        if not self.api_key:
            raise PaddleError("PADDLE_API_KEY is not set")
        client = self._client or httpx.Client(timeout=TIMEOUT_SECONDS)
        try:
            res = client.request(method, self.base_url + path, json=body, headers={
                "Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"})
        except httpx.HTTPError as exc:
            raise PaddleError(f"Paddle could not be reached ({type(exc).__name__})") from exc
        finally:
            if self._client is None:
                client.close()
        if res.status_code >= 400:
            code = ""
            try:
                code = res.json().get("error", {}).get("code", "")
            except ValueError:
                pass
            raise PaddleError(f"Paddle answered {res.status_code} {code}".strip())
        return res.json().get("data") or {}

    def create_checkout(self, user_id: str, kind: str) -> str:
        """A Paddle transaction for `kind` (one of `KINDS`) on behalf of `user_id`;
        returns its id (txn_...)."""
        price = self.price_ids.get(kind, "")
        if not price:
            raise PaddleError(f"no Paddle price set for {kind}")
        data = self._call("POST", "/transactions", {
            "items": [{"price_id": price, "quantity": 1}],
            "custom_data": {"user_id": user_id, "kind": kind,
                            "proof": self.proof(user_id, kind)},
        })
        txn = str(data.get("id") or "")
        if not txn.startswith("txn_"):
            raise PaddleError("Paddle returned no transaction id")
        return txn

    def manage_url(self, sub: Subscription) -> str:
        data = self._call("POST", f"/customers/{sub.customer_id}/portal-sessions",
                          {"subscription_ids": [sub.subscription_id]})
        url = (data.get("urls") or {}).get("general", {}).get("overview", "")
        if not url:
            raise PaddleError("Paddle returned no customer page link")
        return url

    def cancel(self, sub: Subscription) -> None:
        self._call("POST", f"/subscriptions/{sub.subscription_id}/cancel",
                   {"effective_from": "immediately"})

    def prices(self) -> dict[str, Price]:
        out: dict[str, Price] = {}
        for kind, price_id in self.price_ids.items():
            if not price_id:
                continue
            unit = self._call("GET", f"/prices/{price_id}").get("unit_price") or {}
            try:
                out[kind] = Price(amount_minor=int(unit["amount"]),
                                  currency=str(unit["currency_code"]).upper())
            except (KeyError, TypeError, ValueError) as exc:
                raise PaddleError(f"Paddle returned no usable price for {kind}") from exc
        return out

    # --- whose purchase ----------------------------------------------------------------

    def proof(self, user_id: str, kind: str) -> str:
        """What shows that `custom_data` naming `user_id` and `kind` was written by us."""
        return hmac.new(self._proof_key, f"paddle-checkout:{user_id}:{kind}".encode(),
                        hashlib.sha256).hexdigest()

    def _whose(self, custom: Any) -> tuple[str | None, str | None]:
        """(user id, what was bought) from an event's `custom_data`, only when it carries
        our proof; (None, None) for anything else (a checkout someone opened themselves)."""
        if not isinstance(custom, dict) or not self._proof_key:
            return None, None
        user_id, kind, proof = custom.get("user_id"), custom.get("kind"), custom.get("proof")
        if not (isinstance(user_id, str) and isinstance(kind, str) and isinstance(proof, str)
                and user_id and kind in KINDS):
            return None, None
        if not hmac.compare_digest(proof.encode("utf-8", "surrogatepass"),
                                   self.proof(user_id, kind).encode()):
            logger.warning("a Paddle event's custom data lacks our proof: its user id is ignored")
            return None, None
        return user_id, kind

    def _paid_for(self, data: dict[str, Any], kind: str) -> bool:
        """Is our price for `kind` among the things this transaction paid for?"""
        price = self.price_ids.get(kind, "")
        items = data.get("items")
        if not price or not isinstance(items, list):
            return False
        for item in items:
            if not isinstance(item, dict):
                continue
            inner = item.get("price")
            if (inner.get("id") if isinstance(inner, dict) else item.get("price_id")) == price:
                return True
        return False

    # --- webhooks ----------------------------------------------------------------------

    def verify(self, signature: str | None, raw_body: bytes, now: float | None = None) -> bool:
        """Is this delivery really from Paddle, and fresh?"""
        if not self.webhook_secret or not signature:
            return False
        parts: dict[str, list[str]] = {}
        for item in signature.split(";"):
            key, _, value = item.partition("=")
            parts.setdefault(key.strip(), []).append(value.strip())
        ts = (parts.get("ts") or [""])[0]
        if not ts.isdigit():
            return False
        now = time.time() if now is None else now
        if abs(now - int(ts)) > MAX_AGE_SECONDS:
            return False
        expected = hmac.new(self.webhook_secret.encode(), ts.encode() + b":" + raw_body,
                            hashlib.sha256).hexdigest()
        return any(hmac.compare_digest(expected, h1) for h1 in parts.get("h1", []))

    def parse(self, event: dict[str, Any]) -> BillingUpdate | None:
        """Our `BillingUpdate` for a verified Paddle event; None for events we don't use."""
        kind = str(event.get("event_type") or "")
        data = event.get("data") or {}
        event_id = str(event.get("event_id") or "")
        if not event_id or not isinstance(data, dict):
            return None
        user_id, bought = self._whose(data.get("custom_data"))
        occurred = _when(event.get("occurred_at"))
        if kind.startswith("subscription."):
            state = STATES.get(str(data.get("status") or ""))
            if state is None:
                return None
            period = data.get("current_billing_period") or {}
            return BillingUpdate(
                provider=NAME, event_id=event_id, kind=UpdateKind.subscription,
                user_id=user_id,
                customer_id=str(data.get("customer_id") or ""),
                subscription_id=str(data.get("id") or ""), state=state,
                current_period_end=_when(period.get("ends_at")), occurred_at=occurred)
        if kind in ("adjustment.created", "adjustment.updated"):
            return self._refund(event_id, data, occurred)
        if (kind == "transaction.completed" and not data.get("subscription_id")
                and user_id and bought in OFFERS and self._paid_for(data, bought)):
            return BillingUpdate(
                provider=NAME, event_id=event_id, kind=UpdateKind.pass_bought,
                user_id=user_id, customer_id=str(data.get("customer_id") or ""),
                order_id=str(data.get("id") or ""), months=OFFERS[bought],
                occurred_at=occurred)
        return None

    def _refund(self, event_id: str, data: dict[str, Any],
                occurred: datetime | None) -> BillingUpdate | None:
        """A whole payment refunded and approved: what it paid for ends now."""
        if (data.get("action") not in REFUND_ACTIONS or data.get("type") != "full"
                or data.get("status") != "approved"):
            return None
        sub_id = str(data.get("subscription_id") or "")
        customer = str(data.get("customer_id") or "")
        if sub_id:
            return BillingUpdate(
                provider=NAME, event_id=event_id, kind=UpdateKind.subscription,
                customer_id=customer, subscription_id=sub_id,
                state=SubscriptionState.cancelled,
                current_period_end=occurred or datetime.now(UTC), occurred_at=occurred,
                cancel_at_provider=True)
        order = str(data.get("transaction_id") or "")
        if not order:
            return None
        return BillingUpdate(provider=NAME, event_id=event_id, kind=UpdateKind.pass_refunded,
                             customer_id=customer, order_id=order, occurred_at=occurred)


def _when(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None
