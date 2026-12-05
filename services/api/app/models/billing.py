"""What a person paid for (payments plan, PR 2). Nothing here takes money: a payment
provider's adapter (`app.billing`) turns its webhooks into these rows, and the tier rule
reads them. Off by default (`BILLING_PROVIDER` unset): self-hosted servers never store any.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import Field

from .common import Base, new_id, utcnow


class SubscriptionState(str, Enum):
    active = "active"  # paid up: Coach
    past_due = "past_due"  # a renewal failed and the provider is retrying: still Coach
    paused = "paused"  # paused at the provider: no charge, Free until it resumes
    cancelled = "cancelled"  # ended: Coach until `current_period_end`, then Free


class Subscription(Base):
    """A person's monthly subscription, as the provider last told us. One per person."""

    user_id: str
    provider: str
    customer_id: str
    subscription_id: str
    state: SubscriptionState = SubscriptionState.active
    # The end of the month already paid for: a cancelled subscription keeps Coach until
    # then.
    current_period_end: datetime | None = None
    paused_at: datetime | None = None
    cancelled_at: datetime | None = None
    # When the provider says the latest event we applied happened: an older one arriving
    # late is ignored.
    last_event_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


def store_key(sub: Subscription) -> str:
    """A store subscription's own key: the store and its id there (one person can hold
    several, e.g. one at Apple and one at Google)."""
    return f"{sub.provider}:{sub.subscription_id}"


class CoachPass(Base):
    """A fixed offer (3, 6 or 12 months paid once): Coach from `starts_at` to `ends_at`,
    never renews. Stored passes from before fixed offers were one month long."""

    id: str = Field(default_factory=new_id)
    user_id: str
    provider: str
    order_id: str  # the provider's id for the purchase (a repeated webhook adds nothing)
    starts_at: datetime
    ends_at: datetime
    months: int = 1
    created_at: datetime = Field(default_factory=utcnow)


class BillingEvent(Base):
    """A provider webhook we applied, by its id: a repeated delivery does nothing twice.
    Holds no card or address data, only what kind of event it was and for whom."""

    provider: str
    event_id: str
    kind: str
    user_id: str | None = None
    received_at: datetime = Field(default_factory=utcnow)
