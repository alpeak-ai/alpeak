"""Move one workout to a day the athlete picked in the app ("Do it today", "Move to another
day"), with the rest of the plan following.

The athlete picked the day, so the workout goes there or nowhere:

* a planned workout already on that day trades days with it ("do Thursday's today": today's
  goes to Thursday);
* the move goes through `adaptation.validate_and_apply`, the single verdict, like any change;
* when the checks refuse it as it is, `plan_fix.find` may keep the day by also moving other
  workouts of those weeks: that is applied, and the athlete reads which ones moved;
* a workout done before its week (next Tuesday's on Saturday) has the ones after it move
  up a training day, so no week is left short (`move_up`);
* a fix that would put the workout on another day is not applied (they picked the day):
  they read why that day doesn't work and, when there is one, the nearest day that does.

Nothing is ever reported as moved unless the plan stored after the change has it on that day.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app import i18n, i18n_content
from app.coach import ad_hoc, adaptation, move_up, plan_fix
from app.data.exercise_db import ExerciseCatalog
from app.models import Plan, SessionStatus
from app.models.diff import DiffOp, DiffOpType, PlanDiff


class MoveRefused(Exception):
    """The workout can't go to that day; the message is the athlete's sentence."""


@dataclass
class Move:
    diff: PlanDiff  # the change to apply (validated against `plan` as given)
    note: str  # what else changed, in plain words; "" when only the workout moved


def _day(d: date) -> str:
    from app.coach.session_edit import day_label

    return day_label(d)


def _moves(day: date, new_day: date) -> str:
    return plan_fix.sentence(i18n._("The {day} workout moves to {new_day}.", day=_day(day),
                                    new_day=_day(new_day)))


def _op(plan: Plan, session_id: str, day: date) -> DiffOp:
    s = next(s for s in plan.all_sessions() if s.id == session_id)
    return DiffOp(op=DiffOpType.move_session, session_id=s.id, new_date=day,
                  rationale=i18n._("Move {focus} from {day} to {new_day}",
                                   focus=i18n_content.focus_name(s.focus),
                                   day=_day(s.date), new_day=_day(day)))


def plan_move(plan: Plan, session_id: str, day: date, catalog: ExerciseCatalog, *,
              today: date) -> Move:
    """The change that puts workout `session_id` on `day`, or MoveRefused.
    Raises LookupError for a workout that isn't in the plan."""
    session = next((s for s in plan.all_sessions() if s.id == session_id), None)
    if session is None:
        raise LookupError(session_id)
    if session.status == SessionStatus.done:
        raise MoveRefused(i18n._("This workout is already done."))
    if day < today:
        raise MoveRefused(i18n._("Pick today or a later day."))
    if day == session.date:
        return Move(diff=PlanDiff(ops=[]), note="")
    try:
        ad_hoc.check_placeable(plan, day)
    except ad_hoc.AdHocError as exc:
        raise MoveRefused(i18n._("That day is outside your current plan.")) from exc
    ops = [_op(plan, session_id, day)]
    swapped = ""
    other = ad_hoc.session_on(plan, day, exclude=session_id)
    if other is not None:
        if other.status not in (SessionStatus.planned, SessionStatus.synced) or session.date < today:
            raise MoveRefused(plan_fix.sentence(
                i18n._("You already have a workout on {day}.", day=_day(day))))
        # Trade days: the workout that was there goes where this one was.
        ops.append(_op(plan, other.id, session.date))
        swapped = _moves(day, session.date)
    diff = PlanDiff(ops=ops, scope="session")
    result = adaptation.validate_and_apply(plan, diff, catalog, today=today)
    if result.applied:
        if other is None and (up := move_up.extend(plan, diff, catalog, today=today)):
            return Move(diff=up.diff, note=up.note)
        return Move(diff=diff, note=swapped)
    if result.conflict:
        raise MoveRefused(i18n._("Your plan just changed. Try again."))
    fix = plan_fix.find(plan, diff, result, catalog, today=today)
    if fix is not None and fix.kind == "moved_others":
        moved = [_moves(a, b) for a, b in fix.moved]
        return Move(diff=fix.diff, note=" ".join([swapped, *moved]).strip())
    words = i18n._("{day} doesn't work: it would mean {why}.", day=_day(day),
                   why=plan_fix.why(result.new_issues or []))
    if fix is not None and fix.kind == "other_day":
        to = next((op.new_date for op in fix.diff.ops
                   if op.session_id == session_id and op.new_date), None)
        if to is not None:
            words = f"{plan_fix.sentence(words)} " + i18n._("{day} works.", day=_day(to))
    raise MoveRefused(plan_fix.sentence(words))
