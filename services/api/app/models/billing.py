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
    paused = "paused"  # a month without use (fair pricing): no charge, Free until they're back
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
    # Fair pricing (app.billing.fair): we paused it because the person hadn't used the app
    # for a month, so it starts again when they come back.
    idle_paused: bool = False
    # The provider's id of the last charge we refunded because that month went unused.
    refunded_charge: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class CoachPass(Base):
    """A one-month pass: Coach from `starts_at` to `ends_at`, never renews."""

    id: str = Field(default_factory=new_id)
    user_id: str
    provider: str
    order_id: str  # the provider's id for the purchase (a repeated webhook adds nothing)
    starts_at: datetime
    ends_at: datetime
    created_at: datetime = Field(default_factory=utcnow)


class BillingEvent(Base):
    """A provider webhook we applied, by its id: a repeated delivery does nothing twice.
    Holds no card or address data, only what kind of event it was and for whom."""

    provider: str
    event_id: str
    kind: str
    user_id: str | None = None
    received_at: datetime = Field(default_factory=utcnow)
