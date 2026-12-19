"""`GET /progress`: what the athlete has done, lift by lift (app.coach.progress). Read-only
and keyless."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends

from app.auth import get_user_id
from app.coach.progress import progress_for
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.your_plan)])


@router.get("/progress")
def get_progress(user_id: str = Depends(get_user_id)) -> dict[str, Any]:
    return progress_for(get_container().repo, user_id, as_of=date.today())
