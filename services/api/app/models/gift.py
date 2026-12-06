from __future__ import annotations

from datetime import date, datetime

from pydantic import Field

from .common import Base, utcnow


class Gift(Base):
    """Months of Alpeak bought for someone else (app/billing/gifts.py).

    Paid once through the payment provider like a fixed offer; the code goes to the
    recipient by email on `send_on`, and whoever redeems it gets that many months of Coach.
    Keyed by `code`. `order_id` is the provider's payment: a full refund before the code is
    redeemed makes it unusable (`refunded_at`); after, the months it gave end, like any
    refunded fixed offer (the pass is stored under the same provider and order id).
    """

    code: str
    kind: str  # one of app.billing.OFFERS
    months: int
    provider: str
    order_id: str
    buyer_email: str = ""
    to_email: str
    to_name: str = ""
    from_name: str = ""
    message: str = ""
    send_on: date
    locale: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    sent_at: datetime | None = None
    redeemed_by: str | None = None
    redeemed_at: datetime | None = None
    refunded_at: datetime | None = None
