"""Setup before signing in.

Someone new answers the setup questions and sees the programme they'd get before making
an account; signing in is the last step, to save it (the app keeps the answers on the
device until then and sends them as a normal `form` tap afterwards).

* GET /setup/questions — public: the setup questions, as a new account gets them.
* POST /setup/preview — public: what those answers would build (the recap card's
  programme line and why, and the days of the first week), worked out in memory.
* POST /setup/first-week — public, once they agree that AI reads their answers: the same,
  with the first week the model picks (app/coach/first_week.py). The app keeps it on the
  device and sends it with the answers after sign-in, so it is the week they get.
* GET /setup/exercises/{id} — public: how to do one of its exercises.
* POST /setup/step — public: a visitor who followed a link with a code (an ad) got this
  far, added to that link's total for the day (app.coach.came_from). Always 204.

None stores anything about anyone or reads any account: the answers are applied to a throwaway user in
a throwaway in-memory store, the same code the signed-in `form` tap runs
(app/coach/onboarding.py), so the preview says what the real build will. Only
/setup/first-week calls a model.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app import clock, features
from app.coach import (
    came_from,
    daily_routine,
    first_week,
    onboarding,
    plan_service,
    routine_programme,
)
from app.coach.consent import CURRENT_VERSION, GUEST
from app.coach.first_week import FirstWeek
from app.coach.onboarding import Question, Recap
from app.coach.schemas import ExerciseHowTo
from app.coach.turn_limits import TurnRefusedError
from app.container import get_container
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.models import UserModel
from app.models.plan import Plan, Session
from app.models.profile import PlanningInputs
from app.routers.profile import how_to
from app.routers.waitlist import client_address
from app.tenancy import acting_as

logger = logging.getLogger(__name__)

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])

# Far above the real form (12 questions, a few picks each): a bigger body is refused.
MAX_STEPS = 20
MAX_VALUES = 12  # every body area can be tapped (9)
MAX_VALUE_LEN = 40


class QuestionsOut(BaseModel):
    form: list[Question]


class PreviewIn(BaseModel):
    answers: dict[str, list[str]] = Field(default_factory=dict, max_length=MAX_STEPS)
    dumbbell_max_kg: float | None = Field(default=None, gt=0, le=100)

    @field_validator("answers")
    @classmethod
    def _small(cls, v: dict[str, list[str]]) -> dict[str, list[str]]:
        for key, vals in v.items():
            if len(key) > MAX_VALUE_LEN or len(vals) > MAX_VALUES \
                    or any(len(x) > MAX_VALUE_LEN for x in vals):
                raise ValueError("answer too long")
        return v


class FirstWeekIn(PreviewIn):
    # Their own words (a goal, what to work around), as the coach gets them after sign-in.
    note: str = Field(default="", max_length=2000)
    # The privacy notice they agreed to.
    agreed: str


class PreviewOut(BaseModel):
    # None until every question the programme needs is answered.
    recap: Recap | None = None
    # With the recap: the first week's workouts, as the build after sign-in plans them
    # (the plan screen shows the days and exercises, not only a sentence).
    week: list[Session] = Field(default_factory=list)
    # The week the model picked, which they keep: None when `week` is only the planner's.
    first_week: FirstWeek | None = None
    # Then: the first question still to answer (the setup flow reopens its screen).
    missing: str | None = None


def _guest() -> UserModel:
    return UserModel(user_id=GUEST)


# Building the week takes a moment of CPU on a route anyone can call: a generous cap per
# client address; past it the recap still comes back, without the week.
WEEKS_PER_CLIENT = 60
WEEKS_WINDOW_S = 3600.0
# Weeks the model picks cost money: the answers changed a few times, no more.
PICKED_PER_CLIENT = 6
# Steps counted: a phone network can put many visitors behind one address.
STEPS_PER_CLIENT = 120
_weeks_lock = threading.Lock()
_weeks: dict[str, deque[float]] = {}


def _may_build(client: str, now: float, limit: int = WEEKS_PER_CLIENT) -> bool:
    with _weeks_lock:
        hits = _weeks.setdefault(client, deque())
        while hits and now - hits[0] > WEEKS_WINDOW_S:
            hits.popleft()
        if len(hits) >= limit:
            return False
        hits.append(now)
        if len(_weeks) > 10_000:
            for k in [k for k, v in _weeks.items() if not v or now - v[-1] > WEEKS_WINDOW_S]:
                del _weeks[k]
        return True


def reset_week_limit() -> None:
    """Tests: start from a clean slate."""
    with _weeks_lock:
        _weeks.clear()


def _drafted(repo: InMemoryRepository, user: UserModel) -> Plan:
    """The programme, built the way the signed-in build does it, in the throwaway store."""
    return plan_service.create_plan(repo, get_catalog(), user, from_day=clock.today())


def _first_days(plan: Plan) -> list[Session]:
    """The workouts of its first seven days."""
    sessions = sorted((s for b in plan.blocks for w in b.weeks for s in w.sessions),
                      key=lambda s: s.date)
    if not sessions:
        return []
    end = sessions[0].date + timedelta(days=7)
    return [s for s in sessions if s.date < end]


@router.get("/setup/questions", response_model=QuestionsOut)
def setup_questions() -> QuestionsOut:
    return QuestionsOut(form=onboarding.form(
        _guest(), PlanningInputs(), mobility=features.on_for_everyone(daily_routine.FEATURE)))


@router.get("/setup/exercises/{exercise_id}", response_model=ExerciseHowTo)
def setup_how_to(exercise_id: str) -> ExerciseHowTo:
    return how_to(exercise_id)


def _preview(req: PreviewIn) -> tuple[PreviewOut, InMemoryRepository, UserModel]:
    repo = InMemoryRepository()
    user = _guest()
    onboarding.apply_form(repo, user, req.answers, req.dumbbell_max_kg)
    inputs = onboarding.known_inputs(repo, user.user_id)
    # Words of their own (a goal, what to work around) are read by the coach once they
    # have an account (no model before sign-in): those steps count as answered meanwhile
    # (onboarding.GOAL_IN_WORDS), and a goal of their own shows as all-round fitness.
    if onboarding.complete(user, inputs):
        return PreviewOut(recap=onboarding.recap(user, inputs, repo)), repo, user
    # Day to day, height and weight are optional on screen: never what holds it up.
    missing = onboarding.first_missing(onboarding.known(user, inputs) | onboarding.SOFT_STEPS)
    return PreviewOut(missing="kit" if missing == "equipment" else missing), repo, user


def setup_preview(req: PreviewIn) -> PreviewOut:
    """The recap (or what's still missing) for these answers, without the week."""
    return _preview(req)[0]


@router.post("/setup/preview", response_model=PreviewOut)
def setup_preview_route(req: PreviewIn, request: Request) -> PreviewOut:
    out, repo, user = _preview(req)
    if out.recap is not None and _may_build(client_address(request), time.monotonic()):
        try:
            out.week = _first_days(_drafted(repo, user))
        except Exception:
            # Never an error screen in setup: the recap still comes back and the plan
            # screen shows it without the days (as when the week limit is reached).
            logger.exception("Setup preview: the first week failed to build")
    return out


class StepIn(BaseModel):
    ref: str = Field(max_length=64)
    step: str = Field(max_length=16)


@router.post("/setup/step", status_code=204)
def setup_step_route(req: StepIn, request: Request) -> None:
    if _may_build(f"step {client_address(request)}", time.monotonic(), STEPS_PER_CLIENT):
        came_from.count_step(get_container().repo, req.ref, req.step)


@router.post("/setup/first-week", response_model=PreviewOut)
def setup_first_week_route(req: FirstWeekIn, request: Request) -> PreviewOut:
    """The preview with the week the model picks; without its exercises when it can't."""
    if req.agreed != CURRENT_VERSION:
        raise HTTPException(403, detail={"reason": "consent_required"})
    out, repo, user = _preview(req)
    if out.recap is None or not _may_build(client_address(request), time.monotonic()):
        return out
    try:
        draft = _drafted(repo, user)
        out.week = _first_days(draft)
        if routine_programme.chosen(user):
            out.first_week = FirstWeek(idea=out.recap.why, builds={}, workouts=[])
        elif picked := _picked(f"ai {client_address(request)}", repo, user, draft, req.note):
            out.first_week, plan = picked
            out.week = _first_days(plan)
    except Exception:
        logger.exception("Setup preview: the first week failed to build")
    return out


def _picked(client: str, repo: InMemoryRepository, user: UserModel, draft: Plan, note: str
            ) -> tuple[FirstWeek, Plan] | None:
    from app.container import get_container

    c = get_container()
    if c.settings.llm_offline or not _may_build(client, time.monotonic(), PICKED_PER_CLIENT):
        return None
    try:
        c.guest_weeks.spend(GUEST, 1, clock.today().isoformat())
    except TurnRefusedError:
        logger.warning("Setup preview: the day's first weeks are used up")
        return None
    with acting_as(GUEST):
        return first_week.pick(c.gateway, c.catalog, user, draft,
                               inputs=onboarding.known_inputs(repo, user.user_id), words=note)
