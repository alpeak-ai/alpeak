"""A person's own data (DESIGN.md §14; GDPR access, portability, erasure).

* GET /me/export — everything stored about the signed-in person, as one JSON download.
* GET /me/consent — has the person agreed to the current privacy notice?
* POST /me/consent — agree to it (`version` must be the current one).
* DELETE /me/consent — take that OK back: the app stops using the person's data (it
  stays until they delete it) and asks again next time. Not for the owner (400).
* DELETE /me — delete the account and its data (see app.coach.my_data for what stays and
  why). The owner's data can't be deleted here (400).
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.auth import get_user_id
from app.coach import consent, my_data
from app.container import get_container

router = APIRouter()


@router.get("/me/export")
def export(user_id: str = Depends(get_user_id)) -> Response:
    body = json.dumps(my_data.export_user_data(get_container(), user_id), indent=2)
    return Response(
        content=body, media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="my-training-data.json"'},
    )


@router.delete("/me")
def delete_me(user_id: str = Depends(get_user_id)) -> dict[str, str | bool]:
    try:
        sign_in_deleted = my_data.delete_account(get_container(), user_id)
    except my_data.OwnerDeletionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "deleted", "sign_in_deleted": sign_in_deleted}


class ConsentOut(BaseModel):
    required: bool  # True = ask before anything else
    version: str  # the current privacy notice
    accepted_at: str | None = None


class ConsentIn(BaseModel):
    version: str
    # "I'm 18 or older" ticked on the consent screen (security review M9).
    adult: bool = False


def _consent_out(user_id: str) -> ConsentOut:
    repo = get_container().repo
    c = repo.get_consent(user_id)
    ok = consent.has_consented(repo, user_id)
    return ConsentOut(
        required=not ok, version=consent.CURRENT_VERSION,
        accepted_at=c.accepted_at.isoformat() if ok and c else None,
    )


@router.get("/me/consent", response_model=ConsentOut)
def get_consent(user_id: str = Depends(get_user_id)) -> ConsentOut:
    return _consent_out(user_id)


@router.post("/me/consent", response_model=ConsentOut)
def give_consent(body: ConsentIn, user_id: str = Depends(get_user_id)) -> ConsentOut:
    try:
        consent.accept(get_container().repo, user_id, body.version, adult=body.adult)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _consent_out(user_id)


@router.delete("/me/consent", response_model=ConsentOut)
def withdraw_consent(user_id: str = Depends(get_user_id)) -> ConsentOut:
    try:
        consent.withdraw(get_container().repo, user_id)
    except consent.OwnerWithdrawalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _consent_out(user_id)
