"""Swap one exercise from the app, with the reason saying how far the swap goes.

The athlete taps an exercise, picks why, then what instead:

* **not for me**: swapped in every workout still to do, and remembered as a dislike, so no
  plan picks it again (selection.dislikes.v1, the same lists the coach's
  record_exercise_preference writes);
* **just this workout** (the equipment is taken, a crowded gym): this workout only, the plan
  keeps it after.

"It hurts" is this workout only too, for something that spares where it hurts
(app/coach/sore_spots.py); anywhere the body drawing doesn't show goes to the coach, whose
pain path asks and adapts (safety.pain.v1). The choices are the planner's (`planner.alternatives_for`): the same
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
from app.coach import sore_spots
from app.coach.sore_spots import Spot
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
            prescription_id: str, *, limit: int = 4, done: bool = False,
            sore: Spot | None = None) -> list[Exercise]:
    """What the exercise can be swapped for, best first (none: nothing else fits).

    `sore`: where it hurts. The same job when it spares that spot, then what spares it.

    `done`: what the athlete may have done in its place, for the log ("did the barbell
    version instead"): the exercise as planned first, then the same list for it, on any
    workout, done ones too, leaving out only the other exercises of the workout."""
    from app.coach import planner

    ctx = _context(repo, catalog, plan, session_id, prescription_id, done=done)
    if ctx is None:
        return []
    ex, user, inputs, history, taken, focus = ctx
    found = planner.alternatives_for(ex, catalog, user, inputs, history, taken=taken,
                                     focuses={focus}, limit=limit if sore is None else 40)
    if sore is not None:
        session, slot = _target(plan, session_id, prescription_id)
        near = [e for e in found if sore_spots.spares(e, sore)][:2]
        rest = sore_spots.instead(ex, [sore], session.prescriptions, user, inputs, catalog,
                                  steady=slot.superset_group is None)
        found = [*near, *(e for e in rest if e not in near)][:limit]
    # For the log, the exercise as planned comes first: what to go back to.
    return [ex, *found] if done else found


def _context(repo: Repository, catalog: ExerciseCatalog, plan: Plan, session_id: str,
             prescription_id: str, *, done: bool = False):
    """What the swap list is worked out from: the exercise, the athlete, their profile,
    their history, the exercises already in the workout and its focus."""
    from app.coach import novelty
    from app.coach.profile import ProfileService

    session, presc = _target(plan, session_id, prescription_id, done=done)
    ex = catalog.get(presc.planned_exercise_id or presc.exercise_id if done else presc.exercise_id)
    if ex is None:
        return None
    user = repo.get_user_model(plan.user_id)
    others = [p for p in repo.list_plans(plan.user_id) if p.id != plan.id]
    history = novelty.history_for(others, user, catalog)
    inputs = ProfileService(repo).get_planning_inputs(plan.user_id)
    taken = {p.exercise_id for p in session.prescriptions if not (done and p.id == presc.id)}
    if done:
        taken.add(ex.id)
    return ex, user, inputs, history, taken, session.focus


def why_none(repo: Repository, catalog: ExerciseCatalog, plan: Plan, session_id: str,
             prescription_id: str) -> str | None:
    """Why the swap list is empty, in the athlete's words, when something of theirs is the
    reason (None: the catalog has nothing else for this muscle and kind of exercise).
    Each of their limits is lifted in turn, and the first one whose lifting brings a swap
    back is named: an injury, the exercises they'd rather not do, their equipment, the
    other options already being in the workout. A bare "no close swap" when their own
    profile empties the list reads as a broken app (2026-12-18)."""
    from dataclasses import replace

    from app.coach import planner

    ctx = _context(repo, catalog, plan, session_id, prescription_id)
    if ctx is None:
        return None
    ex, user, inputs, history, taken, focus = ctx

    def any_with(u=user, i=inputs, h=history, t=taken) -> bool:
        return bool(planner.alternatives_for(ex, catalog, u, i, h, taken=t, focuses={focus},
                                             limit=1))

    if user.injuries and any_with(u=user.model_copy(update={"injuries": []})):
        return i18n._("The other options don't suit your injury.")
    unwanted_user = user.model_copy(update={"dislikes": [], "novelty_vetoes": []})
    unwanted_inputs = inputs.model_copy(update={"avoid": [], "never_exercises": [],
                                                "never_equipment": []}) if inputs else None
    if any_with(u=unwanted_user, i=unwanted_inputs,
                h=replace(history, vetoed=frozenset(), disliked_families=frozenset())):
        return i18n._("The other options are ones you'd rather not do.")
    gym = sorted({e.equipment for e in catalog.all() if e.equipment})
    if user.equipment and any_with(u=user.model_copy(update={"equipment": gym})):
        return i18n._("Nothing else works this muscle with your equipment.")
    if any_with(t=set()):
        return i18n._("The other options are already in this workout.")
    return None


def swap(repo: Repository, catalog: ExerciseCatalog, plan: Plan, session_id: str,
         prescription_id: str, exercise_id: str, reason: Reason, *, today: date,
         sore: Spot | None = None) -> Swapped:
    """Make the swap, or SwapError. Raises LookupError for a workout or exercise that isn't
    in the plan."""
    from app.coach import log_correction, plan_service
    from app.models import DiffOp, DiffOpType, LoopType, PlanDiff

    session, presc = _target(plan, session_id, prescription_id)
    old = catalog.get(presc.exercise_id)
    new = next((c for c in options(repo, catalog, plan, session_id, prescription_id, limit=6,
                                    sore=sore)
                if c.id == exercise_id), None)
    if old is None or new is None:
        raise SwapError(i18n._("That exercise doesn't fit here. Pick one from the list."))
    old_name = i18n_content.exercise_name(old.id, old.name)
    new_name = i18n_content.exercise_name(new.id, new.name)
    if sore is not None:
        reason = "this_workout"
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
    if sore is not None:
        user = repo.get_user_model(plan.user_id)
        if sore_spots.remember(user, [sore], today):
            repo.save_user_model(user)
        # Often another kind of exercise: with its own sets and reps.
        ops = [sore_spots.change(session, sore_spots.replace(session, presc, new, [sore]), user,
                                 catalog, rationale)]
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
