"""Feature switches (app.features).

* GET /me/features — which features the signed-in person has now: {"features": {id: bool}}.
* GET /admin/features — every feature: the server default, what admins set for everyone,
  and the members with a setting of their own.
* PUT /admin/features/{id} — for everyone: "on", "off", "admins", or null (server default).
* GET /admin/members/{user_id}/features — each feature for one member: their own setting
  (or none), what everyone gets, and the result.
* PUT /admin/members/{user_id}/features/{id} — on, off, or null (what everyone gets).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import features, i18n
from app.auth import get_user_id, require_admin
from app.container import get_container
from app.features import Feature, Mode

router = APIRouter()


class MyFeaturesOut(BaseModel):
    features: dict[str, bool]


@router.get("/me/features", response_model=MyFeaturesOut)
def my_features(user_id: str = Depends(get_user_id)) -> MyFeaturesOut:
    return MyFeaturesOut(features=features.for_user(user_id))


class MemberSettingOut(BaseModel):
    user_id: str
    on: bool


class FeatureOut(BaseModel):
    id: str
    name: str
    description: str
    server_default: Mode
    everyone: Mode | None  # set in Admin; None = the server default
    everyone_gets: Mode  # what applies to anyone without a setting of their own
    members: list[MemberSettingOut]


def _feature(feature_id: str) -> Feature:
    f = features.get(feature_id)
    if f is None:
        raise HTTPException(status_code=404, detail="no such feature")
    return f


def _out(f: Feature) -> FeatureOut:
    c = get_container()
    sw = features.switches(c.repo)
    live = {a.user_id for a in c.repo.list_accounts() if a.deleted_at is None}
    stored = sw.everyone.get(f.id)
    return FeatureOut(
        id=f.id, name=i18n._(f.name), description=i18n._(f.description),
        server_default=features.server_default(f),
        everyone=stored if stored in features.MODES else None,  # type: ignore[arg-type]
        everyone_gets=features.everyone_mode(f, sw),
        members=[MemberSettingOut(user_id=u, on=on)
                 for u, on in sw.members.get(f.id, {}).items() if u in live],
    )


@router.get("/admin/features", response_model=list[FeatureOut])
def list_features(_: str = Depends(require_admin)) -> list[FeatureOut]:
    return [_out(f) for f in features.all_features()]


class EveryoneIn(BaseModel):
    mode: Mode | None = None


@router.put("/admin/features/{feature_id}", response_model=FeatureOut)
def set_everyone(feature_id: str, body: EveryoneIn,
                 admin: str = Depends(require_admin)) -> FeatureOut:
    from app.routers.admin import record

    f = _feature(feature_id)
    c = get_container()
    features.set_everyone(c.repo, f.id, body.mode)
    record(c, admin, "feature_changed", f.id, body.mode or "default")
    return _out(f)


class MemberFeatureOut(BaseModel):
    id: str
    name: str
    description: str
    own: bool | None  # this member's own setting; None = what everyone gets
    everyone_gets: bool  # for this member, without a setting of their own
    on: bool


def _member_out(user_id: str) -> list[MemberFeatureOut]:
    c = get_container()
    sw = features.switches(c.repo)
    out = []
    for f in features.all_features():
        own = sw.members.get(f.id, {}).get(user_id)
        mode = features.everyone_mode(f, sw)
        if mode == "admins":
            from app import roles

            gets = roles.is_admin(user_id, c.repo)
        else:
            gets = mode == "on"
        out.append(MemberFeatureOut(
            id=f.id, name=i18n._(f.name), description=i18n._(f.description),
            own=own, everyone_gets=gets, on=gets if own is None else own,
        ))
    return out


def _member(user_id: str) -> None:
    if not any(a.user_id == user_id and a.deleted_at is None
               for a in get_container().repo.list_accounts()):
        raise HTTPException(status_code=404, detail="no such member")


@router.get("/admin/members/{user_id}/features", response_model=list[MemberFeatureOut])
def member_features(user_id: str, _: str = Depends(require_admin)) -> list[MemberFeatureOut]:
    _member(user_id)
    return _member_out(user_id)


class MemberIn(BaseModel):
    on: bool | None = None


@router.put("/admin/members/{user_id}/features/{feature_id}",
            response_model=list[MemberFeatureOut])
def set_member(user_id: str, feature_id: str, body: MemberIn,
               admin: str = Depends(require_admin)) -> list[MemberFeatureOut]:
    from app.routers.admin import record

    f = _feature(feature_id)
    _member(user_id)
    c = get_container()
    features.set_member(c.repo, f.id, user_id, body.on)
    record(c, admin, "member_feature_changed", user_id,
           f"{f.id}={'default' if body.on is None else 'on' if body.on else 'off'}")
    return _member_out(user_id)
