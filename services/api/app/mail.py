"""Sending email (payments plan, PR 6): plain SMTP, off unless SMTP_HOST is set.

The app sends very few emails: today only the reminder a week before an account unused
for three months is deleted (app.coach.goodbye). Plain SMTP keeps the provider a setting
(an Infomaniak mailbox, Scaleway TEM, Postmark...): nothing here knows which one. Emails
are plain text (the joining emails add an HTML version, app.coach.join_mail), in the
person's language, with no tracking.
"""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import make_msgid

from app.config import Settings

TIMEOUT_SECONDS = 20


class MailError(RuntimeError):
    """The email could not be handed to the SMTP server."""


def enabled(settings: Settings) -> bool:
    return bool(settings.smtp_host.strip() and settings.mail_from.strip()
                and settings.public_url.strip())


def send(settings: Settings, to: str, subject: str, body: str, html: str | None = None) -> None:
    """Hand one email to the SMTP server: plain text, plus an HTML version when given
    (mail clients show the HTML, the text is the fallback). Raises MailError on failure."""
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
