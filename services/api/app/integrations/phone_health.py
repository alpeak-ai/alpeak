"""Apple Health and Health Connect: the phone's own health stores (DESIGN.md §9, §13
step 8).

Neither has a web API: the data lives on the phone, and only the store app (Capacitor) can
read it, after the athlete allows it in the system's health permission sheet. So the flow is
the reverse of Garmin's: on "Sync" the app reads the recent workouts and nights and uploads
them (`POST /integrations/{id}/upload`, `upload`), then starts the usual import job. In that
job this provider "pulls" from what the phone uploaded (the observation store), so plan
matching, the profile and the coach review treat it like any other provider.

The stores collect what other apps wrote (Garmin Connect copies every watch workout and
night there), so their copies are only read where nothing better has the same workout or
night: see `app.data.dedupe`.

Times: the app sends each workout's start with the phone's UTC offset. Like Garmin's
`startTimeLocal`, it is kept as the local wall-clock time (tagged UTC), so workouts from
both line up for the duplicate check and land on the athlete's own day.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from app import i18n
from app.data.observation import (
    ObservationQuery,
    activity_to_observations,
    recovery_to_observations,
)
from app.integrations.base import PushResult
from app.integrations.registry import Capability, ProviderStatus
from app.models import (
    ActivityKind,
    ActivitySummary,
    Observation,
    ObservationKind,
    Plan,
    RecoverySnapshot,
    Session,
)

if TYPE_CHECKING:
    from app.coach.sync_jobs import SyncJob
    from app.data.repository import Repository

logger = logging.getLogger("ai-gym-coach.phone_health")

Platform = Literal["ios", "android"]

# Workout types (the plugin's names for HealthKit / Health Connect activity types) that
# are strength work: matched into the plan like a Garmin strength activity.
STRENGTH_SPORTS = frozenset({
    "traditionalStrengthTraining", "functionalStrengthTraining", "strengthTraining",
    "weightlifting", "coreTraining", "calisthenics", "backExtension", "barbellShoulderPress",
    "benchPress", "deadlift", "latPullDown", "lunge", "dumbbellCurlLeftArm",
    "dumbbellCurlRightArm", "dumbbellFrontRaise", "dumbbellLateralRaise",
    "dumbbellTricepsExtensionLeftArm", "dumbbellTricepsExtensionRightArm",
    "dumbbellTricepsExtensionTwoArm", "plank", "crunch", "benchSitUp",
})
NOT_TRAINING = frozenset({"other", "transition", "cooldown", "preparationAndRecovery",
                          "mindAndBody", "guidedBreathing", "meditation"})

# How much history one upload may carry (the first sync reads ~90 days).
MAX_WORKOUTS = 1000
MAX_DAYS = 400


class HealthWorkoutIn(BaseModel):
    id: str = Field(min_length=1, max_length=200)  # the store's own id for the record
    start: datetime  # with the phone's UTC offset
    end: datetime | None = None
    sport: str = Field(default="other", max_length=60)  # the plugin's workout type
    calories: int | None = Field(default=None, ge=0, le=20000)
    origin: str | None = Field(default=None, max_length=200)  # the app that recorded it


class HealthDayIn(BaseModel):
    """One day's recovery: the night that ended that morning, and that day's readings."""

    day: date
    sleep_hours: float | None = Field(default=None, ge=0, le=24)
    hrv_ms: float | None = Field(default=None, gt=0, le=500)
    resting_hr: int | None = Field(default=None, ge=20, le=200)


class HealthUploadIn(BaseModel):
    workouts: list[HealthWorkoutIn] = Field(default_factory=list, max_length=MAX_WORKOUTS)
    days: list[HealthDayIn] = Field(default_factory=list, max_length=MAX_DAYS)


@dataclass
class UploadResult:
    workouts: int  # new workouts stored
    days: int  # days that brought something new


def _wall_clock(dt: datetime) -> datetime:
    """The local time the phone gave (its offset kept as the wall clock), tagged UTC like
    Garmin's local start times."""
    return dt.replace(tzinfo=None).replace(tzinfo=UTC)


def sport_name(sport: str) -> str:
    """"traditionalStrengthTraining" -> "Traditional strength training"."""
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", sport).lower().strip()
    return words[:1].upper() + words[1:] if words else "Workout"


def kind_of(sport: str) -> ActivityKind:
    if sport in STRENGTH_SPORTS:
        return ActivityKind.strength
    return ActivityKind.other if sport in NOT_TRAINING else ActivityKind.cardio


