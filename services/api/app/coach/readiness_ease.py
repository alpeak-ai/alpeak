"""A rough check-in eases today's workout, right away (rule readiness.ease_today.v1).

The athlete taps a few stars on Today ("How do you feel?"). When the answers say it's a
rough day (a short night, low energy, sore muscles, a lot of stress) and today's workout is
still to do, it gets a little lighter on the spot: an extra rep in the tank on each lift,
and with two or more rough answers, one set fewer too. The change is saved like any coach
change, so Undo puts it back (`change_commit.undo`), and it happens once per workout:
editing the check-in later never stacks a second easing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date

from app import i18n, rulebook
from app.coach import pending_proposal, plan_service
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import DiffOp, DiffOpType, IntensityType, Plan, PlanDiff, SessionStatus, UserModel
from app.models.plan import LOOSEN_UP, Session, WarmUpStyle
from app.models.readiness import ReadinessEntry

logger = logging.getLogger(__name__)

#: Exercises a rough day leaves alone: they are not taken near failure anyway.
_FINISHERS = frozenset({"cardio", "mobility", "balance"})


@dataclass
class Eased:
    note: str
    plan: Plan
    undo_version: int


def rough_signs(entry: ReadinessEntry) -> int:
    """How many answers say it's a rough day. Soreness and stress are stored with 5 as
    the worst (the app shows them flipped, as "Muscles feel fresh" and "Calm")."""
    then = rulebook.get().rule("readiness.ease_today.v1").then
    low, high = int(then["poor_sleep_max"]), int(then["poor_body_min"])
    energy_low = int(then["poor_energy_max"])
    signs = [
        entry.sleep is not None and entry.sleep <= low,
        entry.energy is not None and entry.energy <= energy_low,
        entry.soreness is not None and entry.soreness >= high,
        entry.stress is not None and entry.stress >= high,
    ]
    return sum(signs)


def todays_workout(plan: Plan, day: date) -> Session | None:
    """Not one of the mobility programme: it asks how they feel itself (routine_service.say)."""
    for s in plan.all_sessions():
        if s.date == day and s.status == SessionStatus.planned and s.prescriptions \
                and s.focus != LOOSEN_UP:
            return s
    return None


def ease_ops(session: Session, catalog: ExerciseCatalog, signs: int) -> list[DiffOp]:
    then = rulebook.get().rule("readiness.ease_today.v1").then
    extra, fewer_from, min_sets = (float(then["extra_rir"]), int(then["fewer_sets_from"]),
                                   int(then["min_sets"]))
    ops: list[DiffOp] = []
    for p in session.prescriptions:
        ex = catalog.get(p.exercise_id)
        if ex is not None and ex.category in _FINISHERS:
            continue
        if p.intensity_type == IntensityType.rir and p.intensity_value is not None:
            ops.append(DiffOp(op=DiffOpType.adjust_intensity, session_id=session.id,
                              prescription_id=p.id, intensity_delta=extra,
                              rationale=f"{p.display_name}: one more rep in reserve"))
        if signs >= fewer_from and p.sets > min_sets:
            ops.append(DiffOp(op=DiffOpType.adjust_sets, session_id=session.id,
                              prescription_id=p.id, sets_delta=-1,
                              rationale=f"{p.display_name}: one set fewer"))
    if ops and session.warm_up is not None:
        # A rough day starts a little slower: a longer warm-up (warmup.adjust.v1).
        extra = int(rulebook.get().rule("warmup.adjust.v1").then["rough_day_extra_minutes"])
        style = session.warm_up_style or WarmUpStyle()
        style = style.model_copy(update={"extra_minutes": style.extra_minutes + extra})
        ops.append(DiffOp(op=DiffOpType.set_warm_up, session_id=session.id, warm_up_style=style,
                          rationale=f"warm-up {extra} min longer"))
    return ops


def _note(entry: ReadinessEntry, signs: int, fewer: bool, warm_up: int = 0) -> str:
    then = rulebook.get().rule("readiness.ease_today.v1").then
    short_night = entry.sleep is not None and entry.sleep <= int(then["poor_sleep_max"])
    if short_night and signs == 1:
        lead = i18n._("Short night, so today's workout is a little lighter")
    else:
        lead = i18n._("Rough day, so today's workout is a little lighter")
    if fewer:
        rest = i18n._("one set fewer on each exercise, and you stop each set one rep earlier.")
    else:
        rest = i18n._("you stop each set one rep earlier.")
    note = i18n._("{lead}: {rest}", lead=lead, rest=rest)
    if warm_up:
        note += " " + i18n._("And {minutes} more minutes of warm-up.", minutes=warm_up)
    return note


def ease_today(repo: Repository, catalog: ExerciseCatalog, user: UserModel,
               entry: ReadinessEntry, today: date) -> Eased | None:
    """Ease today's workout for a rough check-in, save it with Undo, and say what changed.
    None when the day isn't rough, nothing is planned today, or it was eased already."""
    if entry.day != today or rough_signs(entry) == 0:
        return None
    plans = repo.list_plans(user.user_id)
    if not plans:
        return None
    plan = plans[-1]
    session = todays_workout(plan, today)
    if session is None or session.id in user.readiness_eased:
        return None
    signs = rough_signs(entry)
    ops = ease_ops(session, catalog, signs)
    if not ops:
        return None
    with i18n.use(user.locale):
        warm = next((op.warm_up_style.extra_minutes for op in ops
                     if op.op == DiffOpType.set_warm_up and op.warm_up_style is not None), 0)
        note = _note(entry, signs, any(op.op == DiffOpType.adjust_sets for op in ops), warm)
    diff = PlanDiff(ops=ops, scope="session", rationale=note)
    result = plan_service.apply_diff_versioned(repo, catalog, plan.id, diff,
                                               expected_version=plan.version, today=today)
    if not result.applied:
        logger.info("check-in did not ease today's workout: %s", result.rejected_reason)
        return None
    pending_proposal.applied(user, plan.id, [note], before=plan,
                             after_version=result.plan.version)
    user.readiness_eased = [*user.readiness_eased, session.id][-20:]
    repo.save_user_model(user)
    return Eased(note=note, plan=result.plan, undo_version=result.plan.version)
