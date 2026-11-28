"""Garmin Personal API adapter — uses the official Garmin Personal API SDK for reading data.

This replaces the `python-garminconnect` (unofficial, session-scraping) library for ALL
read operations: pull_activities() and pull_recovery(). The Personal API uses an API key
(no email/password) and OAuth2 bearer tokens.

The Personal API is **read-only** — it cannot create or schedule workouts. Push operations
still use the unofficial `python-garminconnect` library with the cached OAuth tokenstore.

The SDK (`garmin-connect-personal-api-python`) is optional — the app works fully offline
without it. Install with: `uv sync --extra garmin-personal-api`
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from app.data.exercise_db import ExerciseCatalog
from app.integrations.garmin.sets import parse_exercise_sets
from app.models import (
    ActivityKind,
    ActivitySummary,
    PerformedSet,
    RecoverySnapshot,
)

# Provider name reported in ActivitySummary / RecoverySnapshot
_PROVIDER = "garmin-personal-api"

# Garmin activity type keys that map to strength training
_STRENGTH_TYPE_KEYS = {"strength_training", "strength", "indoor_cardio_strength"}

# Garmin activity type keys that map to cardio
_CARDIO_TYPE_KEYS = {
    "running", "road_running", "trail_running", "cycling", "indoor_cycling",
    "swimming", "lap_swimming", "walking", "hiking", "elliptical", "rowing",
    "indoor_rowing", "cardio", "treadmill_running",
}


class GarminPersonalApiAdapter:
    """Read-only adapter for the Garmin Personal API.

    Lazy-imports the SDK so the app works without it installed.
    """

    name = _PROVIDER

    def __init__(self, api_key: str | None, catalog: ExerciseCatalog) -> None:
        self.api_key = api_key
        self.catalog = catalog
        self._client = None

    def _get_client(self):
        """Lazy-init the official Personal API client with bearer token auth.

        The SDK handles: reading the API key from a file or env var, exchanging it
        for a 24h bearer token, caching the token, and refreshing when expired.
        """
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise RuntimeError(
                "Garmin Personal API key not configured — "
                "set GARMIN_PERSONAL_API_KEY in environment or .env"
            )
        try:
            from garmin_personal_api import (
                GarminPersonalApiClient,
                PersonalApiAuthenticator,
            )
        except ImportError:
            raise RuntimeError(
                "garmin-connect-personal-api-python not installed — "
                "run: uv sync --extra garmin-personal-api"
            ) from None

        with PersonalApiAuthenticator() as authenticator:
            token = authenticator.obtain_token(self.api_key)
        self._client = GarminPersonalApiClient(token.access_token)
        return self._client

    # ------------------------------------------------------------------ pull
    def pull_activities(self, start: date, end: date) -> list[ActivitySummary]:
        """Fetch activities in [start, end] and map to provider-neutral ActivitySummary.

        Uses the Personal API's search_activities endpoint for the activity list, then
        get_activity_workouts for per-set detail on strength activities.
        """
        client = self._get_client()
        raw = _safe(lambda: client.search_activities(
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            limit=50,
        )) or []
        out: list[ActivitySummary] = []
        for a in raw:
            summary = _to_activity_summary(a)
            if summary is None:
                continue
            # Fetch per-set detail for strength activities
            if summary.kind == ActivityKind.strength and not summary.exercise_sets:
                workout_sets = _safe(
                    lambda ext=summary.external_id: client.get_activity_workouts(ext)
                ) or []
                summary.exercise_sets = _extract_sets_from_workouts(workout_sets)
            out.append(summary)
        return out

    def pull_recovery(self, day: date) -> RecoverySnapshot:
        """Assemble a provider-neutral RecoverySnapshot from Personal API endpoints.

        Each source is best-effort: an absent/unauthorized endpoint leaves its field
        as None rather than failing the whole snapshot.
        """
        client = self._get_client()
        iso = day.isoformat()
        snap = RecoverySnapshot(provider=self.name, day=day)

        snap.hrv_ms = _safe(
            lambda: _extract_hrv_personal_api(client.get_daily_hrv(iso))
        )
        sleep = _safe(lambda: client.get_daily_sleep(iso))
        if sleep:
            snap.sleep_hours = _extract_sleep_hours(sleep)
            snap.sleep_score = _extract_sleep_score(sleep)
        snap.body_battery = _safe(
            lambda: _extract_body_battery_personal_api(
                client.get_daily_body_battery(iso, iso)
            )
        )
        # Personal API has no direct readiness score — approximate from HRV + sleep.
        summary = _safe(lambda: client.get_daily_summaries(iso, iso))
        if summary:
            snap.resting_hr = _extract_rhr_from_summary(summary[0] if isinstance(summary, list) else summary)

        return snap


# --------------------------------------------------------------- mappers

def _safe(fn):
    try:
        return fn()
    except Exception:  # noqa: BLE001 — best-effort per-field pull; absent data = None
        return None


def _to_activity_summary(a: dict) -> ActivitySummary | None:
    """Map a Personal API activity dict to our neutral ActivitySummary."""
    activity_id = a.get("activityId")
    if activity_id is None:
        return None
    type_key = ((a.get("activityType") or {}).get("typeKey") or "").lower()
    kind = ActivityKind.strength if type_key in _STRENGTH_TYPE_KEYS else (
        ActivityKind.cardio if type_key in _CARDIO_TYPE_KEYS or type_key else ActivityKind.other
    )
    start = _parse_dt(a.get("startTimeLocal") or a.get("startTimeGMT"))
    return ActivitySummary(
        provider=_PROVIDER,
        external_id=str(activity_id),
        start=start,
        day=start.date(),
        kind=kind,
        name=a.get("activityName"),
        sport=type_key or None,
        duration_seconds=_as_int(a.get("duration")),
        calories=_as_int(a.get("calories")),
    )


def _parse_dt(value) -> datetime:
    if not value:
        return datetime.now(UTC)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(str(value), fmt).replace(tzinfo=UTC)
        except (ValueError, TypeError):
            continue
    return datetime.now(UTC)


def _as_int(value):
    try:
        return round(float(value))
    except (TypeError, ValueError):
        return None


def _as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _extract_sets_from_workouts(workouts: list[dict]) -> list[PerformedSet]:
    """Extract per-set detail (reps, weight, rest taken) from Personal API activity workout
    data. The workouts endpoint returns sets grouped by exercise."""
    out: list[PerformedSet] = []
    for w in workouts or []:
        out.extend(parse_exercise_sets(w.get("exerciseSets") or w.get("sets")))
    return out


def _grams_to_kg(value):
    g = _as_int(value)
    return round(g / 1000.0, 1) if g else None


def _extract_hrv_personal_api(data) -> float | None:
    """HRV data from Personal API returns lastNightAvg or weeklyAvg."""
    if not data:
        return None
    if isinstance(data, list):
        data = data[0] if data else {}
    return _as_float(data.get("lastNightAvg") or data.get("weeklyAvg"))


def _extract_sleep_hours(data) -> float | None:
    """Sleep data from Personal API returns sleepTimeSeconds."""
    if not data:
        return None
    secs = data.get("sleepTimeSeconds") or (data.get("dailySleepDTO") or {}).get("sleepTimeSeconds")
    return round(secs / 3600.0, 1) if secs else None


def _extract_sleep_score(data) -> int | None:
    """Sleep score from Personal API."""
    if not data:
        return None
    scores = data.get("sleepScores") or (data.get("dailySleepDTO") or {}).get("sleepScores") or {}
    overall = scores.get("overall") or {}
    return _as_int(overall.get("value"))


def _extract_body_battery_personal_api(data) -> int | None:
    """Body battery from Personal API returns daily reports with max values."""
    if not data:
        return None
    if not isinstance(data, list):
        data = [data]
    levels: list[int] = []
    for day in data:
        for pair in day.get("bodyBatteryValuesArray") or []:
            if len(pair) >= 2 and pair[1] is not None:
                levels.append(int(pair[1]))
    return max(levels) if levels else None


def _extract_rhr_from_summary(summary) -> int | None:
    """Resting heart rate from daily summary data."""
    if not summary:
        return None
    metrics = summary.get("allMetrics", {}).get("metricsMap", {})
    rhr_list = metrics.get("WELLNESS_RESTING_HEART_RATE") or []
    if rhr_list:
        return _as_int(rhr_list[0].get("value"))
    return _as_int(summary.get("restingHeartRate"))
