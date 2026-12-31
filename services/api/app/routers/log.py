"""Session logging endpoints (M2, Chunk 2).

Records what you actually did and changes a session's status. Both mutate the Plan (the
source of truth) and bump its version, so the calendar and the adaptation loop see the
update immediately.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import clock, i18n
from app.auth import get_user_id, plan_not_on_hold
from app.coach import plan_service, progress, warm_up_skips
from app.coach import session_log as log_service
from app.coach.schemas import (
    DeleteLogOut,
    LogSessionRequest,
    MoveOut,
    RescheduleRequest,
    SessionStatusRequest,
)
from app.container import get_container
from app.data.repository import PlanNotFoundError, PlanVersionConflict
from app.entitlements import Entitlement as E
from app.entitlements import free, member
from app.models import Actual, Plan, Session, SessionStatus, SetDone, utcnow

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.logging)])

logger = logging.getLogger("alpeak.log")


def _local_start(started_at: datetime | None) -> datetime | None:
    """The live workout's start on the athlete's own clock, when it came with a UTC offset
    and is recent (a stale or offset-less time teaches nothing about their habits)."""
    if started_at is None or started_at.utcoffset() is None:
        return None
    if abs(utcnow() - started_at) > timedelta(days=3):
        return None
    return started_at.replace(tzinfo=None)


def _feed_profile_from_log(c, user_id: str, session: Session, entries: dict[str, Actual],
                           plan_id: str | None = None,
                           local_start: datetime | None = None) -> None:
    """A logged workout is profile evidence: store the performed sets as manual
    observations (manual wins, DESIGN.md §2.6) and rebuild the persisted profile so the
    new workout shows up in traits immediately. Best-effort — logging itself already
    succeeded. A stretching workout or a walk is not training evidence: nothing to feed."""
    from app.coach import app_use, mobility, walks

    if walks.is_walk(session):
        app_use.count(c.repo, user_id, app_use.of_feature(walks.FEATURE))
        return
    if mobility.is_mobility(session):
        return
    try:
        log_service.record_evidence(c.repo, user_id, session, entries, local_start)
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


class TasteFollowedOut(BaseModel):
    """The workouts ahead no longer have the exercises just marked as not liked
    (app/coach/exercise_taste.py): the plan, the one line saying so, and the version Undo
    (POST /plans/{id}/undo?version=) puts back."""

    plan: Plan
    note: str
    undo_version: int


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
    it done. Logging an exercise again replaces what was logged for it before. The write is version-checked
    (compare-and-set) so it can't clobber a concurrent chat/scheduler write."""
    c = get_container()
    _load_owned_plan(c, plan_id, user_id)

    entries = {
        e.prescription_id: Actual(
            sets=e.sets, reps=e.reps, weight_kg=e.weight_kg, rpe=e.rpe,
            duration_seconds=e.duration_seconds, source=e.source,
            skipped_sets=e.skipped_sets or None, skip_reason=e.skip_reason,
            liked=e.liked,
            each_set=[SetDone(**x.model_dump()) for x in e.each_set] if e.each_set else None,
        )
        for e in req.entries
    }
    done_instead, added = {}, {}
    for e in req.entries:
        if e.exercise_id is None:
            if e.added:
                raise HTTPException(422, "an added exercise needs its exercise_id")
            continue
        ex = c.catalog.get(e.exercise_id)
        if ex is None:
            raise HTTPException(422, "unknown exercise")
        (added if e.added else done_instead)[e.prescription_id] = ex
    session: Session | None = None
    logged = entries

    def _mut(p) -> None:
        nonlocal session, logged
        # A fresh copy each try: logging re-keys exercises added on top to their new slots.
        logged = dict(entries)
        session = log_service.log_session(p, session_id, logged, mark_done=req.mark_done,
                                         warm_up=req.warm_up, done_instead=done_instead,
                                         added=added)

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
    _feed_profile_from_log(c, user_id, session, logged, plan_id,
                           local_start=_local_start(req.started_at))
    if req.warm_up == "skipped":
        _shorten_skipped_warm_ups(c, user_id, plan_id)
    _remember_taste(c, user_id, session)
    return session  # type: ignore[return-value]


class FollowedOut(BaseModel):
    """The workouts ahead now have the exercise done in place of the planned one
    (app/coach/done_instead.py): the plan, the one line saying so, and the version Undo
    (POST /plans/{id}/undo?version=) puts back."""

    plan: Plan
    note: str
    undo_version: int


@router.post("/plans/{plan_id}/sessions/{session_id}/follow-done-instead", dependencies=[member(E.adapting)],
             response_model=FollowedOut | None)
