"""Payments, off by default (payments plan, PR 2).

Payments decide one thing: whether a person's tier is Coach. Everything downstream (the
allowance, the coach, the Free fallback) is unchanged. Our server is the source of truth:
a payment provider's adapter verifies the provider's webhooks and turns each one into a
`BillingUpdate`, and `apply()` stores it (`Subscription`, `CoachPass`), once per event id.

* **The switch.** `BILLING_PROVIDER` unset or "none": no payments at all (`enabled()` is
  False), nothing is ever stored here, and an admin gives plans by hand as before.
  Self-hosted servers stay this way unless their owner wants to charge with their own
  provider account. Provider adapters plug in by name (`PROVIDERS`): "stripe"
  (app.billing.stripe, with Managed Payments: Stripe is the seller).
* **The tier rule** (`pays()`, read by app.coach.allowance): Coach while a subscription
  is active or past due (the provider is retrying a failed renewal), while a cancelled
  one's paid month lasts, or while a fixed offer runs (3, 6 or 12 months paid once, never
  renewed; `OFFERS`). An admin's hand grant (`Membership.tier = coach`) still works on
  its own.
* **Prices** (`prices()`): what the Plan screen shows before anyone buys, read from the
  provider (set there, not here) and kept an hour (`PRICES_TTL`). When the
  provider can't be reached the screen shows no amount; the checkout still shows it.
* **Bought in the phone app** (`STORES`): Apple and Google sell the same things through
  their own payment systems (their rules for apps). Their updates use the store's name as
  `provider` and are kept next to the website's (`list_store_subscriptions`): someone can
  pay on the website and in the app at once, and each counts. Fixed offers from a store
  are passes like the website's.
* **Deleting the account** (`forget()`): the provider is asked to cancel first, so nobody
  is charged for an account that no longer exists; then our rows go. A store
  subscription can only be cancelled by the person in their phone's settings (the app
  says so before they delete).
"""

from __future__ import annotations

import calendar
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Protocol

from app import clock
from app.config import Settings
from app.data.repository import Repository
from app.models import BillingEvent, CoachPass, Subscription, SubscriptionState

logger = logging.getLogger("alpeak.billing")

OFF = ("", "none")
# What's on sale: the monthly subscription, and fixed offers paid once for a number of
# months (they never renew).
MONTHLY = "monthly"
OFFERS: dict[str, int] = {"months_3": 3, "months_6": 6, "months_12": 12}
KINDS = (MONTHLY, *OFFERS)
# Purchases made in the phone app: the store's name is the update's `provider`.
STORES = ("app_store", "play_store")
# Test payments (an admin buying through a sandbox): kept, but never real money.
TEST_PROVIDERS = ("stripe_test",)


class BillingConfigError(ValueError):
    """`BILLING_PROVIDER` names no known provider."""


class BillingProvider(Protocol):
    """What a payment provider's adapter does for us. Webhook parsing lives in the adapter's
    own route; these are the calls our side makes."""

    name: str

    def create_checkout(self, user_id: str, kind: str, new_year: bool = False) -> str:
        """Start a purchase of `kind` (one of `KINDS`) for `user_id`; returns the address
        of the provider's checkout page, where the app sends the person. `new_year`: the
        monthly subscription gets the New Year price (app.billing.new_year)."""
        ...

    def manage_url(self, sub: Subscription) -> str:
        """A one-time link to the provider's page where the person changes their card,
        reads receipts or cancels."""
        ...

    def cancel(self, sub: Subscription) -> None:
        """Stop the subscription at the provider now (no further charges)."""
        ...

    def free_payment(self, sub: Subscription, month_id: str) -> bool:
        """Make the next payment of `sub` free (app.billing.invites); asking again for the
        same `month_id` changes nothing. False when this isn't the moment: another price
        cut is still running, or the subscription is about to end."""
        ...

    def prices(self) -> dict[str, Price]:
        """The price of each thing on sale (`KINDS`) as the provider has it.
        Raises a RuntimeError (e.g. StripeError) when the provider can't answer."""
        ...


@dataclass(frozen=True)
class Price:
    amount_minor: int  # in the currency's smallest unit (900 = CHF 9.00)
    currency: str  # ISO 4217, e.g. "CHF"


PRICES_TTL = timedelta(hours=1)
_price_cache: dict[tuple, tuple[datetime, dict[str, Price]]] = {}


