"""`GET /progress`: what the athlete has done, lift by lift (app.coach.progress), read-only.
`POST /progress/moment`: how far they've come has opened (app.coach.progress_moment).
Keyless."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app import clock
from app.auth import get_user_id
from app.coach import progress_moment
from app.coach.progress import progress_for
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.models import Plan

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.your_plan)])


@router.get("/progress")
def get_progress(user_id: str = Depends(get_user_id)) -> dict[str, Any]:
    c = get_container()
    return progress_for(c.repo, user_id, c.catalog, as_of=clock.today())


class MomentChange(BaseModel):
    more: bool  # more sets, or fewer
    since: str  # the first day it shows
    areas: list[str]
    exercises: list[str]


class MomentOut(BaseModel):
    """What the workouts ahead got from it; no plan when nothing changed."""
    plan: Plan | None = None
    changes: list[MomentChange] = []


@router.post("/progress/moment", response_model=MomentOut)
def open_moment(user_id: str = Depends(get_user_id)) -> MomentOut:
    """The screen opened by itself: it won't again for four weeks, and what it says comes
    next goes into the plan (Undo: POST /plans/{id}/undo). Not due (opened on another device
    just now): nothing changes."""
    c = get_container()
    if not progress_for(c.repo, user_id, c.catalog, as_of=clock.today())["moment_due"]:
        return MomentOut()
    done = progress_moment.act(c.repo, c.catalog, c.settings, user_id)
    return MomentOut(plan=done[0], changes=done[1]) if done else MomentOut()
