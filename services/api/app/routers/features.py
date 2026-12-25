"""Feature switches (app.features).

* GET /me/features — which features the signed-in person has now: {"features": {id: bool}}.

Admins set them on the hosted service (its own Admin > Releases screen, app.hosted); a
self-hosted server sets each with FEATURE_<ID> in its environment.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app import features
from app.auth import get_user_id
from app.entitlements import Entitlement as E
from app.entitlements import free

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])


class MyFeaturesOut(BaseModel):
    features: dict[str, bool]


@router.get("/me/features", response_model=MyFeaturesOut)
def my_features(user_id: str = Depends(get_user_id)) -> MyFeaturesOut:
    return MyFeaturesOut(features=features.for_user(user_id))
