"""Sick and busy stretches (app/coach/life_stretch.py), behind the switch `life_stretches`.

* `POST /plans/{id}/sick`: they're sick from today; nothing is moved or asked until better.
* `POST /plans/{id}/sick/better`: they're better; the next workouts ease them back in
  (answer with Undo).
* `POST /plans/{id}/keep`: busy weeks ahead; a couple of short workouts a week keep what
  they've built.
* `GET /plans/{id}/keep`: how many workouts a week a busy stretch would keep (for the sheet).
* `DELETE /plans/{id}/keep`: back to full training.

The state itself rides on the plan (`Plan.sick_since`, `Plan.keep`).
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth import get_user_id, plan_not_on_hold
from app.coach import life_stretch
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import member
from app.models import Plan

# Alpeak adapting the plan for their days: part of a membership (app.entitlements).
router = APIRouter(dependencies=[member(E.adapting)])


class LifeOut(BaseModel):
    plan: Plan
    #: One line saying what changed, in the reader's language.
    note: str
    #: The plan version Undo goes back from; None when there's nothing to undo.
    undo_version: int | None = None


def _plan(plan_id: str, user_id: str) -> Plan:
    c = get_container()
    if not life_stretch.on(c.repo, user_id):
        raise HTTPException(404, "not found")
    plan = c.repo.get_plan(plan_id)
    if plan is None or plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    return plan


@router.post("/plans/{plan_id}/sick", response_model=LifeOut)
def start_sick(plan_id: str, user_id: str = Depends(get_user_id)) -> LifeOut:
    c = get_container()
    plan = life_stretch.start_sick(c.repo, _plan(plan_id, user_id), date.today())
    return LifeOut(plan=plan, note="")


@router.post("/plans/{plan_id}/sick/better", response_model=LifeOut)
def sick_better(plan_id: str, user_id: str = Depends(get_user_id)) -> LifeOut:
    c = get_container()
    plan = _plan(plan_id, user_id)
    out = life_stretch.better(c.repo, c.catalog, c.repo.get_user_model(user_id), plan,
                              date.today())
    return LifeOut(plan=out.plan, note=out.note, undo_version=out.undo_version)


class KeepOut(BaseModel):
    per_week: int


@router.get("/plans/{plan_id}/keep", response_model=KeepOut)
def keep_offer(plan_id: str, user_id: str = Depends(get_user_id)) -> KeepOut:
    c = get_container()
    plan = _plan(plan_id, user_id)
    if plan.keep is not None:
        return KeepOut(per_week=plan.keep.per_week)
    return KeepOut(per_week=life_stretch.per_week(c.repo.get_user_model(user_id)))


@router.post("/plans/{plan_id}/keep", response_model=LifeOut)
def start_keep(plan_id: str, user_id: str = Depends(get_user_id),
               _hold: None = Depends(plan_not_on_hold)) -> LifeOut:
    c = get_container()
    plan = _plan(plan_id, user_id)
    out = life_stretch.start_keep(c.repo, c.catalog, c.repo.get_user_model(user_id), plan,
                                  date.today())
    return LifeOut(plan=out.plan, note=out.note)


@router.delete("/plans/{plan_id}/keep", response_model=LifeOut)
def end_keep(plan_id: str, user_id: str = Depends(get_user_id),
             _hold: None = Depends(plan_not_on_hold)) -> LifeOut:
    c = get_container()
    plan = _plan(plan_id, user_id)
    out = life_stretch.end_keep(c.repo, c.repo.get_user_model(user_id), plan, date.today())
    return LifeOut(plan=out.plan, note=out.note)
