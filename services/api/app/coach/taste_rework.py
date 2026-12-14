"""Rework the workouts still to do around what the athlete likes, when they ask.

On Profile the athlete marks exercises they like, dislike or never want, and equipment
they prefer or never want. Saving that only updates the profile; the workouts already
planned stay as they are until the athlete chooses to rework them (the app offers it
right after the save, and only when something would change).

The rework swaps exercises in the workouts still to do, the way the planner would pick
them today (`planner.alternatives_for`: the same job (same main muscle, push for push), inside their equipment,
level, injuries and never-lists):

* an exercise they now rule out (disliked, never, equipment they never want or no longer
  have) is replaced;
* where a liked exercise fits the same slot, it comes in;
* where they prefer some equipment and an option uses it, that option comes in
  (body-weight exercises stay: preferring dumbbells doesn't mean no more push-ups).

The same exercise is swapped for the same pick in every workout, the change goes through
the plan checks like any other, and it is saved with Undo (`change_commit.undo`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date

from app import i18n, i18n_content
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import DiffOp, DiffOpType, Exercise, LoopType, Plan, PlanDiff, SessionStatus

logger = logging.getLogger(__name__)

_TO_DO = (SessionStatus.planned, SessionStatus.synced)
_BODY = "body only"


@dataclass
class Swap:
    session_id: str
    prescription_id: str
    old: Exercise
    new: Exercise


@dataclass
class Reworked:
    plan: Plan
    note: str
    undo_version: int


def swaps(repo: Repository, catalog: ExerciseCatalog, plan: Plan, today: date, *,
          drop: set[str] | None = None) -> list[Swap]:
    """What a rework would change in `plan`'s workouts from `today` on (empty: nothing).
    With `drop` (exercise ids): only those exercises change, each for its best pick (an
    exercise the athlete just said they didn't like, app/coach/exercise_taste.py)."""
    from app.coach import novelty, planner
    from app.coach.profile import ProfileService

    user = repo.get_user_model(plan.user_id)
    others = [p for p in repo.list_plans(plan.user_id) if p.id != plan.id]
    history = novelty.history_for(others, user, catalog)
    inputs = ProfileService(repo).get_planning_inputs(plan.user_id)
    rules = planner._constraints_for(user, inputs, history)

    def ruled_out(ex: Exercise) -> bool:
        if not rules.option_ok(ex):
            return True
        if ex.movement_pattern is None:
            return False
        return ex.id not in {c.id for c in catalog.by_pattern(ex.movement_pattern, user.equipment)}

    def better(ex: Exercise, options: list[Exercise]) -> Exercise | None:
        if drop is not None:
            liked = next((c for c in options if planner._is_preferred(c, rules.preferred)), None)
            return liked or (options[0] if options else None)
        if ruled_out(ex):
            return options[0] if options else None
        if planner._is_preferred(ex, rules.preferred):
            return None
        liked = next((c for c in options if planner._is_preferred(c, rules.preferred)), None)
        if liked is not None:
            return liked
        gear = rules.preferred_equipment
        if gear and ex.equipment not in gear and ex.equipment != _BODY:
            return next((c for c in options if c.equipment in gear), None)
        return None

    out: list[Swap] = []
    picked: dict[str, str] = {}  # old exercise id -> its replacement, the same everywhere
    for session in sorted(plan.all_sessions(), key=lambda s: s.date):
        if session.status not in _TO_DO or session.date < today:
            continue
        taken = {p.exercise_id for p in session.prescriptions}
        for presc in session.prescriptions:
            ex = catalog.get(presc.exercise_id)
            if ex is None or ex.movement_pattern is None:
                continue  # finishers and anything the catalog doesn't know stay
            if drop is not None and ex.id not in drop:
                continue
            options = planner.alternatives_for(ex, catalog, user, inputs, history,
                                               taken=taken, focuses={session.focus}, limit=6,
                                               same_lift=True)
            new = None
            if ex.id in picked:
                new = next((c for c in options if c.id == picked[ex.id]), None)
            if new is None:
                new = better(ex, options)
            if new is None:
                continue
            picked.setdefault(ex.id, new.id)
            taken = (taken - {ex.id}) | {new.id}
            out.append(Swap(session.id, presc.id, ex, new))
    return out


def rework(repo: Repository, catalog: ExerciseCatalog, plan: Plan, today: date) -> Reworked | None:
    """Make the swaps and save them with Undo; None when nothing changes or the plan checks
    refuse them."""
    from app.coach import pending_proposal, plan_service

    found = swaps(repo, catalog, plan, today)
    if not found:
        return None
    user = repo.get_user_model(plan.user_id)
    with i18n.use(user.locale):
        names = {s.new.id: i18n_content.exercise_name(s.new.id, s.new.name) for s in found}
        olds = {s.old.id: i18n_content.exercise_name(s.old.id, s.old.name) for s in found}
        ops = [DiffOp(op=DiffOpType.swap_exercise, session_id=s.session_id,
                      prescription_id=s.prescription_id, new_exercise_id=s.new.id,
                      new_display_name=s.new.name,
                      rationale=i18n._("In place of {old}.", old=olds[s.old.id]))
               for s in found]
        brought = list(dict.fromkeys(names[s.new.id] for s in found))
        more = len(brought) - 3
        note = (i18n.ngettext("{names} and {n} more in your workouts from now on.",
                              "{names} and {n} more in your workouts from now on.",
                              more, names=", ".join(brought[:3]))
                if more > 0 else
                i18n._("{names} in your workouts from now on.", names=i18n.join_and(brought)))
    result = plan_service.apply_diff_versioned(
        repo, catalog, plan.id,
        PlanDiff(ops=ops, scope="block", rationale=note, loop_type=LoopType.manual),
        expected_version=plan.version, today=today)
    if not result.applied:
        logger.info("taste rework refused: %s", result.rejected_reason)
        return None
    pending_proposal.applied(user, plan.id, [note], before=plan,
                             after_version=result.plan.version)
    repo.save_user_model(user)
    return Reworked(plan=result.plan, note=note, undo_version=result.plan.version)
