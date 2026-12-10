"""Apple Health / Health Connect: the phone app uploads, the server reads each workout and
night once (DESIGN.md §9, §13; app/integrations/phone_health.py,
app/data/dedupe.py).

No mocks: the real app over HTTP, the real registry, sync runner, matcher and repository.
Garmin's records are stored the way Garmin's provider stores what Garmin sends
(`activity_to_observations`, source "garmin"), so the two sources meet in the store
exactly as they do in production.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from app.coach import plan_service
from app.coach.extractors import ExtractionContext, SessionHabitsExtractor
from app.container import get_container
from app.data.dedupe import effective_observations, without_duplicates
from app.data.observation import ObservationQuery
from app.models import (
    SINGLE_USER_ID,
    ActivityKind,
    ActivitySummary,
    Observation,
    ObservationKind,
    SessionStatus,
    UserModel,
)
from app.models.user import ExperienceLevel
from app.tenancy import acting_as

from .sources import client  # noqa: F401 (fixture)

U = SINGLE_USER_ID


def _providers(client) -> dict[str, dict]:  # noqa: F811
    return {p["id"]: p for p in client.get("/integrations").json()["providers"]}


def _plan(cont, days_ago: int = 10):
    user = UserModel(
        user_id=U,
        goals=["build muscle"],
        experience_level=ExperienceLevel.intermediate,
        days_per_week=3,
        session_minutes=45,
        equipment=["barbell", "dumbbell", "machine", "cable"],
        constraints_asked=True,
    )
    cont.repo.save_user_model(user)
    return plan_service.create_plan(
        cont.repo, cont.catalog, user, start=date.today() - timedelta(days=days_ago)
    )


def _first_past_session(plan):
    return next(s for s in plan.all_sessions() if s.date < date.today())


def _phone_workout(
    day: date,
    hour: int = 18,
    minutes: int = 50,
    *,
    offset: str = "+01:00",
    wid: str = "hk-1",
    sport: str = "traditionalStrengthTraining",
    origin: str = "Connect",
) -> dict:
    start = f"{day.isoformat()}T{hour:02d}:00:00{offset}"
    end_h, end_m = divmod(hour * 60 + minutes, 60)
    end = f"{day.isoformat()}T{end_h:02d}:{end_m:02d}:00{offset}"
    return {
        "id": wid,
        "start": start,
        "end": end,
        "sport": sport,
        "calories": 300,
        "origin": origin,
    }


def _garmin_stored(cont, day: date) -> None:
    """Garmin's record of a session at 18:02 local, as its provider stores it."""
    from app.data.observation import activity_to_observations

    cont.repo.add_observations(
        activity_to_observations(
            ActivitySummary(
                provider="garmin",
                external_id=f"g-{day.isoformat()}",
                # Garmin's local start time: wall clock, tagged UTC.
                start=datetime(day.year, day.month, day.day, 18, 2, tzinfo=UTC),
                day=day,
                kind=ActivityKind.strength,
                name="Strength",
                duration_seconds=2900,
            ),
            U,
        )
    )


# ------------------------------------------------------------------ connecting + upload
def test_both_stores_are_listed_for_their_own_phone_only(client):  # noqa: F811
    providers = _providers(client)
    assert providers["apple_health"]["platform"] == "ios"
    assert providers["health_connect"]["platform"] == "android"
    for pid in ("apple_health", "health_connect"):
        p = providers[pid]
        assert p["state"] == "not_connected" and p["connect_method"] == "phone_app"
        assert set(p["capabilities"]) == {"workouts", "recovery"}
    # Garmin's own endpoints aren't the stores'.
    assert client.post("/integrations/garmin/connect").status_code == 404
    assert client.post("/integrations/garmin/upload", json={}).status_code == 404


