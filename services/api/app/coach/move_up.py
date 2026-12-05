"""A workout done before its week: the ones after it move up, so no week is left short.

Doing next Tuesday's workout on Saturday used to leave next week one workout short, and the
programme simply had a gap. A coach doesn't count weeks, it keeps the rhythm: the athlete
started early, so the next workouts each take the training day before theirs (the freed
day first), in order, on the days the plan already uses (schedule.athlete_days.v1 /
schedule.spread.v1). Every week keeps its count, and the programme ends a training day
earlier; nothing is added.

The rhythm guards recovery: a workout only moves up when the days since the workout before
it stay at least the 48 h the same muscles need (safety.same_muscle_recovery.v1), or the
plan's own shortest gap when the athlete's days are closer than that (back-to-back days
they chose; the plan checks still screen the muscles); otherwise it, and every one after
it, stays where it is. So doing Monday's on Sunday never puts Wednesday's on Monday.

Only a move into an earlier calendar week does this: a workout brought forward within its
week leaves that week's count as it was. The extended change still goes through
`adaptation.validate_and_apply`, the single verdict; when it fails, the plain move stands.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from itertools import pairwise

from app import i18n, i18n_content, rulebook
from app.coach import ad_hoc, adaptation
from app.data.exercise_db import ExerciseCatalog
from app.models import Plan, SessionStatus
from app.models.diff import DiffOp, DiffOpType, PlanDiff
from app.models.plan import Session

BOOK = rulebook.get()
_OPEN = (SessionStatus.planned, SessionStatus.synced)
#: Days between workouts so the same muscles recover (48 h).
_RECOVERY_DAYS = -(-int(BOOK.rule("safety.same_muscle_recovery.v1").then["min_hours"]) // 24)


@dataclass
class MovedUp:
    diff: PlanDiff  # the move plus every workout that moves up
    result: adaptation.DiffResult  # the verdict on it (applied)
    moved: int  # how many other workouts moved up
    note: str  # one line for the athlete


def _block_sessions(plan: Plan, session_id: str) -> list[Session]:
    for b in plan.blocks:
        sessions = [s for w in b.weeks for s in w.sessions]
        if any(s.id == session_id for s in sessions):
            return sessions
    return []


def ops(plan: Plan, diff: PlanDiff) -> list[DiffOp]:
    """The moves that keep the rhythm after `diff`'s early workout, or [] when `diff`
    moves no planned workout into an earlier week, or nothing can move up."""
    moves = [op for op in diff.ops if op.op == DiffOpType.move_session and op.new_date]
    if len(moves) != 1:  # a trade of days, or several moves: the athlete placed them
        return []
    op = moves[0]
    sessions = _block_sessions(plan, op.session_id or "")
    early = next((s for s in sessions if s.id == op.session_id), None)
    day = op.new_date
    if early is None or day is None or ad_hoc.monday(day) >= ad_hoc.monday(early.date):
        return []
    programmed = sorted(s.date for s in sessions if not s.ad_hoc)
    gaps = [(b - a).days for a, b in pairwise(programmed) if b > a]
    min_gap = min([*gaps, _RECOVERY_DAYS])
    later = sorted((s for s in sessions if s.date > early.date and not s.ad_hoc),
                   key=lambda s: s.date)
    # Workouts that stay put: every other workout of the plan (skipped ones train nothing),
    # and the early one on its new day.
    moving = {s.id for s in later}
    staying = {s.date for s in plan.all_sessions()
               if s.status != SessionStatus.skipped and s.id != early.id
               and s.id not in moving}
    staying.add(day)
    slots = [early.date, *(s.date for s in later)]
    out: list[DiffOp] = []
    for i, s in enumerate(later):
        if s.status not in _OPEN or any(p.actuals for p in s.prescriptions):
            break
        to = slots[i]
        before = max((d for d in staying if d < to), default=None)
        if before is not None and (to - before).days < min_gap:
            break  # too close to the workout before it: this one and the rest stay
        staying.add(to)
        out.append(DiffOp(op=DiffOpType.move_session, session_id=s.id, new_date=to,
                          rationale=i18n._("Move {focus} from {day} to {new_day}",
                                           focus=i18n_content.focus_name(s.focus),
                                           day=_day(s.date), new_day=_day(to))))
    return out


def _day(d: date) -> str:
    from app.coach.session_edit import day_label

    return day_label(d)


def extend(plan: Plan, diff: PlanDiff, catalog: ExerciseCatalog, *,
           today: date) -> MovedUp | None:
    """`diff` plus the workouts that move up after its early workout, when that passes the
    plan checks; None when nothing moves up or the extended change fails them."""
    more = ops(plan, diff)
    if not more:
        return None
    extended = diff.model_copy(update={"ops": [*diff.ops, *more]})
    result = adaptation.validate_and_apply(plan, extended, catalog, today=today)
    if not result.applied:
        return None
    note = i18n._("Your next workouts move up so every week stays full.")
    return MovedUp(diff=extended, result=result, moved=len(more), note=note)
