"""`GET /progress`: what the athlete has done, lift by lift (app.coach.progress). Read-only
and keyless. `GET`/`PUT /everyday`: what they want to feel in daily life and how they rate it
(app.coach.everyday, switch `everyday`)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import clock
from app.auth import get_user_id
from app.coach import everyday
from app.coach.progress import progress_for
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.models import UserModel
from app.models.user import EverydayArea

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.your_plan)])


@router.get("/progress")
def get_progress(user_id: str = Depends(get_user_id)) -> dict[str, Any]:
    return progress_for(get_container().repo, user_id, as_of=clock.today())


class EverydayOut(BaseModel):
    #: What Today asks: "pick" (nothing chosen yet), "again" (time to rate them again).
    ask: str | None = None
    areas: list[EverydayArea]


class EverydayIn(BaseModel):
    scores: dict[str, int]


def _repo(user_id: str):
    repo = get_container().repo
    if not everyday.on(repo, user_id):
        raise HTTPException(404, "not found")
    return repo


@router.get("/everyday", response_model=EverydayOut)
def get_everyday(user_id: str = Depends(get_user_id)) -> EverydayOut:
    repo = _repo(user_id)
    user = repo.get_user_model(user_id) or UserModel(user_id=user_id)
    return EverydayOut(ask=everyday.ask(repo, user, clock.today()), areas=user.everyday)


@router.put("/everyday", response_model=EverydayOut)
def put_everyday(req: EverydayIn, user_id: str = Depends(get_user_id)) -> EverydayOut:
    repo = _repo(user_id)
    try:
        user = everyday.rate(repo, user_id, req.scores, clock.today())
    except ValueError as e:
        raise HTTPException(422, "pick one or two, each rated 1 to 5") from e
    return EverydayOut(areas=user.everyday)
