"""Day-to-day readiness / health model (M3 Phase 2.7).

Stores a daily self-report covering sleep, soreness, energy, and stress —
each rated 1-5 — so the adaptation loop can factor fatigue into training
volume/intensity.
"""

from __future__ import annotations

from datetime import date as date_

from pydantic import Field

from .common import SINGLE_USER_ID, Base, new_id, utcnow


class ReadinessEntry(Base):
    """A single day's readiness self-report."""

    id: str = Field(default_factory=new_id)
    user_id: str = SINGLE_USER_ID
    day: date_
    sleep: int | None = None     # 1-5
    soreness: int | None = None  # 1-5
    energy: int | None = None    # 1-5
    stress: int | None = None    # 1-5
    note: str | None = None      # optional free-text
    created_at: str = Field(default_factory=lambda: utcnow().isoformat())
