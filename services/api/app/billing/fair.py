"""Fair pricing: nobody pays for a month they didn't use (payments plan, PR 5).

The promise on the pricing page, as rules the scheduler and sign-in keep:

* **Pause.** A monthly membership whose person hasn't used the app for a month
  (app.coach.use_clock: opening the app, logging, talking to the coach; a watch syncing
  doesn't count) is paused at the provider, so nothing more is charged.
* **Refund.** If the latest charge came after their last use, that month went unused
  from its first day, and the whole charge is given back. A month they used part of is
  theirs; it isn't refunded.
* **Resume.** When they come back, the membership starts again by itself: at their first
  request after the month away (`on_return`, in the background so the request doesn't
  wait) and, as a safety net, at the scheduler's next hourly look (`upkeep`). A new paid
  month starts that day.

Only memberships we paused this way resume by themselves (`Subscription.idle_paused`); a
cancelled one stays cancelled. While paused the person is on Free (app.billing.pays).
Provider calls can fail: each step is retried at the next hourly look (the refund too,
until `refunded_charge` holds it), and one person's failure never stops the others.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime

from app.billing import provider
from app.coach import use_clock
from app.config import Settings
from app.data.repository import Repository
from app.models import Subscription, SubscriptionState

logger = logging.getLogger("ai-gym-coach.billing.fair")


def upkeep(repo: Repository, settings: Settings, now: datetime | None = None) -> None:
    """Pause, refund and resume what's due for everyone (the scheduler, hourly)."""
    p = provider(settings)
    if p is None:
        return
    now = now or datetime.now(UTC)
    for sub in repo.list_subscriptions():
        if sub.provider != p.name:
            continue
        try:
            _keep(repo, p, sub, now)
        except RuntimeError as exc:  # a provider error: tried again at the next look
            logger.warning("fair-pricing upkeep for a membership failed: %s", exc)


def _keep(repo: Repository, p, sub: Subscription, now: datetime) -> None:
    idle = use_clock.is_idle(repo, sub.user_id, now)
    if sub.state is SubscriptionState.active and idle:
        p.pause(sub)
        sub.state, sub.idle_paused, sub.paused_at = SubscriptionState.paused, True, now
        _save(repo, sub, now)
        logger.info("paused a membership unused for a month")
    if sub.state is SubscriptionState.paused and sub.idle_paused:
        if idle:
            _refund_unused_month(repo, p, sub, now)
        else:
            _resume(repo, p, sub, now)


def _refund_unused_month(repo: Repository, p, sub: Subscription, now: datetime) -> None:
    charge = p.latest_charge(sub)
    if charge is None or charge.id == sub.refunded_charge:
        return
    last = use_clock.last_used(repo, sub.user_id)
    if last is not None and last >= _aware(charge.billed_at):
        return  # they used part of that month: it's theirs
    p.refund(charge.id)
    sub.refunded_charge = charge.id
    _save(repo, sub, now)
    logger.info("refunded an unused month")


def _resume(repo: Repository, p, sub: Subscription, now: datetime) -> None:
    p.resume(sub)
    sub.state, sub.idle_paused, sub.paused_at = SubscriptionState.active, False, None
    _save(repo, sub, now)
    logger.info("resumed a membership: the person is back")


def resume_if_back(repo: Repository, settings: Settings, user_id: str,
                   now: datetime | None = None) -> bool:
    """Start `user_id`'s membership again if we paused it while they were away and they
    are back. True when it was resumed."""
    p = provider(settings)
    sub = repo.get_subscription(user_id)
    if p is None or sub is None or sub.provider != p.name:
        return False
    if not (sub.state is SubscriptionState.paused and sub.idle_paused):
        return False
    now = now or datetime.now(UTC)
    if use_clock.is_idle(repo, user_id, now):
        return False
    try:
        _resume(repo, p, sub, now)
    except RuntimeError as exc:
        logger.warning("resuming a membership failed (retried hourly): %s", exc)
        return False
    return True


def on_return(repo: Repository, settings: Settings, user_id: str) -> None:
    """The person's first request after a month away: resume in the background."""
    threading.Thread(target=resume_if_back, args=(repo, settings, user_id),
                     name="fair-pricing-resume", daemon=True).start()


def _save(repo: Repository, sub: Subscription, now: datetime) -> None:
    # `last_event_at` stays the provider's: its own event about this change (paused,
    # resumed, with the new paid month) must still apply when it arrives.
    sub.updated_at = now
    repo.save_subscription(sub)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
