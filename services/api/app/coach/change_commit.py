"""A plan change the coach makes is saved straight away, and can be undone in one tap.

An Apply step made the app look unsure of itself: either it does what was asked, or it is
of no use. So there is none. What made Apply safe stays, in code:

- every change is built and screened on the server and goes through the plan checks
  (`adaptation.validate_and_apply`: safety, coherence, lost workouts) before it is written;
  a change that fails them is never saved, and the coach finds another way (plan_fix);
- the write is a compare-and-set on the plan version, so a concurrent writer (a sync, a
  logged workout) is never overwritten;
- the plan as it was before the change is kept, so the card's Undo puts it back exactly,
  as long as nothing else changed the plan since.
"""

from __future__ import annotations

import logging

from pydantic import ValidationError

from app import clock
from app.coach import pending_proposal, plan_service
from app.coach.schemas import AdaptPreviewOut
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import PlanNotFoundError, PlanVersionConflict, Repository
from app.models import Plan, PlanDiff

logger = logging.getLogger(__name__)


class UndoError(Exception):
    """Nothing to undo, or the plan changed since (`reason`: nothing | changed)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def commit(repo: Repository, catalog: ExerciseCatalog, user_id: str,
           preview: AdaptPreviewOut, *, before: Plan | None = None
           ) -> AdaptPreviewOut | None:
    """Save the change `preview` shows. Returns the preview marked applied (with the new
    plan version), or None when it could not be saved (it fails the checks on the plan
    as it is now, or the plan is gone): nothing was written then. `before`: what Undo
    puts back when the change began with saves of its own (the week writer saves the
    athlete's notes and days first); else the plan as it is just before the ops."""
    try:
        diff = PlanDiff.model_validate(
            {"ops": preview.ops, "scope": preview.scope, "rationale": preview.rationale,
             "loop_type": preview.loop})
    except ValidationError:
        logger.warning("coach change could not be read back; not saved")
        return None
    if not diff.ops:
        return None
    expected = preview.expected_version
    given = before
    for _ in range(2):
        now = repo.get_plan(preview.plan_id)
        if now is None or now.user_id != user_id:
            return None
        before = given or now
        try:
            result = plan_service.apply_diff_versioned(
                repo, catalog, preview.plan_id, diff, expected_version=expected,
                # As the card was checked: a past workout never logged trained nothing.
                today=clock.today(), accepted=preview.accepted)
        except PlanNotFoundError:
            return None
        if result.conflict:
            # Something else wrote the plan during the turn (a sync, a logged workout):
            # the change is checked again on the plan as it is now (Undo then puts back
            # that plan: the older one would also undo what was written meanwhile).
            expected = None
            given = None
            continue
        if not result.applied:
            logger.info("coach change fails the checks on the current plan: %s",
                        result.rejected_reason)
            return None
        user = repo.get_user_model(user_id)
        pending_proposal.applied(user, preview.plan_id, [op.rationale for op in diff.ops],
                                 before=before, after_version=result.plan.version)
        repo.save_user_model(user)
        return preview.model_copy(update={"applied": True,
                                          "expected_version": result.plan.version})
    logger.warning("coach change kept meeting a concurrent write; not saved")
    return None


def undo(repo: Repository, user_id: str, plan_id: str, version: int | None = None) -> Plan:
    """Put the plan back as it was before the last change the coach saved. `version`: the
    plan version that change left (the card's), so an older card can't undo a later
    change. Raises UndoError when there is nothing to undo or the plan changed since."""
    user = repo.get_user_model(user_id)
    p = user.pending_proposal or {}
    if p.get("plan_id") != plan_id or not p.get("before") or not p.get("applied_at"):
        raise UndoError("nothing")
    current = repo.get_plan(plan_id)
    if current is None or current.user_id != user_id:
        raise UndoError("nothing")
    if current.version != p.get("after_version") or (
            version is not None and version != p.get("after_version")):
        raise UndoError("changed")
    restored = pending_proposal.unpack(p["before"])
    restored.version = current.version + 1
    try:
        repo.save_plan_versioned(plan_id, current.version, restored)
    except (PlanVersionConflict, PlanNotFoundError) as exc:
        raise UndoError("changed") from exc
    user.pending_proposal = {
        "plan_id": plan_id,
        "undone_at": clock.now().isoformat(),
        "changes": p.get("changes") or [],
        # The change itself, so the Undo can be taken back (`redo`) while nothing else moved.
        "after": pending_proposal.pack(current),
        "undone_version": restored.version,
        "undone_from": current.version,
    }
    repo.save_user_model(user)
    return restored


def redo(repo: Repository, user_id: str, plan_id: str) -> Plan:
    """Take an Undo back: the change it removed is in the plan again, with its own Undo.
    Raises UndoError when there is nothing to put back or the plan changed since."""
    user = repo.get_user_model(user_id)
    p = user.pending_proposal or {}
    if p.get("plan_id") != plan_id or not p.get("after") or not p.get("undone_at"):
        raise UndoError("nothing")
    current = repo.get_plan(plan_id)
    if current is None or current.user_id != user_id:
        raise UndoError("nothing")
    if current.version != p.get("undone_version"):
        raise UndoError("changed")
    again = pending_proposal.unpack(p["after"])
    again.version = current.version + 1
    # A workout's Why names the version its Undo takes: the change's version is new now.
    for s in again.all_sessions():
        for w in s.why:
            if w.facts.get("version") == p.get("undone_from"):
                w.facts["version"] = again.version
    try:
        repo.save_plan_versioned(plan_id, current.version, again)
    except (PlanVersionConflict, PlanNotFoundError) as exc:
        raise UndoError("changed") from exc
    pending_proposal.applied(user, plan_id, p.get("changes") or [], before=current,
                             after_version=again.version)
    repo.save_user_model(user)
    return again
