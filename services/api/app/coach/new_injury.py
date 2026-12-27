"""The workouts still to do, around an injury just added to the profile.

An injury keeps its exercises out of any programme built after it (`safety.REGION_*`), but
the workouts already planned were built before. Here each exercise it keeps out is swapped,
in every workout still to do: for the planner's own next pick for the same job
(`taste_rework.swaps`), else for what spares that part of the body on a sore day
(`sore_spots.instead`). With neither, it comes out. No model: it is done at once.
"""

from __future__ import annotations

from datetime import date

from app.coach import planner, session_edit, sore_spots, taste_rework
from app.coach.profile import ProfileService
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import DiffOp, DiffOpType, Exercise, Plan, Prescription, UserModel


def ops(repo: Repository, catalog: ExerciseCatalog, plan: Plan, regions: list[str],
        today: date) -> list[DiffOp]:
    """The plan change that keeps `regions` out of the workouts from `today` on."""
    user = repo.get_user_model(plan.user_id)
    inputs = ProfileService(repo).get_planning_inputs(plan.user_id)
    rules = planner._constraints_for(user, inputs)
    only = planner._constraints_for(UserModel(injuries=regions), None)
    spots = [s for s, region in sore_spots.REGION.items() if region in regions]
    todo = [s for s in plan.all_sessions()
            if s.status in taste_rework.TO_DO and s.date >= today]
    loads = {ex.id for s in todo for p in s.prescriptions
             if (ex := catalog.get(p.exercise_id)) is not None
             and ex.category in sore_spots.WORK and only.region_reason(ex) is not None}
    if not loads:
        return []
    swaps = {(s.session_id, s.prescription_id): s.new
             for s in taste_rework.swaps(repo, catalog, plan, today, drop=loads)}
    out: list[DiffOp] = []
    for s in todo:
        now = list(s.prescriptions)
        for p in s.prescriptions:
            if p.exercise_id not in loads:
                continue
            old = catalog.get(p.exercise_id)
            assert old is not None
            new = swaps.get((s.id, p.id)) or next(iter(sore_spots.instead(
                old, spots, now, user, inputs, catalog, 1, steady=p.superset_group is None)
                if spots else []), None)
            at = now.index(p)
            now[at:at + 1] = [_in_place(p, old, new, rules)] if new is not None else []
        if not now or now == s.prescriptions:
            continue
        now = planner.big_lift_first(now, lambda p: catalog.get(p.exercise_id),
                                     lambda p: p.superset_group, rules.priority_ids)
        session_edit.fix_supersets(now)
        built = session_edit.with_rests(s, now, catalog, plan.blocks[0].goal)
        out.append(DiffOp(op=DiffOpType.set_exercises, session_id=s.id,
                          new_prescriptions=built.prescriptions))
    return out


def _in_place(slot: Prescription, old: Exercise, new: Exercise,
              rules: planner._Constraints) -> Prescription:
    """`new` for good: the slot's sets, and its reps and effort when both are main lifts or
    both small ones."""
    p = sore_spots.fill(slot, new)
    p.sets, p.stands_for = slot.sets, slot.stands_for
    if planner.small_lift(old) == planner.small_lift(new) and slot.rep_low and p.rep_low \
            and p.intensity_type == slot.intensity_type:
        p.rep_low, p.rep_high, p.intensity_value = slot.rep_low, slot.rep_high, slot.intensity_value
    p.notes = rules.knee_note(new)
    return p
