"""A rough check-in eases today's workout, right away (rule readiness.ease_today.v1).

The athlete taps a few stars on Today ("How do you feel?"). When the answers say it's a
rough day (a short night, low energy, sore muscles, a lot of stress) and today's workout is
still to do, it gets a little lighter on the spot: an extra rep in the tank on each lift,
and with two or more rough answers, one set fewer too. The change is saved like any coach
change, so Undo puts it back (`change_commit.undo`), and it happens once per workout:
editing the check-in later never stacks a second easing.

Sore somewhere (a tap on the body drawing): what loads that spot is swapped, in the same
change (app/coach/sore_spots.py).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from app import i18n, rulebook
from app.coach import pending_proposal, plan_service, sore_spots, start_loads
from app.coach.profile import ProfileService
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
    #: None: nothing changed, only something to say.
    undo_version: int | None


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
               entry: ReadinessEntry, today: date, spots: Sequence[sore_spots.Spot] = (),
               *, adapting: bool = True) -> Eased | None:
    """Fit today's workout to the check-in, save it with Undo, and say what changed: what
    loads a sore spot is swapped, and a rough day makes the rest lighter, once per workout
    (`adapting`: part of their membership). None when nothing changes."""
    if entry.day != today:
        return None
    if spots:
        # They said where it is sore: that is what's gone easy on, not the whole workout.
        entry = entry.model_copy(update={"soreness": None})
        if sore_spots.remember(user, spots, today):
            repo.save_user_model(user)
    plans = repo.list_plans(user.user_id)
    plan = plans[-1] if plans else None
    session = todays_workout(plan, today) if plan is not None else None
    if plan is None or session is None:
        return None
    ops: list[DiffOp] = []
    notes: list[str] = []
    with i18n.use(user.locale):
        if spots:
            inputs = ProfileService(repo).get_planning_inputs(user.user_id)
            done = sore_spots.around(session, spots, user, inputs, catalog)
            if done.swapped or done.dropped or done.kept:
                notes.append(sore_spots.note(spots, done, catalog))
            if done.swapped or done.dropped:
                ops.append(sore_spots.change(session, done.prescriptions, user, catalog, notes[0]))
                session = session.model_copy(update={"prescriptions": done.prescriptions})
        signs = rough_signs(entry) if adapting and session.id not in user.readiness_eased else 0
        lighter = ease_ops(session, catalog, signs) if signs else []
        if lighter:
            warm = next((op.warm_up_style.extra_minutes for op in lighter
                         if op.op == DiffOpType.set_warm_up and op.warm_up_style is not None), 0)
            fewer = any(op.op == DiffOpType.adjust_sets for op in lighter)
            notes.append(_note(entry, signs, fewer, warm))
        if spots and not notes:
            notes.append(i18n._("Nothing in today's workout is hard on it, so it stays as it is."))
    if not notes:
        return None
    note = " ".join(notes)
    if not (ops or lighter):
        return Eased(note=note, plan=plan, undo_version=None)
    diff = PlanDiff(ops=[*ops, *lighter], scope="session", rationale=note)
    result = plan_service.apply_diff_versioned(repo, catalog, plan.id, diff,
                                               expected_version=plan.version, today=today)
    if not result.applied:
        logger.info("check-in did not change today's workout: %s", result.rejected_reason)
        with i18n.use(user.locale):
            return Eased(note=i18n._("Today's workout couldn't be changed. Tap an exercise to swap it."),
                         plan=plan, undo_version=None) if spots else None
    out = result.plan
    # What came in starts from what is known of it, never from the old lift's weight.
    if ops and start_loads.refresh_latest(repo, user.user_id, today=today):
        out = repo.get_plan(plan.id) or out
    pending_proposal.applied(user, plan.id, notes, before=plan, after_version=out.version)
    if lighter:
        user.readiness_eased = [*user.readiness_eased, session.id][-20:]
    repo.save_user_model(user)
    return Eased(note=note, plan=out, undo_version=out.version)
