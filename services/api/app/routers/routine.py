"""The daily routine (app/coach/routine_service.py), behind the feature switch
`mobility_routine`. Every answer is the whole state: Today's card needs one call.

* `GET /routine`: today's exercises, for where they felt it last.
* `POST /routine/today`: where they feel it today, and whether it's worse than usual.
* `POST /routine/done`: what they did that day and how it feels after. Sent twice, it
  counts once.
* `PUT /routine`: how long it is, what to plan around, back on. `DELETE`: off.

`day` is the person's own date: the phone knows it, the server may be a day off.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import clock, entitlements
from app.auth import get_user_id, plan_not_on_hold
from app.coach import red_flags, routine_service
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.models import Plan
from app.models.routine import After, Limit

router = APIRouter()


class AreaOut(BaseModel):
    id: str
    name: str


class ItemOut(BaseModel):
    exercise_id: str
    name: str
    role: str
    reps: int | None = None
    seconds: int  # one round on one side
    sides: bool
    rounds: int
    own_time: bool
    pos: str  # stand, sit, any (either), floor, bed
    note: str
    gentle: bool  # the gentle version, for where they feel it
    liked: bool  # feels good to them


class DayOut(BaseModel):
    day: date
    areas: list[str]  # where they feel it; none: all over
    worse: bool
    done: list[str]
    finished: bool
    minutes: int
    after: After | None = None
    eased: bool  # today's workout goes easier on it too
    seconds: int
    ask: str  # the question right after
    changed: str
    items: list[ItemOut]


class RoutineOut(BaseModel):
    on: bool
    started: bool  # they have said where, or done one, before
    areas: list[AreaOut]
    minutes: int
    limits: list[Limit]
    hidden: int  # exercises they asked not to see again
    looser: int  # of the last ones they answered for
    answered: int
    days: list[date]  # done this week
    today: DayOut
    #: Today's workout, made easier or put back.
    note: str = ""
    #: Why training waits (a health flag): no routine until it's lifted.
    hold: str = ""
    plan: Plan | None = None
    undo_version: int | None = None


def _on(user_id: str = Depends(get_user_id)) -> str:
    if not routine_service.on(get_container().repo, user_id):
        raise HTTPException(404, "not found")
    return user_id


def _day(day: date) -> date:
    if abs((day - clock.today()).days) > 1:
        raise HTTPException(422, "day must be today")
    return day


def _state(user_id: str, day: date, **more: Any) -> RoutineOut:
    c = get_container()
    user = c.repo.get_user_model(user_id)
    return RoutineOut.model_validate({
        **routine_service.view(c.repo, c.catalog, user, day),
        "hold": red_flags.plan_pause(user) or "", **more})


@router.get("/routine", response_model=RoutineOut, dependencies=[free(E.your_plan)])
def get_routine(day: date, user_id: str = Depends(_on)) -> RoutineOut:
    return _state(user_id, _day(day))


class SettingsIn(BaseModel):
    day: date
    minutes: int | None = None
    limits: list[Limit] | None = None
    unhide: bool = False


@router.put("/routine", response_model=RoutineOut, dependencies=[free(E.your_edits)])
def settings(req: SettingsIn, user_id: str = Depends(_on)) -> RoutineOut:
    c = get_container()
    try:
        routine_service.settings(c.repo, c.repo.get_user_model(user_id), _day(req.day),
                                 minutes=req.minutes, limits=req.limits, unhide=req.unhide)
    except routine_service.RoutineError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _state(user_id, req.day)


@router.delete("/routine", response_model=RoutineOut, dependencies=[free(E.your_edits)])
def stop(day: date, user_id: str = Depends(_on)) -> RoutineOut:
    c = get_container()
    routine_service.settings(c.repo, c.repo.get_user_model(user_id), _day(day), stopped=True)
    return _state(user_id, day)


class TodayIn(BaseModel):
    day: date
    areas: list[str] = Field(default=[], max_length=8)
    worse: bool = False


@router.post("/routine/today", response_model=RoutineOut, dependencies=[free(E.your_plan)])
def today(req: TodayIn, user_id: str = Depends(_on),
          _hold: None = Depends(plan_not_on_hold)) -> RoutineOut:
    c = get_container()
    said = routine_service.say(
        c.repo, c.catalog, c.repo.get_user_model(user_id), _day(req.day), req.areas, req.worse,
        # Easing the workout is Alpeak adapting: part of a membership (app.entitlements).
        adapting=entitlements.has(c.repo, user_id, c.settings, E.adapting))
    more: dict[str, Any] = {"plan": said.back, "note": said.stays}
    if said.eased:
        more = {"note": said.eased.note, "plan": said.eased.plan,
                "undo_version": said.eased.undo_version}
    return _state(user_id, req.day, **more)


class DoneIn(BaseModel):
    day: date
    areas: list[str] = Field(default=[], max_length=8)
    done: list[str] = Field(..., max_length=20)
    minutes: int = Field(0, ge=0, le=120)
    finished: bool = False
    after: After | None = None
    changed: dict[str, int] = Field(default={}, max_length=20)
    liked: dict[str, bool] = Field(default={}, max_length=20)
    hidden: list[str] = Field(default=[], max_length=20)


@router.post("/routine/done", response_model=RoutineOut, dependencies=[free(E.logging)])
def done(req: DoneIn, user_id: str = Depends(_on)) -> RoutineOut:
    # Done without a connection, it is sent later: up to a week back.
    if not clock.today() - timedelta(days=7) <= req.day <= clock.today() + timedelta(days=1):
        raise HTTPException(422, "day must be this week")
    c = get_container()
    routine_service.did(
        c.repo, c.repo.get_user_model(user_id), req.day, areas=req.areas, done=req.done,
        minutes=req.minutes, finished=req.finished, after=req.after, changed=req.changed,
        liked=req.liked, hidden=req.hidden)
    return _state(user_id, req.day)
