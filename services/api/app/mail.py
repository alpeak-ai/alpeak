"""Sending email (payments plan, PR 6): plain SMTP, off unless SMTP_HOST is set.

The app sends very few emails (the joining emails, app.coach.join_mail; alerts to the
operator, app.alerts). Plain SMTP keeps the provider a setting
(an Infomaniak mailbox, Scaleway TEM, Postmark...): nothing here knows which one. Emails
are plain text (the joining emails add an HTML version, app.coach.join_mail), in the
person's language, with no tracking.

Every email goes through `send`, which names its kind (app.models.MailKind). One going to
a member's address is recorded on their account (what kind, when, and whether the server
took it): Admin shows it on the member. Nothing else has to remember to record a send.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import make_msgid

from app import clock
from app.config import Settings
from app.models import MailKind, SentMail, SentMails

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 20
# Per account, newest kept: enough to see what someone got, small enough to never matter.
KEPT = 100
# Emails that can reach someone with an account: `send` needs the repository to record
# them. Alerts only ever go to the operator's address.
RECORDED = frozenset(MailKind) - {MailKind.alert}


class MailError(RuntimeError):
    """The email could not be handed to the SMTP server."""


def enabled(settings: Settings) -> bool:
    return bool(settings.smtp_host.strip() and settings.mail_from.strip()
                and settings.public_url.strip())


def send(settings: Settings, to: str, subject: str, body: str, html: str | None = None, *,
         kind: MailKind, repo=None) -> None:
    """Hand one email to the SMTP server: plain text, plus an HTML version when given
    (mail clients show the HTML, the text is the fallback). Raises MailError on failure.

    With `repo`, the send (or the failed try) is recorded on the account the address
    belongs to, if there is one; every kind but alerts needs it."""
    if kind in RECORDED and repo is None:
        raise ValueError(f"a {kind.value} email can reach a member: pass repo to record it")
    try:
        _deliver(settings, to, subject, body, html)
    except MailError:
        if repo is not None:
            record(repo, to, kind, sent=False)
        raise
    if repo is not None:
        record(repo, to, kind)


def record(repo, to: str, kind: MailKind, *, sent: bool = True,
           at: datetime | None = None) -> None:
    """Note the email on the account `to` belongs to. Never raises: a send that went out
    is not undone by a note that couldn't be kept."""
    try:
        address = to.strip().lower()
        user_id = next((a.user_id for a in repo.list_accounts()
                        if a.deleted_at is None and (a.email or "").strip().lower() == address),
                       None)
        if user_id is None:
            return
        log = repo.get_sent_mails(user_id) or SentMails(user_id=user_id)
        log.mails = [*log.mails, SentMail(kind=kind, at=at or clock.now(), sent=sent)][-KEPT:]
        repo.save_sent_mails(log)
    except Exception:
        logger.exception("a sent email could not be recorded")


def history(user, mails: SentMails | None) -> list[SentMail]:
    """What one member was sent, newest first. Emails from before sends were recorded are
    filled in from what the account already kept (the first-days email, the latest
    comeback email)."""
    def utc(at: datetime) -> datetime:
        return at if at.tzinfo else at.replace(tzinfo=UTC)

    kept = list(mails.mails) if mails else []
    for kind, at in ((MailKind.first_days, user.first_days_mail_at),
                     (MailKind.comeback, user.comeback_mail_at)):
        # The field holds the latest send of its kind: recorded too when a record of that
        # kind is as recent (minutes apart at most).
        if at is not None and not any(
                m.kind is kind and utc(m.at) > utc(at) - timedelta(minutes=10) for m in kept):
            kept.append(SentMail(kind=kind, at=at))
    return sorted(kept, key=lambda m: utc(m.at), reverse=True)


def _deliver(settings: Settings, to: str, subject: str, body: str, html: str | None) -> None:
    if not enabled(settings):
        raise MailError("email is not set up (SMTP_HOST, MAIL_FROM, PUBLIC_URL)")
    msg = EmailMessage()
    try:
        msg["From"] = settings.mail_from
        msg["To"] = to
        # One line: a subject taken from a log line or an error can hold line breaks, which
        # a header may not (the message would be refused before it is sent).
        msg["Subject"] = " ".join(subject.split())
    except ValueError as exc:  # a line break in an address: never sent
        raise MailError("the email's sender or recipient is not a plain address") from exc
    msg["Message-ID"] = make_msgid(domain=settings.mail_from.rpartition("@")[2].strip("> ") or None)
    msg.set_content(body)
    if html is not None:
        msg.add_alternative(html, subtype="html")
    security = (settings.smtp_security or "starttls").strip().lower()
    try:
        if security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                settings.smtp_host, settings.smtp_port, timeout=TIMEOUT_SECONDS,
                context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=TIMEOUT_SECONDS)
        with server:
            if security == "starttls":
                server.starttls(context=ssl.create_default_context())
            if settings.smtp_username:
                server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        raise MailError(f"sending email failed ({type(exc).__name__})") from exc
