"""An imported workout deleted by the athlete.

A watch's or phone's service doesn't tell us when a workout is deleted on its side, so a
workout deleted there stays here until the athlete deletes it here too. It is then gone
from the plan, the profile and everything the coach reads, and never comes back with a
later sync (`dedupe.deleted_mark`).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.coach import activity_feed, change_commit, plan_service, start_loads
from app.coach.session_log import back_to_planned, bump, forget_evidence, manual_edits
from app.data.dedupe import deleted_mark, is_deleted
from app.models import ObservationKind, Plan, Session

if TYPE_CHECKING:
    from app.container import Container

logger = logging.getLogger(__name__)


def _counted(plan: Plan, external_id: str) -> list[Session]:
    return [s for s in [*plan.all_sessions(), *plan.walk_sessions()] if s.activity_id == external_id]


def _uncount(plan: Plan, external_id: str) -> None:
    """The plan workout it counted as is still to do; one the athlete also logged by hand
    stays done, with only what they logged."""
    for s in _counted(plan, external_id):
        if not manual_edits(s):
            back_to_planned(s)
            continue
        s.activity_id = None
        for p in s.prescriptions:
            p.actuals = [a for a in p.actuals if a.source != "garmin"]
            p.replaced_actuals = []
    bump(plan)


def delete(c: Container, user_id: str, activity_id: str) -> bool:
    """Delete the workout `activity_id` ("source:external id"). False when there is none."""
    source, _, external_id = activity_id.partition(":")
    kind = ObservationKind.activity
    stored = c.repo.get_observation(user_id, kind, source, external_id)
    if (stored is None or is_deleted(stored) or source in activity_feed.IN_APP
            or stored.payload.get("type") == "set"):
        return False

    def _remove() -> int:
        c.repo.replace_observation(deleted_mark(stored))
        return 1 + c.repo.delete_observations(user_id, source, f"{external_id}_set_")

    # Marked first, so a sync running meanwhile can't count it again.
    try:
        forget_evidence(c.repo, user_id, _remove)
    except Exception:
        # The workout goes whatever happens to the profile (rebuilt at the next sync).
        logger.exception("profile update after deleting an imported workout failed")
        _remove()
    for plan in c.repo.list_plans(user_id):
        eased = activity_feed.eased(plan, external_id)
        if eased and eased["undo_version"] == plan.version:
            # The workout it made lighter is as planned again.
            try:
                change_commit.undo(c.repo, user_id, plan.id, plan.version)
            except change_commit.UndoError:
                logger.info("the workout eased after a deleted one stays as it is")
        if _counted(plan, external_id):
            plan_service.update_plan(c.repo, plan.id, lambda p: _uncount(p, external_id))
    start_loads.refresh_latest(c.repo, user_id)
    return True
