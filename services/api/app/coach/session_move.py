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
* that is a warning, not a wall: when all the checks found is the rhythm of the week
  (the same muscles two days running, a heavy week, a fast build-up), they may do it
  anyway. The workout goes on their day and the rest of the plan makes up for it: a later
  workout now the day after one training the same muscles moves on a day when a free day
  makes it clean, or else is a little lighter on those muscles. Only the issues they were
  warned about are accepted (`Move.accepted`), so nothing else slips through.

What stays refused: a workout already done, a day in the past, a day outside the plan, a
day that already has a logged workout, and anything while a health flag pauses the plan
(the route's `plan_not_on_hold`).

Nothing is ever reported as moved unless the plan stored after the change has it on that day.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from app import i18n, i18n_content
from app.coach import ad_hoc, adaptation, move_up, plan_fix, safety
from app.data.exercise_db import ExerciseCatalog
from app.models import Plan, SessionStatus
from app.models.diff import DiffOp, DiffOpType, PlanDiff

#: What the athlete may override: the rhythm of their own week. Every other refusal stands.
OVERRIDABLE = frozenset({"recovery", "weekly", "jump"})
#: How many days on a later workout may move to get its rest back.
MAX_SHIFT = 2
_OPEN = (SessionStatus.planned, SessionStatus.synced)


class MoveRefused(Exception):
    """The workout can't go to that day as the plan stands; the message is the athlete's
    sentence. `warning` set: a heads-up they may override ("Do it anyway"), in one
    sentence; `other_day`: the nearest day that works, when there is one."""

    def __init__(self, message: str, *, warning: str = "", other_day: date | None = None):
        super().__init__(message)
        self.warning = warning
        self.other_day = other_day


@dataclass
class Move:
    diff: PlanDiff  # the change to apply (validated against `plan` as given)
    note: str  # what else changed, in plain words; "" when only the workout moved
    #: The issues the athlete was warned about and went ahead with (pass to the apply).
    accepted: list[str] = field(default_factory=list)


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
              today: date, anyway: bool = False) -> Move:
    """The change that puts workout `session_id` on `day`, or MoveRefused. With `anyway`
    (the athlete saw the warning and went ahead), a move refused only over the rhythm of
    the week goes through, the rest of the plan making up for it.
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
    issues = list(result.new_issues or [])
    soft = bool(issues) and all(getattr(i, "kind", None) in OVERRIDABLE for i in issues)
    if anyway and soft:
        return _anyway(plan, diff, session_id, catalog, today=today)
    words = i18n._("{day} doesn't work: it would mean {why}.", day=_day(day),
                   why=plan_fix.why(issues))
    to = None
    if fix is not None and fix.kind == "other_day":
        to = next((op.new_date for op in fix.diff.ops
                   if op.session_id == session_id and op.new_date), None)
        if to is not None:
            words = f"{plan_fix.sentence(words)} " + i18n._("{day} works.", day=_day(to))
    warning = plan_fix.sentence(i18n._("It would mean {why}.", why=plan_fix.why(issues))) if soft else ""
    raise MoveRefused(plan_fix.sentence(words), warning=warning, other_day=to)


def _new_issues(plan: Plan, base: set[str], ops: list[DiffOp], catalog: ExerciseCatalog,
                today: date) -> list[safety.Issue] | None:
    """The issues `ops` bring to `plan`, or None when they would lose a workout."""
    candidate = adaptation.apply_diff(plan, PlanDiff(ops=ops, scope="session"), catalog)
    if adaptation.lost_sessions(plan, candidate):
        return None
    return [i for i in safety.validate_plan(candidate, catalog, today=today) if i not in base]


def _anyway(plan: Plan, diff: PlanDiff, session_id: str, catalog: ExerciseCatalog, *,
            today: date) -> Move:
    """The move the athlete insisted on, with later workouts making up for it: each open
    workout after it that now trains the same muscles the day after another moves on up
    to `MAX_SHIFT` days when that leaves it clean and breaks nothing new, or else does one
    set fewer of the lifts for those muscles. The workout itself stays as it is: they
    asked for it."""
    base = set(safety.validate_plan(plan, catalog, today=today))
    ops = list(diff.ops)
    issues = _new_issues(plan, base, ops, catalog, today)
    if issues is None:
        raise MoveRefused(i18n._("Your plan just changed. Try again."))
    away = {d for e in plan.events if e.unavailable for d in e.days()}
    done: set[str] = {session_id}
    for issue in sorted((i for i in issues if i.kind == "recovery"), key=lambda i: i.days[1]):
        candidate = adaptation.apply_diff(plan, PlanDiff(ops=ops, scope="session"), catalog)
        later = ad_hoc.session_on(candidate, issue.days[1])
        if (later is None or later.id in done or later.status not in _OPEN
                or later.date <= today or any(p.actuals for p in later.prescriptions)):
            continue
        done.add(later.id)
        shifted = False
        for k in range(1, MAX_SHIFT + 1):
            to = later.date + timedelta(days=k)
            if to in away or ad_hoc.session_on(candidate, to, exclude=later.id) is not None:
                continue
            try:
                ad_hoc.check_placeable(candidate, to)
            except ad_hoc.AdHocError:
                continue
            trial = [o for o in ops if o.session_id != later.id or o.op != DiffOpType.move_session]
            trial.append(_op(plan, later.id, to))
            found = _new_issues(plan, base, trial, catalog, today)
            # Fewer issues and none new: the shift only gives rest back.
            if found is not None and set(found) < set(issues):
                ops, issues, shifted = trial, found, True
                break
        if shifted:
            continue
        muscles = {i.muscle for i in issues
                   if i.kind == "recovery" and i.days and i.days[1] == later.date}
        eased = [
            DiffOp(op=DiffOpType.adjust_sets, session_id=later.id, prescription_id=p.id,
                   sets_delta=-1,
                   rationale=i18n._("One set fewer to recover from the day before"))
            for p in later.prescriptions
            if p.sets > adaptation.MIN_SETS and not p.work_seconds
            and (ex := catalog.get(p.exercise_id)) is not None
            and muscles & set(ex.primary_muscles or [])
        ]
        if eased:
            ops = [*ops, *eased]
    final = _new_issues(plan, base, ops, catalog, today)
    if final is None or any(i.kind not in OVERRIDABLE for i in final):
        ops = list(diff.ops)  # making up for it broke something else: the plain move
        final = _new_issues(plan, base, ops, catalog, today) or []
    return Move(diff=PlanDiff(ops=ops, scope="session"), note=_note(plan, ops, session_id),
                accepted=[str(i) for i in final])


def _note(plan: Plan, ops: list[DiffOp], session_id: str) -> str:
    """What else changed, from the change itself: each other workout that moves (from the
    day it was on), then each one made lighter (on the day it ends up on)."""
    was = {s.id: s.date for s in plan.all_sessions()}
    now = dict(was)
    out: list[str] = []
    for op in ops:
        if op.op == DiffOpType.move_session and op.session_id and op.new_date:
            now[op.session_id] = op.new_date
            if op.session_id != session_id:
                out.append(_moves(was[op.session_id], op.new_date))
    lighter = dict.fromkeys(op.session_id for op in ops
                            if op.op == DiffOpType.adjust_sets and op.session_id)
    out += [plan_fix.sentence(i18n._("The {day} workout is a little lighter.", day=_day(now[sid])))
            for sid in lighter if sid]
    return " ".join(out)
