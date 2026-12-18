"""One email a few days after joining: how is it going, what should change?

The coach is only as good as what it hears, and most people never say that a workout was
too long or an exercise felt wrong; they just stop. So `AFTER_DAYS` days after someone
joins (or after their chosen start day, app/coach/start_day.py), the coach writes once and
asks, in their language. Three cases, each with its own question:

* **Trained**: how did the first workouts feel? One sentence back and the coach adjusts
  what's ahead.
* **Training plan, nothing logged**: what's in the way? The coach reworks the week.
* **No training plan yet**: was something unclear or missing?

Each email also says that a reply reaches a real person (it goes to MAIL_FROM), for
anything about the app itself.

Plain text like a note, in their language, no tracking (app.mail). Sent once
(`UserModel.first_days_mail_at`) and only in the first `GIVE_UP_DAYS` days, so nobody who
joined long ago gets it when it is turned on. Not sent when emails from the coach are off
(Settings), behind its feature switch, to test accounts and admins, while the plan is on
hold for a health reason, or to someone not let in or who hasn't agreed to the privacy
notice (the scheduler skips them). Best-effort: email off or a failed send changes
nothing.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from enum import Enum

from app import i18n, mail
from app.config import Settings
from app.data.repository import Repository
from app.models import Plan, SessionStatus, UserModel

logger = logging.getLogger(__name__)

AFTER_DAYS = 2
GIVE_UP_DAYS = 14


class Case(Enum):
    trained = "trained"
    nothing_logged = "nothing_logged"
    no_plan = "no_plan"


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _joined_at(repo: Repository, user_id: str) -> datetime | None:
    """When their (live, real) account was let in (made, for one let in straight away);
    None for test accounts, blocked or waiting ones."""
    from app.coach import access, test_member

    accounts = [a for a in repo.accounts_for_user(user_id) if a.deleted_at is None]
    if not accounts or any(test_member.is_test_account(a) for a in accounts):
        return None
    live = [a for a in accounts if a.access is access.Access.active and a.blocked_at is None]
    if not live:
        return None
    return min(_aware(a.activated_at or a.created_at) for a in live)


def _first_workout_day(plan: Plan) -> date | None:
    days = [s.date for s in plan.all_sessions()
            if s.status in (SessionStatus.planned, SessionStatus.synced, SessionStatus.done)]
    return min(days) if days else None


def case_for(plan: Plan | None) -> Case:
    if plan is None:
        return Case.no_plan
    if any(s.status == SessionStatus.done for s in plan.all_sessions()):
        return Case.trained
    return Case.nothing_logged


def due(repo: Repository, user: UserModel, plan: Plan | None, now: datetime) -> bool:
    """Whether the email is due for `user` now."""
    from app import features, roles

    if not user.coach_emails or user.first_days_mail_at is not None:
        return False
    if not features.is_on("first_days_email", user.user_id, repo):
        return False
    if roles.is_admin(user.user_id, repo):
        return False
    joined = _joined_at(repo, user.user_id)
    if joined is None:
        return False
    # From the day they start training: someone who signed up on 20 December to begin on
    # 4 January is asked once those first days have happened, not before.
    start = joined
    first = _first_workout_day(plan) if plan is not None else None
    if first is not None and case_for(plan) is not Case.trained:
        start = max(start, datetime(first.year, first.month, first.day, tzinfo=UTC))
    if now < start + timedelta(days=AFTER_DAYS):
        return False
    return now <= start + timedelta(days=GIVE_UP_DAYS)


def content(case: Case, url: str) -> tuple[str, str]:
    """(subject, body) in the current language."""
    _ = i18n._
    reply = _("Something unclear or not working in the app? Just reply to this email: a "
              "real person reads every reply.")
    footer = _("You're getting this email because you train with Alpeak. To stop these "
               "emails, turn off Emails from your coach in Settings.")
    if case is Case.trained:
        subject = _("How are your first workouts going?")
        lines = [
            _("How did your first workouts feel? Too easy, too hard, too long, an exercise "
              "you didn't enjoy?"),
            _("Tell me in one sentence and I'll adjust the workouts ahead. The more you tell "
              "me, the better your training fits you."),
            _("Talk to your coach") + "\n" + url + "coach",
            reply,
        ]
    elif case is Case.nothing_logged:
        subject = _("How's your first week going?")
        lines = [
            _("Your training is ready, but no workout is logged yet. Days that don't suit "
              "you, workouts too long, not sure where to start?"),
            _("Tell me what's in the way in one sentence and I'll rework your week."),
            _("Talk to your coach") + "\n" + url + "coach",
            reply,
        ]
    else:
        subject = _("Anything missing?")
        lines = [
            _("Your training isn't set up yet. Was something unclear, or missing?"),
            _("Reply to this email and tell us: a real person reads every reply."),
            _("Build my first plan") + "\n" + url,
        ]
    return subject, "\n\n".join([*lines, footer])


def send_if_due(settings: Settings, repo: Repository, user: UserModel, plan: Plan | None, *,
                now: datetime | None = None) -> bool:
    """Write once, a few days after joining. True when sent."""
    from app.coach import red_flags
    from app.coach.join_mail import _email_of

    now = now or datetime.now(UTC)
    if not mail.enabled(settings) or not due(repo, user, plan, now):
        return False
    if red_flags.plan_pause(user) is not None:
        return False
    to = _email_of(repo, user.user_id)
    if to is None:
        return False
    with i18n.use(user.locale):
        written = content(case_for(plan), settings.public_url.rstrip("/") + "/")
    try:
        mail.send(settings, to, *written)
    except mail.MailError as exc:
        logger.warning("the first-days email could not be sent: %s", exc)
        return False
    user.first_days_mail_at = now
    repo.save_user_model(user)
    return True
