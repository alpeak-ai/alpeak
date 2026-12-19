"""Observation store implementation (DESIGN.md §6).

The observation store holds normalized, append-only facts. It provides:
- Append-only storage of observations
- Idempotent writes (deduplication by idempotency key)
- Query by user, date range, kind, source
- Sync cursor management for incremental ingestion
- Bounded backfill support for onboarding

Observations are immutable once stored. The store never drops unmatched activities.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

from app import clock
from app.models import (
    ActivitySummary,
    Actual,
    Observation,
    ObservationKind,
    Prescription,
    RecoverySnapshot,
    Session,
    SyncCursor,
    utcnow,
)
from app.models.observation import HealthMetric

# Bounded backfill window: ~12 months for onboarding
_BACKFILL_WINDOW_DAYS = 365


@dataclass
class ObservationQuery:
    """Query parameters for fetching observations."""

    user_id: str
    start_day: date | None = None
    end_day: date | None = None
    kind: ObservationKind | None = None
    source: str | None = None
    limit: int | None = None


@dataclass
class SyncResult:
    """Result of a sync operation."""

    observations_added: int = 0
    observations_skipped: int = 0  # duplicates
    cursors_advanced: int = 0
    unmatched_activities_stored: int = 0
    backfill_complete: bool = False
    last_sync: datetime | None = None


class ObservationStore(Protocol):
    """Protocol for the observation store seam."""

    def add_observation(self, observation: Observation) -> Observation | None: ...
    def add_observations(self, observations: list[Observation]) -> list[Observation]: ...
    def get_observation(
        self, user_id: str, kind: ObservationKind, source: str, external_id: str
    ) -> Observation | None: ...
    def query_observations(self, query: ObservationQuery) -> list[Observation]: ...
    def get_sync_cursor(self, user_id: str, source: str, stream: str) -> SyncCursor | None: ...
    def set_sync_cursor(self, cursor: SyncCursor) -> SyncCursor: ...
    def advance_sync_cursor(
        self, user_id: str, source: str, stream: str, cursor_value: str, backfill_complete: bool = False
    ) -> SyncCursor: ...
    def get_backfill_start(self, user_id: str, source: str, stream: str) -> date | None: ...


class InMemoryObservationStore:
    """In-memory implementation of ObservationStore.

    Used for testing and development. Stores all data in memory.
    """

    def __init__(self) -> None:
        self._observations: dict[tuple[str, str, str, str], Observation] = {}
        self._cursors: dict[tuple[str, str, str], SyncCursor] = {}

    def add_observation(self, observation: Observation) -> Observation | None:
        """Add an observation if not already present (idempotent).

        Returns the observation if added, None if it was a duplicate.
        """
        key = observation.idempotency_key
        if key in self._observations:
            return None
        self._observations[key] = observation
        return observation

    def add_observations(self, observations: list[Observation]) -> list[Observation]:
        """Add multiple observations. Returns the list of observations that were actually added."""
        added = []
        for obs in observations:
            result = self.add_observation(obs)
            if result is not None:
                added.append(result)
        return added

    def get_observation(
        self, user_id: str, kind: ObservationKind, source: str, external_id: str
    ) -> Observation | None:
        """Get an observation by its idempotency key."""
        key = (user_id, kind, source, external_id)
        return self._observations.get(key)

    def query_observations(self, query: ObservationQuery) -> list[Observation]:
        """Query observations matching the criteria."""
        results = []
        for obs in self._observations.values():
            if obs.user_id != query.user_id:
                continue
            if query.kind is not None and obs.kind != query.kind:
                continue
            if query.source is not None and obs.source != query.source:
                continue
            if query.start_day is not None and obs.day < query.start_day:
                continue
            if query.end_day is not None and obs.day > query.end_day:
                continue
            results.append(obs)

        # Sort by timestamp descending
        results.sort(key=lambda o: o.timestamp, reverse=True)
        if query.limit is not None:
            results = results[: query.limit]
        return results

    def get_sync_cursor(self, user_id: str, source: str, stream: str) -> SyncCursor | None:
        """Get the sync cursor for a (user_id, source, stream) combination."""
        key = (user_id, source, stream)
        return self._cursors.get(key)

    def set_sync_cursor(self, cursor: SyncCursor) -> SyncCursor:
        """Set/update a sync cursor."""
        self._cursors[cursor.sync_key] = cursor
        return cursor

    def advance_sync_cursor(
        self, user_id: str, source: str, stream: str, cursor_value: str, backfill_complete: bool = False
    ) -> SyncCursor:
        """Advance a sync cursor to a new value."""
        key = (user_id, source, stream)
        now = clock.now()
        if key in self._cursors:
            cursor = self._cursors[key]
            cursor.cursor_value = cursor_value
            cursor.last_sync = now
            cursor.backfill_complete = backfill_complete
        else:
            cursor = SyncCursor(
                user_id=user_id,
                source=source,
                stream=stream,
                last_sync=now,
                cursor_value=cursor_value,
                backfill_complete=backfill_complete,
            )
        self._cursors[key] = cursor
        return cursor

    def get_backfill_start(self, user_id: str, source: str, stream: str) -> date | None:
        """Get the start date for bounded backfill.

        If backfill is already complete, returns None.
        Otherwise, returns the start date based on the cursor or a default window.
        """
        cursor = self.get_sync_cursor(user_id, source, stream)
        if cursor and cursor.backfill_complete:
            return None
        # Start from cursor if it exists, otherwise from 12 months ago
        if cursor and cursor.cursor_value:
            try:
                cursor_date = datetime.fromisoformat(cursor.cursor_value).date()
                return cursor_date - timedelta(days=_BACKFILL_WINDOW_DAYS)
            except (ValueError, TypeError):
                pass
        return clock.today() - timedelta(days=_BACKFILL_WINDOW_DAYS)


def make_observation_store(settings) -> ObservationStore:
    """Factory function to create an observation store based on DATABASE_URL."""
    url = (settings.database_url or "").strip()
    if not url or url.startswith("memory:"):
        return InMemoryObservationStore()
    if url.startswith("sqlite"):
        from app.data.observation_sql import SqliteObservationStore

        if url.startswith("sqlite:////"):
            path = "/" + url[len("sqlite:////") :]
        elif url.startswith("sqlite:///"):
            path = url[len("sqlite:///") :]
        elif "://" in url:
            path = url.split("://", 1)[1]
        else:
            path = url
        return SqliteObservationStore(path or "./data/observations.db")
    if url.startswith("postgres"):
        from app.data.observation_sql import PostgresObservationStore

        return PostgresObservationStore(url)
    raise ValueError(f"Unsupported database_url for observation store: {url!r}")


# ------------------------------------------------------------------ helpers

def activity_to_observations(
    activity: ActivitySummary, user_id: str
) -> list[Observation]:
    """Convert an ActivitySummary to observation(s).

    Creates one observation for the activity itself, and additional observations
    for each performed set if present.
    """
    observations = []

    # Main activity observation
    act_obs = Observation(
        user_id=user_id,
        kind=ObservationKind.activity,
        source=activity.provider,
        external_id=activity.external_id,
        timestamp=activity.start,
        day=activity.day,
        payload={
            "name": activity.name,
            "kind": activity.kind,
            "sport": activity.sport,
            "duration_seconds": activity.duration_seconds,
            "calories": activity.calories,
            "set_count": len(activity.exercise_sets),
            **({"origin": activity.origin} if activity.origin else {}),
            **({"device": activity.device} if activity.device else {}),
        },
    )
    observations.append(act_obs)

    # Per-set observations (if any)
    for i, pset in enumerate(activity.exercise_sets):
        set_obs = Observation(
            user_id=user_id,
            kind=ObservationKind.activity,
            source=activity.provider,
            external_id=f"{activity.external_id}_set_{i}",
            timestamp=activity.start,
            day=activity.day,
            payload={
                "type": "set",
                "exercise_name": pset.exercise_name,
                "reps": pset.reps,
                "weight_kg": pset.weight_kg,
                "duration_seconds": pset.duration_seconds,
                "rest_seconds": pset.rest_seconds,
                "rpe": pset.rpe,
                "rir": pset.rir,
                "parent_external_id": activity.external_id,
            },
        )
        observations.append(set_obs)

    return observations


def _norm_name(name: str) -> str:
    return " ".join(name.lower().replace("_", " ").replace("-", " ").split())


def same_exercise(name: str | None, names: list[str]) -> bool:
    """A recorded set name ("chest_supported_dumbbell_row", "Chest-Supported Dumbbell Row")
    is one of `names`: equal once normalized, or one contains the other (Garmin names are
    terse, ours descriptive), as the pull matcher pairs them."""
    if not name:
        return False
    n = _norm_name(name)
    return any(m and (m == n or m in n or n in m) for m in (_norm_name(x) for x in names))


def slot_names(presc: Prescription) -> list[str]:
    """The names a provider may have recorded this slot's sets under: the planned
    exercise (what the watch was sent) and what the slot names now, with their Garmin
    enums."""
    from app.data.exercise_db import get_catalog

    catalog = get_catalog()
    names: list[str] = []
    for ex_id, shown in ((presc.planned_exercise_id, presc.planned_display_name),
                         (presc.exercise_id, presc.display_name)):
        if shown:
            names.append(shown)
        ex = catalog.get(ex_id) if ex_id else None
        if ex is not None and ex.garmin_exercise_name:
            names.append(ex.garmin_exercise_name)
    return list(dict.fromkeys(names))


def supersedes_for(session: Session, presc: Prescription, day: date) -> dict:
    """What a manual record of `presc` replaces: the provider sets recorded that day that
    the pull matcher would pair with this slot. The session's slots go along in order, so
    a terse watch name ("ROW") goes to the first slot it fits, as `pull_sync` pairs it, and
    not to every row of the session."""
    slots = [slot_names(p) for p in session.prescriptions]
    index = next((i for i, p in enumerate(session.prescriptions) if p.id == presc.id), None)
    if index is None:
        slots, index = [*slots, slot_names(presc)], len(slots)
    return {"day": day.isoformat(), "slots": slots, "slot": index}


def _first_slot(name: str | None, slots: list[list[str]]) -> int | None:
    n = _norm_name(name or "")
    if not n:
        return None
    for i, names in enumerate(slots):  # an exact name first (the Garmin enum pass) ...
        if any(_norm_name(x) == n for x in names):
            return i
    for i, names in enumerate(slots):  # ... then containment, as pull_sync matches
        if same_exercise(name, names):
            return i
    return None


def superseded_set_ids(observations: list[Observation]) -> set[str]:
    """Provider set observations a manual log replaces (manual wins, DESIGN.md §2.6): a
    manual record carries `supersedes` (see `supersedes_for`) for the slot it logs, and a
    non-manual set that day that pairs with that slot is the same work, so it is not
    counted again (or, after a correction, under the exercise that wasn't done). Works in
    either order: a Garmin pull that lands after the correction is covered too."""
    rules: dict[str, list[tuple[list[list[str]], int]]] = {}
    for o in observations:
        sup = o.payload.get("supersedes") if o.source == "manual" else None
        if isinstance(sup, dict) and sup.get("day") and isinstance(sup.get("slots"), list):
            rule = ([list(map(str, x)) for x in sup["slots"]], int(sup.get("slot", -1)))
            if rule not in rules.setdefault(str(sup["day"]), []):
                rules[str(sup["day"])].append(rule)
    if not rules:
        return set()
    out: set[str] = set()
    for o in observations:
        if (o.source == "manual" or o.kind != ObservationKind.activity
                or o.payload.get("type") != "set"):
            continue
        for slots, slot in rules.get(o.day.isoformat(), []):
            if _first_slot(o.payload.get("exercise_name"), slots) == slot:
                out.add(o.external_id)
                break
    return out


def slot_observations(user_id: str, session: Session, presc: Prescription,
                      day: date) -> list[Observation]:
    """A corrected slot as evidence: one manual set observation per performed set it now
    holds (under the exercise actually done), plus a marker that supersedes what a
    provider recorded for the slot that day. Ids start `manual:<session>:<slot>:` so a
    re-correction replaces them and deleting the log removes them."""
    sup = supersedes_for(session, presc, day)
    base = f"manual:{session.id}:{presc.id}:fix"
    when = datetime(day.year, day.month, day.day, 12, 0, tzinfo=UTC)
    out = [Observation(
        user_id=user_id, kind=ObservationKind.manual, source="manual",
        external_id=f"{base}:marker", timestamp=when, day=day,
        payload={"type": "correction", "exercise_name": presc.display_name,
                 "planned": presc.planned_display_name, "supersedes": sup,
                 "parent_external_id": f"manual:{session.id}"},
    )]
    n = 0
    for actual in presc.actuals:
        for _ in range(max(1, actual.sets or 1)):
            out.append(Observation(
                user_id=user_id, kind=ObservationKind.activity, source="manual",
                external_id=f"{base}:set{n}", timestamp=actual.performed_at or when, day=day,
                payload={"type": "set", "exercise_name": presc.display_name,
                         "reps": actual.reps, "weight_kg": actual.weight_kg,
                         "rpe": actual.rpe, "duration_seconds": actual.duration_seconds,
                         "parent_external_id": f"manual:{session.id}"},
            ))
            n += 1
    return out


def _target_rir(presc) -> int | None:
    from app.models import IntensityType

    if presc is None or presc.intensity_type != IntensityType.rir or presc.intensity_value is None:
        return None
    return int(presc.intensity_value)


def session_log_to_observations(
    user_id: str, session: Session, entries: dict[str, Actual],
    local_start: datetime | None = None,
) -> list[Observation]:
    """Convert a manual session log (prescription_id → Actual) into per-set observations
    with source="manual" (manual entries win, DESIGN.md §2.6) so logged workouts feed the
    same extractors as provider data. One observation per performed set, mirroring
    `activity_to_observations`, with an idempotent external id per (session, prescription,
    performed_at, set index). `local_start`: when the workout started on the athlete's own
    clock, from the live workout (app/coach/training_time.py reads it)."""
    observations: list[Observation] = []
    by_id = {p.id: p for p in session.prescriptions}
    for presc_id, actual in entries.items():
        if actual.sets == 0:
            continue  # skipped whole (live workout): nothing was performed
        presc = by_id.get(presc_id)
        name = presc.display_name if presc is not None else presc_id
        performed_at = actual.performed_at or utcnow()
        day = performed_at.date()
        for i in range(max(1, actual.sets or 1)):
            observations.append(
                Observation(
                    user_id=user_id,
                    kind=ObservationKind.activity,
                    source="manual",
                    external_id=(
                        f"manual:{session.id}:{presc_id}:{performed_at.isoformat()}:set{i}"
                    ),
                    timestamp=performed_at,
                    day=day,
                    payload={
                        "type": "set",
                        "exercise_name": name,
                        "reps": actual.reps,
                        "weight_kg": actual.weight_kg,
                        "rpe": actual.rpe,
                        # No effort logged: the set was done at the prescribed reps in
                        # reserve (the forecast reads it the same way), so the set still
                        # counts towards the lift's e1RM and sets the next starting weight.
                        **({"rir": _target_rir(presc)}
                           if actual.rpe is None and _target_rir(presc) is not None else {}),
                        "parent_external_id": f"manual:{session.id}",
                        **({"local_start": local_start.replace(tzinfo=None).isoformat(
                            timespec="minutes")} if local_start is not None else {}),
                        # Manual wins: the watch's copy of this slot that day isn't
                        # counted again (see superseded_set_ids).
                        **({"supersedes": supersedes_for(session, presc, day)}
                           if presc is not None else {}),
                    },
                )
            )
    return observations


def recovery_to_observations(
    snapshot: RecoverySnapshot, user_id: str
) -> list[Observation]:
    """Convert a RecoverySnapshot to health observations."""
    observations = []
    day = snapshot.day
    timestamp = datetime.combine(day, datetime.min.time()).replace(tzinfo=UTC)

    if snapshot.hrv_ms is not None:
        obs = Observation(
            user_id=user_id,
            kind=ObservationKind.health,
            source=snapshot.provider,
            external_id=f"{day}_hrv",
            timestamp=timestamp,
            day=day,
            payload={"metric": HealthMetric.hrv, "value": snapshot.hrv_ms, "unit": "ms"},
        )
        observations.append(obs)

    if snapshot.resting_hr is not None:
        obs = Observation(
            user_id=user_id,
            kind=ObservationKind.health,
            source=snapshot.provider,
            external_id=f"{day}_rhr",
            timestamp=timestamp,
            day=day,
            payload={"metric": HealthMetric.resting_heart_rate, "value": snapshot.resting_hr, "unit": "bpm"},
        )
        observations.append(obs)

    if snapshot.sleep_hours is not None:
        obs = Observation(
            user_id=user_id,
            kind=ObservationKind.health,
            source=snapshot.provider,
            external_id=f"{day}_sleep_hours",
            timestamp=timestamp,
            day=day,
            payload={"metric": HealthMetric.sleep_hours, "value": snapshot.sleep_hours, "unit": "hours"},
        )
        observations.append(obs)

    if snapshot.sleep_score is not None:
        obs = Observation(
            user_id=user_id,
            kind=ObservationKind.health,
            source=snapshot.provider,
            external_id=f"{day}_sleep_score",
            timestamp=timestamp,
            day=day,
            payload={"metric": HealthMetric.sleep_score, "value": snapshot.sleep_score, "unit": ""},
        )
        observations.append(obs)

    if snapshot.body_battery is not None:
        obs = Observation(
            user_id=user_id,
            kind=ObservationKind.health,
            source=snapshot.provider,
            external_id=f"{day}_body_battery",
            timestamp=timestamp,
            day=day,
            payload={"metric": HealthMetric.body_battery, "value": snapshot.body_battery, "unit": ""},
        )
        observations.append(obs)

    if snapshot.readiness is not None:
        obs = Observation(
            user_id=user_id,
            kind=ObservationKind.health,
            source=snapshot.provider,
            external_id=f"{day}_readiness",
            timestamp=timestamp,
            day=day,
            payload={"metric": HealthMetric.readiness, "value": snapshot.readiness, "unit": ""},
        )
        observations.append(obs)

    return observations
