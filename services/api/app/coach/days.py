"""A day's version of a workout: shorter, for a day with less time than usual. The week
writer (app/coach/week_writer.py) places the workouts; what a workout becomes on a short day
(`fit_minutes`) or with other equipment (`away.adapt_session`) is code, so the model never
picks exercises.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.coach import novelty
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import Plan, Prescription, Session
from app.models.plan import session_seconds


def fit_minutes(session: Session, minutes: int, catalog: ExerciseCatalog | None = None
                ) -> list[Prescription] | None:
    """The session within `minutes`, as a real shorter workout: the smaller exercises at
    the end come down to two sets, then the last ones go (never fewer than two exercises,
    never the only one of a main movement, so the workout stays balanced), then the rest
    come down a set at a time. None when it already fits."""
    budget = minutes * 60
    if session_seconds(session) <= budget:
        return None
    work = [p.model_copy(deep=True) for p in session.prescriptions]

    def cut() -> bool:
        for floor, pool in ((2, work[1:]), (1, work)):
            for p in reversed(pool):
                if p.sets > floor:
                    p.sets -= 1
                    return True
            droppable = [i for i in range(len(work) - 1, 0, -1) if _spare(work, i, catalog)]
            if floor == 2 and len(work) > 2 and droppable:
                gone = work.pop(droppable[0])
                mates = [q for q in work if gone.superset_group
                         and q.superset_group == gone.superset_group]
                if len(mates) == 1:
                    mates[0].superset_group = None
                return True
        return False

    while session_seconds(session, work) > budget and cut():
        pass
    return stand_for(session.prescriptions, work)


def stand_for(full: list[Prescription], kept: list[Prescription]) -> list[Prescription]:
    """A shorter version of a workout (`kept`, from `full`) that still stands for the full
    one in the weekly checks (`Prescription.stands_for`), so the full workouts coming back
    aren't a jump."""
    by_id = {p.id: p for p in full}
    for k in kept:
        orig = by_id.get(k.id)
        k.stands_for = dict(orig.stands_for) if orig is not None and orig.stands_for \
            else {k.exercise_id: orig.sets if orig is not None else k.sets}
    kept_ids = {k.id for k in kept}
    for p in full:
        if p.id not in kept_ids and kept:
            for ex_id, n in (p.stands_for or {p.exercise_id: p.sets}).items():
                kept[0].stands_for[ex_id] = kept[0].stands_for.get(ex_id, 0) + n
    return kept


def _spare(work: list[Prescription], i: int, catalog: ExerciseCatalog | None) -> bool:
    """Whether the workout keeps every main movement without exercise `i`."""
    if catalog is None:
        return True
    from app.coach import safety

    def pattern(p: Prescription):
        ex = catalog.get(p.exercise_id)
        return ex.movement_pattern if ex else None

    mine = pattern(work[i])
    return mine not in safety.MAIN_PATTERNS or any(
        pattern(q) == mine for j, q in enumerate(work) if j != i)


@dataclass
class Context:
    user: object
    inputs: object
    history: novelty.History


def context(repo: Repository, catalog: ExerciseCatalog, plan: Plan) -> Context:
    from app.coach.profile import ProfileService

    user = repo.get_user_model(plan.user_id)
    others = [p for p in repo.list_plans(plan.user_id) if p.id != plan.id]
    return Context(user=user, inputs=ProfileService(repo).get_planning_inputs(plan.user_id),
                history=novelty.history_for(others, user, catalog))
