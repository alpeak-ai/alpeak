from __future__ import annotations

from datetime import datetime

from pydantic import Field

from .common import Base, utcnow


class WaitlistEntry(Base):
    """Someone who left their email on the landing page to hear when an invite is ready.

    Not an account: no sign-in, no data beyond the address. Keyed by the address in lower
    case, so signing up twice keeps one entry (and the first date).

    `invited_at`: an admin invited them (an email went out when email is set up). Their
    first sign-in with this address gets in past the join mode and caps, and the entry
    is dropped then: they are an account from that point.
    """

    email: str
    created_at: datetime = Field(default_factory=utcnow)
    invited_at: datetime | None = None
