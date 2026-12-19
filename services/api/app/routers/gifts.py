"""Give Alpeak (app/billing/gifts.py).

* GET /gifts/config — public: whether gifts are on sale, and the price of each.
* POST /gifts/checkout — public (the buyer needn't have an account): start buying a gift;
  answers the provider's checkout page. 404 while gifts aren't on sale. Limited per client
  address, like the waiting list.
* POST /gifts/redeem — signed in: turn a code into months of Coach.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import billing, clock, i18n
from app.auth import get_user_id
from app.billing import gifts
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free

logger = logging.getLogger("alpeak.gifts")
# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])
_ = i18n._

PER_CLIENT = 10  # checkouts started per client address an hour
WINDOW_S = 3600.0
_lock = threading.Lock()
_recent: dict[str, deque[float]] = {}


def _allow(client: str, now: float) -> bool:
    with _lock:
        hits = _recent.setdefault(client, deque())
        while hits and now - hits[0] > WINDOW_S:
            hits.popleft()
        if len(hits) >= PER_CLIENT:
            return False
        hits.append(now)
        if len(_recent) > 10_000:
            for k in [k for k, v in _recent.items() if not v or now - v[-1] > WINDOW_S]:
                del _recent[k]
        return True


def reset_rate_limit() -> None:
    with _lock:
        _recent.clear()


class GiftPriceOut(BaseModel):
    kind: str
    months: int
    amount_minor: int | None = None
    currency: str | None = None


class GiftConfigOut(BaseModel):
    on_sale: bool
    prices: list[GiftPriceOut] = []
    latest_send_on: str | None = None


@router.get("/gifts/config", response_model=GiftConfigOut)
def gift_config() -> GiftConfigOut:
    c = get_container()
    if not gifts.on_sale(c.repo, c.settings):
        return GiftConfigOut(on_sale=False)
    found = billing.prices(c.settings)
    out = []
    for kind, months in billing.OFFERS.items():
        p = found.get(kind)
        out.append(GiftPriceOut(kind=kind, months=months,
                                amount_minor=p.amount_minor if p else None,
                                currency=p.currency if p else None))
    return GiftConfigOut(on_sale=True, prices=out,
                         latest_send_on=gifts.latest_send_day(clock.today()).isoformat())


class GiftCheckoutIn(BaseModel):
    kind: Literal["months_3", "months_6", "months_12"]
    to_email: str = Field(max_length=254)
    to_name: str = Field(default="", max_length=gifts.MAX_NAME)
    from_name: str = Field(default="", max_length=gifts.MAX_NAME)
    message: str = Field(default="", max_length=gifts.MAX_MESSAGE)
    send_on: date | None = None  # None: today


class GiftCheckoutOut(BaseModel):
    pay_url: str


@router.post("/gifts/checkout", response_model=GiftCheckoutOut)
def gift_checkout(body: GiftCheckoutIn, request: Request) -> GiftCheckoutOut:
    from app.billing.stripe import StripeProvider
    from app.routers.waitlist import client_address, valid_email

    c = get_container()
    if not gifts.on_sale(c.repo, c.settings):
        raise HTTPException(status_code=404, detail={"reason": "gifts_off"})
    email = body.to_email.strip().lower()
    if not valid_email(email):
        raise HTTPException(status_code=422, detail={
            "reason": "bad_email", "message": _("Check the email address.")})
    today = clock.today()
    send_on = body.send_on or today
    if send_on < today or send_on > gifts.latest_send_day(today):
        raise HTTPException(status_code=422, detail={
            "reason": "bad_day", "message": _("Pick a day in the next two months.")})
    if not _allow(client_address(request), time.monotonic()):
        raise HTTPException(status_code=429, detail={
            "reason": "too_many", "message": _("Too many tries. Please wait a little.")})
    order = gifts.Order(kind=body.kind, to_email=email, send_on=send_on,
                        to_name=" ".join(body.to_name.split()),
                        from_name=" ".join(body.from_name.split()),
                        message=body.message.strip(), locale=i18n.current())
    try:
        url = StripeProvider(c.settings).create_gift_checkout(order)
    except Exception:
        logger.exception("starting a gift checkout failed")
        raise HTTPException(status_code=502, detail={
            "reason": "payments_unavailable",
            "message": _("Payments aren't available right now. Please try again in a few "
                         "minutes."),
        }) from None
    return GiftCheckoutOut(pay_url=url)


class RedeemIn(BaseModel):
    code: str = Field(max_length=40)


class RedeemOut(BaseModel):
    months: int
    starts_on: str
    ends_on: str


@router.post("/gifts/redeem", response_model=RedeemOut)
def gift_redeem(body: RedeemIn, user_id: str = Depends(get_user_id)) -> RedeemOut:
    c = get_container()
    try:
        p = gifts.redeem(c.repo, user_id, body.code)
    except gifts.RedeemError as exc:
        message = {
            "used": _("This gift code has already been used."),
            "refunded": _("This gift code was refunded, so it no longer works."),
        }.get(exc.reason, _("We couldn't find that gift code. Check it and try again."))
        raise HTTPException(status_code=404 if exc.reason == "not_found" else 409,
                            detail={"reason": exc.reason, "message": message}) from None
    return RedeemOut(months=p.months, starts_on=p.starts_at.date().isoformat(),
                     ends_on=p.ends_at.date().isoformat())
