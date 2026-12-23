"""The morning nudge on a workout day (feature switch `morning_nudge`): a notification at
`push.WEEK_AT` naming today's workout, and a line on Today from last night's sleep and
recovery ("You slept 7h40 and recovered well. How do you feel?"), with the check-in.

Both are the coach talking, so the Settings switch "Questions from your coach" turns them
off. The notification never says how they slept (nothing private on a lock screen,
app/push.py), doesn't count toward the week's share, and stays away on a day the coach
already sent something. A workout the health data already changed (app/coach/recovery_ease.py)
says so on its card: no line on top of it. Nothing while they're sick.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from app import features, i18n, i18n_content, push
from app.coach import app_use, athlete_state, life_stretch, recovery_ease
from app.coach.readiness_ease import todays_workout

if TYPE_CHECKING:
    from app.container import Container
    from app.models import Session

FEATURE = "morning_nudge"


def _workout(c: Container, user_id: str, today: date) -> Session | None:
    """Today's workout still to do, when the nudge is on for them."""
    if not features.is_on(FEATURE, user_id, c.repo):
        return None
    if not c.repo.get_user_model(user_id).push_questions:
        return None
    plans = c.repo.list_plans(user_id)
    if not plans or life_stretch.sick(plans[-1]):
        return None
    return todays_workout(plans[-1], today)


def _focus(session: Session) -> str:
    return i18n_content.focus_name(session.focus)


def line(c: Container, user_id: str, today: date) -> str | None:
    """Today's line from last night's data, in place of the check-in's question, in the
    current language, or None: no workout, no data, a rough night, or a workout already
    changed (its card says why)."""
    session = _workout(c, user_id, today)
    if session is None:
        return None
    user = c.repo.get_user_model(user_id)
    if recovery_ease.adjusted_already(user, session):
        return None
    health = recovery_ease.health_data(c, user_id, today)
    if not health:
        return None
    rec = athlete_state.recovery_on(c.repo, user, health, today)
    if recovery_ease.signs_from(rec).count:
        return None
    hours = recovery_ease.last_night_hours(c, user_id, today)
    recovered = recovery_ease.recovered(rec)
    # The workout's card is right above: the line is about the night, then the check-in.
    if recovered and hours is not None:
        return i18n._("You slept {slept} and recovered well. How do you feel?",
                      slept=recovery_ease.slept(hours))
    if recovered:
        return i18n._("You've recovered well. How do you feel?")
    if hours is not None:
        return i18n._("You slept {slept}. How do you feel?", slept=recovery_ease.slept(hours))
    return None


def notification(session: Session) -> str:
    """The lock-screen words: the workout and its length, nothing about the night."""
    focus = _focus(session)
    text = i18n._("{focus} today, about {minutes} minutes.", focus=focus,
                  minutes=session.estimated_minutes) if session.estimated_minutes else (
        i18n._("{focus} today.", focus=focus))
    return text[:1].upper() + text[1:]


def queue_push(c: Container, user_id: str, today: date) -> bool:
    """Keep today's notification for the morning (app/push.py sends it). True when kept."""
    session = _workout(c, user_id, today)
    if session is None:
        return False
    with i18n.use(c.repo.get_user_model(user_id).locale):
        text = notification(session)
    if not push.queue(c.settings, c.repo, user_id, push.MORNING, text, route="/today"):
        return False
    app_use.count(c.repo, user_id, app_use.of_feature(FEATURE))
    return True
