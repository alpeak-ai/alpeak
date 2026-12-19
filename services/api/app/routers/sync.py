import logging
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response

from app import i18n
from app.auth import get_user_id
from app.coach.schemas import SyncJobOut
from app.coach.sync_jobs import SyncAlreadyRunning
from app.coach.sync_runner import NO_WORKOUT_TARGET, NOTHING_CONNECTED
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free, member
from app.integrations.registry import app_name, integrations_of

# Reading how a sync went is free; starting one is part of a membership (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])

logger = logging.getLogger("alpeak.sync")


@router.post("/sync/jobs", dependencies=[member(E.sync)], response_model=SyncJobOut, status_code=202)
def start_sync_job(
    background: BackgroundTasks,
    response: Response,
    kind: Literal["sync", "import", "push"] = "sync",
    plan_id: str | None = None,
    days: int = Query(default=30, ge=1, le=365),
    session_id: str | None = None,
    user_id: str = Depends(get_user_id),
) -> SyncJobOut:
    """Start a sync in the background and return its job at once; the UI follows it with
    `GET /sync/jobs/latest` (stages, progress, warnings, outcome).

    `kind=sync` (the default) is the athlete's one Sync, both ways: it pulls what is new
    from every connected provider (since the last sync, or the last `days` the first
    time, and the plan's dates), matches workouts into the plan and updates the profile,
    then brings the watch up to date with the plan (`plan_id`), re-sending only the
    workouts that changed. `kind=import` is the older name and runs the same sync.
    `kind=push` only sends the plan's upcoming workouts (the rolling window), or only
    `session_id` when given. If a sync is already
    running for this user, that job is returned (200) instead of starting a second one.
    """
    from app.coach.sync_jobs import same_family
    from app.coach.sync_runner import run_push, run_sync

    c = get_container()
    if kind == "import":
        kind = "sync"
    plan = None
    if plan_id is not None:
        plan = c.repo.get_plan(plan_id)
        if plan is None or plan.user_id != user_id:
            raise HTTPException(404, "plan not found")
    if kind == "push" and plan is None:
        raise HTTPException(422, "plan_id is required to send a plan")
    integrations = integrations_of(c)
    target = integrations.workout_target(user_id)
    current = c.sync_jobs.latest(user_id)
    if current is None or not current.running:  # a running job answers below either way
        if kind == "push" and target is None:
            raise HTTPException(409, i18n._(NO_WORKOUT_TARGET))
        if kind == "sync" and not integrations.sources(user_id):
            raise HTTPException(409, i18n._(NOTHING_CONNECTED))
    if session_id is not None and (
        plan is None or not any(s.id == session_id for s in plan.all_sessions())
    ):
        raise HTTPException(404, "session not found in plan")
    try:
        job = c.sync_jobs.start(
            kind, user_id, session_id=session_id if kind == "push" else None,
            send=kind == "sync" and target is not None and plan is not None,
            target=app_name(target) if target is not None else "",
        )
    except SyncAlreadyRunning as running:
        if not same_family(running.job.kind, kind):
            # Returning the other job (as for a double tap) silently dropped the request:
            # "Send plan to Garmin" during an import just showed the import.
            busy = (i18n._("Busy sending workouts. Try again when it finishes.")
                    if running.job.kind == "push" else i18n._("Busy with a sync. Try again when it finishes."))
            raise HTTPException(409, busy) from running
        response.status_code = 200
        return SyncJobOut(**running.job.to_dict())
    if kind == "sync":
        background.add_task(run_sync, c, job, user_id=user_id, plan_id=plan_id, days=days)
    else:
        assert plan is not None
        background.add_task(run_push, c, job, plan=plan, session_id=session_id)
    return SyncJobOut(**job.to_dict())


@router.get("/sync/jobs/latest", response_model=SyncJobOut | None)
def latest_sync_job(user_id: str = Depends(get_user_id)) -> SyncJobOut | None:
    """The running sync job, else the last finished one (null before any sync since the
    server started). Includes scheduled pulls, so a background backfill is visible too."""
    job = get_container().sync_jobs.latest(user_id)
    return SyncJobOut(**job.to_dict()) if job else None


@router.get("/sync/jobs/{job_id}", response_model=SyncJobOut)
def get_sync_job(job_id: str, user_id: str = Depends(get_user_id)) -> SyncJobOut:
    job = get_container().sync_jobs.get(job_id)
    if job is None or job.user_id != user_id:
        raise HTTPException(404, "sync job not found")
    return SyncJobOut(**job.to_dict())
