"""Back after a week or more without a workout: pick up where they stopped.

Someone who comes back finds a plan that went on without them: a row of missed workouts,
and a week further on than they are. Today says welcome back instead, with one tap that
puts the plan where they are (`pick_up`), saved with Undo:

* the first whole week they missed starts now, and every week after it moves with it;
* today gets that week's first workout, with the main exercises only and an easier effort
  (ramp.after_gap.v1); after two weeks or more the rest of that week is easier too;
* workouts of that week with no day left, and any missed before it, are skipped: nothing
  waits to be caught up on.

The plan stays on its dates when something ahead is tied to one (a trip, a race, a busy
stretch): then the missed ones are skipped and the next workout is the easier one.

While they're away the daily job moves and asks nothing, and doesn't build a next plan on
top of the one they left. Behind the feature switch `welcome_back`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise

from app import features, i18n, rulebook
from app.coach import life_stretch, pending_proposal, plan_service, routine_programme
from app.coach.ad_hoc import monday
from app.coach.session_edit import day_label
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import Plan, SessionStatus, UserModel, Week
from app.models.plan import Session

logger = logging.getLogger(__name__)

FEATURE = "welcome_back"
RULE = "ramp.after_gap.v1"
_PEAK_RULE = "block.length.event.v1"
#: Two workouts for the same muscles are this many days apart, unless the plan's own days
#: are closer (safety.same_muscle_recovery.v1).
_RECOVERY_DAYS = -(-int(rulebook.get().rule("safety.same_muscle_recovery.v1").then["min_hours"]) // 24)


@dataclass(frozen=True)
class Away:
    days: int  # since their last workout, or since the first one planned
    last_done: date | None


def on(repo: Repository, user_id: str) -> bool:
    return features.is_on(FEATURE, user_id, repo)


def _planned(plan: Plan) -> list[Session]:
    return sorted((s for s in plan.all_sessions() if not s.ad_hoc), key=lambda s: s.date)


def away(plan: Plan | None, today: date) -> Away | None:
    """How long they have been away from `plan`, when it is long enough to pick it up again
    and there is something left of it."""
    if plan is None or plan.sick_since is not None or routine_programme.is_one(plan):
        return None
    then = rulebook.get().rule(RULE).then
    done = [s.date for s in plan.all_sessions() if s.status == SessionStatus.done]
    last = max(done, default=None)
    missed = [s for s in _planned(plan)
              if s.date < today and life_stretch._open(s) and (last is None or s.date > last)]
    if len(missed) < int(then["missed"]):
        return None
    days = (today - (last or missed[0].date)).days
    if days < int(then["from_days"]):
        return None
    if _first_missed_week(plan, last) is None and not any(
            s.date >= today and life_stretch._open(s) for s in _planned(plan)):
        return None
    return Away(days=days, last_done=last)


def _first_missed_week(plan: Plan, last_done: date | None) -> int | None:
    """Where the first whole week after their last workout is in the block's weeks."""
    if not plan.blocks:
        return None
    for i, week in enumerate(plan.blocks[0].weeks):
        dates = [s.date for s in week.sessions if life_stretch._open(s)]
        if dates and (last_done is None or monday(min(dates)) > monday(last_done)):
            return i
    return None


def _tied_to_dates(plan: Plan, today: date) -> bool:
    return (plan.keep is not None
            or any(e.days()[-1] >= today for e in plan.events)
            or any(w.rule == _PEAK_RULE for b in plan.blocks for w in b.why))


def _restart(weeks: list[Week], today: date, min_gap: int) -> None:
    """The first of `weeks` starts now, the others follow."""
    first = weeks[0]
    old = monday(min(s.date for s in first.sessions))
    todo = sorted((s for s in first.sessions if life_stretch._open(s)), key=lambda s: s.date)
    # Their next training day after today, this week or next.
    weekdays = [s.date.weekday() for s in todo]
    this_week = [monday(today) + timedelta(days=d) for d in weekdays]
    after = [min(s.date for s in w.sessions) - old + monday(today)
             for w in weeks[1:2] if w.sessions]
    later = [d for d in this_week if d >= today + timedelta(days=min_gap)]
    fits = bool(later) or not after or (after[0] - today).days >= min_gap
    start = monday(today) if fits else monday(today) + timedelta(days=7)
    for w in weeks:
        for s in [*w.sessions, *w.mobility, *w.walks]:
            s.date += start - old
    if fits:
        for s, day in zip(todo, [today, *later], strict=False):
            s.date = day
        # No day left for these: they keep one of the week's days that has no workout now.
        free = [d for d in this_week if d != today and d not in later]
        for s, day in zip(todo[1 + len(later):], free, strict=False):
            s.date = day
            s.status = SessionStatus.skipped
        first.sessions.sort(key=lambda s: s.date)
        busy = {s.date for s in first.sessions if s.status != SessionStatus.skipped}
        for s in [*first.mobility, *first.walks]:
            if s.date < today or s.date in busy:
                s.status = SessionStatus.skipped


def pick_up(repo: Repository, catalog: ExerciseCatalog, user: UserModel, plan: Plan,
            today: date) -> life_stretch.Changed | None:
    """Put `plan` where they stopped. None when they haven't been away from it."""
    gap = away(plan, today)
    if gap is None:
        return None
    rule = rulebook.get().rule(RULE)

    def _put(p: Plan) -> None:
        at = None if _tied_to_dates(p, today) else _first_missed_week(p, gap.last_done)
        weeks = p.blocks[0].weeks[at:] if at is not None else []
        moving = {s.id for w in weeks for s in w.sessions}
        dates = sorted({s.date for s in _planned(p)})
        min_gap = min([(b - a).days for a, b in pairwise(dates)] + [_RECOVERY_DAYS])
        for s in _planned(p):
            if s.date < today and s.id not in moving and life_stretch._open(s):
                s.status = SessionStatus.skipped
        if weeks:
            _restart(weeks, today, min_gap)
            p.blocks[0].ended_noted = False
        ahead = [s for s in _planned(p) if s.date >= today and life_stretch._open(s)
                 and s.prescriptions]
        easier = [s for s in ahead if monday(s.date) == monday(ahead[0].date)] \
            if gap.days >= int(rule.then["whole_week_from_days"]) else ahead[:1]
        for i, s in enumerate(easier):
            if i == 0:
                s.prescriptions = life_stretch.main_only(s, catalog)
            life_stretch.ease(s, catalog, rule, first=i == 0, version=p.version + 1)
        p.version += 1

    after = plan_service.update_plan(repo, plan.id, _put)
    with i18n.use(user.locale):
        dates = sorted(s.date for s in _planned(after) if s.date >= today and life_stretch._open(s))
        if dates and dates[-1] > max(s.date for s in _planned(plan)):
            note = i18n._("Your plan continues on {day} and now ends on {end}.",
                          day=day_label(dates[0]), end=day_label(dates[-1])) \
                if dates[0] > today else i18n._(
                    "Your plan continues today and now ends on {end}.", end=day_label(dates[-1]))
        elif dates:
            note = i18n._("Your next workout is a short, easier one, on {day}.",
                          day=day_label(dates[0]))
        else:
            note = i18n._("Welcome back!")
    pending_proposal.applied(user, plan.id, [note], before=plan, after_version=after.version)
    repo.save_user_model(user)
    logger.info("picked the plan up after %d days away", gap.days)
    return life_stretch.Changed(plan=after, note=note, undo_version=after.version)
