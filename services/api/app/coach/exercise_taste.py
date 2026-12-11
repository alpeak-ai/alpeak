"""Liked it or not: the log screen's thumbs on each exercise, and what the plan does with it.

After a workout the athlete can say, per exercise, whether they liked doing it (one tap,
never asked twice, never required). It lands on the log (Actual.liked), so the coach reads
it with the rest of the workout, and in the same lists record_exercise_preference writes:

* **liked**: joins the exercises they like, which the planner picks first (selection.likes),
  so it stays in the next programmes;
* **not liked**: joins the ones they avoid (selection.dislikes.v1), so no plan picks it
  again, and the workouts still to do swap it for the planner's next pick in the same slot
  (`taste_rework.swaps`, same movement and kind, inside their equipment, level and
  injuries), saved with Undo (change_commit.undo) and told in one line.

Behind the "exercise_likes" feature switch: off, a thumbs up/down sent anyway changes
nothing (the app doesn't show them).

The swap is made when the app asks right after the save (POST …/follow-taste), the way
done_instead.follow works; the like/dislike itself is saved with the log, so a log queued
offline still teaches it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date

from app import i18n, i18n_content
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import DiffOp, DiffOpType, LoopType, Plan, PlanDiff, Session

logger = logging.getLogger(__name__)


@dataclass
class Followed:
    plan: Plan
    note: str
    undo_version: int


def _tastes(session: Session) -> dict[str, bool]:
    """Exercise id -> liked, from the latest record of each exercise that says it."""
    out: dict[str, bool] = {}
    for p in session.prescriptions:
        said = [a.liked for a in p.actuals if a.liked is not None]
        if said:
            out[p.exercise_id] = said[-1]
    return out


def remember(repo: Repository, catalog: ExerciseCatalog, user_id: str, session: Session) -> None:
    """Save the session's likes/dislikes as exercise preferences (the lists the planner
    and the coach read). Nothing to save, nothing written."""
    from app import features
    from app.coach import log_correction

    if not features.is_on("exercise_likes", user_id):
        return
    tastes = _tastes(session)
    prefer = [ex.name for i, v in tastes.items() if v and (ex := catalog.get(i)) is not None]
    avoid = [ex.name for i, v in tastes.items() if not v and (ex := catalog.get(i)) is not None]
    if not prefer and not avoid:
        return
    liked = {x.lower() for x in log_correction.current_list(repo, user_id, log_correction.LIKED_EXERCISES_KEY)}
    avoided = {x.lower() for x in log_correction.current_list(repo, user_id, log_correction.AVOIDED_KEY)}
    prefer = [x for x in prefer if x.lower() not in liked]
    avoid = [x for x in avoid if x.lower() not in avoided]
    if prefer or avoid:
        log_correction.record_preference(repo, catalog, user_id, prefer=prefer, avoid=avoid,
                                         reason="said so after a workout")


def follow(repo: Repository, catalog: ExerciseCatalog, plan: Plan, session_id: str,
           today: date) -> Followed | None:
    """The exercises of this workout marked as not liked leave the workouts still to do.
    None when nothing changes (none disliked, none ahead, or the plan checks refuse it)."""
    from app import features
    from app.coach import pending_proposal, plan_service, taste_rework

    if not features.is_on("exercise_likes", plan.user_id):
        return None
    session = plan.find_session(session_id)
    if session is None:
        return None
    drop = {i for i, liked in _tastes(session).items() if not liked}
    if not drop:
        return None
    found = [s for s in taste_rework.swaps(repo, catalog, plan, today, drop=drop)
             if s.session_id != session.id]
    if not found:
        return None
    user = repo.get_user_model(plan.user_id)
    with i18n.use(user.locale):
        def name(ex) -> str:
            return i18n_content.exercise_name(ex.id, ex.name)

        ops = [DiffOp(op=DiffOpType.swap_exercise, session_id=s.session_id,
                      prescription_id=s.prescription_id, new_exercise_id=s.new.id,
                      new_display_name=s.new.name,
                      rationale=i18n._("In place of {old}.", old=name(s.old)))
               for s in found]
        pairs = list(dict.fromkeys((name(s.new), name(s.old)) for s in found))
        note = " ".join(i18n._("{new} from now on, in place of {old}.", new=n, old=o)
                        for n, o in pairs)
    result = plan_service.apply_diff_versioned(
        repo, catalog, plan.id,
        PlanDiff(ops=ops, scope="block", rationale=note, loop_type=LoopType.manual),
        expected_version=plan.version, today=today)
    if not result.applied:
        logger.info("dislike swap refused: %s", result.rejected_reason)
        return None
    pending_proposal.applied(user, plan.id, [note], before=plan,
                             after_version=result.plan.version)
    repo.save_user_model(user)
    return Followed(plan=result.plan, note=note, undo_version=result.plan.version)