def prices(settings: Settings, now: datetime | None = None) -> dict[str, Price]:
    """What's on sale and for how much; {} while payments are off or the provider can't
    be reached (a failure isn't kept, so the next look tries again)."""
    p = provider(settings)
    if p is None:
        return {}
    now = now or clock.now()
    key = (p.name, settings.stripe_api_url, settings.stripe_price_monthly,
           settings.stripe_price_3_months, settings.stripe_price_6_months,
           settings.stripe_price_12_months)
    hit = _price_cache.get(key)
    if hit is not None and now - hit[0] < PRICES_TTL:
        return hit[1]
    try:
        found = p.prices()
    except RuntimeError as exc:  # a provider error (StripeError): no amount shown
        logger.warning("reading prices from %s failed: %s", p.name, exc)
        return {}
    _price_cache[key] = (now, found)
    return found


def _stripe(settings: Settings) -> BillingProvider:
    from app.billing.stripe import StripeProvider

    return StripeProvider(settings)


# Adapters by `BILLING_PROVIDER` name: a factory taking the settings.
PROVIDERS: dict[str, Callable[[Settings], BillingProvider]] = {"stripe": _stripe}


def provider_name(settings: Settings) -> str:
    """The configured provider's name, "" when payments are off. Raises on a name no
    adapter answers to, so a typo fails at start-up instead of silently charging nobody."""
    name = (settings.billing_provider or "").strip().lower()
    if name in OFF:
        return ""
    if name not in PROVIDERS:
        raise BillingConfigError(
            f"BILLING_PROVIDER={name!r} is not a payment provider this server knows "
            f"(known: none{''.join(', ' + p for p in sorted(PROVIDERS))})")
    return name


def enabled(settings: Settings) -> bool:
    return provider_name(settings) != ""


def provider(settings: Settings) -> BillingProvider | None:
    name = provider_name(settings)
    return PROVIDERS[name](settings) if name else None


def test_enabled(settings: Settings) -> bool:
    """Can admins make test payments here (a Stripe sandbox next to the live account)?"""
    from app.billing import stripe

    return enabled(settings) and stripe.test_enabled(settings)


def test_provider(settings: Settings) -> BillingProvider | None:
    """The sandbox that test payments go through, None where there is none."""
    from app.billing.stripe import StripeProvider

    return StripeProvider(settings, test=True) if test_enabled(settings) else None


def provider_for(settings: Settings, name: str) -> BillingProvider | None:
    """The adapter that handles what was bought through `name` (the live provider, or
    the sandbox for a test payment); None when this server has no such provider now."""
    live = provider(settings) if enabled(settings) else None
    if live is not None and live.name == name:
        return live
    test = test_provider(settings)
    return test if test is not None and test.name == name else None


# --- what the provider told us --------------------------------------------------------


class UpdateKind(str, Enum):
    subscription = "subscription"  # created or changed: state, period end
    pass_bought = "pass_bought"  # a fixed offer (`months` long) was paid
    pass_refunded = "pass_refunded"  # the store refunded a fixed offer: it ends now
    # A website payment went back in full (refund policy): the fixed offer it paid for
    # (`order_id`) ends now, or else the subscription of the customer who paid
    # (`customer_id`) ends now. The webhook cancels that subscription at the provider
    # first (`refunded_subscription`), so nothing renews.
    refunded = "refunded"


@dataclass(frozen=True)
class BillingUpdate:
    """One provider webhook, in our words. `user_id` comes from the checkout's own data
    (we pass it when opening checkout); later events about the same subscription may lack
    it and are matched by `subscription_id`."""

    provider: str
    event_id: str
    kind: UpdateKind
    user_id: str | None = None
    customer_id: str = ""
    subscription_id: str = ""
    state: SubscriptionState | None = None
    current_period_end: datetime | None = None
    order_id: str = ""
    months: int = 0  # a fixed offer's length
    occurred_at: datetime | None = None


def refunded_pass(repo: Repository, update: BillingUpdate) -> CoachPass | None:
    """The fixed offer a refund paid for, if it was one."""
    if not update.order_id:
        return None
    return next((p for p in repo.list_passes()
                 if p.provider == update.provider and p.order_id == update.order_id), None)


def refunded_subscription(repo: Repository, update: BillingUpdate) -> Subscription | None:
    """The website subscription a refund ends: when the refunded payment wasn't for a
    fixed offer, the subscription of the customer who paid it."""
    if update.kind is not UpdateKind.refunded or refunded_pass(repo, update) is not None:
        return None
    if not update.customer_id:
        return None
    return next((s for s in repo.list_subscriptions()
                 if s.provider == update.provider and s.customer_id == update.customer_id), None)


