"""Provider-neutral integration domain types (M2, Chunk 6; DESIGN D3/§9/§13).

The `IntegrationAdapter` seam exchanges THESE types, never a provider's raw JSON. Garmin
maps its API onto them today; Strava / Apple Health / Whoop / Terra map theirs onto the same
shapes later, so the core (the activities→Actuals matcher, the medium loop, the API) never
changes when a provider is added or swapped. Every field is optional where providers differ
in what they expose — a `RecoverySnapshot` from a chest-strap and from a watch carry
different subsets, and that's fine.
"""

from __future__ import annotations

from datetime import date as date_
from datetime import datetime
from enum import Enum

from pydantic import Field

from .common import Base


class ActivityKind(str, Enum):
    strength = "strength"
    cardio = "cardio"
    other = "other"


class PerformedSet(Base):
    """One performed set extracted from a provider activity, already normalised to our
    units (kg, seconds). Reps/weight are present only when the provider records them —
    Garmin strength activities sometimes do, sometimes don't."""

    exercise_name: str | None = None
    reps: int | None = None
    rpe: float | None = None  # Rating of Perceived Exertion (1-10)
    rir: int | None = None  # Reps in Reserve
    weight_kg: float | None = None
    duration_seconds: int | None = None
    rest_seconds: int | None = None  # rest recorded after this set (Garmin REST set)


class ActivitySummary(Base):
    """A completed activity, provider-neutral. The matcher pairs these with plan sessions by
    date to write `Actual`s; `exercise_sets` feeds per-exercise detail when available."""

    provider: str  # "garmin" | "strava" | …
    external_id: str  # the provider's activity id (idempotency / dedupe)
    start: datetime
    day: date_
    kind: ActivityKind = ActivityKind.other
    name: str | None = None
    sport: str | None = None  # provider sport type, e.g. Garmin typeKey "running", "cycling"
    duration_seconds: int | None = None
    calories: int | None = None
    exercise_sets: list[PerformedSet] = Field(default_factory=list)
    # The app that recorded it, when the provider collects other apps' data (a phone health
    # store: "Garmin Connect", "Apple Watch").
    origin: str | None = None
    # The device that recorded it, as the provider names it ("Forerunner 965"), when the
    # provider says. Shown next to the provider's name where the provider asks for credit.
    device: str | None = None


class RecoverySnapshot(Base):
    """A day's recovery/readiness signals, provider-neutral. Feeds the medium loop (DESIGN
    §9 pull → recovery-driven adaptation). All optional; absent = provider didn't report it."""

    provider: str
    day: date_
    hrv_ms: float | None = None
    resting_hr: int | None = None
    sleep_hours: float | None = None
    sleep_score: int | None = None
    body_battery: int | None = None
    readiness: int | None = None