def follow_done_instead(plan_id: str, session_id: str,
                        user_id: str = Depends(get_user_id),
                        _hold: None = Depends(plan_not_on_hold)) -> FollowedOut | None:
    """After a log where another exercise was done in place of a planned one: the second
    time it's the same one, the workouts still to do take it (with Undo). None when
    nothing changes."""
    from app.coach import done_instead

    c = get_container()
    plan = _load_owned_plan(c, plan_id, user_id)
    out = done_instead.follow(c.repo, c.catalog, plan, session_id, clock.today())
    if out is None:
        return None
    return FollowedOut(plan=out.plan, note=out.note, undo_version=out.undo_version)


@router.post("/plans/{plan_id}/sessions/{session_id}/follow-taste", dependencies=[member(E.adapting)],
             response_model=TasteFollowedOut | None)
def follow_taste(plan_id: str, session_id: str,
                 user_id: str = Depends(get_user_id),
                 _hold: None = Depends(plan_not_on_hold)) -> TasteFollowedOut | None:
    """After a log with exercises marked as not liked: the workouts still to do swap them
    for the planner's next pick (with Undo). None when nothing changes."""
    from app.coach import exercise_taste

    c = get_container()
    plan = _load_owned_plan(c, plan_id, user_id)
    out = exercise_taste.follow(c.repo, c.catalog, plan, session_id, clock.today())
    if out is None:
        return None
    return TasteFollowedOut(plan=out.plan, note=out.note, undo_version=out.undo_version)


def _remember_taste(c, user_id: str, session: Session | None) -> None:
    """Liked or disliked on the log screen: joins the exercises they like or avoid
    (app/coach/exercise_taste.py). Best effort: the log is saved whatever happens here."""
    if session is None:
        return
    try:
        from app.coach import exercise_taste

        exercise_taste.remember(c.repo, c.catalog, user_id, session)
    except Exception:
        logger.exception("saving exercise likes after a log failed")


def _shorten_skipped_warm_ups(c, user_id: str, plan_id: str) -> None:
    """A warm-up skipped once too often shortens the next ones (app/coach/warm_up_skips.py).
    Best effort: the log is saved whatever happens here."""
    try:
        plan = c.repo.get_plan(plan_id)
        if plan is not None:
            warm_up_skips.after_log(c.repo, c.catalog, c.repo.get_user_model(user_id), plan,
                                    clock.today())
    except Exception:
        logger.exception("shortening skipped warm-ups failed for plan %s", plan_id)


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


def _move(c, plan_id: str, session_id: str, new_date, user_id: str
          ) -> tuple[Plan, str, int | None]:
    """Put a workout on the day the athlete picked, the rest of the plan following
    (app/coach/session_move.py). Returns the stored plan, what else moved, and when other
    workouts moved, the plan version Undo puts back (app/coach/change_commit.py)."""
    from datetime import timedelta

    from app.coach import session_move

    plan = c.repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(404, "plan not found")
    today = clock.today()
    if new_date == today - timedelta(days=1):
        today = new_date  # the athlete's today, west of the server's clock
    apart = [*plan.mobility_sessions(), *plan.walk_sessions()]
    if any(s.id == session_id for s in apart):
        return _move_apart(c, plan_id, session_id, new_date, today), "", None
    try:
        move = session_move.plan_move(plan, session_id, new_date, c.catalog, today=today,
                                      asked=True)
    except LookupError as exc:
        raise HTTPException(404, "session not found") from exc
    except session_move.MoveRefused as exc:
        raise HTTPException(422, {"reason": "move_refused", "message": str(exc)}) from exc
    if not move.diff.ops:
        return plan, "", None
    try:
        result = plan_service.apply_diff_versioned(
            c.repo, c.catalog, plan_id, move.diff, expected_version=plan.version, today=today,
            accepted=move.accepted)
    except PlanNotFoundError as exc:
        raise HTTPException(404, "plan not found") from exc
    if result.conflict:
        raise HTTPException(
            409, {"reason": "version_conflict", "current_version": result.version})
    if not result.applied:
        from app.coach import plan_fix

        raise HTTPException(422, {"reason": "move_refused",
                                  "message": plan_fix.blocked_words(result.new_issues or [])})
    if len(move.diff.ops) < 2 and not move.accepted:
        return result.plan, move.note, None
    # Other workouts moved too (or it went ahead with a heads-up): saved like a coach change, so one tap puts it all back.
    from app.coach import pending_proposal

    user = c.repo.get_user_model(user_id)
    pending_proposal.applied(user, plan_id, [op.rationale for op in move.diff.ops],
                             before=plan, after_version=result.plan.version)
    c.repo.save_user_model(user)
    return result.plan, move.note, result.plan.version


