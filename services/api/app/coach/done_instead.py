"""The athlete keeps doing another exercise than the planned one: the plan follows.

On the log screen (or in the live workout) the athlete can say they did another exercise in
a slot ("the barbell decline bench, not the dumbbell one"); the slot then names what was
done (session_log.name_done). Once is a crowded gym. The second time the same planned
exercise gives way to the same other one, it is what they do: the workouts still to do take
it in place of the planned one, and it joins the exercises they like, so the next programme
picks it too (selection.likes, the same list record_exercise_preference writes). Saved with
Undo (change_commit.undo), told in one line, never asked first.

It acts once per pair: on the second time exactly. An athlete who undid it is not asked
again on the third.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date

from app import i18n, i18n_content
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import DiffOp, DiffOpType, LoopType, Plan, PlanDiff, SessionStatus

logger = logging.getLogger(__name__)

#: How many workouts with the same exercise done in place of the same planned one make it a
#: habit the plan follows (convention: once can be the equipment being taken).
TIMES = 2

_TO_DO = (SessionStatus.planned, SessionStatus.synced)


@dataclass
class Followed:
    plan: Plan
    note: str
    undo_version: int


def times_done_instead(plans: list[Plan], planned_id: str, done_id: str) -> int:
    """Workouts, across the athlete's programmes, where `done_id` was done in place of
    `planned_id`."""
    return sum(1 for plan in plans for s in plan.all_sessions()
               if any(p.planned_exercise_id == planned_id and p.exercise_id == done_id
                      for p in s.prescriptions))


def follow(repo: Repository, catalog: ExerciseCatalog, plan: Plan, session_id: str,
           today: date) -> Followed | None:
    """After a log: each exercise done in place of the planned one for the second time
    replaces it in the workouts still to do. None when nothing changes (first time, no
    workout ahead has it, or the plan checks refuse it)."""
    from app.coach import log_correction, pending_proposal, plan_service

    session = plan.find_session(session_id)
    if session is None:
        return None
    plans = repo.list_plans(plan.user_id)
    pairs = [(p.planned_exercise_id, p.exercise_id) for p in session.prescriptions
             if p.planned_exercise_id and not p.added_in_log]
    pairs = [(x, y) for x, y in dict.fromkeys(pairs)
             if times_done_instead(plans, x, y) == TIMES]
    if not pairs:
        return None
    user = repo.get_user_model(plan.user_id)
    ops: list[DiffOp] = []
    told: list[tuple[str, str]] = []
    liked: list[str] = []
    with i18n.use(user.locale):
        for old_id, new_id in pairs:
            old, new = catalog.get(old_id), catalog.get(new_id)
            if old is None or new is None:
                continue
            old_name = i18n_content.exercise_name(old.id, old.name)
            new_name = i18n_content.exercise_name(new.id, new.name)
            found = [(s, p) for s in plan.all_sessions()
                     if s.status in _TO_DO and s.date >= today and s.id != session.id
                     and not any(q.exercise_id == new.id for q in s.prescriptions)
                     for p in s.prescriptions if p.exercise_id == old.id]
            if not found:
                continue
            ops += [DiffOp(op=DiffOpType.swap_exercise, session_id=s.id, prescription_id=p.id,
                           new_exercise_id=new.id, new_display_name=new.name,
                           rationale=i18n._("In place of {old}.", old=old_name))
                    for s, p in found]
            told.append((new_name, old_name))
            liked.append(new.name)
        if not ops:
            return None
        note = " ".join(i18n._("{new} from now on, in place of {old}.", new=n, old=o)
                        for n, o in told)
    result = plan_service.apply_diff_versioned(
        repo, catalog, plan.id,
        PlanDiff(ops=ops, scope="block", rationale=note, loop_type=LoopType.manual),
        expected_version=plan.version, today=today)
    if not result.applied:
        logger.info("done-instead follow refused: %s", result.rejected_reason)
        return None
    pending_proposal.applied(user, plan.id, [note], before=plan,
                             after_version=result.plan.version)
    repo.save_user_model(user)
    log_correction.record_preference(repo, catalog, plan.user_id, prefer=liked, avoid=[],
                                     reason="did it in place of the planned exercise twice")
    return Followed(plan=result.plan, note=note, undo_version=result.plan.version)
