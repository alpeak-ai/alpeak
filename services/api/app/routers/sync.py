import logging
from collections import Counter
from datetime import date as date_
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response

from app import i18n
from app.auth import get_user_id
from app.coach import pull_sync
from app.coach.feed import analysis_done_message, post_assistant_message
from app.coach.schemas import (
    GarminSyncStatusOut,
    IngestResultOut,
    PullResultOut,
    RecoveryOut,
    SyncJobOut,
    SyncResult,
)
from app.coach.sync_jobs import SyncAlreadyRunning
from app.coach.sync_runner import NO_WORKOUT_TARGET, NOTHING_CONNECTED
from app.container import get_container
from app.data.observation import activity_to_observations
from app.integrations.base import PushResult
from app.integrations.registry import integrations_of

router = APIRouter()

logger = logging.getLogger("ai-gym-coach.sync")


def _require_garmin(c, user_id: str) -> None:
    """The server's Garmin login is one person's (adapter._available_to): nobody else may
    pull from or push to it (members get Garmin through the official developer program,
    as its own provider)."""
    if not c.garmin.available_to(user_id):
        raise HTTPException(404, i18n._("Garmin isn't available on your account yet."))


def _rebuild_profile(c, user_id: str) -> str:
    """Fold everything ingested so far into the persisted AthleteProfile (DESIGN.md §5,
    §11 deep analysis on sync). The backfill is just another input: it starts building the
    profile like any pull, chat message, or logged workout. Best-effort — never fatal."""
    try:
        from app.coach.profile import ProfileService

        profile = ProfileService(c.repo).build_profile(user_id)
        return f"profile updated ({len(profile.traits)} trait(s))"
    except Exception:
        logger.exception("profile rebuild after ingest failed")
        return "profile rebuild failed"


def _suggest_from_new_data(c, user_id: str, new_observations: list) -> str:
    """LLM suggestion pass over the newly ingested observations + current profile
    (DESIGN.md §7 Phase A step 3, §11): proposals land as candidates for the user to
    confirm/correct. Best-effort — skipped silently when the LLM is offline or there is
    no new data."""
    from app.coach.profile_suggester import suggest_profile_updates

    applied = suggest_profile_updates(
        settings=c.settings, gateway=c.gateway, repo=c.repo,
        user_id=user_id, new_observations=new_observations,
    )
    return f"{len(applied)} profile suggestion(s) proposed" if applied else ""


def _summary(plan_id: str, dry_run: bool, results: list[PushResult]) -> SyncResult:
    workouts = [
        {
            "session_date": r.session_date.isoformat(),
            "status": r.status,
            "detail": r.detail,
            "workout_id": r.workout_id,
            # The exact Connect workout (steps, rests, estimated duration) on a preview.
            **({"payload": r.payload} if dry_run and r.payload is not None else {}),
        }
        for r in results
    ]
    deferred = [r for r in results if r.status == "deferred"]
    attempted = [r for r in results if r.status != "deferred"]
    ok = sum(1 for r in attempted if r.status in ("scheduled", "dry_run"))
    unscheduled = [r for r in attempted if r.status == "uploaded"]
    errors = [r for r in attempted if r.status == "error"]
    if dry_run:
        detail = f"{ok}/{len(attempted)} upcoming sessions previewed"
    else:
        detail = f"{ok}/{len(attempted)} upcoming sessions on your Garmin calendar"
    if not attempted and not deferred:
        detail = "no upcoming sessions to push"
    if unscheduled:
        detail += f" — {len(unscheduled)} uploaded but not scheduled ({unscheduled[0].detail})"
    if errors:
        # Surface the dominant failure reason so a 0/N push isn't a silent dead end.
        reason, count = Counter(e.detail for e in errors).most_common(1)[0]
        detail += f" — {len(errors)} failed ({count}×: {reason})"
    if deferred:
        detail += f"; {len(deferred)} later session(s) queued, pushed as earlier ones pass"
    return SyncResult(plan_id=plan_id, dry_run=dry_run, detail=detail, workouts=workouts)


