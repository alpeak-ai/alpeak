"""A run or a match outside the plan eases the next workout that trains the same muscles
(rule events.ease_after_sport.v1).

When a workout comes in from a watch or phone (an endurance or sport session long enough
to load muscles, `athlete_state.sport_muscles`) and the next plan workout, later that day
or the next, trains some of those muscles, the lifts that train them get one more rep in
the tank; after a long session (`fewer_sets_from_minutes`), one set fewer too. Nothing
else changes. It happens once per workout, is saved like any coach change (Undo puts it
back, `change_commit.undo`), and the workout's Why says what happened, which is also
what the app shows on the workout and on the imported session.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import TYPE_CHECKING

from app import clock, i18n, rulebook
from app.coach import pending_proposal, plan_service
from app.coach.athlete_state import sport_muscles
from app.coach.chat_traits import clean_text
from app.data.repository import PlanVersionConflict
from app.models import ActivityKind, IntensityType, SessionStatus

if TYPE_CHECKING:
    from app.container import Container
    from app.data.exercise_db import ExerciseCatalog
    from app.models import ActivitySummary, Plan, Session

logger = logging.getLogger(__name__)

RULE = "events.ease_after_sport.v1"
_FINISHERS = frozenset({"cardio", "mobility", "balance"})


def _target(plan: Plan, day: date, today: date) -> Session | None:
    """The next open plan workout on the activity's day or the day after, not yet past."""
    for s in sorted(plan.all_sessions(), key=lambda s: s.date):
        if max(day, today) <= s.date <= day + timedelta(days=1) and s.status == SessionStatus.planned \
                and s.prescriptions:
            return s
    return None


def _lifts(session: Session, loaded: frozenset[str], catalog: ExerciseCatalog) -> list:
    out = []
    for p in session.prescriptions:
        ex = catalog.get(p.exercise_id)
        if ex is None or ex.category in _FINISHERS:
            continue
        if loaded & set(ex.primary_muscles or []):
            out.append(p)
    return out


def ease_after(c: Container, user_id: str, activities: list[ActivitySummary], *,
               today: date | None = None) -> list[str]:
    """Ease the next workout after each new off-plan session that loaded its muscles.
    Returns the plain notes of what changed (empty when nothing did)."""
    today = today or clock.today()
    rule = rulebook.get().rule(RULE)
    min_minutes = float(rule.then["min_minutes"])
    long_minutes = float(rule.then["fewer_sets_from_minutes"])
    min_sets = int(rule.then["min_sets"])
    recent = [a for a in activities
              if a.kind != ActivityKind.strength and a.day >= today - timedelta(days=1)
              and (a.duration_seconds or 0) / 60 >= min_minutes]
    if not recent:
        return []
    plans = c.repo.list_plans(user_id)
    if not plans:
        return []
    user = c.repo.get_user_model(user_id)
    notes: list[str] = []
    for a in sorted(recent, key=lambda a: a.start):
        minutes = (a.duration_seconds or 0) / 60
        loaded = sport_muscles(a.sport, a.name, minutes)
        plan = plans[-1]
        session = _target(plan, a.day, today)
        if not loaded or session is None or any(w.rule == RULE for w in session.why):
            continue
        if not _lifts(session, loaded, c.catalog):
            continue
        fewer = minutes >= long_minutes
        name = clean_text(a.name or a.sport or "", 60) or None
        session_id = session.id

        def _ease(p: Plan, _sid: str = session_id, _a: ActivitySummary = a,
                  _loaded: frozenset[str] = loaded, _fewer: bool = fewer, _name: str | None = name) -> None:
            s = next((x for x in p.all_sessions() if x.id == _sid), None)
            if s is None or s.status != SessionStatus.planned or any(w.rule == RULE for w in s.why):
                return
            changed = False
            for pr in _lifts(s, _loaded, c.catalog):
                if pr.intensity_type == IntensityType.rir and pr.intensity_value is not None:
                    pr.intensity_value += float(rule.then["extra_rir"])
                    changed = True
                if _fewer and pr.sets > min_sets:
                    pr.sets -= 1
                    changed = True
            if not changed:
                return
            p.version += 1
            s.why.append(rule.trace("fewer" if _fewer else "default", kind="load",
                                    activity=_name or "", activity_id=_a.external_id,
                                    version=p.version))

        before = plan
        try:
            after = plan_service.update_plan(c.repo, plan.id, _ease)
        except PlanVersionConflict:
            continue
        s = next((x for x in after.all_sessions() if x.id == session_id), None)
        trace = next((w for w in (s.why if s else []) if w.rule == RULE), None)
        if trace is None:
            continue
        with i18n.use(user.locale):
            note = i18n._("{weekday}'s workout is a little lighter after {activity}.",
                          weekday=i18n.day_name(session.date),
                          activity=name or i18n._("your workout"))
        pending_proposal.applied(user, plan.id, [note], before=before, after_version=after.version)
        c.repo.save_user_model(user)
        plans[-1] = after
        notes.append(note)
        # On their phone too, from the morning (app/push.py); not if they saw it in the app.
        from app import push

        push.queue(c.settings, c.repo, user_id, push.WEEK, note, route="/today")
    return notes