def owner_of(repo: Repository, update: BillingUpdate) -> str | None:
    """Whose purchase `update` is about, None when it names nobody we know."""
    if update.user_id:
        return update.user_id
    if update.kind is UpdateKind.refunded:
        found = refunded_pass(repo, update) or refunded_subscription(repo, update)
        return found.user_id if found is not None else None
    if update.subscription_id:
        subs = (repo.list_store_subscriptions() if update.provider in STORES
                else repo.list_subscriptions())
        for s in subs:
            if s.provider == update.provider and s.subscription_id == update.subscription_id:
                return s.user_id
    return None


def apply(repo: Repository, update: BillingUpdate, now: datetime | None = None) -> bool:
    """Store what `update` says. False when it was already applied, or names nobody we
    know (logged; the provider's retry won't help, so it isn't an error to them)."""
    now = now or clock.now()
    if repo.get_billing_event(update.provider, update.event_id) is not None:
        return False
    user_id = owner_of(repo, update)
    if user_id is None:
        logger.warning("a %s billing event names no known person", update.provider)
        return False
    accounts = repo.accounts_for_user(user_id)
    if accounts and all(a.deleted_at is not None for a in accounts):
        # The account is gone (its subscription was cancelled then): a late event about
        # it must not bring rows back.
        logger.info("a %s billing event for a deleted account was dropped", update.provider)
        return False
    if update.kind is UpdateKind.subscription:
        _apply_subscription(repo, user_id, update, now)
    elif update.kind is UpdateKind.pass_bought:
        _apply_pass(repo, user_id, update, now)
    elif update.kind is UpdateKind.pass_refunded:
        _end_pass(repo, user_id, update, now)
    elif update.kind is UpdateKind.refunded:
        _apply_refund(repo, user_id, update, now)
    repo.save_billing_event(BillingEvent(
        provider=update.provider, event_id=update.event_id, kind=update.kind.value,
        user_id=user_id, received_at=now))
    return True


def _apply_subscription(repo: Repository, user_id: str, u: BillingUpdate, now: datetime) -> None:
    store = u.provider in STORES
    if store:
        sub = next((s for s in repo.list_store_subscriptions(user_id)
                    if s.provider == u.provider and s.subscription_id == u.subscription_id), None)
    else:
        sub = repo.get_subscription(user_id)
    if sub is None or sub.subscription_id != u.subscription_id:
        sub = Subscription(user_id=user_id, provider=u.provider, customer_id=u.customer_id,
                           subscription_id=u.subscription_id, created_at=now)
    elif (u.occurred_at is not None and sub.last_event_at is not None
          and _aware(u.occurred_at) < _aware(sub.last_event_at)):
        # Delivered out of order: older news than what we hold changes nothing.
        return
    if u.occurred_at is not None:
        sub.last_event_at = u.occurred_at
    # A subscription id belongs to one account: news from the sandbox marks it a test
    # purchase, even one stored before test payments existed.
    sub.provider = u.provider
    state = u.state or sub.state
    if state is SubscriptionState.paused and sub.state is not SubscriptionState.paused:
        sub.paused_at = now
    if state is not SubscriptionState.paused:
        sub.paused_at = None
    if state is SubscriptionState.cancelled and sub.cancelled_at is None:
        sub.cancelled_at = now
    sub.state = state
    sub.customer_id = u.customer_id or sub.customer_id
    sub.current_period_end = u.current_period_end or sub.current_period_end
    sub.updated_at = now
    if store:
        repo.save_store_subscription(sub)
    else:
        repo.save_subscription(sub)


def _apply_pass(repo: Repository, user_id: str, u: BillingUpdate, now: datetime) -> None:
    """A fixed offer starts now, or when the running one ends (buying another extends it)."""
    if any(p.order_id == u.order_id and p.provider == u.provider
           for p in repo.list_passes(user_id)):
        return
    start = max([now, *(_aware(p.ends_at) for p in repo.list_passes(user_id))])
    # The purchase is the row's own key: the same purchase arriving twice at the same
    # moment (two events, or one delivered twice) still makes one offer, not two.
    repo.save_pass(CoachPass(id=f"{u.provider}:{u.order_id}", user_id=user_id,
                             provider=u.provider, order_id=u.order_id, starts_at=start, ends_at=add_months(start, u.months),
                             months=u.months, created_at=now))