@router.post("/sync/garmin", response_model=SyncResult)
def sync_garmin(
    plan_id: str,
    dry_run: bool = True,
    session_id: str | None = None,
    user_id: str = Depends(get_user_id),
) -> SyncResult:
    """Push a plan's sessions to Garmin Connect (and schedule them on the calendar).

    Pass `session_id` to push a single session (useful for testing one workout without
    flooding the account). `dry_run=true` (default) builds + returns the Connect payloads
    without uploading. Real pushes require the `garmin` extra + credentials + a seeded
    tokenstore.
    """
    c = get_container()
    plan = c.repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(404, "plan not found")
    if plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    if not dry_run:
        _require_garmin(c, user_id)
        from app.coach import red_flags

        if (paused := red_flags.plan_pause(c.repo.get_user_model(user_id))) is not None:
            # Nothing goes to the watch while a health flag pauses the plan.
            raise HTTPException(423, {"reason": "health_hold", "message": paused})

    try:
        if session_id is not None:
            session = next((s for s in plan.all_sessions() if s.id == session_id), None)
            if session is None:
                raise HTTPException(404, "session not found in plan")
            results = [c.garmin.push_session(
                session, dry_run=dry_run, plan_id=plan.id, user_id=user_id,
            )]
        else:
            results = c.garmin.push_plan(plan, dry_run=dry_run)
    except HTTPException:
        raise
    except Exception as exc:  # e.g. garmin extra not installed, or auth failure
        from app import roles

        logger.warning("garmin push failed", exc_info=True)
        detail = f"garmin push failed: {exc}" if roles.is_admin(user_id) else "garmin push failed"
        raise HTTPException(502, detail) from exc

    return _summary(plan_id, dry_run, results)


@router.post("/sync/jobs", response_model=SyncJobOut, status_code=202)
@router.post("/sync/garmin/jobs", response_model=SyncJobOut, status_code=202, include_in_schema=False)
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
    `session_id` when given. `/sync/garmin/jobs` is the older alias. If a sync is already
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
@router.get("/sync/garmin/jobs/latest", response_model=SyncJobOut | None, include_in_schema=False)
def latest_sync_job(user_id: str = Depends(get_user_id)) -> SyncJobOut | None:
    """The running sync job, else the last finished one (null before any sync since the
    server started). Includes scheduled pulls, so a background backfill is visible too."""
    job = get_container().sync_jobs.latest(user_id)
    return SyncJobOut(**job.to_dict()) if job else None


@router.get("/sync/jobs/{job_id}", response_model=SyncJobOut)
@router.get("/sync/garmin/jobs/{job_id}", response_model=SyncJobOut, include_in_schema=False)
def get_sync_job(job_id: str, user_id: str = Depends(get_user_id)) -> SyncJobOut:
    job = get_container().sync_jobs.get(job_id)
    if job is None or job.user_id != user_id:
        raise HTTPException(404, "sync job not found")
    return SyncJobOut(**job.to_dict())


@router.get("/sync/garmin/status", response_model=GarminSyncStatusOut)
def garmin_status(user_id: str = Depends(get_user_id)) -> GarminSyncStatusOut:
    """Garmin read-path health: key configured, Personal API SDK installed in this
    deployment, and the last pull attempt's outcome (success or the error)."""
    import importlib.util

    c = get_container()
    s = c.settings
    # The server's own Garmin login is one person's (adapter._available_to): nobody else
    # learns whether it exists.
    mine = c.garmin.available_to(user_id)
    return GarminSyncStatusOut(
        key_set=mine and bool(s.garmin_personal_api_key),
        unofficial_credentials=mine and bool(s.garmin_email and s.garmin_password),
        personal_api_sdk=importlib.util.find_spec("garmin_personal_api") is not None,
        last_sync=c.garmin.last_sync_status(user_id),
    )


@router.post("/sync/garmin/ingest", response_model=IngestResultOut)
def ingest_garmin(
    start: date_ | None = None,
    end: date_ | None = None,
    days: int = Query(default=30, ge=1, le=365),
    backfill: bool = False,
    user_id: str = Depends(get_user_id),
) -> IngestResultOut:
    """Pull Garmin activities + recovery into the observation store over a bounded window
    (default last 30 days, capped at 365) — independent of any plan, so data lands even
    before onboarding produced one. Records last-sync status either way."""
    c = get_container()
    _require_garmin(c, user_id)
    end = end or date_.today()
    start = start or (end - timedelta(days=min(days, 365)))
    try:
        added = c.garmin.pull_and_store_observations(user_id, start, end, backfill=backfill)
    except Exception as exc:
        c.garmin.record_last_sync(user_id, ok=False, detail=f"ingest failed: {exc}")
        raise HTTPException(502, f"garmin ingest failed: {exc}") from exc
    detail = (
        f"{len(added)} new observation(s) from {start.isoformat()} to {end.isoformat()}; "
        + _rebuild_profile(c, user_id)
    )
    suggestion_detail = _suggest_from_new_data(c, user_id, added)
    if suggestion_detail:
        detail += f"; {suggestion_detail}"
    c.garmin.record_last_sync(user_id, ok=True, detail=detail)
    # Announce in chat that the analysis over the ingested data is done (DESIGN.md §11).
    analysis_msg = analysis_done_message(
        c.repo, user_id, observations_ingested=len(added),
        ingest_detail=f"{start.isoformat()} to {end.isoformat()}",
    )
    if analysis_msg:
        post_assistant_message(c.repo, analysis_msg, user_id=user_id)
    return IngestResultOut(
        start=start.isoformat(), end=end.isoformat(),
        observations_added=len(added), detail=detail,
    )


