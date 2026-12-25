from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import Field

from .common import Base


class MailKind(str, Enum):
    """Which email it was. Every email the app sends names one (app.mail.send), so a new
    email can't go out without saying what it is."""

    welcome = "welcome"  # signed up and got straight in (app.coach.join_mail)
    youre_in = "youre_in"  # let in from the waiting list (app.coach.join_mail)
    invite = "invite"  # a waiting-list address invited (app.coach.join_mail)
    gift_receipt = "gift_receipt"  # to who bought a gift (app.billing.gifts)
    gift = "gift"  # to who a gift is for (app.billing.gifts)
    free_month = "free_month"  # an invite earned them a month (app.billing.invites)
    sign_in_code = "sign_in_code"  # app.login_mail
    first_days = "first_days"  # how is it going, a few days in (app.coach.first_days_mail)
    first_workout = "first_workout"  # the eve of the first workout (app.coach.start_day)
    comeback = "comeback"  # back after time away (app.coach.comeback_mail)
    alert = "alert"  # to the operator, never a member (app.alerts)


class SentMail(Base):
    kind: MailKind
    at: datetime
    # False: the mail server refused it or couldn't be reached; it never arrived.
    sent: bool = True


class SentMails(Base):
    """The emails the app sent one account, newest last (app.mail): what kind and when,
    never the words. Admin shows them on the member; deleted with the account."""

    user_id: str
    mails: list[SentMail] = Field(default_factory=list)
