from __future__ import annotations

from datetime import datetime

from pydantic import Field

from .common import Base


class Problem(Base):
    at: datetime
    # The error log line's first line, cleaned like every log line (app.observability):
    # what went wrong in the app, never what the member wrote.
    what: str
    # Search the logs and the error tracker with it.
    request_id: str | None = None


class Problems(Base):
    """Errors that happened in one account's requests or background work, newest last
    (app.problems). Admin shows them on the member, beside their emails; deleted with
    the account."""

    user_id: str
    items: list[Problem] = Field(default_factory=list)
