"""Pick the day you start: sign up now, begin on the day you choose.

Someone who signs up on 28 December to start on Monday 4 January sees their programme
straight away, and the first workout lands on that day or the first of their days after
it. The coach writes once, the day before that first workout: in the coach chat, and by
email when emails from the coach are on (they may not open the app until then). Until the
first workout, "you haven't opened Alpeak for 10 days" isn't true of anything, so the
comeback email waits (app/coach/comeback_mail.py).
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

from app import i18n, i18n_content, mail
from app.config import Settings
from app.data.repository import Repository
from app.models import MailKind, Plan, Session, SessionStatus, UserModel

logger = logging.getLogger(__name__)

#: How far ahead a start day may be.
MAX_DAYS_AHEAD = 60


def parse(values: list[str], today: date | None = None) -> date | None:
    """The start day from the setup answer (an ISO date), or None for "as soon as my days
    allow", a day in the past or one too far ahead."""
    today = today or date.today()
    if not values:
        return None
    try:
        day = date.fromisoformat(values[0].strip()[:10])
    except ValueError:
        return None
    if day <= today or day > today + timedelta(days=MAX_DAYS_AHEAD):
        return None
    return day


def first_day(user: UserModel, today: date) -> date:
    """The day the first programme starts from: their chosen day while it is ahead."""
    return user.start_on if user.start_on is not None and user.start_on > today else today


def _first_workout(plan: Plan) -> Session | None:
    sessions = sorted((s for s in plan.all_sessions()
                       if s.status in (SessionStatus.planned, SessionStatus.synced)),
                      key=lambda s: s.date)
    return sessions[0] if sessions else None


def not_started(plan: Plan, today: date) -> bool:
    """Nothing done yet and the first workout still ahead."""
    if any(s.status == SessionStatus.done for s in plan.all_sessions()):
        return False
    first = _first_workout(plan)
    return first is not None and first.date > today


def eve_note_due(user: UserModel, plan: Plan, today: date) -> bool:
    """The day before a later-chosen first workout, once."""
    if user.start_on is None or user.first_workout_note_at is not None:
        return False
    first = _first_workout(plan)
    return first is not None and first.date == today + timedelta(days=1) \
        and not any(s.status == SessionStatus.done for s in plan.all_sessions())


def eve_words(plan: Plan) -> tuple[str, str]:
    """(chat line, email subject) in the current language."""
    first = _first_workout(plan)
    assert first is not None
    minutes = first.estimated_minutes
    focus = i18n_content.focus_name(first.focus)
    line = (i18n._("Tomorrow's your first workout: {focus}, about {minutes} minutes. It's "
                   "ready on Today.", focus=focus, minutes=minutes) if minutes else
            i18n._("Tomorrow's your first workout: {focus}. It's ready on Today.",
                   focus=focus))
    return line, i18n._("Your first workout is tomorrow")


def send_eve_note(settings: Settings, repo: Repository, user: UserModel, plan: Plan, *,
                  today: date | None = None, now: datetime | None = None) -> bool:
    """Post (and email) the note for the eve of the first workout, when due. True when
    posted."""
    from app.coach import red_flags
    from app.coach.feed import post_assistant_message

    today = today or date.today()
    if not eve_note_due(user, plan, today) or red_flags.plan_pause(user) is not None:
        return False
    with i18n.use(user.locale):
        line, subject = eve_words(plan)
        footer = i18n._("You're getting this email because you train with Alpeak. To stop "
                        "these emails, turn off Emails from your coach in Settings.")
    post_assistant_message(repo, line, user_id=user.user_id)
    user.first_workout_note_at = now or datetime.now(UTC)
    repo.save_user_model(user)
    if user.coach_emails and mail.enabled(settings):
        from app.coach.join_mail import _email_of

        to = _email_of(repo, user.user_id)
        if to is not None:
            body = "\n\n".join([line, settings.public_url.rstrip("/") + "/", footer])
            try:
                mail.send(settings, to, subject, body, kind=MailKind.first_workout, repo=repo)
            except mail.MailError as exc:
                logger.warning("the first-workout email could not be sent: %s", exc)
    return True
