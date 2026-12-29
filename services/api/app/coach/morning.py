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

import re
from datetime import date
from typing import TYPE_CHECKING

from app import features, i18n, i18n_content, push
from app.coach import app_use, athlete_state, life_stretch, recovery_ease, start_loads
from app.coach.extractors import ExtractionContext
from app.coach.readiness_ease import todays_workout
from app.models import ObservationKind, SessionStatus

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


def notification(session: Session, plans: list[Plan], used: dict[str, float]) -> str:
    """The lock-screen words: the workout, with the one true thing that makes today worth
    showing up for, best first: the very first workout, the last one of a full week, a
    weight above all they've `used` (`heaviest_used`). On other days, the exercise it opens
    with, in one of two wordings by turns. Nothing about the night."""
    focus = _focus(session)
    minutes = max(5, 5 * round(session.estimated_minutes / 5))
    done = sum(s.status == SessionStatus.done for p in plans for s in p.all_sessions())
    week = _full_week(session, plans[-1])
    heavier = _heavier(session, used)
    first = _name(session.prescriptions[0])
    if not done:
        text = i18n._("Day one, here we go! {focus} today, about {minutes} min.",
                      focus=focus, minutes=minutes)
    elif week:
        text = i18n._("One more workout and your week is complete, {n} out of {n}! {focus} "
                      "today, about {minutes} min.", n=week, focus=focus, minutes=minutes)
    elif heavier:
        text = i18n._("You've earned it: {kg} kg on the {exercise} today, your heaviest yet! "
                      "{focus}, about {minutes} min.", kg=heavier.start_kg,
                      exercise=_name(heavier), focus=focus, minutes=minutes)
    elif done % 2:
        text = i18n._("{focus} today! You kick off with the {exercise}, and in about "
                      "{minutes} min it's done.", focus=focus, exercise=first, minutes=minutes)
    else:
        text = i18n._("Ready for today? {focus}, about {minutes} min, and you're straight "
                      "into the {exercise}.", focus=focus, minutes=minutes, exercise=first)
    # The focus is a lowercase word, wherever a language puts it: capitals after the fact.
    return re.sub(r"(?:^|[.!?]\s+)\w", lambda m: m[0].upper(), text)


def _name(p: Prescription) -> str:
    return i18n_content.everyday_name(p.exercise_id, p.display_name)


def _full_week(session: Session, plan: Plan) -> int | None:
    """How many workouts this week has, when today's is the only one left to do."""
    week = next(w.sessions for b in plan.blocks for w in b.weeks
                if any(s.id == session.id for s in w.sessions))
    planned = [s for s in week if not s.ad_hoc]
    others = [s for s in planned if s.id != session.id]
    if not session.ad_hoc and others and all(s.status == SessionStatus.done for s in others):
        return len(planned)
    return None


def _heavier(session: Session, used: dict[str, float]) -> Prescription | None:
    """The first exercise today that starts heavier than they ever used on it."""
    return next((p for p in session.prescriptions if p.start_kg and p.start_kg
                 > used.get(start_loads.norm(p.display_name), float("inf"))), None)


def heaviest_used(c: Container, user_id: str, plans: list[Plan], today: date) -> dict[str, float]:
    """The heaviest weight on each exercise (`start_loads.norm` name) they ever logged, a
    watch recorded, or they told the coach they use."""
    from app.coach.profile import ProfileService
    from app.data.dedupe import effective_observations
    from app.data.observation import ObservationQuery

    seen = [(p.display_name, a.weight_kg) for plan in plans for s in plan.all_sessions()
            for p in s.prescriptions for a in p.actuals]
    observations = effective_observations(c.repo, ObservationQuery(
        user_id=user_id, end_day=today, kind=ObservationKind.activity))
    seen += [(s.exercise_name, s.weight_kg) for s in ExtractionContext(
        user_id=user_id, observations=observations).extracted_sets]
    for t in ProfileService(c.repo).get_all_traits(user_id):
        said = start_loads.known_value(t.value) if t.key.startswith(start_loads.KNOWN_PREFIX) else None
        if said:
            seen.append((t.key[len(start_loads.KNOWN_PREFIX):], said[0]))
    out: dict[str, float] = {}
    for name, kg in seen:
        if name and kg:
            key = start_loads.norm(name)
            out[key] = max(kg, out.get(key, 0))
    return out


def queue_push(c: Container, user_id: str, today: date) -> bool:
    """Keep today's notification for the morning (app/push.py sends it). True when kept."""
    session = _workout(c, user_id, today)
    if session is None:
        return False
    with i18n.use(c.repo.get_user_model(user_id).locale):
        plans = c.repo.list_plans(user_id)
        text = notification(session, plans, heaviest_used(c, user_id, plans, today))
    if not push.queue(c.settings, c.repo, user_id, push.MORNING, text, route="/today"):
        return False
    app_use.count(c.repo, user_id, app_use.of_feature(FEATURE))
    return True
