"""Payments (app.billing): start a purchase, manage it, and the provider's webhooks.

* GET /billing/config — public: whether this server takes payments, what the pay page
  needs to open the provider's checkout (environment and the public client-side token),
  and the phone app's public RevenueCat keys (empty while the app sells nothing).
* POST /billing/checkout — start buying the monthly subscription or the one-month pass;
  answers the address of our pay page for it. 404 while payments are off.
* GET /billing/manage — a one-time link to the provider's page for the person's
  subscription (card, receipts, cancel). 404 without one.
* POST /billing/webhooks/paddle — Paddle's signed events. No sign-in: the signature is the
  proof. A bad or stale signature is refused (400), so it can't change anyone's plan.
* POST /billing/webhooks/revenuecat — purchases made in the phone app (Apple, Google), as
  RevenueCat reports them (app/billing/revenuecat.py). No sign-in: the Authorization header
  set in RevenueCat's dashboard is the proof (401 without it). 404 while it's off.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel

from app import billing, i18n
from app.auth import get_user_id
from app.container import get_container
from app.models import SubscriptionState

if TYPE_CHECKING:
    from app.billing.paddle import PaddleProvider
    from app.data.repository import Repository

logger = logging.getLogger("ai-gym-coach.billing")

router = APIRouter()

_ = i18n._


class StoreKeysOut(BaseModel):
    ios: str = ""
    android: str = ""


class BillingConfigOut(BaseModel):
    payments: bool
    provider: str = ""
    environment: str = ""
    client_token: str = ""
    # The phone app's buying (RevenueCat's public SDK key per platform); empty = none there.
    store_keys: StoreKeysOut = StoreKeysOut()


@router.get("/billing/config", response_model=BillingConfigOut)
def billing_config() -> BillingConfigOut:
    from app.billing import revenuecat

    s = get_container().settings
    keys = StoreKeysOut(ios=s.revenuecat_apple_key, android=s.revenuecat_google_key) \
        if revenuecat.enabled(s) else StoreKeysOut()
    name = billing.provider_name(s)
    if name != "paddle":
        return BillingConfigOut(payments=bool(name), provider=name, store_keys=keys)
    from app.billing.paddle import PaddleProvider

    p = PaddleProvider(s)
    return BillingConfigOut(payments=True, provider=name, environment=p.environment,
                            client_token=p.client_token, store_keys=keys)


class CheckoutIn(BaseModel):
    kind: Literal["monthly", "months_3", "months_6", "months_12"]


class CheckoutOut(BaseModel):
    pay_url: str  # our own pay page, which opens the provider's checkout


def _provider_or_404():
    p = billing.provider(get_container().settings)
    if p is None:
        raise HTTPException(status_code=404, detail={"reason": "payments_off"})
    return p


def _unavailable() -> HTTPException:
    return HTTPException(status_code=502, detail={
        "reason": "payments_unavailable",
        "message": _("Payments aren't available right now. Please try again in a few minutes."),
    })


@router.post("/billing/checkout", response_model=CheckoutOut)
def checkout(body: CheckoutIn, user_id: str = Depends(get_user_id)) -> CheckoutOut:
    p = _provider_or_404()
    repo = get_container().repo
    from app.coach import allowance

    if allowance.is_included(repo, user_id):
        # The full coach is already theirs at no charge: nothing to buy.
        raise HTTPException(status_code=409, detail={
            "reason": "included",
            "message": _("Your coaching is already included."),
        })
    if body.kind == "monthly" and (
            billing.subscription_pays(repo.get_subscription(user_id), billing.now())
            or billing.store_subscription(repo, user_id, billing.now()) is not None):
        raise HTTPException(status_code=409, detail={
            "reason": "already_subscribed",
            "message": _("You already have a subscription."),
        })
    try:
        txn = p.create_checkout(user_id, body.kind)
    except Exception:
        logger.exception("starting a checkout failed")
        raise _unavailable() from None
    return CheckoutOut(pay_url=f"/pay?_ptxn={txn}")


class ManageOut(BaseModel):
    url: str


@router.get("/billing/manage", response_model=ManageOut)
def manage(user_id: str = Depends(get_user_id)) -> ManageOut:
    p = _provider_or_404()
    sub = get_container().repo.get_subscription(user_id)
    if sub is None or sub.provider != p.name:
        raise HTTPException(status_code=404, detail={"reason": "no_subscription"})
    try:
        return ManageOut(url=p.manage_url(sub))
    except Exception:
        logger.exception("opening the customer page failed")
        raise _unavailable() from None


@router.post("/billing/webhooks/paddle")
async def paddle_webhook(
    request: Request, paddle_signature: str | None = Header(default=None),
) -> dict[str, bool]:
    from app.billing.paddle import PaddleProvider

    c = get_container()
    if billing.provider_name(c.settings) != "paddle":
        raise HTTPException(status_code=404, detail={"reason": "payments_off"})
    raw = await request.body()
    p = PaddleProvider(c.settings)
    if not p.verify(paddle_signature, raw):
        logger.warning("a Paddle webhook with a bad or stale signature was refused")
        raise HTTPException(status_code=400, detail={"reason": "bad_signature"})
    try:
        event = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail={"reason": "bad_body"}) from None
    update = p.parse(event) if isinstance(event, dict) else None
    if update is not None and update.cancel_at_provider:
        _cancel_refunded(c.repo, p, update)
    applied = update is not None and billing.apply(c.repo, update)
    return {"ok": True, "applied": applied}


def _cancel_refunded(repo: Repository, p: PaddleProvider, update: billing.BillingUpdate) -> None:
    """A refunded monthly payment: cancel the subscription at Paddle before storing the
    refund, so nothing renews. If Paddle can't be reached, answer 502 and Paddle sends the
    event again later."""
    from app.billing.paddle import PaddleError

    if repo.get_billing_event(update.provider, update.event_id) is not None:
        return
    sub = next((s for s in repo.list_subscriptions()
                if s.provider == update.provider and s.subscription_id == update.subscription_id),
               None)
    if sub is None or sub.state is SubscriptionState.cancelled:
        return
    try:
        p.cancel(sub)
    except PaddleError as exc:
        logger.warning("a refunded subscription could not be cancelled at Paddle: %s", exc)
        raise HTTPException(status_code=502, detail={"reason": "provider_unreachable"}) from None


@router.post("/billing/webhooks/revenuecat")
async def revenuecat_webhook(
    request: Request, authorization: str | None = Header(default=None),
) -> dict[str, bool]:
    """Purchases made in the phone app (Apple, Google), as RevenueCat reports them."""
    from app.billing import revenuecat

    c = get_container()
    if not revenuecat.enabled(c.settings):
        raise HTTPException(status_code=404, detail={"reason": "payments_off"})
    if not revenuecat.verify(c.settings, authorization):
        logger.warning("a RevenueCat webhook without the right Authorization was refused")
        raise HTTPException(status_code=401, detail={"reason": "bad_authorization"})
    try:
        body = json.loads(await request.body())
    except ValueError:
        raise HTTPException(status_code=400, detail={"reason": "bad_body"}) from None
    update = revenuecat.parse(body) if isinstance(body, dict) else None
    applied = update is not None and billing.apply(c.repo, update)
    return {"ok": True, "applied": applied}
