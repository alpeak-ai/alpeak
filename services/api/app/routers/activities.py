"""`GET /activities`: the workouts that came in from a watch or phone, and what each one
meant for the plan (app.coach.activity_feed). `DELETE /activities/{id}`: one of them deleted
(app.coach.delete_activity). Keyless."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app import clock
from app.auth import get_user_id
from app.coach import activity_feed, delete_activity
from app.container import get_container
from app.data.repository import PlanVersionConflict
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.integrations.registry import integrations_of

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.your_plan)])


@router.get("/activities")
def get_activities(
    start: date | None = None, end: date | None = None, plan_id: str | None = None,
    user_id: str = Depends(get_user_id),
) -> dict[str, Any]:
    c = get_container()
    end = end or clock.today()
    start = start or end - timedelta(days=14)
    if start > end:
        raise HTTPException(422, "start is after end")
    plan = c.repo.get_plan(plan_id) if plan_id else None
    if plan_id and (plan is None or plan.user_id != user_id):
        raise HTTPException(404, "plan not found")
    names = {p.name: p.display_name for p in integrations_of(c).providers.values()}
    return {"activities": activity_feed.activities(
        c.repo, user_id, start, end, plan=plan, catalog=c.catalog, provider_names=names)}


@router.delete("/activities/{activity_id:path}", status_code=204)
def remove_activity(activity_id: str, user_id: str = Depends(get_user_id)) -> None:
    """Delete an imported workout (`id` as `GET /activities` gives it) for good: the next
    sync doesn't bring it back, and a plan workout it counted as is open again."""
    try:
        found = delete_activity.delete(get_container(), user_id, activity_id)
    except PlanVersionConflict as exc:
        raise HTTPException(
            409, {"reason": "version_conflict", "current_version": exc.current_version}
        ) from exc
    if not found:
        raise HTTPException(404, "workout not found")
