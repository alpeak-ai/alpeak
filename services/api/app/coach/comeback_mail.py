"""One email from the coach after 10 days away: the next workout is ready.

People who stop training rarely decide to; a busy week becomes two, and the app is easy to
forget. So once someone hasn't opened Alpeak for `AWAY_DAYS` days (app.coach.use_clock:
opening it, logging or chatting, not a watch syncing), the coach writes once: no blame,
the next workout on their plan, and the offer to rework the week in one sentence. One
email per time away (`UserModel.comeback_mail_at`); nothing more if they don't come back.

Plain text, like a note from a coach, in their language, no tracking (app.mail). Not sent
when emails from the coach are off (Settings), when there is no workout ahead, or while
the plan is on hold for a health reason. Best-effort: email off or a failed send changes
nothing.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

from app import clock, i18n, i18n_content, mail
from app.config import Settings
from app.data.repository import Repository
from app.models import MailKind, Plan, SessionStatus, UserModel

logger = logging.getLogger(__name__)

AWAY_DAYS = 10


def due(repo: Repository, user: UserModel, now: datetime) -> int | None:
    """Days away when the email is due for `user`, else None."""
    from app.coach import use_clock

    if not user.coach_emails:
        return None
    last = use_clock.last_used(repo, user.user_id)
    if last is None or now - last < timedelta(days=AWAY_DAYS):
        return None
    sent = user.comeback_mail_at
    if sent is not None and (sent if sent.tzinfo else sent.replace(tzinfo=UTC)) >= last:
        return None  # already written for this time away
    return (now - last).days


def content(plan: Plan, days: int, url: str, today: date, *,
            pick_up: bool = False) -> tuple[str, str] | None:
    """(subject, body) in the current language, or None with no workout ahead. `pick_up`:
    Today offers to pick the plan up where they stopped (app/coach/welcome_back.py)."""
    from app.coach.session_edit import day_label

    since = i18n._("It's been {n} days since you last opened Alpeak. No worries, life gets busy.",
                   n=days)
    stop = i18n._("You're getting this email because you train with Alpeak. To stop these "
                  "emails, turn off Emails from your coach in Settings.")
    link = i18n._("Pick up where you left off") + "\n" + url
    if pick_up:
        return i18n._("Your next workout is ready"), "\n\n".join([
            since,
            i18n._("Your plan can start again from where you stopped, with nothing to catch up "
                   "on. The first workout back is a short, easier one."),
            link, stop])

    ahead = sorted((s for s in plan.all_sessions()
                    if s.date >= today and s.status in (SessionStatus.planned, SessionStatus.synced)),
                   key=lambda s: s.date)
    if not ahead:
        return None
    nxt = ahead[0]
    subject = i18n._("Your next workout is ready")
    body = "\n\n".join([
        since,
        i18n._("Your next workout is {focus}, on {day}. If your days have changed, or you'd "
               "rather start back lighter, tell me in one sentence and I'll rework the week.",
               focus=i18n_content.focus_name(nxt.focus), day=day_label(nxt.date)),
        link, stop,
    ])
    return subject, body


def send_if_due(settings: Settings, repo: Repository, user: UserModel, plan: Plan, *,
                now: datetime | None = None) -> bool:
    """Write to someone away `AWAY_DAYS` days, once per time away. True when sent."""
    from app.coach import red_flags
    from app.coach.join_mail import _email_of

    now = now or clock.now()
    days = due(repo, user, now)
    if days is None or not mail.enabled(settings) or red_flags.plan_pause(user) is not None:
        return False
    from app.coach import start_day

    if start_day.not_started(plan, now.date()):
        return False  # a start day ahead: there is nothing to come back to yet
    from app.coach import life_stretch

    if life_stretch.sick(plan) and life_stretch.on(repo, user.user_id):
        return False  # sick: no nudge to train (app/coach/life_stretch.py)
    to = _email_of(repo, user.user_id)
    if to is None:
        return False
    from app import entitlements
    from app.coach import welcome_back

    offered = (welcome_back.on(repo, user.user_id)
               and entitlements.has(repo, user.user_id, settings, entitlements.Entitlement.adapting)
               and welcome_back.away(plan, now.date()) is not None)
    with i18n.use(user.locale):
        written = content(plan, days, settings.public_url.rstrip("/") + "/", now.date(),
                          pick_up=offered)
    if written is None:
        return False
    try:
        mail.send(settings, to, *written, kind=MailKind.comeback, repo=repo)
    except mail.MailError as exc:
        logger.warning("the next-workout email could not be sent: %s", exc)
        return False
    user.comeback_mail_at = now
    repo.save_user_model(user)
    return True
