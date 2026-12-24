"""The daily mobility routine (app/coach/routine_service.py), behind the feature switch
`mobility_routine`. Every answer is the whole state: Today's card needs one call.

* `GET /routine`: the routine, today's exercises, this week, whether the four-week look
  back is due; without a routine, only what the setup offers.
* `PUT /routine`: set it up or change what it's for. `DELETE`: turn it off.
* `POST /routine/feel`: how they feel today (Good / Stiff / Sore and where).
* `POST /routine/done`: what they did that day. Sent twice, it counts once.
* `POST /routine/look-back`: how each thing is after four weeks.

`day` is the person's own date: the phone knows it, the server may be a day off.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import clock, entitlements
from app.auth import get_user_id, plan_not_on_hold
from app.coach import daily_routine, red_flags, routine_service
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free, member
from app.models import Plan
from app.models.routine import Ease, Effort, Feel, Limit

router = APIRouter()


class PickOut(BaseModel):
    id: str
    title: str
    common: bool
    only: str | None = None
    standing: bool
    figure: str  # the exercise whose figure stands for it


class AreaOut(BaseModel):
    id: str
    name: str


class KnownOut(BaseModel):
    sore: list[str]
    limits: list[str]
    minutes: int
    picks: list[str]
    hidden: int  # exercises they asked not to see again


class AnswerOut(BaseModel):
    day: date
    ease: Ease


class MineOut(BaseModel):
    id: str
    title: str
    since: date
    start: Ease
    first: str
    now: str
    reached: bool
    answers: list[AnswerOut]


class ItemOut(BaseModel):
    exercise_id: str
    name: str
    role: str
    pick: str | None = None
    reps: int | None = None
    seconds: int  # one round on one side
    sides: bool
    rounds: int
    own_time: bool
    pos: str  # stand, sit, any (either), floor, bed
    note: str
    gentle: bool  # the gentle version, for a sore area


class BuiltOut(BaseModel):
    seconds: int
    changed: str
    items: list[ItemOut]


class DayOut(BaseModel):
    day: date
    feel: Feel | None = None
    area: str | None = None
    done: list[str]
    finished: bool
    minutes: int
    strength_day: bool
    eased: bool  # today's workout goes easier on the sore area
    full: BuiltOut
    short: BuiltOut


class RoutineOut(BaseModel):
    on: bool  # they have a routine
    picks: list[PickOut]
    areas: list[AreaOut]
    known: KnownOut
    mine: list[MineOut] = []
    today: DayOut | None = None
    week: list[date] = []
    look_back: bool = False
    #: Today's workout, made easier on a sore area or put back.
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
    routine = routine_service.current(c.repo, user_id)
    out: dict[str, Any] = {"on": routine is not None, **routine_service.options(),
                           "known": routine_service.known(c.repo, user), **more}
    if routine is not None:
        out |= {
            "hold": red_flags.plan_pause(user) or "",
            "mine": routine_service.picks_view(c.catalog, user, routine, day),
            "today": routine_service.day_view(c.repo, c.catalog, user, routine, day),
            "week": daily_routine.week_days(routine, day),
            "look_back": daily_routine.check_due(routine, day),
        }
    return RoutineOut.model_validate(out)


@router.get("/routine", response_model=RoutineOut, dependencies=[free(E.your_plan)])
def get_routine(day: date, user_id: str = Depends(_on)) -> RoutineOut:
    return _state(user_id, _day(day))


class SetUpIn(BaseModel):
    day: date
    picks: dict[str, Ease] = Field(..., min_length=1, max_length=routine_service.MOST_PICKS)
    sore: list[str] = Field(default=[], max_length=8)
    limits: list[Limit] = []
    minutes: int = 8
    unhide: bool = False


@router.put("/routine", response_model=RoutineOut, dependencies=[member(E.adapting)])
def set_up(req: SetUpIn, user_id: str = Depends(_on),
           _hold: None = Depends(plan_not_on_hold)) -> RoutineOut:
    c = get_container()
    try:
        routine_service.set_up(c.repo, c.repo.get_user_model(user_id), _day(req.day),
                               picks=req.picks, sore=req.sore, limits=req.limits,
                               minutes=req.minutes, unhide=req.unhide)
    except routine_service.RoutineError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _state(user_id, req.day)


@router.delete("/routine", response_model=RoutineOut, dependencies=[free(E.your_edits)])
def stop(day: date, user_id: str = Depends(_on)) -> RoutineOut:
    routine_service.stop(get_container().repo, user_id)
    return _state(user_id, _day(day))


class FeelIn(BaseModel):
    day: date
    feel: Feel
    area: str | None = None


@router.post("/routine/feel", response_model=RoutineOut, dependencies=[free(E.your_plan)])
def answer(req: FeelIn, user_id: str = Depends(_on),
           _hold: None = Depends(plan_not_on_hold)) -> RoutineOut:
    c = get_container()
    try:
        said = routine_service.answer(
            c.repo, c.catalog, c.repo.get_user_model(user_id), _day(req.day), req.feel, req.area,
            # Easing the workout is Alpeak adapting: part of a membership (app.entitlements).
            adapting=entitlements.has(c.repo, user_id, c.settings, E.adapting))
    except routine_service.RoutineError as exc:
        raise HTTPException(422, str(exc)) from exc
    more: dict[str, Any] = {"plan": said.back, "note": said.stays}
    if said.eased:
        more = {"note": said.eased.note, "plan": said.eased.plan,
                "undo_version": said.eased.undo_version}
    return _state(user_id, req.day, **more)


class DoneIn(BaseModel):
    day: date
    done: list[str] = Field(..., max_length=20)
    minutes: int = Field(0, ge=0, le=120)
    finished: bool = False
    short: bool = False
    effort: Effort | None = None
    changed: dict[str, int] = Field(default={}, max_length=20)
    hidden: list[str] = Field(default=[], max_length=20)


@router.post("/routine/done", response_model=RoutineOut, dependencies=[free(E.logging)])
def done(req: DoneIn, user_id: str = Depends(_on)) -> RoutineOut:
    try:
        routine_service.did(
            get_container().repo, user_id, _recent(req.day), done=req.done, minutes=req.minutes,
            finished=req.finished, short=req.short, effort=req.effort, changed=req.changed,
            hidden=req.hidden)
    except routine_service.RoutineError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _state(user_id, req.day)


def _recent(day: date) -> date:
    """A routine done without a connection is sent later: up to a week back."""
    if not clock.today() - timedelta(days=7) <= day <= clock.today() + timedelta(days=1):
        raise HTTPException(422, "day must be this week")
    return day


class LookBackIn(BaseModel):
    day: date
    answers: dict[str, Ease] = Field(..., max_length=routine_service.MOST_PICKS)


@router.post("/routine/look-back", response_model=RoutineOut, dependencies=[free(E.your_plan)])
def look_back(req: LookBackIn, user_id: str = Depends(_on)) -> RoutineOut:
    try:
        routine_service.look_back(get_container().repo, user_id, _day(req.day), req.answers)
    except routine_service.RoutineError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _state(user_id, req.day)
