from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import Field

from .common import Base, new_id, utcnow


class FeedbackWhere(str, Enum):
    """Where the answer was given: the short ask after a workout, or Settings."""

    after_workout = "after_workout"
    settings = "settings"


class Feedback(Base):
    """What someone told us about Alpeak itself ("How do you like Alpeak so far?",
    app.coach.feedback): a rating out of 5 and/or a line of text. Kept with the account
    (Admin shows it) and deleted with it."""

    id: str = Field(default_factory=new_id)
    user_id: str
    created_at: datetime = Field(default_factory=utcnow)
    feature: str | None = None  # about one new feature (app.news.topic); None = Alpeak
    rating: int | None = Field(default=None, ge=1, le=5)
    text: str = ""
    where: FeedbackWhere = FeedbackWhere.after_workout
    locale: str | None = None
    app_version: str | None = None


class FeedbackAsks(Base):
    """When we asked one person how they like Alpeak, and how it went, so the ask stays
    rare (app.coach.feedback.should_ask)."""

    user_id: str
    shown_at: list[datetime] = Field(default_factory=list)
    features: list[str] = Field(default_factory=list)  # asked about by name, each once
    answered_at: datetime | None = None
    dismissed_at: datetime | None = None


class UseCount(Base):
    """How many times one part of the app was used on one day, by everyone together
    (app.coach.app_use). Nothing in it says who: no user, no device, no time of day."""

    day: str  # YYYY-MM-DD, UTC
    name: str
    count: int = 0


class CameFrom(Base):
    """Where one person came from when they joined (app.coach.came_from): the short
    `?ref=` code of the link or ad they followed, if any, and the app they joined in.
    Recorded once, shown to admins only as totals, deleted with the account."""

    user_id: str
    ref: str | None = None
    platform: str = "web"  # web, ios or android
    at: datetime = Field(default_factory=utcnow)
    # Came through a friend's invite and has trained enough: both months were earned then
    # (app.billing.invites).
    invite_counted_at: datetime | None = None
