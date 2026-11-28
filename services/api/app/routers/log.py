"""Session logging endpoints (M2, Chunk 2).

Records what you actually did and changes a session's status. Both mutate the Plan (the
source of truth) and bump its version, so the calendar and the adaptation loop see the
update immediately.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException

from app.auth import get_user_id, plan_not_on_hold
from app.coach import plan_service
from app.coach import session_log as log_service
from app.coach.schemas import (
    DeleteLogOut,
    LogSessionRequest,
    RescheduleRequest,
    SessionStatusRequest,
)
from app.container import get_container
from app.data.observation import session_log_to_observations
from app.data.repository import PlanNotFoundError, PlanVersionConflict
from app.models import Actual, Session, SessionStatus

router = APIRouter()

logger = logging.getLogger("ai-gym-coach.log")


def _feed_profile_from_log(c, user_id: str, session: Session, entries: dict[str, Actual],
                           plan_id: str | None = None) -> None:
    """A logged workout is profile evidence: store the performed sets as manual
    observations (manual wins, DESIGN.md §2.6) and rebuild the persisted profile so the
    new workout shows up in traits immediately. Best-effort — logging itself already
    succeeded."""
    try:
        obs = session_log_to_observations(user_id, session, entries)
        if obs:
            c.repo.add_observations(obs)
        from app.coach.profile import ProfileService

        ProfileService(c.repo).build_profile(user_id)
        # The sets just logged become the next workouts' starting weights (start_loads).
        from app.coach import start_loads

        start_loads.refresh_latest(c.repo, user_id, tell=True)
        if plan_id is not None:
            # Missed the bottom of the range, or cleared the top easily, on bodyweight
            # work: the workouts ahead move a step down or up its ladder (calibration).
            from app.coach import calibration

            calibration.calibrate_latest(c.repo, user_id, plan_id, session.id, entries)
    except Exception:
        logger.exception("profile update after session log failed")


def _load_owned_plan(c, plan_id: str, user_id: str):
    plan = c.repo.get_plan(plan_id)
    if plan is None or plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    return plan


@router.post("/plans/{plan_id}/sessions/{session_id}/log", response_model=Session)
def log_session(
    plan_id: str,
    session_id: str,
    req: LogSessionRequest,
    user_id: str = Depends(get_user_id),
) -> Session:
    """Attach performed sets/reps/weight/RPE to a session's exercises and (by default) mark
    it done. Re-logging appends; history is kept. The write is version-checked
    (compare-and-set) so it can't clobber a concurrent chat/scheduler write."""
    c = get_container()
    _load_owned_plan(c, plan_id, user_id)

    entries = {
        e.prescription_id: Actual(
            sets=e.sets, reps=e.reps, weight_kg=e.weight_kg, rpe=e.rpe,
            duration_seconds=e.duration_seconds, source=e.source,
        )
        for e in req.entries
    }
    session: Session | None = None

    def _mut(p) -> None:
        nonlocal session
        session = log_service.log_session(p, session_id, entries, mark_done=req.mark_done)

    try:
        plan_service.update_plan(c.repo, plan_id, _mut)
    except PlanNotFoundError as exc:
        raise HTTPException(404, "plan not found") from exc
    except PlanVersionConflict as exc:
        raise HTTPException(
            409, {"reason": "version_conflict", "current_version": exc.current_version}
        ) from exc
    except log_service.LogError as exc:
        raise HTTPException(404, str(exc)) from exc
    _feed_profile_from_log(c, user_id, session, entries, plan_id)
    return session  # type: ignore[return-value]


