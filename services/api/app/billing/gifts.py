"""Give Alpeak: 3, 6 or 12 months bought for someone else, sent as a code on a chosen day.

* **The switch.** Gifts are on sale only while payments are on (Stripe) and an admin has
  turned them on in Admin (`JoinConfig.gifts`, off by default): the gift page says they
  aren't on sale otherwise.
* **Buying** (`checkout`): anyone, signed in or not, picks how many months, the
  recipient's email and name, their own name, a short message and the day it should
  arrive (today up to `MAX_DAYS_AHEAD`). The provider's checkout takes the payment; the
  same one-time prices as the fixed offers, so a gift costs what the months cost.
  Everything we need rides in the checkout's metadata, written by our server only.
* **Paid** (`record_paid`, from the provider's webhook): a `Gift` with a fresh code is
  stored once per payment, and the buyer gets an email with the code and the day it will
  arrive (their copy, in case it's needed sooner).
* **Sent** (`send_due`, daily): on the chosen day the recipient gets the email with the
  code and a link that opens it in the app. Their address is put on the waiting list as
  invited, so signing in with it gets them in while sign-ups are closed
  (app.coach.access).
* **Redeemed** (`redeem`): a signed-in person types the code or opens the link; the months
  start when their free trial and any months they already have end. Stored as a fixed
  offer under the payment's provider and order id, so a full refund ends it like any
  other (app.billing). Refunded before anyone redeemed it, the code stops working
  (`refunded`). Test gifts (bought through the sandbox) count only for admins.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from app import i18n, mail
from app.billing import OFFERS, TEST_PROVIDERS, add_months
from app.config import Settings
from app.data.repository import Repository
from app.models import CoachPass, Gift, MailKind, WaitlistEntry

logger = logging.getLogger("alpeak.gifts")

MAX_DAYS_AHEAD = 60
MAX_MESSAGE = 300  # Stripe keeps metadata values up to 500 characters
MAX_NAME = 60
# No 0/O, 1/I/L: read aloud or typed from an email without mistakes.
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def on_sale(repo: Repository, settings: Settings) -> bool:
    from app import billing
    from app.coach import access

    return billing.provider_name(settings) == "stripe" and access.join_config(repo).gifts


def new_code() -> str:
    """'K7QM-3XRA-PW9T': 12 characters, about 59 bits."""
    raw = "".join(secrets.choice(ALPHABET) for _ in range(12))
    return "-".join(raw[i:i + 4] for i in range(0, 12, 4))


def normal_code(text: str) -> str:
    """What someone typed, as stored: upper case, dashes where they belong."""
    raw = "".join(c for c in text.upper() if c.isalnum())
    return "-".join(raw[i:i + 4] for i in range(0, len(raw), 4))


@dataclass(frozen=True)
class Order:
    """What the buyer filled in on the gift page."""

    kind: str
    to_email: str
    send_on: date
    to_name: str = ""
    from_name: str = ""
    message: str = ""
    locale: str | None = None

    def metadata(self) -> dict[str, str]:
        return {"gift": "1", "kind": self.kind, "to_email": self.to_email,
                "send_on": self.send_on.isoformat(), "to_name": self.to_name,
                "from_name": self.from_name, "message": self.message,
                "locale": self.locale or ""}


def order_from(metadata: Any) -> Order | None:
    """The order our checkout wrote, None when the metadata isn't a gift's."""
    if not isinstance(metadata, dict) or metadata.get("gift") != "1":
        return None
    kind = metadata.get("kind")
    try:
        send_on = date.fromisoformat(str(metadata.get("send_on") or ""))
    except ValueError:
        return None
    to_email = str(metadata.get("to_email") or "").strip().lower()
    if kind not in OFFERS or not to_email:
        return None
    return Order(kind=str(kind), to_email=to_email, send_on=send_on,
                 to_name=str(metadata.get("to_name") or "")[:MAX_NAME],
                 from_name=str(metadata.get("from_name") or "")[:MAX_NAME],
                 message=str(metadata.get("message") or "")[:MAX_MESSAGE],
                 locale=str(metadata.get("locale") or "") or None)


def record_paid(repo: Repository, settings: Settings, provider: str, order: Order,
                order_id: str, buyer_email: str, today: date | None = None,
                now: datetime | None = None) -> Gift | None:
    """Store the gift a payment bought (once per payment) and email the buyer. Sends the
    recipient's email now when the day has come. None when it was already stored."""
    if any(g.provider == provider and g.order_id == order_id for g in repo.list_gifts()):
        return None
    now = now or datetime.now(UTC)
    code = new_code()
    while repo.get_gift(code) is not None:
        code = new_code()
    gift = repo.save_gift(Gift(
        code=code, kind=order.kind, months=OFFERS[order.kind], provider=provider,
        order_id=order_id, buyer_email=buyer_email.strip().lower(), to_email=order.to_email,
        to_name=order.to_name, from_name=order.from_name, message=order.message,
        send_on=order.send_on, locale=order.locale, created_at=now))
    _mail(settings, repo, MailKind.gift_receipt, gift.buyer_email, *buyer_email_words(settings, gift))
    send_due(repo, settings, today or now.date(), now=now)
    return repo.get_gift(code)