@router.post("/sync/garmin/pull", response_model=PullResultOut)
def pull_garmin(
    plan_id: str,
    start: date_,
    end: date_,
    user_id: str = Depends(get_user_id),
) -> PullResultOut:
    """Pull Garmin activities in [start, end] and fold completed strength sessions into the
    plan as Actuals (DESIGN §9 pull → adaptation). Provider-neutral end to end: the adapter
    returns ActivitySummary, the matcher writes Actuals; no Garmin JSON reaches the core.
    Requires the `garmin` extra + credentials + a seeded tokenstore.
    """
    c = get_container()
    plan = c.repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(404, "plan not found")
    if plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    _require_garmin(c, user_id)
    try:
        activities = c.garmin.pull_activities(start, end)
    except Exception as exc:  # garmin extra missing, auth failure, etc.
        c.garmin.record_last_sync(user_id, ok=False, detail=f"pull failed: {exc}")
        raise HTTPException(502, f"garmin pull failed: {exc}") from exc

    from app.data.dedupe import unique_activities

    version = plan.version
    report = pull_sync.apply_activities(plan, *unique_activities(activities, c.repo, user_id))
    if plan.version != version:
        c.repo.save_plan(plan)
    # Pulled activities are observations too (stored, never dropped — DESIGN.md §6) —
    # they feed the profile even when they don't match a planned session.
    obs = [o for a in activities for o in activity_to_observations(a, user_id)]
    newly_stored_obs = c.repo.add_observations(obs)
    newly_stored = len(newly_stored_obs)
    detail = (
        f"{report.matched_sessions} session(s) matched "
        f"({report.rescheduled} rescheduled), "
        f"{report.actuals_written} actual(s) written from {len(activities)} activity(ies); "
        f"{newly_stored} observation(s) stored; " + _rebuild_profile(c, user_id)
    )
    suggestion_detail = _suggest_from_new_data(c, user_id, newly_stored_obs)
    if suggestion_detail:
        detail += f"; {suggestion_detail}"
    c.garmin.record_last_sync(user_id, ok=True, detail=detail)
    # Announce in chat that the analysis over the pulled data is done (DESIGN.md §11).
    analysis_msg = analysis_done_message(
        c.repo, user_id, observations_ingested=newly_stored,
        ingest_detail=f"{start.isoformat()} to {end.isoformat()}",
    )
    if analysis_msg:
        post_assistant_message(c.repo, analysis_msg, user_id=user_id)
    return PullResultOut(
        plan_id=plan.id,
        version=plan.version,
        activities_pulled=len(activities),
        matched_sessions=report.matched_sessions,
        actuals_written=report.actuals_written,
        unmatched_activities=report.unmatched_activities,
        rescheduled=report.rescheduled,
        detail=detail,
    )


@router.get("/recovery", response_model=RecoveryOut)
def recovery(day: date_, user_id: str = Depends(get_user_id)) -> RecoveryOut:
    """A day's provider-neutral recovery snapshot (HRV/RHR/sleep/body-battery/readiness).
    Requires the `garmin` extra + credentials + a seeded tokenstore."""
    c = get_container()
    _require_garmin(c, user_id)
    try:
        snap = c.garmin.pull_recovery(day)
    except Exception as exc:
        raise HTTPException(502, f"garmin recovery pull failed: {exc}") from exc
    return RecoveryOut(
        provider=snap.provider,
        day=snap.day.isoformat(),
        hrv_ms=snap.hrv_ms,
        resting_hr=snap.resting_hr,
        sleep_hours=snap.sleep_hours,
        sleep_score=snap.sleep_score,
        body_battery=snap.body_battery,
        readiness=snap.readiness,
    )
