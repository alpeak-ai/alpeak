"""Skipped warm-ups shorten the next ones: the coach notices, cuts, says so once, with Undo.

When the athlete skips the warm-up `skips_to_shorten` workouts in a row (warmup.adjust.v1,
read from what the live workout logged: `Session.warm_up_done`), the warm-ups of the
workouts still to come keep the moves only, at the short end of the range. A warm-up they
keep skipping is time on the clock they don't use; a short one they might do.

It happens once per streak: exactly at the Nth skip in a row, so an Undo isn't undone again
by the next skip. The change is saved like any coach change (`pending_proposal.applied`
with the plan before), so the message's Undo puts it back (`change_commit.undo`).
"""

from __future__ import annotations

import logging
from datetime import date

from app import i18n, rulebook
from app.coach import feed, pending_proposal, plan_service
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import DiffOp, DiffOpType, Plan, PlanDiff, SessionStatus, UserModel
from app.models import warm_up as warm_up_model

logger = logging.getLogger(__name__)


def skip_streak(plan: Plan) -> int:
    """How many logged workouts in a row, latest first, skipped the warm-up."""
    logged = sorted((s for s in plan.all_sessions()
                     if s.status == SessionStatus.done and s.warm_up_done is not None),
                    key=lambda s: s.date)
    streak = 0
    for s in reversed(logged):
        if s.warm_up_done:
            break
        streak += 1
    return streak


def shorten_ops(plan: Plan, today: date) -> list[DiffOp]:
    """The changes that cut every warm-up still to come to the moves only, short."""
    ops: list[DiffOp] = []
    for s in plan.all_sessions():
        if s.status != SessionStatus.planned or s.date < today or s.warm_up is None:
            continue
        style = s.warm_up_style
        if style is not None and style.moves_only and style.shortened:
            continue
        new = warm_up_model.changed(style, "shorter")
        if new is None:
            continue
        new = new.model_copy(update={"moves_only": True})
        ops.append(DiffOp(op=DiffOpType.set_warm_up, session_id=s.id, warm_up_style=new,
                          rationale=f"{s.date.isoformat()}: shorter warm-up, moves only"))
    return ops


def after_log(repo: Repository, catalog: ExerciseCatalog, user: UserModel, plan: Plan,
              today: date) -> bool:
    """Shorten the coming warm-ups when this log made the skip streak reach the rule's
    count, and tell the athlete. False when nothing changed."""
    need = int(rulebook.get().rule("warmup.adjust.v1").then["skips_to_shorten"])
    if skip_streak(plan) != need:
        return False
    ops = shorten_ops(plan, today)
    if not ops:
        return False
    diff = PlanDiff(ops=ops, scope="plan", rationale="skipped warm-ups")
    result = plan_service.apply_diff_versioned(repo, catalog, plan.id, diff,
                                               expected_version=plan.version, today=today)
    if not result.applied:
        logger.info("warm-ups not shortened: %s", result.rejected_reason)
        return False
    upcoming = next((s for s in result.plan.all_sessions()
                     if s.status == SessionStatus.planned and s.date >= today
                     and s.warm_up is not None), None)
    minutes = max(1, round((upcoming.warm_up_seconds if upcoming else 0) / 60))
    with i18n.use(user.locale):
        text = i18n._("You've skipped the warm-up {count} times in a row, so the next ones are "
                      "shorter: {minutes} min, moves only.", count=need, minutes=minutes)
        pending_proposal.applied(user, plan.id, [text], before=plan,
                                 after_version=result.plan.version)
        repo.save_user_model(user)
        feed.post_assistant_message(
            repo, text, user_id=user.user_id,
            quick_replies=[{"label": i18n._("Undo"), "action": "undo",
                            "plan_id": plan.id, "version": str(result.plan.version)}])
    return True