def _move_apart(c, plan_id: str, session_id: str, new_date, today) -> Plan:
    """A stretching workout (app/coach/mobility.py) or a walk (app/coach/walks.py) just
    changes day: neither counts as a workout, so no plan check or other workout follows it."""
    from app.coach import walks

    if new_date < today:
        raise HTTPException(422, {"reason": "move_refused", "message": i18n._("Pick today or a later day.")})

    def _mut(p: Plan) -> None:
        s = p.find_session(session_id)
        if s is None:
            raise HTTPException(404, "session not found")
        if s.status == SessionStatus.done:
            raise HTTPException(422, {"reason": "move_refused",
                                      "message": i18n._("This workout is already done.")})
        if walks.is_walk(s):
            walks.move(p, s, new_date)
        else:
            s.date = new_date

    try:
        return plan_service.update_plan(c.repo, plan_id, _mut)
    except PlanNotFoundError as exc:
        raise HTTPException(404, "plan not found") from exc
    except PlanVersionConflict as exc:
        raise HTTPException(
            409, {"reason": "version_conflict", "current_version": exc.current_version}) from exc


@router.post("/plans/{plan_id}/sessions/{session_id}/reschedule", dependencies=[free(E.your_edits)], response_model=Session)
def reschedule_session(
    plan_id: str,
    session_id: str,
    req: RescheduleRequest,
    user_id: str = Depends(get_user_id),
    _hold: None = Depends(plan_not_on_hold),
) -> Session:
    """Move a session to a new date (older apps; newer ones call `/move`, which also says
    what else moved). A planned workout on that day trades days with it, and other workouts
    move when the plan checks need them to."""
    c = get_container()
    _load_owned_plan(c, plan_id, user_id)
    plan, _, _ = _move(c, plan_id, session_id, req.new_date, user_id)
    moved = plan.find_session(session_id)
    assert moved is not None
    return moved


@router.post("/plans/{plan_id}/sessions/{session_id}/move", dependencies=[free(E.your_edits)], response_model=MoveOut)
def move_session(
    plan_id: str,
    session_id: str,
    req: RescheduleRequest,
    user_id: str = Depends(get_user_id),
    _hold: None = Depends(plan_not_on_hold),
) -> MoveOut:
    """Put a workout on the day the athlete picked ("Do it today", "Move to another day").
    A planned workout on that day trades days with it; when the plan checks refuse the move
    as it is, other workouts of those weeks move too and `note` says which. When only the
    rhythm of the week is in the way, it goes there anyway, the later workouts making up
    for it, and `note` gives the heads-up. A day that can't be (past, done, outside the
    plan) is refused (422) with the reason."""
    c = get_container()
    _load_owned_plan(c, plan_id, user_id)
    plan, note, undo = _move(c, plan_id, session_id, req.new_date, user_id)
    return MoveOut(plan=plan, note=note, undo_version=undo)


class BestsOut(BaseModel):
    """The prescriptions whose set beats that lift's best of every earlier day."""

    bests: list[str]
    #: The prescriptions whose lift was never done before: today's set is the number to
    #: beat next time (the summary's "starting line").
    firsts: list[str] = []
    #: One line on the days people usually give up, when this workout is the first one
    #: past such a day (app/coach/milestones.py).
    milestone: str | None = None


@router.post("/plans/{plan_id}/sessions/{session_id}/bests", response_model=BestsOut)
def session_bests(
    plan_id: str,
    session_id: str,
    req: LogSessionRequest,
    user_id: str = Depends(get_user_id),
) -> BestsOut:
    """Before the workout is saved, which of these sets are new bests (the Progress
    screen's rule, app.coach.progress.new_bests), so the summary can say so, and the
    milestone line when there is one. Read-only."""
    c = get_container()
    plan = _load_owned_plan(c, plan_id, user_id)
    session = log_service.find_session(plan, session_id)
    if session is None:
        raise HTTPException(404, "session not found")
    # Named for the exercise really done: another one in a slot, or one added on top.
    names = {p.id: p.display_name for p in session.prescriptions}
    for e in req.entries:
        ex = c.catalog.get(e.exercise_id) if e.exercise_id else None
        if ex is not None:
            names[e.prescription_id] = ex.name
    done = {e.prescription_id: (names[e.prescription_id], e.reps, e.weight_kg)
            for e in req.entries if e.prescription_id in names and e.duration_seconds is None}
    from app.coach import milestones

    today = clock.today()
    bests, firsts = progress.bests_and_firsts_for(c.repo, user_id, done, as_of=today)
    return BestsOut(bests=bests, firsts=firsts,
                    milestone=milestones.milestone_for(c.repo, user_id, today))