def _end_pass(repo: Repository, user_id: str, u: BillingUpdate, now: datetime) -> None:
    """A refunded fixed offer gives no more Coach: it ends now (or never starts), and the
    offers queued after it move up by the time it no longer covers."""
    passes = repo.list_passes(user_id)
    gone = next((p for p in passes if p.order_id == u.order_id and p.provider == u.provider), None)
    if gone is None:
        return
    start, end = _aware(gone.starts_at), _aware(gone.ends_at)
    new_end = min(end, max(now, start))
    removed = end - new_end
    gone.ends_at = new_end
    repo.save_pass(gone)
    if removed > timedelta(0):
        for p in passes:
            if p is not gone and _aware(p.starts_at) >= end:
                p.starts_at = _aware(p.starts_at) - removed
                p.ends_at = _aware(p.ends_at) - removed
                repo.save_pass(p)


def _apply_refund(repo: Repository, user_id: str, u: BillingUpdate, now: datetime) -> None:
    """A whole payment went back: what it paid for ends now."""
    if refunded_pass(repo, u) is not None:
        _end_pass(repo, user_id, u, now)
        return
    sub = refunded_subscription(repo, u)
    if sub is None:
        return
    sub.state = SubscriptionState.cancelled
    sub.cancelled_at = sub.cancelled_at or now
    sub.current_period_end = now
    sub.updated_at = now
    if u.occurred_at is not None:
        sub.last_event_at = u.occurred_at
    repo.save_subscription(sub)


def add_months(start: datetime, months: int) -> datetime:
    """The same day `months` later (the month's last day when it has no such day)."""
    month0 = start.month - 1 + months
    year, month = start.year + month0 // 12, month0 % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return start.replace(year=year, month=month, day=day)


# --- the tier rule ----------------------------------------------------------------------


def subscription_pays(sub: Subscription | None, now: datetime) -> bool:
    if sub is None:
        return False
    if sub.state in (SubscriptionState.active, SubscriptionState.past_due):
        return True
    if sub.state is SubscriptionState.cancelled and sub.current_period_end is not None:
        return _aware(sub.current_period_end) > now
    return False


def pass_ends_at(repo: Repository, user_id: str, now: datetime) -> datetime | None:
    """When the running fixed offer (or the last of offers bought back to back) ends;
    None when none runs now."""
    running = [p for p in repo.list_passes(user_id)
               if _aware(p.starts_at) <= now < _aware(p.ends_at)]
    if not running:
        return None
    return max(_aware(p.ends_at) for p in repo.list_passes(user_id))


def store_subscription(repo: Repository, user_id: str, now: datetime) -> Subscription | None:
    """The phone-app subscription that pays for `user_id` now (the latest when several
    do), or None."""
    paying = [s for s in repo.list_store_subscriptions(user_id) if subscription_pays(s, now)]
    return paying[-1] if paying else None


def pays(repo: Repository, user_id: str, now: datetime | None = None) -> bool:
    """Is `user_id` on Coach because they paid (subscription or fixed offer, on the
    website or in the phone app)?"""
    now = now or clock.now()
    return (subscription_pays(repo.get_subscription(user_id), now)
            or store_subscription(repo, user_id, now) is not None
            or pass_ends_at(repo, user_id, now) is not None)


# --- account deletion -------------------------------------------------------------------


def forget(repo: Repository, settings: Settings, user_id: str) -> None:
    """The account is being deleted: cancel at the provider, then drop our rows. Event
    ids stay (no personal data; they keep a late repeat of a webhook from re-creating a
    subscription)."""
    sub = repo.get_subscription(user_id)
    if sub is not None and sub.state is not SubscriptionState.cancelled:
        p = provider_for(settings, sub.provider)
        if p is not None:
            p.cancel(sub)
        else:
            logger.warning("a deleted account's %s subscription could not be cancelled here",
                           sub.provider)
    for s in repo.list_store_subscriptions(user_id):
        if subscription_pays(s, now()) and s.state is not SubscriptionState.cancelled:
            # Only the person can stop it, in their phone's settings.
            logger.info("a deleted account still has a %s subscription", s.provider)
    repo.delete_subscription(user_id)
    repo.delete_store_subscriptions(user_id)
    repo.delete_passes(user_id)
    # A gift they redeemed: the person it was for is gone, so are their name and address.
    for g in repo.list_gifts():
        if g.redeemed_by == user_id:
            repo.save_gift(g.model_copy(update={"to_email": "", "to_name": "", "message": "",
                                                "redeemed_by": "deleted"}))


def now() -> datetime:
    return clock.now()


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
