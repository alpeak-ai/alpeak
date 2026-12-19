"""Payments (app.billing): start a purchase, manage it, and the provider's webhooks.

* GET /billing/config — public: whether this server takes payments, and the phone app's
  public RevenueCat keys (empty while the app sells nothing).
* POST /billing/checkout — start buying the monthly subscription or a fixed 3, 6 or
  12 months; answers the address of the provider's checkout page. 404 while payments are
  off.
* GET /billing/manage — a one-time link to the provider's page for the person's
  subscription (card, receipts, cancel). 404 without one.
* POST /billing/webhooks/stripe — Stripe's signed events. No sign-in: the signature is the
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
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.models import SubscriptionState

if TYPE_CHECKING:
    from app.billing.stripe import StripeProvider
    from app.data.repository import Repository

logger = logging.getLogger("alpeak.billing")

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])

_ = i18n._


class StoreKeysOut(BaseModel):
    ios: str = ""
    android: str = ""


class BillingConfigOut(BaseModel):
    payments: bool
    provider: str = ""
    # The phone app's buying (RevenueCat's public SDK key per platform); empty = none there.
    store_keys: StoreKeysOut = StoreKeysOut()


@router.get("/billing/config", response_model=BillingConfigOut)
def billing_config() -> BillingConfigOut:
    from app.billing import revenuecat

    s = get_container().settings
    keys = StoreKeysOut(ios=s.revenuecat_apple_key, android=s.revenuecat_google_key) \
        if revenuecat.enabled(s) else StoreKeysOut()
    name = billing.provider_name(s)
    return BillingConfigOut(payments=bool(name), provider=name, store_keys=keys)


class CheckoutIn(BaseModel):
    kind: Literal["monthly", "months_3", "months_6", "months_12"]
    # Admins only, where a sandbox is set up: buy through it with a test card.
    test: bool = False


class CheckoutOut(BaseModel):
    pay_url: str  # the provider's checkout page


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
    from app import roles
    from app.coach import allowance

    if body.test:
        test = billing.test_provider(get_container().settings)
        if test is None or not roles.is_admin(user_id, repo):
            raise HTTPException(status_code=403, detail={"reason": "test_payments_off"})
        p = test
    elif allowance.is_included(repo, user_id):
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
        from app.billing import new_year

        offer = body.kind == "monthly" and new_year.eligible(repo, user_id, billing.now())
        url = p.create_checkout(user_id, body.kind, new_year=offer)
    except Exception:
        logger.exception("starting a checkout failed")
        raise _unavailable() from None
    return CheckoutOut(pay_url=url)


class ManageOut(BaseModel):
    url: str


@router.get("/billing/manage", response_model=ManageOut)
def manage(user_id: str = Depends(get_user_id)) -> ManageOut:
    _provider_or_404()
    sub = get_container().repo.get_subscription(user_id)
    p = billing.provider_for(get_container().settings, sub.provider) if sub else None
    if sub is None or p is None:
        # No subscription, or one bought through a provider this server no longer has
        # (a test payment once the sandbox is switched off): nothing to open.
        raise HTTPException(status_code=404, detail={
            "reason": "no_subscription",
            "message": _("There's no subscription to manage here."),
        })
    try:
        return ManageOut(url=p.manage_url(sub))
    except Exception:
        logger.exception("opening the customer page failed")
        raise _unavailable() from None


@router.post("/billing/webhooks/stripe")
async def stripe_webhook(
    request: Request, stripe_signature: str | None = Header(default=None),
) -> dict[str, bool]:
    from app.billing.stripe import StripeProvider

    c = get_container()
    if billing.provider_name(c.settings) != "stripe":
        raise HTTPException(status_code=404, detail={"reason": "payments_off"})
    raw = await request.body()
    p = StripeProvider(c.settings)
    if not p.verify(stripe_signature, raw):
        # The sandbox for admins' test payments posts to the same address.
        test = StripeProvider(c.settings, test=True) if billing.test_enabled(c.settings) else None
        if test is None or not test.verify(stripe_signature, raw):
            logger.warning("a Stripe webhook with a bad or stale signature was refused")
            raise HTTPException(status_code=400, detail={"reason": "bad_signature"})
        p = test
    try:
        event = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail={"reason": "bad_body"}) from None
    if isinstance(event, dict) and (paid := p.gift_paid(event)) is not None:
        # A gift (app/billing/gifts.py): nobody's purchase yet, stored with its code.
        from app.billing import gifts

        order, payment, buyer = paid
        stored = gifts.record_paid(c.repo, c.settings, p.name, order, payment, buyer)
        return {"ok": True, "applied": stored is not None}
    update = p.parse(event) if isinstance(event, dict) else None
    if update is not None and update.kind is billing.UpdateKind.refunded and update.order_id:
        from app.billing import gifts

        if gifts.refunded(c.repo, p.name, update.order_id):
            return {"ok": True, "applied": True}
    if update is not None and p.test and not _for_an_admin(c.repo, update):
        # The sandbox is not guarded like the live account (its keys sit in more hands):
        # what it says counts for admins only, so it can never give anyone else Coach.
        logger.warning("a Stripe test payment for someone who is not an admin was ignored")
        update = None
    if update is not None:
        _cancel_refunded(c.repo, p, update)
    applied = update is not None and billing.apply(c.repo, update)
    return {"ok": True, "applied": applied}


def _for_an_admin(repo: Repository, update: billing.BillingUpdate) -> bool:
    from app import roles

    owner = billing.owner_of(repo, update)
    return owner is not None and roles.is_admin(owner, repo)


def _cancel_refunded(repo: Repository, p: StripeProvider, update: billing.BillingUpdate) -> None:
    """A refunded monthly payment: cancel the subscription at Stripe before storing the
    refund, so nothing renews. If Stripe can't be reached, answer 502 and Stripe sends the
    event again later."""
    from app.billing.stripe import StripeError

    if repo.get_billing_event(update.provider, update.event_id) is not None:
        return
    sub = billing.refunded_subscription(repo, update)
    if sub is None or sub.state is SubscriptionState.cancelled:
        return
    try:
        p.cancel(sub)
    except StripeError as exc:
        logger.warning("a refunded subscription could not be cancelled at Stripe: %s", exc)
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
