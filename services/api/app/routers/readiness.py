"""Readiness / daily health questionnaire (M3 Phase 2.7).

Lets the user submit a simple 1-5 daily self-report (sleep, soreness, energy, stress)
that the adaptation loop can factor into training volume/intensity.
"""

from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app import clock, entitlements
from app.auth import get_user_id
from app.coach.sore_spots import SPOTS, Spot
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.models import Plan
from app.models.readiness import ReadinessEntry

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.your_plan)])

NOTE_MAX_CHARS = 1000
HISTORY_MAX_DAYS = 366


class ReadinessIn(BaseModel):
    day: date = Field(..., description="ISO date (YYYY-MM-DD)")
    sleep: int | None = Field(None, ge=1, le=5)
    soreness: int | None = Field(None, ge=1, le=5)
    energy: int | None = Field(None, ge=1, le=5)
    stress: int | None = Field(None, ge=1, le=5)
    note: str | None = Field(None, max_length=NOTE_MAX_CHARS)
    #: Where it is sore, from the body drawing: today's workout goes around it.
    areas: list[Spot] = Field(default_factory=list, max_length=len(SPOTS))


class EasedOut(BaseModel):
    """Today's workout, fitted to the check-in (app/coach/readiness_ease.py)."""
    note: str
    plan: Plan
    undo_version: int


class ReadinessOut(ReadinessEntry):
    eased: EasedOut | None = None
    #: What to tell them when the workout stays as it is.
    message: str | None = None


@router.post("/readiness", response_model=ReadinessOut)
def save_readiness(
    req: ReadinessIn,
    user_id: str = Depends(get_user_id),
) -> ReadinessOut:
    """Submit your daily readiness scores. Re-submitting on the same day updates the
    existing entry (idempotent per day). A rough day with a workout still to do today
    makes it a little lighter, saved with Undo (`eased`)."""
    from app.coach import readiness_ease, red_flags

    entry = ReadinessEntry(
        user_id=user_id,
        day=req.day,
        sleep=req.sleep,
        soreness=req.soreness,
        energy=req.energy,
        stress=req.stress,
        note=req.note,
    )
    c = get_container()
    saved = c.repo.save_readiness(entry)
    user = c.repo.get_user_model(user_id)
    if red_flags.plan_pause(user) is not None:
        return ReadinessOut(**saved.model_dump())
    # Going around a sore spot is their own swap; easing the workout is Alpeak adapting,
    # part of a membership (app.entitlements).
    spots = list(dict.fromkeys(req.areas))
    eased = readiness_ease.ease_today(
        c.repo, c.catalog, user, saved, clock.today(), spots,
        adapting=entitlements.has(c.repo, user_id, c.settings, E.adapting))
    if eased is None or eased.undo_version is None:
        return ReadinessOut(**saved.model_dump(), message=eased.note if eased else None)
    return ReadinessOut(**saved.model_dump(), eased=EasedOut(
        note=eased.note, plan=eased.plan, undo_version=eased.undo_version))


@router.get("/readiness/today", response_model=ReadinessEntry | None)
def get_today_readiness(user_id: str = Depends(get_user_id)) -> ReadinessEntry | None:
    """Return today's readiness entry, if one was submitted."""
    today = clock.today().isoformat()
    return get_container().repo.get_readiness(user_id, today)


@router.get("/readiness/history", response_model=list[ReadinessEntry])
def list_readiness(
    limit: int = Query(default=14, ge=1, le=HISTORY_MAX_DAYS),
    user_id: str = Depends(get_user_id),
) -> list[ReadinessEntry]:
    """Return recent readiness entries (most recent first)."""
    return get_container().repo.list_readiness(user_id, limit=limit)


class SyncedSleepOut(BaseModel):
    """Last night's sleep from the person's health data, for the check-in's Sleep row
    (behind the feature switch `recovery_data`; empty when it's off or nothing synced)."""
    sleep_hours: float | None = None
    #: The Sleep row's stars for those hours (the check-in's 1-5, more = better).
    sleep_stars: int | None = None
    #: Today's morning line from last night's data (app/coach/morning.py), or None.
    morning: str | None = None


@router.get("/readiness/synced", response_model=SyncedSleepOut)
def synced_sleep(user_id: str = Depends(get_user_id)) -> SyncedSleepOut:
    """Last night's sleep as synced (phone health app, Garmin), so the check-in doesn't ask
    for what the data already shows."""
    from app.coach import morning, recovery_ease

    c = get_container()
    today = clock.today()
    line = morning.line(c, user_id, today)
    hours = recovery_ease.last_night_hours(c, user_id, today)
    if hours is None:
        return SyncedSleepOut(morning=line)
    return SyncedSleepOut(sleep_hours=round(hours, 2), sleep_stars=recovery_ease.sleep_stars(hours),
                          morning=line)


class HistoryNoteOut(BaseModel):
    """The first sync's strength history, once it set the starting weights ahead
    (app/coach/history_note.py): shown on Today once, until closed. Empty otherwise."""
    sessions: int | None = None
    workouts_changed: int | None = None


@router.get("/me/history-note", response_model=HistoryNoteOut)
def history_note(user_id: str = Depends(get_user_id)) -> HistoryNoteOut:
    user = get_container().repo.get_user_model(user_id)
    if user.history_note is None or user.history_note_seen:
        return HistoryNoteOut()
    return HistoryNoteOut(sessions=int(user.history_note.get("sessions") or 0),
                          workouts_changed=int(user.history_note.get("workouts_changed") or 0))


@router.post("/me/history-note/seen", response_model=HistoryNoteOut)
def history_note_seen(user_id: str = Depends(get_user_id)) -> HistoryNoteOut:
    repo = get_container().repo
    user = repo.get_user_model(user_id)
    user.history_note_seen = True
    repo.save_user_model(user)
    return HistoryNoteOut()
