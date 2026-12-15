"""Planned events (DESIGN.md §9): commitments ahead the plan works around.

`POST /plans/{id}/events` saves the event (a fact, saved straight away) and returns the
rescheduler's card: 2-3 scored ways to fit the week around it, recommended first, each an
applicable diff for `POST /plans/{id}/adapt/apply`. Nothing in the plan moves until one is
applied.

With the week writer on (switch `week_writer`, app/coach/week_writer.py) a one-off day goes
to it as the newest note about their days, as if said in chat: the card is the weeks it
wrote. When it can't write them, nothing is saved and the answer says so (503).
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException

from app import i18n
from app.auth import get_user_id, plan_not_on_hold
from app.coach import away, change_commit, event_service, events, week_writer
from app.coach.schemas import AdaptPreviewOut, PlannedEventIn, PlannedEventOut
from app.coach.turn_limits import TurnRefusedError
from app.container import get_container
from app.data.repository import PlanVersionConflict
from app.models import Plan, PlannedEvent

router = APIRouter()

#: The week writer couldn't write the weeks (nothing was saved).
GAVE_UP = i18n.N_("Your week couldn't be reworked around that just now, so nothing has "
                  "changed. Try again in a moment.")


def _write(user_id: str, plan: Plan, said: str, through: date | None = None, *,
           add: list[PlannedEvent] | None = None, drop: set[str] | None = None):
    """The week writer's answer for the Plan screen and Today (None: the day records
    answer instead). Errors as HTTP answers."""
    c = get_container()
    try:
        return event_service.write_days(c.repo, c.catalog, c.gateway, c.turns, user_id, plan,
                                        said, through=through, add=add, drop=drop)
    except event_service.GaveUp as e:
        raise HTTPException(503, i18n._(GAVE_UP)) from e
    except TurnRefusedError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail(),
                            headers=e.headers()) from e
    except PlanVersionConflict as e:
        raise HTTPException(409, {"reason": "version_conflict"}) from e


def _plan(plan_id: str, user_id: str) -> Plan:
    plan = get_container().repo.get_plan(plan_id)
    if plan is None or plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    return plan


@router.get("/plans/{plan_id}/events", response_model=list[PlannedEvent])
def list_events(plan_id: str, user_id: str = Depends(get_user_id)) -> list[PlannedEvent]:
    return _plan(plan_id, user_id).events


@router.post("/plans/{plan_id}/events", response_model=PlannedEventOut)
def add_event(plan_id: str, req: PlannedEventIn, user_id: str = Depends(get_user_id),
    _hold: None = Depends(plan_not_on_hold)
              ) -> PlannedEventOut:
    """Save an event and return the ways to fit the plan around it."""
    c = get_container()
    plan = _plan(plan_id, user_id)
    today = date.today()
    try:
        event = events.make_event(
            activity=req.activity, iso=req.date.isoformat(),
            end_day=req.end_date.isoformat() if req.end_date else "",
            minutes=req.minutes, intensity=req.intensity, unavailable=req.unavailable,
            muscles=req.muscles, note=req.note, peak=req.peak,
            equipment=away.equipment_for(req.kit) if req.kit else None,
            max_minutes=req.max_minutes, today=today,
        )
    except events.EventError as e:
        raise HTTPException(422, str(e)) from e
    weekly = req.every_week and not (away.is_away(event) or event.unavailable
                                     or event.max_minutes)
    # The week writer, when it's theirs: the sheet's answer is the newest note (a weekly
    # sport goes on with the weeks written around it).
    copies = events.weekly_copies(plan, event) if weekly else []
    out = _write(user_id, plan, week_writer.note_for(event, weekly=weekly),
                 event.end_date or event.date, add=copies)
    if out is not None:
        saved, reschedule = out
        return PlannedEventOut(
            plan=saved, added=copies or event_service.written(
                saved, event.date, event.end_date or event.date),
            preview=event_service.preview_out(saved, reschedule))
    try:
        rec = event_service.record(c.repo, c.catalog, plan_id, event,
                                   every_week=req.every_week, today=today)
    except PlanVersionConflict as e:
        raise HTTPException(409, {"reason": "version_conflict"}) from e
    except events.EventError as e:  # the plan is full of events
        raise HTTPException(422, str(e)) from e
    return PlannedEventOut(plan=rec.plan, added=rec.added,
                           preview=event_service.preview_out(rec.plan, rec.reschedule))


@router.get("/plans/{plan_id}/events/{event_id}/options", response_model=AdaptPreviewOut)
def event_options(plan_id: str, event_id: str, user_id: str = Depends(get_user_id)
                  ) -> AdaptPreviewOut:
    """The ways to fit the plan around an event already on it (recomputed now)."""
    c = get_container()
    plan = _plan(plan_id, user_id)
    event = next((e for e in plan.events if e.id == event_id), None)
    if event is None:
        raise HTTPException(404, "event not found")
    if out := _write(user_id, plan, "", event.end_date or event.date):
        return event_service.preview_out(*out)
    plan, reschedule = event_service.options(c.repo, c.catalog, plan, event)
    return event_service.preview_out(plan, reschedule)


@router.post("/plans/{plan_id}/events/{event_id}/fit", response_model=AdaptPreviewOut)
def event_fit(plan_id: str, event_id: str, user_id: str = Depends(get_user_id)
              ) -> AdaptPreviewOut:
    """Fit the plan around an event already on it and save the best way at once (Undo on
    the card): a day off that still has a workout on it is never left like that."""
    c = get_container()
    plan = _plan(plan_id, user_id)
    event = next((e for e in plan.events if e.id == event_id), None)
    if event is None:
        raise HTTPException(404, "event not found")
    if out := _write(user_id, plan, "", event.end_date or event.date):
        preview = event_service.preview_out(*out)
        return (change_commit.commit(c.repo, c.catalog, user_id, preview) or preview
                ) if preview.ops else preview
    try:
        return event_service.fit_now(c.repo, c.catalog, user_id, plan, event)
    except PlanVersionConflict as e:
        raise HTTPException(409, {"reason": "version_conflict"}) from e


@router.delete("/plans/{plan_id}/events/{event_id}", response_model=Plan)
def delete_event(plan_id: str, event_id: str, series: bool = False,
                 user_id: str = Depends(get_user_id)) -> Plan:
    """Take an event off the plan (`series=true`: every week of a weekly one, and the next
    block stops planning around it). Sessions already moved for it stay where they are."""
    c = get_container()
    plan = _plan(plan_id, user_id)
    event = next((e for e in plan.events if e.id == event_id), None)
    if event is None:
        raise HTTPException(404, "event not found")
    out = None
    if event.series:
        # A weekly sport (or one week of it) comes off with the weeks written again.
        gone = ({e.id for e in plan.events if e.series == event.series} if series
                else {event.id})
        said = (week_writer.note_for(event, removed=True, weekly=True) if series
                else week_writer.note_for(event, removed=True))
        out = _write(user_id, plan, said, event.date, drop=gone)
    elif event.note == "written":
        # Days the writer wrote: the newest note takes them back and the weeks are
        # written again (the workouts come back as the programme had them).
        out = _write(user_id, plan, week_writer.note_for(event, removed=True),
                     event.end_date or event.date)
    if out is not None:
        saved, reschedule = out
        preview = event_service.preview_out(saved, reschedule)
        if preview.ops:
            change_commit.commit(c.repo, c.catalog, user_id, preview)
        now = c.repo.get_plan(plan_id) or saved
        if not any(e.id == event_id for e in now.events):
            return now
        plan = now
    try:
        plan, _ = event_service.remove(c.repo, plan_id, event_id, series=series,
                                       catalog=c.catalog)
    except PlanVersionConflict as e:
        raise HTTPException(409, {"reason": "version_conflict"}) from e
    return plan
