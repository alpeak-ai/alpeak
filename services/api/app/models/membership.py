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
    coach's own jobs) never moves it. A month without use pauses background syncing."""

    user_id: str
    at: datetime = Field(default_factory=utcnow)


class AppClient(Base):
    """Which app a person last used on one kind of device (app.app_clients): the website,
    or the phone app with its store version and the screens it runs. Admin > Versions
    counts them, so the admin sees which versions people really run."""

    user_id: str
    platform: str  # "web", "ios" or "android"
    app_version: str | None = None  # the store app's own version (phone app only)
    bundle_version: str  # the screens it runs (a live update can be newer than the store app)
    shell: str | None = None  # the phone app's native parts (scripts/native-inputs.mjs)
    watch_version: str | None = None  # the watch app that follows it ("1": from before it said)
    seen_at: datetime = Field(default_factory=utcnow)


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
    # Gifts (app/billing/gifts.py) on sale: off until an admin turns them on.
    gifts: bool = False
    # A short personal note at the end of the joining emails, per language ("en", "fr", "de", "it"),
    # and the name it is signed with. Empty = no note. Set on the Admin page, so a
    # self-hosted server never sends someone else's words.
    welcome_note: dict[str, str] = Field(default_factory=dict)
    welcome_note_by: str = Field(default="", max_length=80)
    updated_at: datetime = Field(default_factory=utcnow)


class FeatureSwitches(Base):
    """What admins set for each feature switch (app.features): for everyone, and for single
    members. A feature missing here follows the server's default (code, or FEATURE_<ID>).

    `everyone`: feature id -> "on" | "off" | "admins".
    `members`: feature id -> {user_id: True (on) | False (off)}.
    """

    everyone: dict[str, str] = Field(default_factory=dict)
    members: dict[str, dict[str, bool]] = Field(default_factory=dict)
    updated_at: datetime = Field(default_factory=utcnow)


class ThrowawayAccount(Base):
    """A test account an admin made in Admin (app.coach.throwaway): this address signs in
    with its fixed code, gets no email, and starts on Included."""

    email: str
    code: str  # the 6-digit code, encrypted (app.own_login._fernet)
    label: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class ThrowawayAccounts(Base):
    accounts: list[ThrowawayAccount] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=utcnow)


class NewsSent(Base):
    """One announcement an admin sent (app.news)."""

    at: datetime = Field(default_factory=utcnow)
    push: bool = False  # also as a phone notification
    withdrawn_at: datetime | None = None  # taken back: no longer shown


class NewsState(Base):
    """The announcements of new features sent so far (app.news): id -> when and how."""

    sent: dict[str, NewsSent] = Field(default_factory=dict)
    updated_at: datetime = Field(default_factory=utcnow)


class SchedulerState(Base):
    """When the background scheduler last did each daily job (app.scheduler). Stored, so
    a restart or a deploy doesn't redo the day's work, and the copy that takes over
    during a rolling deploy picks up where the old one stopped."""

    last_pull_day: date | None = None
    last_synthesis_check_day: date | None = None
    last_check_in_day: date | None = None
    last_evening_day: date | None = None
    updated_at: datetime = Field(default_factory=utcnow)


class Consent(Base):
    """A person's OK to process their training and health data (GDPR art. 9(2)(a)): which
    version of the privacy notice they agreed to, and when."""

    user_id: str
    version: str
    accepted_at: datetime = Field(default_factory=utcnow)
