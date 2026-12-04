"""The three-month goodbye (pricing page; payments plan, PR 6).

The promise: after three months away the account and its data are deleted (and a
membership cancelled), with a reminder a week before that carries a download link and
"keep my data". As rules, run once a day by the scheduler (`run`):

* **Away** counts like fair pricing (app.coach.use_clock): opening the app, logging or
  talking to the coach. A watch syncing doesn't count. "Keep my data" restarts the count
  without counting as a visit (a paused membership stays paused).
* **Reminder** at `REMIND_DAYS` away, by email to the address the sign-in verified, in the
  person's language. Sent once per spell away (`LastUse.goodbye_sent_at`); a visit clears
  it. A failed send is tried again the next day.
* **Delete** at `DELETE_DAYS` away, only if the reminder went out at least `NOTICE_DAYS`
  before: nobody is deleted without the week's notice. So with email off (SMTP_HOST unset)
  or no address on file, nobody is deleted.
* **Keep my data**: the email's link (`keep_url`) is signed with the server's key and
  names the reminder it came from, so it can't be guessed or reused for a later one.

Admins (they run the server), test members and people not let in yet are left out
(their own rules apply).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from app import mail
from app.coach import use_clock
from app.config import Settings
from app.i18n import _, use
from app.models import LastUse

logger = logging.getLogger("ai-gym-coach.goodbye")

REMIND_DAYS = 83
DELETE_DAYS = 90
NOTICE_DAYS = 7


def _away_since(repo, user_id: str) -> datetime | None:
    last = use_clock.last_used(repo, user_id)
    rec = repo.get_last_use(user_id)
    kept = _aware(rec.kept_at) if rec is not None and rec.kept_at else None
    marks = [d for d in (last, kept) if d is not None]
    return max(marks) if marks else None


def _email(repo, user_id: str) -> str | None:
    for a in repo.accounts_for_user(user_id):
        if a.deleted_at is None and a.email:
            return a.email
    return None


def _in_scope(repo, user_id: str) -> bool:
    from app import roles
    from app.coach import access, test_member

    if roles.is_admin(user_id, repo) or test_member.is_test_member(repo, user_id):
        return False
    live = [a for a in repo.accounts_for_user(user_id) if a.deleted_at is None]
    return bool(live) and access.is_active(repo, user_id)


def run(c, now: datetime | None = None) -> None:
    """Send the reminders and delete the accounts that are due (once a day)."""
    now = now or datetime.now(UTC)
    if not mail.enabled(c.settings) or not c.settings.account_hash_key:
        return  # no reminder possible, so nobody is deleted
    for uid in sorted({a.user_id for a in c.repo.list_accounts() if a.deleted_at is None}):
        try:
            _step(c, uid, now)
        except Exception:
            logger.exception("the three-month goodbye failed for a person")


def _step(c, user_id: str, now: datetime) -> None:
    repo = c.repo
    if not _in_scope(repo, user_id):
        return
    since = _away_since(repo, user_id)
    if since is None:
        return
    away = now - since
    rec = repo.get_last_use(user_id)
    sent = _aware(rec.goodbye_sent_at) if rec is not None and rec.goodbye_sent_at else None
    if sent is not None and sent < since:
        sent = None  # from an earlier spell away, before "keep my data"
    if away >= timedelta(days=DELETE_DAYS) and sent is not None \
            and now - sent >= timedelta(days=NOTICE_DAYS):
        from app.coach import my_data

        my_data.delete_account(c, user_id)
        logger.info("deleted an account unused for three months (reminded a week before)")
        return
    if away >= timedelta(days=REMIND_DAYS) and sent is None:
        to = _email(repo, user_id)
        if to is None:
            return
        deletes_on = (since + timedelta(days=DELETE_DAYS))
        deletes_on = max(deletes_on, now + timedelta(days=NOTICE_DAYS))
        locale = repo.get_user_model(user_id).locale
        with use(locale):
            subject, body = _reminder(c.settings, user_id, now, deletes_on)
        try:
            mail.send(c.settings, to, subject, body)
        except mail.MailError as exc:
            logger.warning("the three-month reminder could not be sent (tried again tomorrow): %s", exc)
            return
        rec = rec or LastUse(user_id=user_id, at=since)
        rec.goodbye_sent_at = now
        repo.save_last_use(rec)
        logger.info("sent the three-month reminder")


def _reminder(settings: Settings, user_id: str, sent: datetime, deletes_on: datetime) -> tuple[str, str]:
    from app.coach.allowance import day_month

    day = day_month(deletes_on.date())
    base = settings.public_url.rstrip("/")
    subject = _("Your Alpeak account will be deleted on {day}", day=day)
    body = "\n\n".join([
        _("Hi,"),
        _("You haven't opened Alpeak for almost three months. As promised, we'll delete your "
          "account and everything in it on {day}, and cancel your membership if you have "
          "one.", day=day),
        _("Want a copy first? Download your data in Settings, under Your data:") + "\n"
        + f"{base}/settings?data=1",
        _("Want to keep your account? Open the app, or use this link and we'll keep your "
          "data:") + "\n" + keep_url(settings, user_id, sent),
        _("If you're done with Alpeak, there's nothing to do."),
        "Alpeak",
    ])
    return subject, body


# --- keep my data -------------------------------------------------------------------------


def _key(settings: Settings) -> bytes:
    return hmac.new(settings.account_hash_key.encode(), b"goodbye-keep", hashlib.sha256).digest()


def _sign(settings: Settings, user_id: str, stamp: int) -> str:
    return hmac.new(_key(settings), f"{user_id}:{stamp}".encode(), hashlib.sha256).hexdigest()


def keep_url(settings: Settings, user_id: str, sent: datetime) -> str:
    stamp = int(sent.timestamp())
    q = urlencode({"u": user_id, "s": stamp, "t": _sign(settings, user_id, stamp)})
    return f"{settings.public_url.rstrip('/')}/api/goodbye/keep?{q}"


def keep(repo, settings: Settings, user_id: str, stamp: int, token: str,
         now: datetime | None = None) -> bool:
    """"Keep my data" from the reminder: restart the goodbye count. False when the link
    is forged, or isn't for the reminder this person was last sent."""
    # Compared as bytes: a token with any non-ASCII character is just a wrong token.
    if not settings.account_hash_key or not hmac.compare_digest(
            token.encode("utf-8", "surrogatepass"), _sign(settings, user_id, stamp).encode()):
        return False
    rec = repo.get_last_use(user_id)
    if rec is None or rec.goodbye_sent_at is None \
            or int(_aware(rec.goodbye_sent_at).timestamp()) != stamp:
        return False
    rec.kept_at = now or datetime.now(UTC)
    rec.goodbye_sent_at = None
    repo.save_last_use(rec)
    return True


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
