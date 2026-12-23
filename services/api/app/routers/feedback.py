"""What people think of Alpeak, and which parts they use (app.coach.feedback,
app.coach.app_use).

* POST /feedback/prompt — a workout was just saved: `{"ask": true}` when now is a good
  moment to ask how they like Alpeak, or the new feature it names (recorded as asked).
* POST /feedback — their answer: stars (1-5) and/or a line of text.
* POST /feedback/dismiss — they closed the ask without answering.
* POST /app-use — one use of a part of the app only the app sees (a tab opened, a live
  workout started), added to the day's totals. Names outside `app_use.CLIENT_NAMES` are
  refused.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from app import i18n, news
from app.auth import get_user_id
from app.coach import app_use, feedback
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.models import FeedbackWhere
from app.version import app_version

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])


class AboutOut(BaseModel):
    id: str
    title: str


class PromptOut(BaseModel):
    ask: bool
    feature: AboutOut | None = None  # ask about this one instead of Alpeak


@router.post("/feedback/prompt", response_model=PromptOut)
def prompt(user_id: str = Depends(get_user_id)) -> PromptOut:
    ask, about = feedback.prompt(get_container().repo, user_id)
    return PromptOut(ask=ask, feature=AboutOut(id=news.topic(about), title=i18n._(about.title))
                     if about else None)


class FeedbackIn(BaseModel):
    rating: int | None = Field(default=None, ge=1, le=5)
    text: str = Field(default="", max_length=feedback.MAX_TEXT)
    where: FeedbackWhere = FeedbackWhere.after_workout
    feature: str | None = None  # app.news.topic; None = Alpeak

    @model_validator(mode="after")
    def _something(self) -> FeedbackIn:
        if self.rating is None and not self.text.strip():
            raise ValueError("a rating or some text")
        if self.feature is not None and self.feature not in news.topics():
            raise ValueError("unknown feature")
        return self


@router.post("/feedback", status_code=204)
def send(body: FeedbackIn, user_id: str = Depends(get_user_id)) -> None:
    feedback.answer(
        get_container().repo, user_id, rating=body.rating, text=body.text, where=body.where,
        locale=i18n.current(), app_version=app_version(), feature=body.feature,
    )


@router.post("/feedback/dismiss", status_code=204)
def dismiss(user_id: str = Depends(get_user_id)) -> None:
    feedback.dismiss(get_container().repo, user_id)


class UseIn(BaseModel):
    name: str


@router.post("/app-use", status_code=204)
def use(body: UseIn, user_id: str = Depends(get_user_id)) -> None:
    if body.name not in app_use.CLIENT_NAMES:
        raise HTTPException(status_code=422, detail="unknown name")
    app_use.count(get_container().repo, user_id, body.name)