def test_connect_upload_and_disconnect(client):  # noqa: F811
    assert client.post("/integrations/apple_health/connect").json()["any_connected"] is True
    day = date.today() - timedelta(days=1)
    body = {
        "workouts": [
            _phone_workout(day),
            _phone_workout(day, 7, 30, wid="hk-run", sport="running"),
        ],
        "days": [{"day": day.isoformat(), "sleep_hours": 7.2, "hrv_ms": 61.0, "resting_hr": 52}],
    }
    r = client.post("/integrations/apple_health/upload", json=body)
    assert r.status_code == 200, r.text
    assert (r.json()["workouts"], r.json()["days"]) == (2, 1)
    apple = {p["id"]: p for p in r.json()["integrations"]["providers"]}["apple_health"]
    assert apple["state"] == "connected" and apple["last_sync_ok"] is True
    assert "2 workouts" in apple["last_sync_detail"]

    # Re-sending the same window adds nothing.
    again = client.post("/integrations/apple_health/upload", json=body).json()
    assert (again["workouts"], again["days"]) == (0, 0)

    stored = get_container().repo.query_observations(
        ObservationQuery(user_id=U, source="apple_health")
    )
    workout = next(o for o in stored if o.external_id == "hk-1")
    # Local wall clock kept (18:00 at +01:00 is 18:00 on the athlete's day), like Garmin.
    assert workout.timestamp == datetime(day.year, day.month, day.day, 18, 0, tzinfo=UTC)
    assert workout.payload["kind"] == "strength" and workout.payload["duration_seconds"] == 3000
    assert workout.payload["name"] == "Traditional strength training"
    assert workout.payload["origin"] == "Connect"
    hrv = next(o for o in stored if o.payload.get("metric") == "hrv")
    assert hrv.payload["method"] == "sdnn"

    after = client.delete("/integrations/apple_health").json()
    assert {p["id"]: p for p in after["providers"]}["apple_health"]["state"] == "not_connected"
    # What it brought in stays.
    assert get_container().repo.query_observations(
        ObservationQuery(user_id=U, source="apple_health")
    )


