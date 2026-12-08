"""Integrations page API: which providers exist, which are connected, and connecting /
disconnecting them (DESIGN.md §9, §13). Garmin is one provider among several; the phone
health stores (Apple Health, Health Connect) are connected and fed by the phone app."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from app import i18n
from app.auth import get_user_id
from app.coach.schemas import IntegrationOut, IntegrationsOut, SignInCodeIn, SignInIn, SignInOut
from app.container import get_container
from app.integrations.garmin.sign_in import SignInError, has_pending_code
from app.integrations.phone_health import HealthUploadIn, PhoneHealthProvider
from app.integrations.registry import integrations_of

router = APIRouter()
logger = logging.getLogger("ai-gym-coach.integrations")


def _listing(user_id: str) -> IntegrationsOut:
    reg = integrations_of(get_container())
    providers = []
    for st in reg.statuses(user_id):
        providers.append(IntegrationOut(
            **st.__dict__,
            awaiting_code=st.id == "garmin" and st.state == "not_connected" and has_pending_code(user_id),
        ))
    target = reg.workout_target(user_id)
    return IntegrationsOut(
        providers=providers,
        workout_target=target.name if target else None,
        any_connected=reg.any_connected(user_id),
    )


@router.get("/integrations", response_model=IntegrationsOut)
def list_integrations(user_id: str = Depends(get_user_id)) -> IntegrationsOut:
    return _listing(user_id)


def _garmin():
    return get_container().garmin


@router.post("/integrations/garmin/sign-in", response_model=SignInOut)
def garmin_sign_in(body: SignInIn, user_id: str = Depends(get_user_id)) -> SignInOut:
    """Step 1: email + password, relayed to Garmin once and never stored. Answers
    `needs_code` when Garmin sent a verification code (then call `/sign-in/code`)."""
    try:
        state = _garmin().sign_in(user_id, body.email, body.password)
    except SignInError as exc:
        logger.warning("garmin sign-in failed: %s (%r)", exc, exc.__cause__)
        raise HTTPException(400, str(exc)) from exc
    return SignInOut(state=state, integrations=_listing(user_id))


@router.post("/integrations/garmin/sign-in/code", response_model=SignInOut)
def garmin_sign_in_code(body: SignInCodeIn, user_id: str = Depends(get_user_id)) -> SignInOut:
    """Step 2: the verification code Garmin sent."""
    try:
        _garmin().submit_code(user_id, body.code)
    except SignInError as exc:
        logger.warning("garmin sign-in code failed: %s (%r)", exc, exc.__cause__)
        raise HTTPException(400, str(exc)) from exc
    return SignInOut(state="connected", integrations=_listing(user_id))


# --- Garmin's official program (app/integrations/garmin/official.py) ---------------------


def _official():
    from app.integrations.garmin.official import GarminOfficialProvider

    provider = get_container().garmin_official
    if not isinstance(provider, GarminOfficialProvider):
        raise HTTPException(404, "integration not found")
    return provider


class GarminConnectOut(BaseModel):
    url: str  # Garmin's consent page; the app opens it


@router.post("/integrations/garmin/connect", response_model=GarminConnectOut)
def garmin_connect(user_id: str = Depends(get_user_id)) -> GarminConnectOut:
    """Start connecting Garmin: the address of Garmin's own consent page."""
    return GarminConnectOut(url=_official().start_sign_in(user_id))


@router.get("/integrations/garmin/callback", include_in_schema=False)
def garmin_callback(state: str = "", code: str = "", error: str = "") -> RedirectResponse:
    """Garmin sends the member's browser back here after the consent page. No sign-in of
    ours comes with it: the one-use state names the member. Always ends on the app's
    Integrations page, which says how it went."""
    from app.integrations.garmin.official import GarminOAuthError

    outcome = "connected"
    if error:
        outcome = "declined"
    else:
        try:
            _official().finish_sign_in(state, code)
        except GarminOAuthError as exc:
            logger.warning("garmin connect failed: %s", exc)
            outcome = "failed"
        except Exception:
            logger.exception("garmin connect failed")
            outcome = "failed"
    return RedirectResponse(f"/settings/integrations?garmin={outcome}", status_code=303)


@router.post("/integrations/garmin/push/{key}", include_in_schema=False)
async def garmin_push(key: str, request: Request) -> dict[str, bool]:
    """Garmin's pushes of new data. Garmin doesn't sign them: the address's key (derived
    from our client secret, shown in Admin) is the proof. Answers 200 for anything it
    could read, so Garmin doesn't retry a batch over one odd item."""
    import hmac
    import json

    from app.integrations.garmin.official import push_key

    provider = _official()
    if not hmac.compare_digest(key, push_key(provider.settings)):
        raise HTTPException(404, "not found")
    try:
        body = json.loads(await request.body())
    except ValueError:
        raise HTTPException(400, "bad body") from None
    stored = provider.receive(body)
    logger.info("garmin push: %(activities)d workouts, %(days)d days, %(skipped)d skipped", stored)
    return {"ok": True}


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


def _phone_store(provider_id: str) -> PhoneHealthProvider:
    provider = integrations_of(get_container()).get(provider_id)
    if not isinstance(provider, PhoneHealthProvider):
        raise HTTPException(404, "integration not found")
    return provider


@router.post("/integrations/{provider_id}/connect", response_model=IntegrationsOut)
def connect_phone_store(provider_id: str, user_id: str = Depends(get_user_id)) -> IntegrationsOut:
    """The athlete allowed the phone app to read Apple Health / Health Connect."""
    _phone_store(provider_id).connect(user_id)
    return _listing(user_id)


class HealthUploadOut(BaseModel):
    workouts: int  # new workouts stored
    days: int  # days that brought new sleep / recovery readings
    integrations: IntegrationsOut


@router.post("/integrations/{provider_id}/upload", response_model=HealthUploadOut)
def upload_phone_store(
    provider_id: str, body: HealthUploadIn, user_id: str = Depends(get_user_id),
) -> HealthUploadOut:
    """What the phone app read from Apple Health / Health Connect: workouts and per-day
    sleep, HRV and resting heart rate. Idempotent; the app then starts the usual sync
    (`POST /sync/jobs`), which matches the workouts into the plan."""
    store = _phone_store(provider_id)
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
