"""Purchases made in the phone app, through RevenueCat (payments: in-app purchases).

Apple and Google require subscriptions bought inside an app to go through their own payment
systems. The app buys through RevenueCat's SDK, signed in as the person's own user id (its
"App User ID"); RevenueCat checks every purchase with the store and sends us what happened
to POST /billing/webhooks/revenuecat. This module turns those events into `BillingUpdate`s
(app.billing), with the store's name as the provider, so the tier rule, /me/plan, export
and delete treat them like the website's.

* **Proof.** The webhook carries the Authorization header set in RevenueCat's dashboard;
  it must equal `REVENUECAT_WEBHOOK_SECRET` (compared in constant time). Unset: off.
* **What's on sale** (`PRODUCTS`): the same four things as on the website, with fixed
  product ids in both stores. Google names a plan as `<product>:<base plan>`; only the
  product part counts here.
* **Subscriptions** (monthly): bought, renewed, turned back on or extended = active until
  `expiration_at_ms`; a failed charge = past due (the store keeps retrying, Coach stays);
  auto-renew turned off = cancelled, Coach to the end of the paid month; refunded =
  cancelled now; expired = cancelled at its end. The subscription's id is the store's
  original transaction id, the same on every renewal.
* **Fixed offers** (3, 6, 12 months, never renewed: Apple non-renewing subscriptions,
  Google prepaid plans): each purchase is a pass (`order_id` = the store's transaction id,
  so a repeated event adds nothing); a refund ends it.
* **Everything else** (tests, transfers, experiments, price consent...) is answered 200 and
  changes nothing. Restores should keep purchases with the account that bought them
  (RevenueCat's "Transfer behavior": keep with original App User ID), so no TRANSFER is
  expected; one is logged.
* **Sandbox.** Store test purchases (TestFlight, Play internal testing, the stores' own
  reviewers) arrive with environment SANDBOX and count like real ones: App Review must see
  what it bought work. Only testers the stores let in can make them.
* **A free month** (`add_month`, app.billing.invites): the one thing we ask RevenueCat's API. The
  store moves the subscription's next payment a month later and says so in an event like any
  other. Apple allows two a year per person.
"""

from __future__ import annotations

import hmac
import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from app import clock
from app.billing import OFFERS, BillingUpdate, UpdateKind, add_months
from app.config import Settings
from app.models import Subscription, SubscriptionState

logger = logging.getLogger("alpeak.billing")

# Product ids in App Store Connect and Google Play Console (Google: the subscription's id;
# its base plan comes after a colon).
MONTHLY_PRODUCT = "alpeak_monthly"
PRODUCTS: dict[str, str] = {
    MONTHLY_PRODUCT: "monthly",
    "alpeak_3_months": "months_3",
    # Apple never reuses a deleted product's id: the App Store's 3 months had to be made again.
    "alpeak_3_months_2": "months_3",
    "alpeak_6_months": "months_6",
    "alpeak_12_months": "months_12",
}
STORE_NAMES = {"APP_STORE": "app_store", "PLAY_STORE": "play_store"}

# Monthly subscription events: what the subscription is now.
_ACTIVE = {"INITIAL_PURCHASE", "RENEWAL", "UNCANCELLATION", "PRODUCT_CHANGE",
           "SUBSCRIPTION_EXTENDED", "REFUND_REVERSED"}
# Fixed offers: events that mean a new purchase.
_BOUGHT = {"INITIAL_PURCHASE", "NON_RENEWING_PURCHASE", "RENEWAL"}
# A cancellation the store made because the money went back.
_REFUND_REASONS = {"CUSTOMER_SUPPORT"}


def enabled(settings: Settings) -> bool:
    return bool(settings.revenuecat_webhook_secret)


def verify(settings: Settings, authorization: str | None) -> bool:
    secret = settings.revenuecat_webhook_secret
    if not secret or authorization is None:
        return False
    given = authorization.strip()
    if given.lower().startswith("bearer "):
        given = given[7:].strip()
    return hmac.compare_digest(given.encode(), secret.encode())


API_URL = "https://api.revenuecat.com"


class RevenueCatError(RuntimeError):
    """RevenueCat refused a call or couldn't be reached."""