class PhoneHealthProvider:
    """A phone health store as a provider: connected once the athlete allowed it in the
    app; its data arrives by upload, never by a server-side pull."""

    capabilities: tuple[Capability, ...] = ("workouts", "recovery")

    def __init__(
        self, name: str, display_name: str, platform: Platform, *,
        hrv_method: str, repo: Callable[[], Repository],
    ) -> None:
        self.name = name
        self.display_name = display_name
        self.platform = platform
        # How the store measures HRV (Apple Health: SDNN; Health Connect: RMSSD). Kept on
        # each reading: values from different methods are never compared.
        self.hrv_method = hrv_method
        self._repo = repo

    # ------------------------------------------------------------------ connection
    def _cursor(self, user_id: str, stream: str) -> str | None:
        c = self._repo().get_sync_cursor(user_id, self.name, stream)
        return c.cursor_value if c else None

    def _set_cursor(self, user_id: str, stream: str, value: str) -> None:
        self._repo().advance_sync_cursor(user_id, self.name, stream, value)

    def is_connected(self, user_id: str) -> bool:
        return self._cursor(user_id, "connection") == "on"

    def can_send_workouts(self, user_id: str) -> bool:
        return False

    def available_to(self, user_id: str) -> bool:
        """Switched on for this person (Admin, feature "phone_health"): off, the store isn't
        listed and the app's uploads are refused."""
        from app import features

        return features.is_on("phone_health", user_id, self._repo())

    def connect(self, user_id: str) -> None:
        self._set_cursor(user_id, "connection", "on")

    def disconnect(self, user_id: str) -> None:
        """Stop reading it. What it brought in stays (DESIGN.md §6); the phone's own
        permission is the athlete's to revoke in the system settings."""
        self._set_cursor(user_id, "connection", "off")

    def status(self, user_id: str) -> ProviderStatus:
        connected = self.is_connected(user_id)
        last = self.last_sync_status(user_id) if connected else None
        failed = bool(last and last.get("ok") is False)
        if not connected:
            state, summary = "not_connected", i18n._("Not connected")
        elif failed:
            state, summary = "needs_attention", i18n._("Last sync failed")
        else:
            state, summary = "connected", i18n._("Connected")
        return ProviderStatus(
            id=self.name, name=self.display_name, capabilities=list(self.capabilities),
            state=state, connect_method="phone_app", summary=summary,
            last_sync_at=(last or {}).get("ts"), last_sync_ok=(last or {}).get("ok"),
            last_sync_detail=str((last or {}).get("detail") or ""),
            can_disconnect=connected, platform=self.platform,
        )

    def explain_error(self, exc: Exception) -> str:
        return str(exc) or type(exc).__name__

    # ------------------------------------------------------------------ the upload
    def to_activity(self, w: HealthWorkoutIn) -> ActivitySummary:
        start = _wall_clock(w.start)
        duration = None
        if w.end is not None and w.end > w.start:
            duration = int((w.end - w.start).total_seconds())
        return ActivitySummary(
            provider=self.name, external_id=w.id, start=start, day=start.date(),
            kind=kind_of(w.sport), name=sport_name(w.sport), sport=w.sport,
            duration_seconds=duration, calories=w.calories, origin=w.origin,
        )

    def to_snapshot(self, d: HealthDayIn) -> RecoverySnapshot:
        return RecoverySnapshot(
            provider=self.name, day=d.day, sleep_hours=d.sleep_hours, hrv_ms=d.hrv_ms,
            resting_hr=d.resting_hr,
        )

    def upload(self, user_id: str, body: HealthUploadIn) -> UploadResult:
        """Store what the phone read. Idempotent: the store's ids key the workouts, the
        day keys the readings, so re-sending a window adds nothing twice."""
        repo = self._repo()
        self.connect(user_id)  # an upload means the athlete allowed it on the phone
        new_workouts = 0
        for w in body.workouts:
            obs = activity_to_observations(self.to_activity(w), user_id)
            if repo.add_observations(obs):
                new_workouts += 1
        new_days = 0
        for d in body.days:
            obs = recovery_to_observations(self.to_snapshot(d), user_id)
            for o in obs:
                if o.payload.get("metric") == "hrv":
                    o.payload["method"] = self.hrv_method
            if repo.add_observations(obs):
                new_days += 1
        self.record_last_sync(user_id, ok=True, detail=_upload_detail(len(body.workouts), len(body.days)),
                              force=True)
        return UploadResult(workouts=new_workouts, days=new_days)

    # ------------------------------------------------------------------ the import job
    def _since_last_import(self, user_id: str) -> datetime | None:
        raw = self._cursor(user_id, "imported")
        try:
            return datetime.fromisoformat(raw) if raw else None
        except ValueError:
            return None

    def _stored(self, user_id: str, start: date, end: date, kind: ObservationKind) -> list[Observation]:
        return self._repo().query_observations(ObservationQuery(
            user_id=user_id, start_day=start, end_day=end, kind=kind, source=self.name,
        ))

    def pull_activities(self, start: date, end: date) -> list[ActivitySummary]:
        """The workouts the phone uploaded in [start, end] (the job runs as the user)."""
        from app.tenancy import current_user_id

        out: list[ActivitySummary] = []
        for o in self._stored(current_user_id(), start, end, ObservationKind.activity):
            p = o.payload
            if p.get("type") == "set":
                continue
            out.append(ActivitySummary(
                provider=self.name, external_id=o.external_id, start=o.timestamp, day=o.day,
                kind=ActivityKind(str(getattr(p.get("kind"), "value", p.get("kind")) or "other")),
                name=p.get("name"), sport=p.get("sport"),
                duration_seconds=p.get("duration_seconds"), calories=p.get("calories"),
                origin=p.get("origin"),
            ))
        return out

    def pull_recovery(self, day: date) -> RecoverySnapshot:
        from app.tenancy import current_user_id

        snap = RecoverySnapshot(provider=self.name, day=day)
        for o in self._stored(current_user_id(), day, day, ObservationKind.health):
            metric, value = o.payload.get("metric"), o.payload.get("value")
            if metric == "hrv":
                snap.hrv_ms = value
            elif metric == "resting_heart_rate":
                snap.resting_hr = value
            elif metric == "sleep_hours":
                snap.sleep_hours = value
        return snap

    def _new(self, user_id: str, start: date, end: date, kind: ObservationKind) -> list[Observation]:
        since = self._since_last_import(user_id)
        return [o for o in self._stored(user_id, start, end, kind)
                if since is None or o.created_at > since]

    def store_activities(self, user_id: str, activities: list[ActivitySummary]) -> list[Observation]:
        """Already stored by the upload: the workouts that arrived since the last import
        are this job's new data (for the coach's review)."""
        if not activities:
            return []
        days = [a.day for a in activities]
        return self._new(user_id, min(days), max(days), ObservationKind.activity)

    def pull_and_store_recovery(
        self, user_id: str, start: date, end: date, *, progress: SyncJob | None = None
    ) -> list[Observation]:
        return self._new(user_id, start, end, ObservationKind.health)

    def advance_cursors(self, user_id: str, end: date, *, backfill: bool = False) -> None:
        self._set_cursor(user_id, "imported", datetime.now().isoformat())

    def pull_and_store_observations(
        self, user_id: str, start: date, end: date, *, backfill: bool = False,
        progress: SyncJob | None = None,
    ) -> list[Observation]:
        new = (self._new(user_id, start, end, ObservationKind.activity)
               + self._new(user_id, start, end, ObservationKind.health))
        self.advance_cursors(user_id, end)
        return new

    def is_backfill_complete(self, user_id: str) -> bool:
        return True  # the phone sends its history itself

    def sync_with_backfill(
        self, user_id: str, *, days: int = 365, progress: SyncJob | None = None
    ) -> list[Observation]:
        end = date.today()
        return self.pull_and_store_observations(user_id, end - timedelta(days=days), end)

    def record_last_sync(self, user_id: str, *, ok: bool, detail: str, force: bool = False) -> None:
        """The last sync is the phone's last upload: a server-side job that only re-read
        what was uploaded doesn't count as one, unless it failed."""
        if ok and not force:
            return
        self._set_cursor(user_id, "last_sync", json.dumps({
            "ts": datetime.now(UTC).isoformat(), "ok": bool(ok), "detail": detail[:500],
        }))

    def last_sync_status(self, user_id: str) -> dict | None:
        raw = self._cursor(user_id, "last_sync")
        if not raw:
            return None
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return {"ts": None, "ok": None, "detail": raw}

    # ------------------------------------------------------------------ sending (never)
    def push_plan(
        self, plan: Plan, *, dry_run: bool = False,
        progress: Callable[[int, int], None] | None = None,
    ) -> list[PushResult]:
        return []

    def push_session(
        self, session: Session, *, dry_run: bool = False, plan_id: str = "", user_id: str = "",
    ) -> PushResult:
        return PushResult(session.id, session.date, status="error",
                          detail=f"{self.display_name} can't receive workouts")

    def pushed_plan_ids(self, user_id: str) -> list[str]:
        return []


def _upload_detail(workouts: int, days: int) -> str:
    w = "1 workout" if workouts == 1 else f"{workouts} workouts"
    d = "1 day" if days == 1 else f"{days} days"
    return f"{w} and {d} of sleep and recovery read from the phone"


def phone_health_providers(repo: Callable[[], Repository]) -> list[PhoneHealthProvider]:
    return [
        PhoneHealthProvider("apple_health", "Apple Health", "ios", hrv_method="sdnn", repo=repo),
        PhoneHealthProvider("health_connect", "Health Connect", "android", hrv_method="rmssd",
                            repo=repo),
    ]
