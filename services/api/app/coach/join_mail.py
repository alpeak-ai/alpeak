"""The two joining emails (app.coach.access): "you're in" and "you're invited".

* **You're in**: a waiting account was let in (by an admin, or by the daily upkeep once
  there is room). Without it a person who signed up and was told to wait would never
  know to come back. In their language when the app knows it.
* **You're invited**: an admin invited an address from the landing page's waiting list.
  It has no account yet, so no known language: the email carries English and French.

Both are best-effort: email off (SMTP_HOST unset) or a failed send never stops letting
someone in. Plain text, no tracking (app.mail).
"""

from __future__ import annotations

import logging

from app import mail
from app.config import Settings
from app.i18n import _, use

logger = logging.getLogger("ai-gym-coach.join_mail")


def _app_url(settings: Settings) -> str:
    return settings.public_url.rstrip("/") + "/"


def _email_of(repo, user_id: str) -> str | None:
    for a in repo.accounts_for_user(user_id):
        if a.deleted_at is None and a.email:
            return a.email
    return None


def welcome_text(settings: Settings) -> tuple[str, str]:
    subject = _("You're in: Alpeak is ready for you")
    body = "\n\n".join([
        _("Hi,"),
        _("Thanks for waiting. Your Alpeak account is open: sign in again and your coach "
          "will build your first plan with you."),
        _app_url(settings),
        _("See you there."),
    ])
    return subject, body


def send_welcome(settings: Settings, repo, user_id: str) -> bool:
    """Tell someone just let in. True when the email went out."""
    if not mail.enabled(settings):
        return False
    to = _email_of(repo, user_id)
    if to is None:
        return False
    with use(repo.get_user_model(user_id).locale):
        subject, body = welcome_text(settings)
    try:
        mail.send(settings, to, subject, body)
    except mail.MailError as exc:
        logger.warning("the you're-in email could not be sent: %s", exc)
        return False
    return True


def _invite_part(settings: Settings, trial_days: int) -> tuple[str, str]:
    subject = _("Your invitation to Alpeak")
    body = "\n\n".join([
        _("Hi,"),
        _("You asked to hear when Alpeak opens. Your spot is ready: sign up with this "
          "email address and you can start straight away."),
        _app_url(settings),
        _("Your first {days} days are free, no card needed.", days=trial_days),
    ])
    return subject, body


def invite_text(settings: Settings, trial_days: int) -> tuple[str, str]:
    """English first, then French: a waiting-list address has no known language."""
    with use("en"):
        subject, en = _invite_part(settings, trial_days)
    with use("fr"):
        fr_subject, fr = _invite_part(settings, trial_days)
    return f"{subject} / {fr_subject}", f"{en}\n\n---\n\n{fr}"


def send_invite(settings: Settings, to: str, trial_days: int) -> bool:
    """Invite a waiting-list address. True when the email went out."""
    if not mail.enabled(settings):
        return False
    subject, body = invite_text(settings, trial_days)
    try:
        mail.send(settings, to, subject, body)
    except mail.MailError as exc:
        logger.warning("an invitation email could not be sent: %s", exc)
        return False
    return True
