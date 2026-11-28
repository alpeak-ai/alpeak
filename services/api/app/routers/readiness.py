"""Readiness / daily health questionnaire (M3 Phase 2.7).

Lets the user submit a simple 1-5 daily self-report (sleep, soreness, energy, stress)
that the adaptation loop can factor into training volume/intensity.
"""

from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.auth import get_user_id
from app.container import get_container
from app.models.readiness import ReadinessEntry

router = APIRouter()

NOTE_MAX_CHARS = 1000
HISTORY_MAX_DAYS = 366


class ReadinessIn(BaseModel):
    day: date = Field(..., description="ISO date (YYYY-MM-DD)")
    sleep: int | None = Field(None, ge=1, le=5)
    soreness: int | None = Field(None, ge=1, le=5)
    energy: int | None = Field(None, ge=1, le=5)
    stress: int | None = Field(None, ge=1, le=5)
    note: str | None = Field(None, max_length=NOTE_MAX_CHARS)


@router.post("/readiness", response_model=ReadinessEntry)
def save_readiness(
    req: ReadinessIn,
    user_id: str = Depends(get_user_id),
) -> ReadinessEntry:
    """Submit your daily readiness scores. Re-submitting on the same day updates the
    existing entry (idempotent per day)."""
    entry = ReadinessEntry(
        user_id=user_id,
        day=req.day,
        sleep=req.sleep,
        soreness=req.soreness,
        energy=req.energy,
        stress=req.stress,
        note=req.note,
    )
    return get_container().repo.save_readiness(entry)


@router.get("/readiness/today", response_model=ReadinessEntry | None)
def get_today_readiness(user_id: str = Depends(get_user_id)) -> ReadinessEntry | None:
    """Return today's readiness entry, if one was submitted."""
    today = date.today().isoformat()
    return get_container().repo.get_readiness(user_id, today)


@router.get("/readiness/history", response_model=list[ReadinessEntry])
def list_readiness(
    limit: int = Query(default=14, ge=1, le=HISTORY_MAX_DAYS),
    user_id: str = Depends(get_user_id),
) -> list[ReadinessEntry]:
    """Return recent readiness entries (most recent first)."""
    return get_container().repo.list_readiness(user_id, limit=limit)
