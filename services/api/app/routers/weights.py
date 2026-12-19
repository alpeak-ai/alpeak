""""I know my weights" (DESIGN.md §7 first workout, §9 calibration bridge; onboarding plan
PR D).

* GET  /weights — the latest plan's main weighted lifts, each with what's known: the usual
  weight × reps the athlete gave (declared), or the estimate from their workouts
  (measured), and the weight the plan starts it at.
* POST /weights — {lifts: [{exercise_id, weight_kg, reps}]}: stored as declared
  `known_weight:<lift>` traits (manual wins, §2.6), the profile rebuilt, then the starting
  weights of the workouts still ahead are worked out again (`start_loads.refresh`). The
  plan's exercises, sets, reps and days stay as they are.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import i18n
from app.auth import get_user_id, plan_not_on_hold
from app.coach import start_loads
from app.coach.profile import ProfileService
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.models import ProfileTrait, TraitSource, TraitStatus

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.your_plan)])


class KnownWeightIn(BaseModel):
    exercise_id: str
    weight_kg: float = Field(gt=0, le=500)
    reps: int = Field(ge=1, le=start_loads.MAX_REPS)


class KnownWeightsIn(BaseModel):
    lifts: list[KnownWeightIn] = Field(min_length=1, max_length=20)


class KnownWeightOut(BaseModel):
    exercise_id: str
    display_name: str
    load_per: str | None = None
    one_implement: bool = False
    weight_kg: float | None = None
    reps: int | None = None
    source: str | None = None  # declared | measured | None
    start_kg: float | None = None


class KnownWeightsOut(BaseModel):
    lifts: list[KnownWeightOut]
    updated: int = 0


def _latest_plan(c, user_id: str):
    plans = c.repo.list_plans(user_id)
    return max(plans, key=lambda p: p.created_at) if plans else None


def _lifts(c, user_id: str) -> list[KnownWeightOut]:
    plan = _latest_plan(c, user_id)
    if plan is None:
        return []
    profile = ProfileService(c.repo)
    traits = {t.key: t for t in profile.get_all_traits(user_id)
              if t.status not in (TraitStatus.rejected, TraitStatus.superseded)}
    inputs = profile.get_planning_inputs(user_id)
    sources = inputs.e1rm_sources
    out = []
    for p in start_loads.main_lifts(plan, date.today()):
        key = start_loads.norm(p.display_name)
        known = traits.get(start_loads.KNOWN_PREFIX + key)
        given = start_loads.known_value(known.value) if known is not None else None
        out.append(KnownWeightOut(
            exercise_id=p.exercise_id, display_name=p.display_name, load_per=p.load_per, one_implement=p.one_implement,
            weight_kg=given[0] if given else None, reps=given[1] if given else None,
            source=sources.get(key) if given or key in sources else None,
            start_kg=p.start_kg,
        ))
    return out


@router.get("/weights", response_model=KnownWeightsOut)
def get_weights(user_id: str = Depends(get_user_id)) -> KnownWeightsOut:
    return KnownWeightsOut(lifts=_lifts(get_container(), user_id))


@router.post("/weights", response_model=KnownWeightsOut)
def save_weights(req: KnownWeightsIn, user_id: str = Depends(get_user_id),
    _hold: None = Depends(plan_not_on_hold)) -> KnownWeightsOut:
    c = get_container()
    plan = _latest_plan(c, user_id)
    if plan is None:
        raise HTTPException(404, i18n._("You don't have a plan yet."))
    names = {p.exercise_id: p.display_name for s in plan.all_sessions() for p in s.prescriptions}
    for lift in req.lifts:
        name = names.get(lift.exercise_id)
        if name is None:
            ex = c.catalog.get(lift.exercise_id)
            if ex is None:
                raise HTTPException(422, f"unknown exercise {lift.exercise_id!r}")
            name = ex.name
        c.repo.save_trait(ProfileTrait(
            user_id=user_id, key=start_loads.known_key(name),
            value={"weight_kg": lift.weight_kg, "reps": lift.reps,
                   "exercise_id": lift.exercise_id, "name": name},
            source=TraitSource.declared, confidence=1.0, status=TraitStatus.active,
            evidence=["declared_by_user"], metadata={"declared_via": "known_weights"},
        ))
    ProfileService(c.repo).build_profile(user_id)
    updated = start_loads.refresh_latest(c.repo, user_id)
    return KnownWeightsOut(lifts=_lifts(c, user_id), updated=updated)
