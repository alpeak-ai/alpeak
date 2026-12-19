"""Integrations page API: which providers exist, which are connected, and connecting /
disconnecting them (DESIGN.md §9, §13). Garmin is one provider among several; the phone
health stores (Apple Health, Health Connect) are connected and fed by the phone app."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import entitlements, i18n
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
    if not isinstance(provider, PhoneHealthProvider) or not provider.available_to(user_id):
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
    from datetime import date

    from app.coach.turn_limits import TurnRefusedError

    try:
        get_container().upload_rows.spend(
            user_id, len(body.workouts) + len(body.days), date.today().isoformat())
    except TurnRefusedError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail(),
                            headers=exc.headers()) from exc
    result = store.upload(user_id, body)
    return HealthUploadOut(workouts=result.workouts, days=result.days, integrations=_listing(user_id))
