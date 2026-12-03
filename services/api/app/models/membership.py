from __future__ import annotations

from datetime import date, datetime
from enum import Enum

from pydantic import Field

from .common import Base, utcnow


class Tier(str, Enum):
    """What a person's coaching includes (DESIGN.md, cost control).

    included: the full coach at no charge, outside the monthly allowance and the members'
      ceiling (`LLM_MONTHLY_BUDGET_USD` still applies), never paused for being away and
      free of the per-person rate limits. An admin gives it in Admin; an admin's own
      membership starts on it. trial: every new account, the full coach for the first
      weeks. coach: the full coach, inside the monthly allowance. free: plan, logging and
      sync, no coach model calls.
    owner: the name `included` had before plans replaced the server owner. Never stored;
      read as `included` if it ever is.
    """

    included = "included"
    owner = "owner"
    trial = "trial"
    coach = "coach"
    free = "free"


class Membership(Base):
    """A user's tier. Stored per user; set by billing or by an admin."""

    user_id: str
    tier: Tier = Tier.trial
    trial_ends_at: datetime | None = None
    updated_at: datetime = Field(default_factory=utcnow)


class LastUse(Base):
    """When the person last used the app themselves: opened it, logged, chatted
    (app.coach.use_clock). Background work (syncs, uploads the phone makes on its own, the
    coach's own jobs) never moves it. Fair pricing reads it: a month without use pauses
    syncing, and later a paid plan."""

    user_id: str
    at: datetime = Field(default_factory=utcnow)
    # The three-month goodbye (app.coach.goodbye): when the reminder that the account will
    # be deleted was sent, and when the person tapped "keep my data" (the goodbye clock
    # then counts from there). A visit writes a fresh clock, which clears both.
    goodbye_sent_at: datetime | None = None
    kept_at: datetime | None = None


class AllowanceConfig(Base):
    """The allowance numbers, as an admin set them (admin API); unset = env defaults."""

    trial_usd: float = Field(ge=0)
    coach_usd: float = Field(ge=0)
    members_ceiling_usd: float = Field(ge=0)  # 0 = no ceiling
    background_share: float = Field(gt=0, le=1)
    trial_days: int = Field(ge=0, le=365)
    updated_at: datetime = Field(default_factory=utcnow)


class JoinMode(str, Enum):
    """Who becomes a member on their first sign-in (an admin's switch, Admin)."""

    invite_only = "invite_only"  # everyone waits until an admin lets them in
    anyone = "anyone"  # straight in, up to `daily_new_members` a day; the rest wait


class JoinConfig(Base):
    """The join settings (admin API); unset = invite only, 5 new members a day, 100 in all.

    `max_members` caps everyone let in so far, together (0 = no limit): in "anyone" mode a
    surge past it waits instead of starting trials. People an admin lets in or invites by
    hand get in past both numbers (the admin chose them).
    """

    mode: JoinMode = JoinMode.invite_only
    daily_new_members: int = Field(default=5, ge=0, le=1000)
    max_members: int = Field(default=100, ge=0, le=100_000)
    updated_at: datetime = Field(default_factory=utcnow)


class SchedulerState(Base):
    """When the background scheduler last did each daily job (app.scheduler). Stored, so
    a restart or a deploy doesn't redo the day's work, and the copy that takes over
    during a rolling deploy picks up where the old one stopped."""

    last_pull_day: date | None = None
    last_synthesis_check_day: date | None = None
    last_check_in_day: date | None = None
    updated_at: datetime = Field(default_factory=utcnow)


class Consent(Base):
    """A person's OK to process their training and health data (GDPR art. 9(2)(a)): which
    version of the privacy notice they agreed to, and when."""

    user_id: str
    version: str
    accepted_at: datetime = Field(default_factory=utcnow)
