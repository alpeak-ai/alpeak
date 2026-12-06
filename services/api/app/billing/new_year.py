"""The New Year offer: people who join by 31 January 2027 pay 5 instead of 8 a month for
the first 3 months of the monthly subscription.

* **Who gets it** (`eligible()`): the account was made by the end of 31 January (Zurich
  time), the person never had a website subscription before, and they start it by
  `CLAIM_BY`, which leaves room for the 30-day free trial to run out first. Fixed offers
  (3, 6 or 12 months paid once) keep their price.
* **How** (app.billing.stripe): the checkout carries one Stripe coupon, `COUPON_ID`,
  3.00 off in EUR and CHF for 3 months. The adapter creates the coupon the first time it
  is needed, so there is nothing to set up by hand, and the coupon stops itself at
  `CLAIM_BY` (`redeem_by`).
* **What people see** (/me/plan `offer`): the Membership sheet shows the lower price
  next to the usual one while the person is eligible.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.data.repository import Repository

COUPON_ID = "new-year-2027"
AMOUNT_OFF_MINOR = 300  # 8.00 -> 5.00
MONTHS = 3
CURRENCIES = ("eur", "chf")
# The end of 31 January in Zurich: an account made before then is in.
JOIN_BY = datetime(2027, 2, 1, tzinfo=ZoneInfo("Europe/Zurich"))
LAST_JOIN_DAY = date(2027, 1, 31)
# The latest a subscription can start with the offer: a trial begun on the last day
# ends 30 days later, plus a month to decide.
CLAIM_BY = JOIN_BY + timedelta(days=60)


@dataclass(frozen=True)
class Offer:
    amount_off_minor: int
    months: int
    join_by: date  # the last day to join


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def eligible(repo: Repository, user_id: str, now: datetime) -> bool:
    if _aware(now) >= CLAIM_BY:
        return False
    if repo.get_subscription(user_id) is not None:
        return False  # had one before: the offer is for a first subscription
    accounts = repo.accounts_for_user(user_id)
    if not accounts:
        return False
    joined = min(_aware(a.created_at) for a in accounts)
    return joined < JOIN_BY


def offer_for(repo: Repository, user_id: str, now: datetime) -> Offer | None:
    """What the Membership sheet shows, None when the person doesn't get the offer."""
    if not eligible(repo, user_id, now):
        return None
    return Offer(amount_off_minor=AMOUNT_OFF_MINOR, months=MONTHS, join_by=LAST_JOIN_DAY)


def coupon_params() -> dict:
    """The coupon as Stripe's API takes it (POST /v1/coupons)."""
    return {
        "id": COUPON_ID,
        "name": "New Year",
        "amount_off": AMOUNT_OFF_MINOR,
        "currency": CURRENCIES[0],
        "currency_options": {c: {"amount_off": AMOUNT_OFF_MINOR} for c in CURRENCIES[1:]},
        "duration": "repeating",
        "duration_in_months": MONTHS,
        "redeem_by": int(CLAIM_BY.timestamp()),
    }
