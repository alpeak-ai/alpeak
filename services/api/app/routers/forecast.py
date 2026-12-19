"""Per-lift forecasts vs actual (DESIGN.md §9 forecasts).

`GET /plans/{id}/forecast`: the block's forecasts (an e1RM band per week, and the weight to
expect for the rep target), where each lift stands against its band today, and the
block-end review once the block is over. Read-only and keyless.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.auth import get_user_id
from app.coach import forecast
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.your_plan)])


@router.get("/plans/{plan_id}/forecast")
def plan_forecast(plan_id: str, user_id: str = Depends(get_user_id)) -> dict[str, Any]:
    c = get_container()
    plan = c.repo.get_plan(plan_id)
    if plan is None or plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    return forecast.report(plan, c.repo, c.catalog)
