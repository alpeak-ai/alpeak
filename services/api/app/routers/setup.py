"""Setup before signing in.

Someone new answers the setup questions and sees the programme they'd get before making
an account; signing in is the last step, to save it (the app keeps the answers on the
device until then and sends them as a normal `form` tap afterwards).

* GET /setup/questions — public: the setup questions, as a new account gets them.
* POST /setup/preview — public: what those answers would build (the recap card's
  programme line and why), worked out in memory.

Neither stores anything, calls a model or reads any account: the answers are applied to
a throwaway user in a throwaway in-memory store, the same code the signed-in `form` tap
runs (app/coach/onboarding.py), so the preview says what the real build will.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field, field_validator

from app.coach import onboarding
from app.coach.onboarding import Question, Recap
from app.data.repository import InMemoryRepository
from app.models import UserModel
from app.models.profile import PlanningInputs

router = APIRouter()

_GUEST = "setup-preview"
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


class PreviewOut(BaseModel):
    # None until every question the programme needs is answered.
    recap: Recap | None = None
    # Then: the first question still to answer (the setup flow reopens its screen).
    missing: str | None = None


def _guest() -> UserModel:
    return UserModel(user_id=_GUEST)


@router.get("/setup/questions", response_model=QuestionsOut)
def setup_questions() -> QuestionsOut:
    return QuestionsOut(form=onboarding.form(_guest(), PlanningInputs()))


@router.post("/setup/preview", response_model=PreviewOut)
def setup_preview(req: PreviewIn) -> PreviewOut:
    repo = InMemoryRepository()
    user = _guest()
    onboarding.apply_form(repo, user, req.answers, req.dumbbell_max_kg)
    inputs = onboarding.known_inputs(repo, user.user_id)
    # Words of their own (a goal, what to work around) are read by the coach once they
    # have an account (no model before sign-in): those steps count as answered meanwhile
    # (onboarding.GOAL_IN_WORDS), and a goal of their own shows as all-round fitness.
    if onboarding.complete(user, inputs):
        return PreviewOut(recap=onboarding.recap(user, inputs, repo))
    # Day to day, height and weight are optional on screen: never what holds it up.
    missing = onboarding.first_missing(onboarding.known(user, inputs) | onboarding.SOFT_STEPS)
    return PreviewOut(missing="kit" if missing == "equipment" else missing)
