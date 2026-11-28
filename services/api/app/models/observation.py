"""Observation store domain types (DESIGN.md §6, §16 step 2).

The observation store holds normalized, append-only facts keyed for idempotency.
No observation is stored server-side without a named feature/consumer.
Observations are immutable; derived traits are versioned.

Streams:
- activities: ActivitySummary + PerformedSet (from Garmin, Strava, etc.)
- health: HealthSample (HRV, RHR, sleep, body battery)
- body: BodyMeasurement (weight, body fat, etc.)
- readiness: ReadinessEntry (user self-reports)
- manual: Manual log entries (highest trust, manual wins)
"""

from __future__ import annotations

from datetime import date as date_
from datetime import datetime
from enum import Enum

from pydantic import Field

from .common import Base


class ObservationKind(str, Enum):
    """The kind/stream of an observation."""

    activity = "activity"
    health = "health"
    body = "body"
    readiness = "readiness"
    manual = "manual"


class HealthMetric(str, Enum):
    """Health metric types for health observations."""

    hrv = "hrv"
    resting_heart_rate = "resting_heart_rate"
    sleep_hours = "sleep_hours"
    sleep_score = "sleep_score"
    body_battery = "body_battery"
    readiness = "readiness"


class BodyMetric(str, Enum):
    """Body measurement types."""

    weight_kg = "weight_kg"
    body_fat_percent = "body_fat_percent"
    muscle_mass_kg = "muscle_mass_kg"


class Observation(Base):
    """An immutable, normalized observation fact.

    Keyed for idempotency by (user_id, source, external_id) within a stream.
    When the same observation arrives twice (same provider, same external_id),
    it is deduplicated and not stored again.

    Fields:
    - user_id: The user this observation belongs to
    - kind: The stream/kind of observation (activity, health, body, etc.)
    - source: The provider source (e.g., "garmin", "garmin-personal-api", "strava")
    - external_id: The provider's unique identifier for this observation
    - timestamp: When the observation was recorded (provider timestamp)
    - day: The date of the observation (for grouping/aggregation)
    - payload: The normalized data payload (structure depends on kind)
    - created_at: When this observation was stored in our system
    """

    user_id: str
    kind: ObservationKind
    source: str
    external_id: str
    timestamp: datetime
    day: date_
    payload: dict
    created_at: datetime = Field(default_factory=datetime.now)

    @property
    def idempotency_key(self) -> tuple[str, str, str, str]:
        """Return the idempotency key for this observation: (user_id, kind, source, external_id)."""
        return (self.user_id, self.kind, self.source, self.external_id)


class SyncCursor(Base):
    """Tracks the sync frontier for a (user_id, source, stream) combination.

    Used for incremental ingestion: we only fetch data newer than the cursor.
    The cursor is advanced after successful ingestion.

    Fields:
    - user_id: The user this cursor belongs to
    - source: The provider source (e.g., "garmin")
    - stream: The stream/kind being synced (e.g., "activities", "health")
    - last_sync: The timestamp of the last successful sync
    - cursor_value: The frontier value (e.g., last fetched activity timestamp or ID)
    - backfill_complete: Whether the initial bounded backfill has been completed
    """

    user_id: str
    source: str
    stream: str
    last_sync: datetime | None = None
    cursor_value: str | None = None  # Can be a date ISO string, an ID, etc.
    backfill_complete: bool = False

    @property
    def sync_key(self) -> tuple[str, str, str]:
        """Return the sync key: (user_id, source, stream)."""
        return (self.user_id, self.source, self.stream)


class HealthSample(Base):
    """A normalized health sample observation.

    Extracted from provider data (Garmin, Whoop, etc.) and stored in the observation store.
    """

    user_id: str
    day: date_
    timestamp: datetime
    metric: HealthMetric
    value: float
    source: str
    external_id: str | None = None
    unit: str = ""

    def to_observation(self) -> Observation:
        """Convert this health sample to an Observation."""
        return Observation(
            user_id=self.user_id,
            kind=ObservationKind.health,
            source=self.source,
            external_id=self.external_id or f"{self.day}_{self.metric}_{self.timestamp.isoformat()}",
            timestamp=self.timestamp,
            day=self.day,
            payload={
                "metric": self.metric,
                "value": self.value,
                "unit": self.unit,
            },
        )


class BodyMeasurement(Base):
    """A normalized body measurement observation."""

    user_id: str
    day: date_
    timestamp: datetime
    metric: BodyMetric
    value: float
    source: str
    external_id: str | None = None
    unit: str = ""

    def to_observation(self) -> Observation:
        """Convert this body measurement to an Observation."""
        return Observation(
            user_id=self.user_id,
            kind=ObservationKind.body,
            source=self.source,
            external_id=self.external_id or f"{self.day}_{self.metric}_{self.timestamp.isoformat()}",
            timestamp=self.timestamp,
            day=self.day,
            payload={
                "metric": self.metric,
                "value": self.value,
                "unit": self.unit,
            },
        )
