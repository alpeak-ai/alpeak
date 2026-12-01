from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import Field

from .common import Base, new_id, utcnow


class Access(str, Enum):
    """Whether a sign-in may use the app (docs/invites-plan.md).

    active: a member. waiting: signed in, but not let in yet (the join mode, or the day's
      cap on new members): the app shows "you're on the list", stores nothing else and
      makes no model calls. Accounts from before this field are active.
    """

    active = "active"
    waiting = "waiting"


class Account(Base):
    """A sign-in identity mapped to our own user (DESIGN.md §14 tenancy path).

    The identity provider's subject (`iss` + `sub`) never becomes a key in our data: rows
    are keyed by `user_id`, so switching providers later is a migration of this one table.
    """

    subject: str  # "<issuer>|<sub>"
    user_id: str
    created_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)
    # From the provider's profile (claims or userinfo), so admins can tell members apart
    # in the admin view. Never sent to the model.
    email: str | None = None
    display_name: str | None = None
    # Set when the person deleted their account (their data is gone; signing in again
    # starts an empty account under the same user).
    deleted_at: datetime | None = None
    # After a delete: whether the sign-in at the provider is gone too (retried daily until
    # it is), and a fingerprint of the email (sha256, never the email itself) so a new
    # sign-in with the same email continues this user instead of starting a new trial.
    identity_deleted: bool = False
    email_fingerprint: str | None = None
    # Set by an admin: this person can't use the app until unblocked, whatever
    # their sign-in says.
    blocked_at: datetime | None = None
    # The day this person said they are under 18 (app/coach/red_flags.py). Kept here as
    # well as on their data, so deleting the account and signing in again doesn't lift
    # the adults-only hold; only an admin lifts it.
    adults_only_since: str | None = None
    access: Access = Access.active
    # When the person was let in (their trial starts then). None: waiting, or an account
    # from before the join gate.
    activated_at: datetime | None = None


class Role(str, Enum):
    """What a user may do beyond their own coaching (app.roles).

    member: everyone. admin: also runs the server: Admin, the knowledge review, the
      debug and set-up views, preview test members, and errors in full.
    """

    member = "member"
    admin = "admin"


class UserRole(Base):
    """A user's role. One row per user, in its own table rather than on `Account`: a user
    can have several sign-ins, a server without sign-in has no accounts at all, and an
    older release re-saving an account can't drop a field it doesn't know. No row = member.
    """

    user_id: str
    role: Role = Role.member
    # This person uses the server's own Garmin login (GARMIN_* settings, one tokenstore,
    # when GARMIN_UNOFFICIAL_ENABLED is on). One person at most: it is one Garmin
    # account. An admin picks them in Admin (app.roles.set_server_garmin).
    server_garmin: bool = False
    updated_at: datetime = Field(default_factory=utcnow)


class AdminAction(Base):
    """One change an admin made in Admin: who, what, to whom, when.
    `target` is a user id or a count, never an email address or a name."""

    id: str = Field(default_factory=new_id)
    at: datetime = Field(default_factory=utcnow)
    actor: str
    action: str
    target: str = ""
    detail: str = ""
