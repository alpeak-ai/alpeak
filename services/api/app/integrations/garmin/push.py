"""Rolling push of a plan's upcoming sessions to Garmin Connect (DESIGN.md §9 push).

Garmin keeps every pushed workout in the user's workout library, which (with the watch's
own workout storage) holds a limited number of workouts. So the push keeps Garmin as a
*rolling window* over the plan instead of dumping every session of every week into it:

- Only upcoming sessions (today or later, still `planned`) are pushed, nearest first, and
  at most `max_app_workouts` of them. Later sessions are `deferred`; the daily scheduler
  tops the window up as earlier sessions pass.
- Each pushed workout is created **and** scheduled on its session date.
- Before pushing, the app makes room by deleting workouts **it created itself** that are no
  longer wanted: past sessions, sessions that left the plan, and the previous copy of a
  session being re-pushed (so a re-push replaces instead of duplicating).

Ownership is tracked in a registry (`PushRegistry`) of the workout ids this app uploaded,
persisted as a sync cursor. Only ids in that registry are ever deleted, so a workout the
user created in Garmin Connect is never touched. Workouts also carry `APP_MARKER` in their
description so the user can tell them apart in Connect.

The Garmin client is duck-typed (`upload_workout`, `schedule_workout`, `delete_workout`,
the python-garminconnect API) and errors are classified without importing garminconnect,
so this module works (and is tested) without the `garmin` extra.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, Protocol

from app.integrations.base import PushResult
from app.models import Session, SessionStatus

logger = logging.getLogger("ai-gym-coach.garmin.push")

APP_MARKER = "Created by Alpeak"
REGISTRY_STREAM = "pushed_workouts"


class GarminWorkoutClient(Protocol):
    def upload_workout(self, workout_json: dict[str, Any]) -> dict[str, Any]: ...
    def schedule_workout(self, workout_id: int, date_str: str) -> dict[str, Any]: ...
    def delete_workout(self, workout_id: int) -> Any: ...
    def get_scheduled_workouts_by_period(self, start: str, end: str) -> Any: ...


class CursorStore(Protocol):
    def get_sync_cursor(self, user_id: str, stream: str) -> str | None: ...
    def set_sync_cursor(self, user_id: str, stream: str, cursor_value: str) -> None: ...


# ------------------------------------------------------------------ registry
@dataclass
class PushedWorkout:
    workout_id: int
    session_id: str
    plan_id: str
    date: str  # session date, ISO
    scheduled_id: int | None = None
    fingerprint: str = ""  # hash of the pushed payload: unchanged sessions aren't re-pushed


class PushRegistry:
    """The workouts this app created in the user's Garmin account (the only ones it may
    delete), persisted as JSON in the `pushed_workouts` sync cursor."""

    def __init__(self, store: CursorStore, user_id: str) -> None:
        self._store = store
        self._user_id = user_id
        self.entries: list[PushedWorkout] = self._load()

    def _load(self) -> list[PushedWorkout]:
        raw = self._store.get_sync_cursor(self._user_id, REGISTRY_STREAM)
        if not raw:
            return []
        try:
            return [PushedWorkout(**e) for e in json.loads(raw)]
        except (ValueError, TypeError) as exc:
            # A corrupt registry must not crash the push; losing it only means the app
            # forgets (and so never deletes) the workouts it listed — the safe direction.
            logger.warning("unreadable Garmin push registry, starting empty: %s", exc)
            return []

    def save(self) -> None:
        self._store.set_sync_cursor(
            self._user_id, REGISTRY_STREAM, json.dumps([asdict(e) for e in self.entries])
        )

    def add(self, entry: PushedWorkout) -> None:
        self.entries.append(entry)
        self.save()

    def remove(self, entry: PushedWorkout) -> None:
        self.entries = [e for e in self.entries if e.workout_id != entry.workout_id]
        self.save()

    def for_session(self, session_id: str) -> list[PushedWorkout]:
        return [e for e in self.entries if e.session_id == session_id]

    def plan_ids(self) -> list[str]:
        return list(dict.fromkeys(e.plan_id for e in self.entries))


# ------------------------------------------------------------------ errors
def _status_code(exc: BaseException) -> int | None:
    resp = getattr(exc, "response", None)
    code = getattr(resp, "status_code", None)
    return code if isinstance(code, int) else None


def is_rate_limited(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return (
        _status_code(exc) == 429
        or type(exc).__name__ == "GarminConnectTooManyRequestsError"
        or "429" in msg
        or "too many requests" in msg
    )


def is_transient(exc: BaseException) -> bool:
    """Worth retrying: rate limits, Garmin 5xx, timeouts / dropped connections."""
    if is_rate_limited(exc):
        return True
    code = _status_code(exc)
    if code is not None and code >= 500:
        return True
    name = type(exc).__name__
    return name in {"Timeout", "ReadTimeout", "ConnectTimeout", "ConnectionError"} or (
        isinstance(exc, (TimeoutError, ConnectionError))
    )


def is_library_full(exc: BaseException) -> bool:
    """Garmin refuses new workouts once the account holds its maximum."""
    msg = str(exc).lower()
    return "maximum number of workouts" in msg or ("exceeded" in msg and "workout" in msg)


def is_not_found(exc: BaseException) -> bool:
    return _status_code(exc) == 404 or type(exc).__name__ == "GarminConnectNotFoundError"


# ------------------------------------------------------------------ pusher
@dataclass
class PushPolicy:
    max_app_workouts: int = 7
    pause_seconds: float = 0.5  # between write calls, so a push doesn't trip the rate limit
    retries: int = 3
    backoff_seconds: float = 2.0  # doubled per retry


class _Abort(Exception):
    """Stop the push: further calls would only fail the same way (rate limit, full
    library, auth)."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def upcoming_sessions(sessions: list[Session], today: date) -> list[Session]:
    return sorted(
        (s for s in sessions if s.date >= today and s.status == SessionStatus.planned),
        key=lambda s: s.date,
    )


