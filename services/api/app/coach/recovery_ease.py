"""Sleep and recovery data adjust today's workout on their own: lighter after a rough night
(rule readiness.ease_from_data.v1), a little harder on a good day (readiness.push_from_data.v1).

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

A good day works the other way (feature switch `good_days`): a good night and at least
one more sign of being recovered (HRV at or above their usual, a high Body Battery or
training readiness, a resting heart rate at or under their usual), and nothing rough
anywhere (no rough sign, check-in or sore spot). Then the first exercise (the main one)
gets one more set, if the workout still fits their time; effort stays the same, so nobody
is pushed closer to failure. Not in their first workouts, a lighter week, a sick or busy
stretch, or a workout already eased: being pushed on those would be wrong.
Same "once per workout", same Undo, same line on Today.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING

from app import clock, features, i18n, i18n_content, rulebook
from app.coach import app_use, athlete_state, pending_proposal, plan_service, session_length
from app.coach.life_stretch import KEEP_RULE, SICK_RULE
from app.coach.readiness_ease import todays_workout
from app.coach.welcome_back import RULE as GAP_RULE
from app.data.repository import PlanVersionConflict
from app.models import IntensityType, SessionStatus

if TYPE_CHECKING:
    from app.container import Container
    from app.data.exercise_db import ExerciseCatalog
    from app.models import Observation, Plan, Session, UserModel

logger = logging.getLogger(__name__)

RULE = "readiness.ease_from_data.v1"
PUSH_RULE = "readiness.push_from_data.v1"
#: The feature switch for the good-day push.
GOOD_DAYS = "good_days"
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


def adjusted_already(user: UserModel, session: Session) -> bool:
    return session.id in user.readiness_eased or session.id in user.readiness_pushed or any(
        w.rule in (RULE, PUSH_RULE) or w.rule in _OTHER_EASINGS for w in session.why)


def health_data(c: Container, user_id: str, today: date) -> list[Observation]:
    from app.data.dedupe import effective_observations
    from app.data.observation import ObservationQuery
    from app.models import ObservationKind

    observations = effective_observations(c.repo, ObservationQuery(
        user_id=user_id, start_day=today - timedelta(days=35), end_day=today))
    return [o for o in observations if o.kind == ObservationKind.health]


def adjust_from_data(c: Container, user_id: str, *, today: date | None = None) -> str | None:
    """Ease today's workout when last night's data says it's a rough day, or push it a
    little on a good day. Returns the line the workout card shows, or None when nothing
    changed (no data, an ordinary night, no workout today, or it was adjusted already)."""
    today = today or clock.today()
    plans = c.repo.list_plans(user_id)
    if not plans:
        return None
    plan = plans[-1]
    session = todays_workout(plan, today)
    user = c.repo.get_user_model(user_id)
    if session is None or adjusted_already(user, session) or not _lifts(session, c.catalog):
        return None
    health = health_data(c, user_id, today)
    if not health:
        return None
    rec = athlete_state.recovery_on(c.repo, user, health, today)
    signs = signs_from(rec)
    if signs.count == 0:
        if not features.is_on(GOOD_DAYS, user_id, c.repo):
            return None
        return _push(c, user, plan, session, rec, today)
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
        if s is None or s.status != SessionStatus.planned or adjusted_already(user, s):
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


def fresh_signs(rec: athlete_state.Recovery) -> tuple[bool, int]:
    """(a good night, how many signs say recovered), counted in groups like `signs_from`:
    the good night once, HRV, Body Battery or training readiness, resting heart rate."""
    then = rulebook.get().rule(PUSH_RULE).then
    m = rec.metrics

    def num(key: str) -> float | None:
        v = m.get(key)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    hours, score = num("sleep_hours_last_night"), num("sleep_score")
    good_night = (hours is not None and hours >= float(then["good_sleep_hours"])) or (
        score is not None and score >= float(then["good_sleep_score"]))
    count = int(good_night)
    z = num("hrv_vs_baseline_sd")
    if z is not None and z >= 0:
        count += 1
    bb, ready = num("body_battery"), num("garmin_training_readiness")
    if (bb is not None and bb >= float(then["high_body_battery"])) or (
            ready is not None and ready >= float(then["high_readiness"])):
        count += 1
    rhr, base = num("resting_hr"), num("resting_hr_baseline")
    if rhr is not None and base is not None and rhr <= base:
        count += 1
    return good_night, count


def recovered(rec: athlete_state.Recovery) -> bool:
    """A good night and enough other signs of being recovered: a good day (`PUSH_RULE`)."""
    good_night, count = fresh_signs(rec)
    return rec.status != "stretched" and good_night and count >= int(
        rulebook.get().rule(PUSH_RULE).then["fresh_signs_from"])


def _lighter_now(plan: Plan, session: Session) -> bool:
    """A lighter week, a sick or busy stretch, or a workout eased back in: no push."""
    if plan.sick_since is not None or plan.keep is not None:
        return True
    if any(w.rule in (SICK_RULE, KEEP_RULE, GAP_RULE) for w in session.why):
        return True
    return any(s.id == session.id for b in plan.blocks for w in b.weeks if w.is_deload
               for s in w.sessions)


def _workouts_done(c: Container, user_id: str) -> int:
    return sum(s.status == SessionStatus.done
               for p in c.repo.list_plans(user_id) for s in p.all_sessions())


def _push(c: Container, user: UserModel, plan: Plan, session: Session,
          rec: athlete_state.Recovery, today: date) -> str | None:
    """One more set on the first exercise when the data says it's a good day."""
    rule = rulebook.get().rule(PUSH_RULE)
    then = rule.then
    if not recovered(rec):
        return None
    if _lighter_now(plan, session) or _workouts_done(c, user.user_id) < int(then["min_done"]):
        return None
    extra, max_sets = int(then["extra_sets"]), int(then["max_sets"])
    window = session_length.window_minutes(user)
    hours = last_night_hours(c, user.user_id, today)
    facts = {"slept": slept(hours)} if hours else {}
    case = "sleep" if facts else "sleep_unknown"
    session_id = session.id

    def _harder(p: Plan) -> None:
        s = next((x for x in p.all_sessions() if x.id == session_id), None)
        if s is None or s.status != SessionStatus.planned or adjusted_already(user, s):
            return
        lifts = _lifts(s, c.catalog)
        if not lifts or lifts[0].sets + extra > max_sets:
            return
        first = lifts[0]
        first.sets += extra
        if window is not None and session_length.is_over(s.estimated_minutes, window):
            first.sets -= extra  # no time for it: the workout stays as it was
            return
        p.version += 1
        # Named in their language: the line says which exercise, not "your first one".
        with i18n.use(user.locale):
            name = i18n_content.exercise_name(first.exercise_id, first.display_name)
        s.why.append(rule.trace(case, kind="load", version=p.version, exercise=name, **facts))

    before = plan
    try:
        after = plan_service.update_plan(c.repo, plan.id, _harder)
    except PlanVersionConflict:
        return None
    s = next((x for x in after.all_sessions() if x.id == session_id), None)
    trace = next((w for w in (s.why if s else []) if w.rule == PUSH_RULE), None)
    if trace is None:
        return None
    with i18n.use(user.locale):
        note = i18n_content.why_text(trace)
    pending_proposal.applied(user, plan.id, [note], before=before, after_version=after.version)
    # Its own record, not `readiness_eased`: a rough check-in later the same day still eases
    # it, and an Undo stays undone.
    user.readiness_pushed = [*user.readiness_pushed, session_id][-20:]
    c.repo.save_user_model(user)
    app_use.count(c.repo, user.user_id, app_use.of_feature(GOOD_DAYS))
    logger.info("recovery data pushed today's workout (%s)", case)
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
    health = health_data(c, user_id, today)
    nights = [o for o in health if athlete_state.metric_of(o) == "sleep_hours"
              and 0 <= (today - o.day).days <= 1
              and isinstance(o.payload.get("value"), (int, float))]
    if not nights:
        return None
    return float(max(nights, key=lambda o: o.day).payload["value"])
