from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from .common import Base, utcnow


class FreeMonth(Base):
    """One free month an invite earned (app.billing.invites)."""

    id: str  # the same for the same friend, so counting a friend twice adds nothing
    # Why: they invited a friend who trained, or were that friend.
    earned: Literal["invited", "joined"]
    earned_at: datetime = Field(default_factory=utcnow)
    # How it was given; None while it waits (for the trial to end, for the next payment...).
    given: Literal["pass", "payment", "store"] | None = None
    # When the month starts, once given.
    starts_at: datetime | None = None


class Invite(Base):
    """A person's own invite link, and the free months invites earned them. Deleted with the
    account."""

    user_id: str
    code: str  # the link's ?ref= (app.coach.came_from)
    months: list[FreeMonth] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