def add_month(settings: Settings, sub: Subscription) -> bool:
    """Move the next payment of a store subscription a month later. False without the
    secret key and the project it's for."""
    if (not settings.revenuecat_secret_key or not settings.revenuecat_project_id
            or sub.current_period_end is None):
        return False
    path = f"/v2/projects/{quote(settings.revenuecat_project_id, safe='')}/subscriptions"
    # RevenueCat has its own id for it; ours is the store's.
    found = _call(settings, "GET", path,
                  params={"store_subscription_identifier": sub.subscription_id})
    theirs = next((s["id"] for s in found.get("items", [])
                   if s.get("customer_id") == sub.user_id), None)
    if theirs is None:
        raise RevenueCatError("RevenueCat doesn't know this subscription")
    days = (add_months(sub.current_period_end, 1) - sub.current_period_end).days
    _call(settings, "POST", f"{path}/{quote(theirs, safe='')}/actions/extend",
          json={"extend_by_days": days, "extend_reason_code": "other"})
    return True


def _call(settings: Settings, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    try:
        res = httpx.request(method, (settings.revenuecat_api_url or API_URL).rstrip("/") + path,
                            headers={"Authorization": f"Bearer {settings.revenuecat_secret_key}"},
                            timeout=10.0, **kwargs)
    except httpx.HTTPError as exc:
        raise RevenueCatError(f"RevenueCat could not be reached ({type(exc).__name__})") from exc
    if res.status_code >= 400:
        raise RevenueCatError(f"RevenueCat answered {res.status_code}")
    return res.json()


def _ms(value: Any) -> datetime | None:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return None
    return datetime.fromtimestamp(value / 1000, UTC)


def kind_of(product_id: str) -> str | None:
    return PRODUCTS.get(product_id.split(":", 1)[0])


def parse(body: dict[str, Any], now: datetime | None = None) -> BillingUpdate | None:
    """The update one RevenueCat webhook body means, or None when it changes nothing."""
    event = body.get("event")
    if not isinstance(event, dict):
        return None
    etype = str(event.get("type") or "")
    if etype == "TRANSFER":
        logger.warning("a RevenueCat transfer between accounts was ignored "
                       "(set Transfer behavior to keep purchases with the original account)")
        return None
    store = STORE_NAMES.get(str(event.get("store") or ""))
    kind = kind_of(str(event.get("product_id") or ""))
    event_id = str(event.get("id") or "")
    user_id = str(event.get("app_user_id") or "")
    if store is None or kind is None or not event_id or not user_id:
        if etype not in ("TEST", ""):
            logger.info("a RevenueCat %s event about nothing we sell was ignored", etype)
        return None
    if user_id.startswith("$RCAnonymousID:"):
        # Bought before the app told RevenueCat who this is: it reaches us again once the
        # app signs in (the purchase moves to the person's own id).
        logger.info("a RevenueCat purchase by an anonymous app user was ignored")
        return None
    occurred = _ms(event.get("event_timestamp_ms"))
    expires = _ms(event.get("expiration_at_ms"))
    common = {"provider": store, "event_id": event_id, "user_id": user_id,
              "occurred_at": occurred}

    if kind in OFFERS:
        order = str(event.get("transaction_id") or "")
        if not order:
            return None
        if etype in _BOUGHT:
            return BillingUpdate(kind=UpdateKind.pass_bought, order_id=order,
                                 months=OFFERS[kind], **common)
        if etype == "CANCELLATION" and event.get("cancel_reason") in _REFUND_REASONS:
            return BillingUpdate(kind=UpdateKind.pass_refunded, order_id=order, **common)
        return None

    sub_id = str(event.get("original_transaction_id") or event.get("transaction_id") or "")
    if not sub_id:
        return None
    state: SubscriptionState | None
    period_end = expires
    if etype in _ACTIVE:
        state = SubscriptionState.active
    elif etype == "BILLING_ISSUE":
        state = SubscriptionState.past_due
    elif etype == "CANCELLATION":
        state = SubscriptionState.cancelled
        if event.get("cancel_reason") in _REFUND_REASONS:
            period_end = occurred or now or clock.now()
    elif etype == "EXPIRATION":
        state = SubscriptionState.cancelled
    else:
        return None
    return BillingUpdate(kind=UpdateKind.subscription, subscription_id=sub_id, state=state,
                         current_period_end=period_end, **common)
