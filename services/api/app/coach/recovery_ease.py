"""Sleep and recovery data ease today's workout on their own (rule readiness.ease_from_data.v1).

The check-in on Today ("How do you feel?") already makes a rough day's workout lighter
(`readiness_ease`). This does the same from the person's synced health data, whatever
it comes from (a phone health app, Garmin), so they don't have to say what the data
already shows: a short night, heart rate variability well under their usual, a low
Body Battery or training readiness, or a resting heart rate well above their usual.

One sign: one more rep in the tank on each lift. Two or more: one set fewer too.
Finishers are left alone. It happens once per workout, shares that "once" with the
check-in and with the easing after a run or a match (at most one automatic change per
workout), is saved like any coach change (Undo puts it back, `change_commit.undo`), and
the workout's Why says what happened, which is the line Today shows on the workout card.

Behind the feature switch `recovery_data`; off, nothing here runs.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING

from app import clock, features, i18n, i18n_content, rulebook
from app.coach import athlete_state, pending_proposal, plan_service
from app.coach.readiness_ease import todays_workout
from app.data.repository import PlanVersionConflict
from app.models import IntensityType, SessionStatus

if TYPE_CHECKING:
    from app.container import Container
    from app.data.exercise_db import ExerciseCatalog
    from app.models import Observation, Plan, Session, UserModel

logger = logging.getLogger(__name__)

RULE = "readiness.ease_from_data.v1"
FEATURE = "recovery_data"
#: The other automatic easings a workout can carry: one per workout in all.
_OTHER_EASINGS = frozenset({"events.ease_after_sport.v1"})
_FINISHERS = frozenset({"cardio", "mobility", "balance"})


@dataclass(frozen=True)
class Signs:
    """What last night's data says, in groups: a short night counts once, whether the
    hours or the sleep score show it."""
    sleep_hours: float | None
    short_night: bool
    other: int  # HRV, Body Battery / training readiness, resting heart rate

    @property
    def count(self) -> int:
        return int(self.short_night) + self.other


def signs_from(rec: athlete_state.Recovery) -> Signs:
    """The device signs in a recovery reading (the check-in's own ratings are not counted:
    the check-in eases on its own)."""
    m = rec.metrics
    hours = m.get("sleep_hours_last_night")
    short = (isinstance(hours, (int, float)) and hours < athlete_state.SHORT_SLEEP_HOURS) or (
        isinstance(m.get("sleep_score"), (int, float))
        and m["sleep_score"] < athlete_state.LOW_SLEEP_SCORE)
    other = 0
    z = m.get("hrv_vs_baseline_sd")
    if isinstance(z, (int, float)) and z <= athlete_state.HRV_STRETCHED_Z:
        other += 1
    bb, ready = m.get("body_battery"), m.get("garmin_training_readiness")
    if (isinstance(bb, (int, float)) and bb < athlete_state.LOW_BODY_BATTERY) or (
            isinstance(ready, (int, float)) and ready < athlete_state.LOW_GARMIN_READINESS):
        other += 1
    rhr, base = m.get("resting_hr"), m.get("resting_hr_baseline")
    if isinstance(rhr, (int, float)) and isinstance(base, (int, float)) \
            and rhr - base >= athlete_state.RHR_ELEVATED_BPM:
        other += 1
    return Signs(sleep_hours=float(hours) if isinstance(hours, (int, float)) else None,
                 short_night=bool(short), other=other)


def slept(hours: float) -> str:
    """Hours of sleep as people say them, to the nearest 5 minutes: 5.67 -> "5h40"."""
    minutes = 5 * round(hours * 12)
    return f"{minutes // 60}h{minutes % 60:02d}"


def variant(signs: Signs) -> str:
    if signs.short_night and signs.other:
        return "both"
    if signs.short_night:
        return "sleep"
    return "recovery_fewer" if signs.other >= _fewer_from() else "recovery"


def _fewer_from() -> int:
    return int(rulebook.get().rule(RULE).then["fewer_sets_from"])


def _lifts(session: Session, catalog: ExerciseCatalog) -> list:
    out = []
    for p in session.prescriptions:
        ex = catalog.get(p.exercise_id)
        if ex is not None and ex.category in _FINISHERS:
            continue
        out.append(p)
    return out


def _eased_already(user: UserModel, session: Session) -> bool:
    return session.id in user.readiness_eased or any(
        w.rule == RULE or w.rule in _OTHER_EASINGS for w in session.why)


def _health(c: Container, user_id: str, today: date) -> list[Observation]:
    from app.data.dedupe import effective_observations
    from app.data.observation import ObservationQuery
    from app.models import ObservationKind

    observations = effective_observations(c.repo, ObservationQuery(
        user_id=user_id, start_day=today - timedelta(days=35), end_day=today))
    return [o for o in observations if o.kind == ObservationKind.health]


def ease_from_data(c: Container, user_id: str, *, today: date | None = None) -> str | None:
    """Ease today's workout when last night's data says it's a rough day. Returns the line
    the workout card shows, or None when nothing changed (switch off, no data, a fine
    night, no workout today, or it was eased already)."""
    today = today or clock.today()
    if not features.is_on(FEATURE, user_id, c.repo):
        return None
    plans = c.repo.list_plans(user_id)
    if not plans:
        return None
    plan = plans[-1]
    session = todays_workout(plan, today)
    user = c.repo.get_user_model(user_id)
    if session is None or _eased_already(user, session) or not _lifts(session, c.catalog):
        return None
    health = _health(c, user_id, today)
    if not health:
        return None
    signs = signs_from(athlete_state.recovery_on(c.repo, user, health, today))
    if signs.count == 0:
        return None
    rule = rulebook.get().rule(RULE)
    extra, min_sets = float(rule.then["extra_rir"]), int(rule.then["min_sets"])
    fewer = signs.count >= _fewer_from()
    case = variant(signs)
    hours = last_night_hours(c, user_id, today) if signs.short_night else None
    facts = {"slept": slept(hours)} if hours else {}
    if signs.short_night and not facts:
        # A low sleep score without the hours: the line still says it was a short night.
        case = "both_unknown" if case == "both" else "sleep_unknown"
    session_id = session.id

    def _ease(p: Plan) -> None:
        s = next((x for x in p.all_sessions() if x.id == session_id), None)
        if s is None or s.status != SessionStatus.planned or _eased_already(user, s):
            return
        changed = False
        for pr in _lifts(s, c.catalog):
            if pr.intensity_type == IntensityType.rir and pr.intensity_value is not None:
                pr.intensity_value += extra
                changed = True
            if fewer and pr.sets > min_sets:
                pr.sets -= 1
                changed = True
        if not changed:
            return
        p.version += 1
        s.why.append(rule.trace(case, kind="load", version=p.version, **facts))

    before = plan
    try:
        after = plan_service.update_plan(c.repo, plan.id, _ease)
    except PlanVersionConflict:
        return None
    s = next((x for x in after.all_sessions() if x.id == session_id), None)
    trace = next((w for w in (s.why if s else []) if w.rule == RULE), None)
    if trace is None:
        return None
    with i18n.use(user.locale):
        note = i18n_content.why_text(trace)
    pending_proposal.applied(user, plan.id, [note], before=before, after_version=after.version)
    user.readiness_eased = [*user.readiness_eased, session_id][-20:]
    c.repo.save_user_model(user)
    logger.info("recovery data eased today's workout (%s)", case)
    return note


def low_streak_days() -> tuple[int, int]:
    """With the switch on, the coach asks about low recovery only when it lasts:
    low on this many of the last that many days (`check_ins._recovery`)."""
    return 5, 7


#: Hours of sleep up to which the check-in's Sleep row reads 1, 2, 3, 4 stars (5 above).
_STAR_HOURS = (5.0, 6.0, 7.0, 8.0)


def sleep_stars(hours: float) -> int:
    """The check-in's Sleep stars for a night of `hours`: under 5 h is 1 star, 8 h or more 5."""
    return 1 + sum(hours >= h for h in _STAR_HOURS)


def last_night_hours(c: Container, user_id: str, today: date) -> float | None:
    """Last night's hours of sleep from the health data (one value a day, best source
    first, `effective_observations`), or None."""
    health = _health(c, user_id, today)
    nights = [o for o in health if athlete_state.metric_of(o) == "sleep_hours"
              and 0 <= (today - o.day).days <= 1
              and isinstance(o.payload.get("value"), (int, float))]
    if not nights:
        return None
    return float(max(nights, key=lambda o: o.day).payload["value"])
