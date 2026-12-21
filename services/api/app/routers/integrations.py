"""Integrations page API: which providers exist, which are connected, and connecting /
disconnecting them (DESIGN.md §9, §13). Garmin is one provider among several; the phone
health stores (Apple Health, Health Connect) are connected and fed by the phone app."""

from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import clock, entitlements, features, i18n
from app.auth import get_user_id
from app.coach.schemas import IntegrationOut, IntegrationsOut
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free, member
from app.integrations.phone_health import HealthUploadIn, PhoneHealthProvider
from app.integrations.registry import integrations_of

# Seeing and disconnecting connections is free; syncing is part of a membership
# (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])
logger = logging.getLogger("alpeak.integrations")


def _listing(user_id: str) -> IntegrationsOut:
    c = get_container()
    reg = integrations_of(c)
    providers = [IntegrationOut(**st.__dict__) for st in reg.statuses(user_id)]
    target = reg.workout_target(user_id)
    return IntegrationsOut(
        providers=providers,
        workout_target=target.name if target else None,
        any_connected=reg.any_connected(user_id),
        membership_needed=not entitlements.has(c.repo, user_id, c.settings, E.sync),
    )


@router.get("/integrations", response_model=IntegrationsOut)
def list_integrations(user_id: str = Depends(get_user_id)) -> IntegrationsOut:
    return _listing(user_id)


@router.delete("/integrations/{provider_id}", response_model=IntegrationsOut)
def disconnect(provider_id: str, user_id: str = Depends(get_user_id)) -> IntegrationsOut:
    """Stop syncing a provider. What it already brought in (workouts, history) stays."""
    provider = integrations_of(get_container()).get(provider_id)
    if provider is None:
        raise HTTPException(404, "integration not found")
    disconnect_fn = getattr(provider, "disconnect", None)
    if disconnect_fn is None:
        raise HTTPException(409, i18n._("This one can't be disconnected from the app."))
    disconnect_fn(user_id)
    return _listing(user_id)


class AutoSyncIn(BaseModel):
    on: bool


@router.put("/integrations/{provider_id}/auto-sync", dependencies=[member(E.sync)], response_model=IntegrationsOut)
def set_auto_sync(provider_id: str, body: AutoSyncIn, user_id: str = Depends(get_user_id)) -> IntegrationsOut:
    """The athlete's switch: sync this connection on its own, or only when they tap Sync."""
    reg = integrations_of(get_container())
    provider = reg.get(provider_id)
    if provider is None or not getattr(provider, "available_to", lambda _u: True)(user_id):
        raise HTTPException(404, "integration not found")
    reg.set_auto_sync(user_id, provider_id, body.on)
    return _listing(user_id)


def _phone_store(provider_id: str, user_id: str) -> PhoneHealthProvider:
    provider = integrations_of(get_container()).get(provider_id)
    if not isinstance(provider, PhoneHealthProvider):
        raise HTTPException(404, "integration not found")
    return provider


@router.post("/integrations/{provider_id}/connect", dependencies=[member(E.sync)], response_model=IntegrationsOut)
def connect_phone_store(provider_id: str, user_id: str = Depends(get_user_id)) -> IntegrationsOut:
    """The athlete allowed the phone app to read Apple Health / Health Connect."""
    _phone_store(provider_id, user_id).connect(user_id)
    return _listing(user_id)


class HealthUploadOut(BaseModel):
    workouts: int  # new workouts stored
    days: int  # days that brought new sleep / recovery readings
    integrations: IntegrationsOut


@router.post("/integrations/{provider_id}/upload", dependencies=[member(E.sync)], response_model=HealthUploadOut)
def upload_phone_store(
    provider_id: str, body: HealthUploadIn, user_id: str = Depends(get_user_id),
) -> HealthUploadOut:
    """What the phone app read from Apple Health / Health Connect: workouts and per-day
    sleep, HRV and resting heart rate. Idempotent; the app then starts the usual sync
    (`POST /sync/jobs`), which matches the workouts into the plan."""
    store = _phone_store(provider_id, user_id)

    from app.coach.turn_limits import TurnRefusedError

    try:
        get_container().upload_rows.spend(
            user_id, len(body.workouts) + len(body.days), clock.today().isoformat())
    except TurnRefusedError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail(),
                            headers=exc.headers()) from exc
    result = store.upload(user_id, body)
    return HealthUploadOut(workouts=result.workouts, days=result.days, integrations=_listing(user_id))


#: Energy of a strength workout, in METs: "resistance training, multiple exercises, 8-15
#: repetitions at varied resistance" (2024 Adult Compendium of Physical Activities, code
#: 02054: 3.5 METs). One MET is about 1 kcal per kg of body weight per hour, and is what the
#: body burns at rest anyway: the health apps count only the energy on top of it (active
#: energy), so the record carries 3.5 - 1 METs.
STRENGTH_METS = 3.5
REST_METS = 1.0


class WorkoutRecordIn(BaseModel):
    start: datetime
    end: datetime


class WorkoutRecordOut(BaseModel):
    kind: str = "strength"  # the store's workout type: traditional strength training
    kcal: float | None = None  # active energy, when their body weight is known
    minutes: int = Field(ge=0)


@router.post("/integrations/{provider_id}/workout-record", dependencies=[member(E.sync)],
             response_model=WorkoutRecordOut)
def workout_record(provider_id: str, body: WorkoutRecordIn, user_id: str = Depends(get_user_id)) -> WorkoutRecordOut:
    """A workout done live in Alpeak, as the phone app saves it to Apple Health / Health
    Connect (switch `health_save`, part of a membership): its type and the energy it used,
    estimated from its length and their body weight. The phone writes it; nothing is kept here."""
    _phone_store(provider_id, user_id)
    c = get_container()
    if not features.is_on("health_save", user_id, c.repo):
        raise HTTPException(404, "not available")
    seconds = (body.end - body.start).total_seconds()
    if seconds <= 0 or seconds > 6 * 3600:
        raise HTTPException(422, "a workout lasts between a minute and six hours")
    from app.models.body import valid_body_mass_kg

    kg = valid_body_mass_kg(getattr(c.repo.get_user_model(user_id), "body_mass_kg", None))
    kcal = round((STRENGTH_METS - REST_METS) * kg * seconds / 3600) if kg else None
    return WorkoutRecordOut(kcal=kcal, minutes=round(seconds / 60))