def send_due(repo: Repository, settings: Settings, today: date,
             now: datetime | None = None) -> int:
    """Email each gift whose day has come and that hasn't gone yet. How many went."""
    now = now or datetime.now(UTC)
    sent = 0
    for gift in repo.list_gifts():
        if gift.sent_at is not None or gift.refunded_at is not None or gift.send_on > today:
            continue
        if not _mail(settings, repo, MailKind.gift, gift.to_email, *recipient_email_words(settings, gift)):
            continue
        _invite(repo, gift.to_email, now)
        gift.sent_at = now
        repo.save_gift(gift)
        sent += 1
    return sent


def _invite(repo: Repository, email: str, now: datetime) -> None:
    """Their first sign-in with this address gets in, even while sign-ups are closed."""
    if any(a.email and a.email.strip().lower() == email and a.deleted_at is None
           for a in repo.list_accounts()):
        return  # already a member
    entry = next((e for e in repo.list_waitlist() if e.email == email), None)
    if entry is None:
        entry = WaitlistEntry(email=email, created_at=now)
    if entry.invited_at is None:
        entry.invited_at = now
        repo.save_waitlist_entry(entry)


class RedeemError(ValueError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason  # not_found, used, refunded


def redeem(repo: Repository, user_id: str, text: str, now: datetime | None = None) -> CoachPass:
    """Give `user_id` the gift's months. Raises RedeemError."""
    from app import roles

    now = now or datetime.now(UTC)
    gift = repo.get_gift(normal_code(text))
    if gift is None or (gift.provider in TEST_PROVIDERS and not roles.is_admin(user_id, repo)):
        raise RedeemError("not_found")
    if gift.refunded_at is not None:
        raise RedeemError("refunded")
    if gift.redeemed_by is not None:
        if gift.redeemed_by == user_id:
            found = next((p for p in repo.list_passes(user_id) if p.order_id == gift.order_id
                          and p.provider == gift.provider), None)
            if found is not None:
                return found
        raise RedeemError("used")
    start = max([now, _trial_end(repo, user_id),
                 *(_aware(p.ends_at) for p in repo.list_passes(user_id))])
    coach_pass = repo.save_pass(CoachPass(
        id=f"{gift.provider}:{gift.order_id}", user_id=user_id, provider=gift.provider,
        order_id=gift.order_id, starts_at=start, ends_at=add_months(start, gift.months),
        months=gift.months, created_at=now))
    gift.redeemed_by = user_id
    gift.redeemed_at = now
    repo.save_gift(gift)
    return coach_pass


def refunded(repo: Repository, provider: str, order_id: str, now: datetime | None = None) -> bool:
    """A gift's payment went back in full: an unredeemed code stops working. True when
    it was a gift nobody had redeemed (a redeemed one ends through its fixed offer)."""
    gift = next((g for g in repo.list_gifts()
                 if g.provider == provider and g.order_id == order_id), None)
    if gift is None or gift.redeemed_by is not None or gift.refunded_at is not None:
        return False
    gift.refunded_at = now or datetime.now(UTC)
    repo.save_gift(gift)
    return True


# ---------------------------------------------------------------------------------- emails


def months_words(months: int) -> str:
    return i18n.ngettext("{n} month of Alpeak", "{n} months of Alpeak", months)


def redeem_url(settings: Settings, code: str) -> str:
    return f"{settings.public_url.rstrip('/')}/gift?code={code}"


def buyer_email_words(settings: Settings, gift: Gift) -> tuple[str, str]:
    """(subject, body) for the buyer, in the language of the gift page."""
    from app.coach.session_edit import day_label

    with i18n.use(gift.locale):
        who = gift.to_name or gift.to_email
        when = (i18n._("It goes to {who} today.", who=who) if gift.send_on <= gift.created_at.date()
                else i18n._("We'll email it to {who} on {day}.", who=who,
                            day=day_label(gift.send_on)))
        body = "\n\n".join([
            i18n._("Thanks for giving {months}.", months=months_words(gift.months)),
            when,
            i18n._("Your copy of the code, in case you'd rather hand it over yourself:")
            + f"\n{gift.code}\n" + redeem_url(settings, gift.code),
            i18n._("You're getting this email because you bought an Alpeak gift."),
        ])
        return i18n._("Your Alpeak gift"), body


def _quoted(words: str, locale: str | None) -> str:
    """The giver's words in the quotation marks of the reader's language."""
    lang = (locale or "")[:2]
    if lang == "fr":
        return f"« {words} »"
    if lang == "de":
        return f"„{words}“"
    return f"“{words}”"


def recipient_email_words(settings: Settings, gift: Gift) -> tuple[str, str]:
    """(subject, body) for the person it's for."""
    with i18n.use(gift.locale):
        subject = (i18n._("{name} gave you {months}", name=gift.from_name,
                          months=months_words(gift.months)) if gift.from_name
                   else i18n._("A gift for you: {months}", months=months_words(gift.months)))
        parts = [f"{i18n._('Hi {name},', name=gift.to_name)}" if gift.to_name else "",
                 subject + ".",
                 _quoted(gift.message, gift.locale) if gift.message else "",
                 i18n._("Alpeak is a coach in your pocket: it builds your workouts around "
                        "your goal, your days and your equipment, and changes them when "
                        "your week does."),
                 i18n._("Open your gift and build your first plan:") + "\n"
                 + redeem_url(settings, gift.code),
                 i18n._("Your code: {code}", code=gift.code),
                 i18n._("You're getting this email because someone gave you an Alpeak gift.")]
        return subject, "\n\n".join(p for p in parts if p)


def _mail(settings: Settings, repo: Repository, kind: MailKind, to: str, subject: str,
          body: str) -> bool:
    if not to or not mail.enabled(settings):
        return False
    try:
        mail.send(settings, to, subject, body, kind=kind, repo=repo)
    except mail.MailError as exc:
        logger.warning("a gift email could not be sent: %s", exc)
        return False
    return True


def _trial_end(repo: Repository, user_id: str) -> datetime:
    from app.models import Tier

    m = repo.get_membership(user_id)
    if m is None or m.tier is not Tier.trial or m.trial_ends_at is None:
        return datetime.min.replace(tzinfo=UTC)
    return _aware(m.trial_ends_at)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def latest_send_day(today: date) -> date:
    return today + timedelta(days=MAX_DAYS_AHEAD)
