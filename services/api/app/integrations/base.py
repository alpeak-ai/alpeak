"""Integration adapter seam. Garmin implements it now; Strava / Apple Health / Whoop /
Terra slot in later as additional implementations (DESIGN.md §9, §13)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from app.models import ActivitySummary, Observation, Plan, RecoverySnapshot


@dataclass
class PushResult:
    session_id: str
    session_date: date
    workout_id: int | None = None
    status: str = "pending"  # uploaded | scheduled | dry_run | error
    detail: str = ""
    payload: dict | None = None
    # False when the provider already held this exact workout on this date, so nothing
    # was sent: a re-sync only re-sends what changed.
    changed: bool = True


@dataclass
class PullResult:
    activities: list[ActivitySummary] = field(default_factory=list)
    recovery: list[RecoverySnapshot] = field(default_factory=list)


class IntegrationAdapter(Protocol):
    name: str

    def push_plan(self, plan: Plan, *, dry_run: bool = False) -> list[PushResult]: ...
    # Pull returns provider-NEUTRAL domain types (DESIGN D3/§9/§13), never raw provider
    # JSON — so the core and every other provider implementation are decoupled from Garmin.
    def pull_activities(self, start: date, end: date) -> list[ActivitySummary]: ...
    def pull_recovery(self, day: date) -> RecoverySnapshot: ...

    # Observation store integration (DESIGN.md \u00a76, \u00a716 step 2)
    # Adapters can convert provider data to observations and store them directly.
    def pull_and_store_observations(
        self, user_id: str, start: date, end: date, *, backfill: bool = False
    ) -> list[Observation]: ...
    def is_backfill_complete(self, user_id: str) -> bool: ...
    def sync_with_backfill(self, user_id: str, *, days: int = 365) -> list[Observation]: ...
    def store_observation(self, observation: Observation) -> Observation | None: ...
    def get_sync_cursor(self, user_id: str, stream: str) -> str | None: ...
    def set_sync_cursor(self, user_id: str, stream: str, cursor_value: str) -> None: ...