class RollingPusher:
    def __init__(
        self,
        client: GarminWorkoutClient,
        registry: PushRegistry,
        *,
        plan_id: str,
        today: date,
        policy: PushPolicy,
        explain: Callable[[Exception], str] = str,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.client = client
        self.registry = registry
        self.plan_id = plan_id
        self.today = today
        self.policy = policy
        self.explain = explain
        self._sleep = sleep
        self._writes = 0
        self._calendar: set[int] | None = None  # ids on the Garmin calendar, read lazily
        self._calendar_read = False

    # -------------------------------------------------------------- public
    def push_plan(
        self,
        sessions: list[Session],
        build_payload: Callable[[Session], dict[str, Any]],
        progress: Callable[[int, int], None] | None = None,
    ) -> list[PushResult]:
        """Mirror the plan's upcoming sessions into Garmin, within the workout cap.
        `progress(done, total)` is called before the first and after each window session."""
        targets = upcoming_sessions(sessions, self.today)
        window = targets[: max(self.policy.max_app_workouts, 0)]
        later = targets[len(window):]
        keep = {s.id for s in window}
        if progress is not None:
            progress(0, len(window))

        results: list[PushResult] = []
        try:
            # Make room first: everything app-owned that isn't one of the window's sessions
            # (past, done, moved out of the window, from a previous plan) goes.
            for entry in list(self.registry.entries):
                if entry.session_id not in keep:
                    self._delete(entry)
            results.extend(self._push_each(window, build_payload, progress))
        except _Abort as stop:
            pushed = {r.session_id for r in results}
            results.extend(
                PushResult(s.id, s.date, status="error", detail=stop.detail)
                for s in window if s.id not in pushed
            )
        results.extend(
            PushResult(
                s.id, s.date, status="deferred",
                detail=(
                    f"queued: Garmin keeps the next {self.policy.max_app_workouts} "
                    "workouts; this one is pushed as earlier ones pass"
                ),
            )
            for s in later
        )
        log_outcome(results)
        return results

    def push_one(
        self, session: Session, build_payload: Callable[[Session], dict[str, Any]]
    ) -> PushResult:
        """Push (or re-push) one session, replacing its previous copy, without ever going
        over the cap: app-owned workouts for past sessions go first, then — if the cap is
        still full — the ones furthest in the future (the daily top-up brings them back as
        the window rolls forward)."""
        try:
            for entry in list(self.registry.entries):
                if entry.date < self.today.isoformat() and entry.session_id != session.id:
                    self._delete(entry)
            room = max(self.policy.max_app_workouts, 1) - 1
            others = sorted(
                (e for e in self.registry.entries if e.session_id != session.id),
                key=lambda e: e.date, reverse=True,
            )
            for entry in others[: max(len(others) - room, 0)]:
                self._delete(entry)
            result = self._push_each([session], build_payload)[0]
        except _Abort as stop:
            result = PushResult(session.id, session.date, status="error", detail=stop.detail)
        log_outcome([result])
        return result

    # -------------------------------------------------------------- steps
    def _push_each(
        self,
        sessions: list[Session],
        build_payload: Callable[[Session], dict[str, Any]],
        progress: Callable[[int, int], None] | None = None,
    ) -> list[PushResult]:
        out: list[PushResult] = []
        for i, s in enumerate(sessions):
            if progress is not None and i:
                progress(i, len(sessions))
            try:
                payload = build_payload(s)
            except Exception as exc:  # noqa: BLE001 - FIT mapping/validation can raise anything; report it per-session
                out.append(PushResult(s.id, s.date, status="error", detail=str(exc)))
                continue
            fp = fingerprint(payload)
            current = self.registry.for_session(s.id)
            if (
                len(current) == 1
                and current[0].fingerprint == fp
                and current[0].date == s.date.isoformat()
                and current[0].scheduled_id is not None
                and self._still_scheduled(current[0], sessions)
            ):
                out.append(PushResult(
                    s.id, s.date, workout_id=current[0].workout_id, status="scheduled",
                    detail=f"already on Garmin for {s.date.isoformat()}", changed=False,
                ))
                continue
            for old in current:
                self._delete(old)
            out.append(self._upload_and_schedule(s, payload, fp))
        if progress is not None and sessions:
            progress(len(sessions), len(sessions))
        return out

    def _upload_and_schedule(
        self, s: Session, payload: dict[str, Any], fp: str
    ) -> PushResult:
        try:
            res = self._call(lambda: self.client.upload_workout(payload)) or {}
        except _Abort:
            raise
        except Exception as exc:
            if is_library_full(exc):
                raise _Abort(
                    "Garmin's workout library is full — delete some old workouts in "
                    f"Garmin Connect, then push again. ({exc})"
                ) from exc
            return PushResult(s.id, s.date, status="error", detail=self.explain(exc))

        workout_id = _as_int(res.get("workoutId"))
        if workout_id is None:
            return PushResult(
                s.id, s.date, status="error",
                detail="Garmin accepted the workout but returned no workout id",
            )
        entry = PushedWorkout(workout_id, s.id, self.plan_id, s.date.isoformat(), fingerprint=fp)
        self.registry.add(entry)  # owned from the moment it exists, even if scheduling fails

        try:
            sched = self._call(
                lambda: self.client.schedule_workout(workout_id, s.date.isoformat())
            ) or {}
        except _Abort as stop:
            return PushResult(
                s.id, s.date, workout_id=workout_id, status="uploaded",
                detail=f"uploaded but not scheduled: {stop.detail}",
            )
        except Exception as exc:  # noqa: BLE001 - a schedule failure still leaves the workout uploaded
            return PushResult(
                s.id, s.date, workout_id=workout_id, status="uploaded",
                detail=f"uploaded but not scheduled: {self.explain(exc)}",
            )
        entry.scheduled_id = _as_int(
            sched.get("workoutScheduleId") or sched.get("scheduleId") or sched.get("id")
        )
        self.registry.save()
        return PushResult(
            s.id, s.date, workout_id=workout_id, status="scheduled",
            detail=f"scheduled {s.date.isoformat()}",
        )

    def _still_scheduled(self, entry: PushedWorkout, sessions: list[Session]) -> bool:
        """Is the workout the registry remembers really still on the Garmin calendar?

        The registry is only the app's memory: the user can delete the workout (or take it
        off the calendar) in Garmin Connect. Trusting it blindly made a re-push report
        "already on Garmin" for every session and send nothing. One read of the calendar
        over the window answers it; when that read fails the session is re-pushed (the
        old copy is deleted first, so this never duplicates)."""
        if not self._calendar_read:
            self._calendar_read = True
            start = self.today.isoformat()
            end = max((s.date for s in sessions), default=self.today).isoformat()
            try:
                items = self._read(
                    lambda: self.client.get_scheduled_workouts_by_period(start, end)
                )
                self._calendar = _calendar_ids(items)
            except Exception as exc:  # noqa: BLE001 - can't verify: re-push rather than trust the registry
                logger.warning(
                    "could not read the Garmin calendar to verify pushed workouts, "
                    "re-pushing them: %s", self.explain(exc),
                )
                self._calendar = None
        if self._calendar is None:
            return False
        found = entry.scheduled_id in self._calendar or entry.workout_id in self._calendar
        if not found:
            logger.info(
                "workout %s for %s is no longer on the Garmin calendar, re-pushing",
                entry.workout_id, entry.date,
            )
        return found

    def _read(self, fn: Callable[[], Any]) -> Any:
        """A Garmin read: retried on transient errors like a write, but not paced."""
        delay = self.policy.backoff_seconds
        for attempt in range(self.policy.retries + 1):
            try:
                return fn()
            except Exception as exc:
                if not is_transient(exc) or attempt == self.policy.retries:
                    raise
                if delay > 0:
                    self._sleep(delay)
                delay *= 2
        raise AssertionError("unreachable")

    def _delete(self, entry: PushedWorkout) -> None:
        try:
            self._call(lambda: self.client.delete_workout(entry.workout_id))
        except _Abort:
            raise
        except Exception as exc:  # noqa: BLE001 - one undeletable workout must not block the push
            if not is_not_found(exc):
                logger.warning(
                    "could not delete app workout %s: %s", entry.workout_id, exc
                )
                return  # keep it registered so the next push retries the delete
        self.registry.remove(entry)  # deleted, or already gone from Garmin

    def _call(self, fn: Callable[[], Any]) -> Any:
        """One Garmin write: paced, retried with backoff on transient errors; a rate limit
        that outlasts the retries aborts the whole push instead of hammering Garmin."""
        if self._writes and self.policy.pause_seconds > 0:
            self._sleep(self.policy.pause_seconds)
        self._writes += 1
        delay = self.policy.backoff_seconds
        for attempt in range(self.policy.retries + 1):
            try:
                return fn()
            except Exception as exc:
                if not is_transient(exc) or attempt == self.policy.retries:
                    if is_rate_limited(exc):
                        raise _Abort(self.explain(exc)) from exc
                    raise
                logger.info("Garmin call failed (%s), retrying in %.1fs", exc, delay)
                if delay > 0:
                    self._sleep(delay)
                delay *= 2
        raise AssertionError("unreachable")


def _calendar_ids(items: Any) -> set[int]:
    """Workout and schedule ids in a Garmin calendar read. The item shape varies between
    endpoints and versions (flat `workoutId`, nested `workout.workoutId`, `id` /
    `workoutScheduleId` / `scheduleId`), so every id-looking field counts: a false match
    only means one session isn't re-pushed, a miss only means it is."""
    if isinstance(items, dict):
        items = (
            items.get("calendarItems") or items.get("workoutScheduleList")
            or items.get("items") or []
        )
    ids: set[int] = set()
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        inner = item.get("workout")
        nested: dict[str, Any] = inner if isinstance(inner, dict) else {}
        for v in (
            item.get("workoutId"), item.get("workoutScheduleId"), item.get("scheduleId"),
            item.get("id"), nested.get("workoutId"),
        ):
            n = _as_int(v)
            if n is not None:
                ids.add(n)
    return ids


def log_outcome(results: list[PushResult]) -> None:
    """One log line per push, plus one per distinct failure, so a push that sent nothing
    is never silent in the server logs."""
    if not results:
        logger.info("garmin push: no upcoming sessions to send")
        return
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    logger.info(
        "garmin push: %s",
        ", ".join(f"{n} {status}" for status, n in sorted(counts.items())),
    )
    reasons: dict[str, int] = {}
    for r in results:
        if r.status == "error" or (r.status == "uploaded" and r.detail):
            key = r.detail or "unknown error"
            reasons[key] = reasons.get(key, 0) + 1
    for reason, n in reasons.items():
        logger.warning("garmin push: %d workout(s) not on the calendar: %s", n, reason)


def fingerprint(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


def _as_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