def test_an_uploaded_strength_workout_matches_the_planned_session(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    session = _first_past_session(plan)
    client.post(
        "/integrations/health_connect/upload",
        json={"workouts": [_phone_workout(session.date, wid="hc-1")]},
    )

    r = client.post("/sync/jobs", params={"kind": "import", "plan_id": plan.id, "days": 14})
    assert r.status_code == 202, r.text
    job = client.get("/sync/jobs/latest").json()
    assert job["state"] == "succeeded", job
    assert "1 workout matched to your plan" in job["summary"]
    done = cont.repo.get_plan(plan.id)
    s = next(x for x in done.all_sessions() if x.id == session.id)
    assert s.status is SessionStatus.done and s.activity_id == "hc-1"
    # The job re-read the upload: the last sync stays the phone's upload, not the job.
    hc = _providers(client)["health_connect"]
    assert hc["state"] == "connected" and "read from the phone" in hc["last_sync_detail"]


# ------------------------------------------------------------------ one workout, once
def test_garmin_and_its_copy_in_the_phone_store_are_one_workout(client):  # noqa: F811
    cont = get_container()
    day = date.today() - timedelta(days=1)
    _garmin_stored(cont, day)
    # Garmin Connect copied the same 18:00 session into Apple Health.
    client.post(
        "/integrations/apple_health/upload", json={"workouts": [_phone_workout(day, wid="hk-copy")]}
    )

    # The coach reads the session once, Garmin's record of it.
    obs = effective_observations(cont.repo, ObservationQuery(user_id=U))
    workouts = [
        o for o in obs if o.kind == ObservationKind.activity and o.payload.get("type") != "set"
    ]
    assert [o.source for o in workouts] == ["garmin"]
    ctx = ExtractionContext(user_id=U, observations=obs)
    assert len(SessionHabitsExtractor._strength_sessions(ctx)) == 1


def test_a_different_workout_the_same_day_is_not_a_copy(client):  # noqa: F811
    cont = get_container()
    day = date.today() - timedelta(days=1)
    _garmin_stored(cont, day)
    # A morning run recorded by the phone, hours before the 18:00 Garmin session.
    client.post(
        "/integrations/apple_health/upload",
        json={"workouts": [_phone_workout(day, 7, 40, wid="hk-run", sport="running")]},
    )
    obs = effective_observations(cont.repo, ObservationQuery(user_id=U))
    sources = sorted(
        o.source
        for o in obs
        if o.kind == ObservationKind.activity and o.payload.get("type") != "set"
    )
    assert sources == ["apple_health", "garmin"]


def _obs(
    source: str,
    day: date,
    payload: dict,
    ext: str,
    kind=ObservationKind.activity,
    at: datetime | None = None,
) -> Observation:
    return Observation(
        user_id=U,
        kind=kind,
        source=source,
        external_id=ext,
        timestamp=at or datetime(day.year, day.month, day.day, 12, tzinfo=UTC),
        day=day,
        payload=payload,
    )


def test_a_logged_workout_wins_over_the_phone_copy():
    day = date(2026, 11, 20)
    manual = _obs(
        "manual", day, {"type": "set", "exercise_name": "Bench Press", "reps": 8}, "manual:s:p:set0"
    )
    copy = _obs("health_connect", day, {"kind": "strength", "duration_seconds": 3000}, "hc-x")
    walk = _obs(
        "health_connect",
        day,
        {"kind": "cardio", "duration_seconds": 1800},
        "hc-walk",
        at=datetime(2026, 11, 20, 8, tzinfo=UTC),
    )
    kept = {o.external_id for o in without_duplicates([manual, copy, walk])}
    assert kept == {"manual:s:p:set0", "hc-walk"}


def test_the_watch_and_another_app_in_one_store_are_one_workout():
    day = date(2026, 11, 20)
    watch = _obs(
        "apple_health",
        day,
        {"kind": "strength", "duration_seconds": 3300},
        "hk-watch",
        at=datetime(2026, 11, 20, 18, 0, tzinfo=UTC),
    )
    other = _obs(
        "apple_health",
        day,
        {"kind": "strength", "duration_seconds": 2900},
        "hk-app",
        at=datetime(2026, 11, 20, 18, 4, tzinfo=UTC),
    )
    assert [o.external_id for o in without_duplicates([watch, other])] == ["hk-watch"]


# ------------------------------------------------------------------ one night, once
def _health(source: str, day: date, metric: str, value: float) -> Observation:
    return _obs(
        source,
        day,
        {"metric": metric, "value": value},
        f"{source}-{day}-{metric}",
        kind=ObservationKind.health,
    )


def test_one_value_per_night_and_signal_direct_provider_first():
    d1, d2 = date(2026, 11, 20), date(2026, 11, 21)
    rows = [
        _health("garmin", d1, "sleep_hours", 7.0),
        _health("apple_health", d1, "sleep_hours", 7.4),  # Garmin's copy
        _health("apple_health", d2, "sleep_hours", 6.5),  # only the phone has this night
        _health("health_connect", d2, "sleep_hours", 6.4),
        _health("garmin", d1, "resting_heart_rate", 51),
        _health("health_connect", d1, "resting_heart_rate", 52),
    ]
    kept = {(o.source, o.day, o.payload["metric"]) for o in without_duplicates(rows)}
    assert kept == {
        ("garmin", d1, "sleep_hours"),
        ("health_connect", d2, "sleep_hours"),
        ("garmin", d1, "resting_heart_rate"),
    }


def test_hrv_is_read_from_one_source_only():
    """Apple's SDNN and Garmin's overnight HRV aren't the same number: a baseline never
    mixes them, even on days only one of them has."""
    days = [date(2026, 11, 1) + timedelta(days=i) for i in range(5)]
    rows = [_health("garmin", d, "hrv", 45) for d in days[:4]]
    rows += [_health("apple_health", d, "hrv", 70) for d in days]
    kept = without_duplicates(rows)
    assert {o.source for o in kept} == {"garmin"} and len(kept) == 4


def test_recovery_from_the_phone_reaches_the_athlete_state(client):  # noqa: F811
    cont = get_container()
    client.post(
        "/integrations/health_connect/upload",
        json={
            "days": [
                {
                    "day": (date.today() - timedelta(days=i)).isoformat(),
                    "sleep_hours": 7.5,
                    "resting_hr": 50,
                }
                for i in range(5)
            ]
        },
    )
    obs = effective_observations(
        cont.repo, ObservationQuery(user_id=U, kind=ObservationKind.health)
    )
    assert {o.payload["metric"] for o in obs} == {"sleep_hours", "resting_heart_rate"}
    with acting_as(U):
        snap = cont.phone_health[1].pull_recovery(date.today())
    assert (snap.sleep_hours, snap.resting_hr) == (7.5, 50)


def test_what_came_in_lists_each_day_for_people_who_want_to_check(client):  # noqa: F811
    """Connected apps › a connection › "What came in": per day, newest first."""
    client.post("/integrations/health_connect/connect")
    today = date.today()
    before = today - timedelta(days=2)
    client.post(
        "/integrations/health_connect/upload",
        json={
            "workouts": [_phone_workout(before, wid="hc-run", sport="running")],
            "days": [
                {"day": today.isoformat(), "sleep_hours": 7.25, "hrv_ms": 61.0, "resting_hr": 52}
            ],
        },
    )
    days = client.get("/integrations/health_connect/received").json()["days"]
    assert [d["day"] for d in days] == [today.isoformat(), before.isoformat()]
    assert days[0] == {
        "day": today.isoformat(),
        "workouts": 0,
        "sleep_hours": 7.2,
        "hrv": 61.0,
        "resting_heart_rate": 52.0,
        "body_battery": None,
    }
    assert days[1]["workouts"] == 1 and days[1]["sleep_hours"] is None
    assert client.get("/integrations/nope/received").status_code == 404