@router.delete("/plans/{plan_id}/sessions/{session_id}/log", response_model=DeleteLogOut)
def delete_log(
    plan_id: str,
    session_id: str,
    user_id: str = Depends(get_user_id),
) -> DeleteLogOut:
    """Delete what was logged by hand for a session: a workout logged after the fact is
    removed from the plan; a planned session loses its manual sets (Garmin-pulled ones
    stay) and goes back to planned. The session's set observations leave the profile and
    it is rebuilt, so traits stop counting the deleted workout."""
    c = get_container()
    _load_owned_plan(c, plan_id, user_id)

    remaining: Session | None = None

    def _mut(p) -> None:
        nonlocal remaining
        remaining = log_service.delete_manual_log(p, session_id)

    try:
        plan = plan_service.update_plan(c.repo, plan_id, _mut)
    except PlanNotFoundError as exc:
        raise HTTPException(404, "plan not found") from exc
    except PlanVersionConflict as exc:
        raise HTTPException(
            409, {"reason": "version_conflict", "current_version": exc.current_version}
        ) from exc
    except log_service.LogError as exc:
        raise HTTPException(404, str(exc)) from exc
    removed_obs = 0
    try:
        removed_obs = log_service.forget_session_evidence(c.repo, user_id, session_id)
        # Weights the deleted log had set go back to what's left (start_loads).
        from app.coach import start_loads

        start_loads.refresh_latest(c.repo, user_id)
    except Exception:
        # Best-effort like logging's profile feed: the plan change already landed.
        logger.exception("profile update after deleting a session log failed")
    return DeleteLogOut(
        plan_version=plan.version, removed=remaining is None, session=remaining,
        observations_removed=removed_obs,
    )


@router.post("/plans/{plan_id}/sessions/{session_id}/status", response_model=Session)
def set_status(
    plan_id: str,
    session_id: str,
    req: SessionStatusRequest,
    user_id: str = Depends(get_user_id),
) -> Session:
    """Mark a session planned / synced / done / skipped without logging numbers."""
    c = get_container()
    _load_owned_plan(c, plan_id, user_id)

    try:
        status = SessionStatus(req.status)
    except ValueError as exc:
        raise HTTPException(
            422, f"invalid status {req.status!r}; expected one of "
            f"{[s.value for s in SessionStatus]}",
        ) from exc

    session: Session | None = None

    def _mut(p) -> None:
        nonlocal session
        session = log_service.set_session_status(p, session_id, status)

    try:
        plan_service.update_plan(c.repo, plan_id, _mut)
    except PlanNotFoundError as exc:
        raise HTTPException(404, "plan not found") from exc
    except PlanVersionConflict as exc:
        raise HTTPException(
            409, {"reason": "version_conflict", "current_version": exc.current_version}
        ) from exc
    except log_service.LogError as exc:
        raise HTTPException(404, str(exc)) from exc
    return session  # type: ignore[return-value]


@router.post("/plans/{plan_id}/sessions/{session_id}/reschedule", response_model=Session)
def reschedule_session(
    plan_id: str,
    session_id: str,
    req: RescheduleRequest,
    user_id: str = Depends(get_user_id),
    _hold: None = Depends(plan_not_on_hold),
) -> Session:
    """Move a session to a new date. If another session already exists on the target date,
    slide it forward one day to avoid conflicts."""
    c = get_container()
    _load_owned_plan(c, plan_id, user_id)

    new_date = req.new_date

    def _mut(p) -> None:
        nonlocal session
        conflict = log_service.find_session_on_date(p, new_date, exclude_id=session_id)
        if conflict is not None:
            conflict.date = conflict.date + __import__("datetime").timedelta(days=1)
        session = log_service.reschedule_session(p, session_id, new_date)

    session: Session | None = None
    try:
        plan_service.update_plan(c.repo, plan_id, _mut)
    except PlanNotFoundError as exc:
        raise HTTPException(404, "plan not found") from exc
    except PlanVersionConflict as exc:
        raise HTTPException(
            409, {"reason": "version_conflict", "current_version": exc.current_version}
        ) from exc
    except log_service.LogError as exc:
        raise HTTPException(404, str(exc)) from exc
    return session  # type: ignore[return-value]
