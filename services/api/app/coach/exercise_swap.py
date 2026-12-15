"""Swap one exercise from the app, with the reason saying how far the swap goes.

The athlete taps an exercise, picks why, then what instead:

* **not for me**: swapped in every workout still to do, and remembered as a dislike, so no
  plan picks it again (selection.dislikes.v1, the same lists the coach's
  record_exercise_preference writes);
* **just this workout** (the equipment is taken, a crowded gym): this workout only, the plan
  keeps it after.

"It hurts" is not a swap here: the app hands it to the coach, whose pain path asks and
adapts (safety.pain.v1). The choices are the planner's (`planner.alternatives_for`): the same
job (same main muscle, push for push), inside the athlete's equipment, level, injuries and dislikes, not already
in the workout, one per kind of equipment first (a dumbbell row offers a cable, machine or
bodyweight row, not three more dumbbell rows). The swap goes through the plan's diff path like any change.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app import i18n, i18n_content
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import Exercise, Plan, SessionStatus

logger = logging.getLogger(__name__)

Reason = Literal["not_for_me", "this_workout"]


class SwapError(Exception):
    """The swap can't be made; the message is the athlete's sentence."""


@dataclass
class Swapped:
    plan: Plan
    message: str


def _target(plan: Plan, session_id: str, prescription_id: str, *, done: bool = False):
    session = next((s for s in plan.all_sessions() if s.id == session_id), None)
    presc = next((p for p in session.prescriptions if p.id == prescription_id), None) \
        if session is not None else None
    if session is None or presc is None:
        raise LookupError(prescription_id)
    if not done and session.status not in (SessionStatus.planned, SessionStatus.synced):
        raise SwapError(i18n._("This workout is already done."))
    return session, presc


def check_slot(plan: Plan, session_id: str, prescription_id: str) -> None:
    """LookupError unless the workout and its exercise are in the plan."""
    _target(plan, session_id, prescription_id, done=True)


def options(repo: Repository, catalog: ExerciseCatalog, plan: Plan, session_id: str,
            prescription_id: str, *, limit: int = 4, done: bool = False) -> list[Exercise]:
    """What the exercise can be swapped for, best first (none: nothing else fits).

    `done`: what the athlete may have done in its place, for the log ("did the barbell
    version instead"): the exercise as planned first, then the same list for it, on any
    workout, done ones too, leaving out only the other exercises of the workout."""
    from app.coach import novelty, planner
    from app.coach.profile import ProfileService

    session, presc = _target(plan, session_id, prescription_id, done=done)
    ex = catalog.get(presc.planned_exercise_id or presc.exercise_id if done else presc.exercise_id)
    if ex is None:
        return []
    user = repo.get_user_model(plan.user_id)
    others = [p for p in repo.list_plans(plan.user_id) if p.id != plan.id]
    history = novelty.history_for(others, user, catalog)
    inputs = ProfileService(repo).get_planning_inputs(plan.user_id)
    taken = {p.exercise_id for p in session.prescriptions if not (done and p.id == presc.id)}
    if done:
        taken.add(ex.id)
    found = planner.alternatives_for(ex, catalog, user, inputs, history, taken=taken,
                                     focuses={session.focus}, limit=limit)
    # For the log, the exercise as planned comes first: what to go back to.
    return [ex, *found] if done else found


def swap(repo: Repository, catalog: ExerciseCatalog, plan: Plan, session_id: str,
         prescription_id: str, exercise_id: str, reason: Reason, *, today: date) -> Swapped:
    """Make the swap, or SwapError. Raises LookupError for a workout or exercise that isn't
    in the plan."""
    from app.coach import log_correction, plan_service
    from app.models import DiffOp, DiffOpType, LoopType, PlanDiff

    session, presc = _target(plan, session_id, prescription_id)
    old = catalog.get(presc.exercise_id)
    new = next((c for c in options(repo, catalog, plan, session_id, prescription_id, limit=6)
                if c.id == exercise_id), None)
    if old is None or new is None:
        raise SwapError(i18n._("That exercise doesn't fit here. Pick one from the list."))
    old_name = i18n_content.exercise_name(old.id, old.name)
    new_name = i18n_content.exercise_name(new.id, new.name)
    if reason == "not_for_me":
        targets = [(s, p) for s in plan.all_sessions()
                   if s.status in (SessionStatus.planned, SessionStatus.synced)
                   and (s.date >= today or s.id == session.id)
                   for p in s.prescriptions if p.exercise_id == old.id]
        rationale = i18n._("In place of {old}.", old=old_name)
        message = i18n._("{new} from now on. {old} won't come back.", new=new_name, old=old_name)
    else:
        targets = [(session, presc)]
        rationale = i18n._("In place of {old}, for this workout.", old=old_name)
        message = i18n._("{new} instead of {old} for this workout.", new=new_name, old=old_name)
    ops = [DiffOp(op=DiffOpType.swap_exercise, session_id=s.id, prescription_id=p.id,
                  new_exercise_id=new.id, new_display_name=new.name, rationale=rationale)
           for s, p in targets]
    result = plan_service.apply_diff_versioned(
        repo, catalog, plan.id,
        PlanDiff(ops=ops, scope="block" if reason == "not_for_me" else "session",
                 rationale=rationale, loop_type=LoopType.manual),
        expected_version=plan.version, today=today)
    if result.conflict:
        raise SwapError(i18n._("Your plan just changed. Try the swap again."))
    if not result.applied:
        logger.info("app swap refused: %s", result.rejected_reason)
        raise SwapError(i18n._("That swap doesn't fit this workout. Try another one."))
    if reason == "not_for_me":
        log_correction.record_preference(repo, catalog, plan.user_id, prefer=[], avoid=[old.name],
                                         reason="swapped it out in the app")
    # The new lift starts from what is known of it (a weight given, sets logged), or from
    # its first guess: never from the old lift's weight (adaptation.apply_diff clears it).
    from app.coach import start_loads

    out = result.plan
    if start_loads.refresh_latest(repo, plan.user_id, today=today):
        out = repo.get_plan(plan.id) or out
    return Swapped(plan=out, message=message)
