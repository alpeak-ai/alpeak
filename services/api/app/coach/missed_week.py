"""A missed workout is moved, not lost: the coach rearranges the week and says so.

The morning after a planned workout didn't happen (nothing logged, skipped or synced for it),
the coach puts it on the next free day of the plan that passes the plan checks, the same
move as "Do it today" (`session_move.plan_move`, which may also shift other workouts of the
week to make room). Then it tells the athlete in one short message, with a one-tap way back:

    "Saw you missed Monday's workout. No worries, life happens: I moved it to Thursday.
     The rest of your week stays as it was."

Only a workout missed in the last `RECENT_DAYS` days, and only while training hasn't moved
on past it (nothing done since): an older one is history, not a plan. Only a single miss,
and only once per workout: two in a row is a pattern, and the "missed" check-in asks
whether the days still work. Nothing moves while the
plan is on hold for a health reason. When no day works, nothing changes and nothing is said
(Today still offers it: "Monday's workout", Do it today).

The move is saved like any coach change (`pending_proposal.applied` with the plan before),
so the message's "Undo" undoes exactly it (`change_commit.undo`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta

from app import i18n
from app.coach import feed, pending_proposal, plan_service, session_move
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import Plan, SessionStatus, UserModel
from app.models.plan import Session

logger = logging.getLogger(__name__)

#: How far back a missed workout is still moved.
RECENT_DAYS = 2
#: How far ahead it may go (the rest of this week and the start of the next).
AHEAD_DAYS = 6

_OPEN = (SessionStatus.planned, SessionStatus.synced)


@dataclass
class Moved:
    session_id: str
    from_day: date
    to_day: date
    message: str
    plan: Plan


def missed(plan: Plan, today: date) -> Session | None:
    """The most recent workout missed in the last few days, with nothing done since."""
    sessions = sorted(plan.all_sessions(), key=lambda s: s.date)
    out = [s for s in sessions if today - timedelta(days=RECENT_DAYS) <= s.date < today
           and s.status in _OPEN and not s.ad_hoc
           and not any(p.actuals for p in s.prescriptions)]
    if not out:
        return None
    last = out[-1]
    if any(s.date > last.date and s.status == SessionStatus.done for s in sessions):
        return None
    # One miss is moved; two in a row is a pattern, and the "missed" check-in asks
    # whether the days still work (app/coach/check_ins.py) instead.
    before = [s for s in sessions if s.date < last.date and not s.ad_hoc]
    if before and before[-1].status not in (SessionStatus.done, SessionStatus.skipped):
        return None
    return last


def _weekday(d: date) -> str:
    return i18n.day_name(d)


def rearrange(repo: Repository, catalog: ExerciseCatalog, user: UserModel, plan: Plan,
              today: date) -> Moved | None:
    """Move the latest missed workout to the first day that works and tell the athlete.
    None when nothing was missed, or no day works (then nothing changes)."""
    from app.coach import red_flags

    if red_flags.plan_pause(user) is not None:
        return None
    session = missed(plan, today)
    if session is None or session.id in user.missed_moved:
        return None
    with i18n.use(user.locale):
        taken = {s.date for s in plan.all_sessions() if s.id != session.id}
        move = day = None
        for k in range(AHEAD_DAYS + 1):
            d = today + timedelta(days=k)
            if d in taken:
                continue
            try:
                move = session_move.plan_move(plan, session.id, d, catalog, today=today)
            except (session_move.MoveRefused, LookupError):
                continue
            day = d
            break
        if move is None or day is None or not move.diff.ops:
            return None
        result = plan_service.apply_diff_versioned(repo, catalog, plan.id, move.diff,
                                                   expected_version=plan.version, today=today)
        if not result.applied:
            logger.info("missed workout not moved: %s", result.rejected_reason)
            return None
        changes = [op.rationale for op in move.diff.ops]
        pending_proposal.applied(user, plan.id, changes, before=plan,
                                 after_version=result.plan.version)
        user.missed_moved = [*user.missed_moved, session.id][-20:]
        repo.save_user_model(user)
        missed_day = _weekday(session.date)
        if day == today:
            text = i18n._("You missed {day}'s workout. No worries, life happens: I moved it "
                          "to today.", day=missed_day)
        elif day == today + timedelta(days=1):
            text = i18n._("You missed {day}'s workout. No worries, life happens: I moved it "
                          "to tomorrow.", day=missed_day)
        else:
            text = i18n._("You missed {day}'s workout. No worries, life happens: I moved it "
                          "to {new_day}.", day=missed_day, new_day=_weekday(day))
        rest = move.note or i18n._("The rest of your week stays as it was.")
        text = f"{text} {rest}"
        feed.post_assistant_message(
            repo, text, user_id=user.user_id,
            quick_replies=[{"label": i18n._("Undo"), "action": "undo",
                            "plan_id": plan.id, "version": str(result.plan.version)}])
    logger.info("missed workout moved for plan %s", plan.id)
    return Moved(session_id=session.id, from_day=session.date, to_day=day, message=text,
                 plan=result.plan)
