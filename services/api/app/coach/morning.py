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
from app.models import SessionStatus

if TYPE_CHECKING:
    from app.container import Container
    from app.models import Plan, Prescription, Session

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


def notification(session: Session, plans: list[Plan]) -> str:
    """The lock-screen words: the workout, with the one true thing that makes today worth
    showing up for, best first: the very first workout, the last one of a full week, a
    weight they've never used on an exercise. On other days, the exercise it opens with, in
    one of two wordings by turns. Nothing about the night."""
    focus = _focus(session)
    opening = focus[:1].upper() + focus[1:]
    minutes = session.estimated_minutes
    done = [s for p in plans for s in p.all_sessions() if s.status == SessionStatus.done]
    if not done:
        return i18n._("Your plan starts today! {focus}, about {minutes} minutes.",
                      focus=opening, minutes=minutes)
    week = _full_week(session, plans[-1])
    if week:
        return i18n._("Last workout of the week: {focus}, about {minutes} minutes. "
                      "That will make it {n} out of {n}!", focus=focus, minutes=minutes, n=week)
    heavier = _heavier(session, done)
    if heavier:
        return i18n._("Moving up to {kg} kg today: {exercise}. {focus}, about {minutes} minutes.",
                      kg=heavier.start_kg, exercise=_name(heavier), focus=opening,
                      minutes=minutes)
    first = _name(session.prescriptions[0])
    if len(done) % 2:
        return i18n._("{focus} today, starting with {exercise}. {minutes} minutes and "
                      "you're done!", focus=opening, exercise=first, minutes=minutes)
    return i18n._("It's workout day! First up: {exercise}. {focus}, about {minutes} minutes.",
                  exercise=first, focus=opening, minutes=minutes)


def _name(p: Prescription) -> str:
    return i18n_content.exercise_name(p.exercise_id, p.display_name)


def _full_week(session: Session, plan: Plan) -> int | None:
    """How many workouts this week has, when today's is the only one left to do."""
    week = next(w.sessions for b in plan.blocks for w in b.weeks
                if any(s.id == session.id for s in w.sessions))
    planned = [s for s in week if not s.ad_hoc]
    others = [s for s in planned if s.id != session.id]
    if not session.ad_hoc and others and all(s.status == SessionStatus.done for s in others):
        return len(planned)
    return None


def _heavier(session: Session, done: list[Session]) -> Prescription | None:
    """The first exercise today that starts heavier than they ever logged it."""
    best: dict[str, float] = {}
    for p in (p for s in done for p in s.prescriptions):
        for a in p.actuals:
            if a.weight_kg:
                best[p.exercise_id] = max(a.weight_kg, best.get(p.exercise_id, 0))
    return next((p for p in session.prescriptions
                 if p.start_kg and p.start_kg > best.get(p.exercise_id, float("inf"))), None)


def queue_push(c: Container, user_id: str, today: date) -> bool:
    """Keep today's notification for the morning (app/push.py sends it). True when kept."""
    session = _workout(c, user_id, today)
    if session is None:
        return False
    with i18n.use(c.repo.get_user_model(user_id).locale):
        text = notification(session, c.repo.list_plans(user_id))
    if not push.queue(c.settings, c.repo, user_id, push.MORNING, text, route="/today"):
        return False
    app_use.count(c.repo, user_id, app_use.of_feature(FEATURE))
    return True
