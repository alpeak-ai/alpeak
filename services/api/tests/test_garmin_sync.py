"""Unit tests for the Garmin read path + pull→fold, and deploy-wiring guards.

No mocks anywhere:
- the Personal API *mappers* are pure functions — plain real-shaped API payload dicts go
  in, neutral models come out;
- the pull→fold (`pull_sync.apply_activities`) runs on real model objects;
- the adapter's observation store / sync cursors / last-sync status run against a real
  `InMemoryRepository`;
- the wiring tests run the real app (TestClient) and real scheduler entrypoint.

Live Garmin API reads (real account, read-only Personal API) are covered by the
integration tests in tests/integration/test_garmin_live.py (marker `garmin`).
"""

from __future__ import annotations

import asyncio
import os
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.data.exercise_db import get_catalog
from app.data.observation import ObservationQuery
from app.data.repository import InMemoryRepository
from app.integrations.garmin.adapter import GarminAdapter
from app.integrations.garmin.personal_api_adapter import (
    _extract_body_battery_personal_api,
    _extract_hrv_personal_api,
    _extract_rhr_from_summary,
    _extract_sets_from_workouts,
    _extract_sleep_hours,
    _extract_sleep_score,
    _grams_to_kg,
    _to_activity_summary,
)
from app.models import (
    SINGLE_USER_ID,
    ActivityKind,
    ActivitySummary,
    Observation,
    ObservationKind,
    PerformedSet,
    RecoverySnapshot,
    UserModel,
)
from app.models.user import ExperienceLevel


# ---------------------------------------------------------------- mapper unit tests
class TestPersonalApiMappers:
    def test_to_activity_summary_strength(self):
        a = {
            "activityId": 9001,
            "activityType": {"typeKey": "strength_training"},
            "activityName": "Upper body",
            "startTimeLocal": "2026-01-05 07:30:00",
            "duration": 3660,
            "calories": 412,
        }
        s = _to_activity_summary(a)
        assert s is not None
        assert s.external_id == "9001"
        assert s.kind is ActivityKind.strength
        assert s.day == date(2026, 1, 5)
        assert s.start == datetime(2026, 1, 5, 7, 30, tzinfo=UTC)
        assert s.duration_seconds == 3660
        assert s.calories == 412
        assert s.provider == "garmin-personal-api"

    def test_to_activity_summary_cardio_and_missing_id(self):
        cardio = _to_activity_summary(
            {"activityId": 7, "activityType": {"typeKey": "running"},
             "startTimeLocal": "2026-01-06 06:00:00"}
        )
        assert cardio.kind is ActivityKind.cardio
        assert _to_activity_summary({"activityName": "no id"}) is None

    def test_extract_sets_from_workouts(self):
        workouts = [{
            "exerciseSets": [
                {"setType": "ACTIVE", "repetitionCount": 8, "weight": 60000,
                 "exercises": [{"name": "Barbell Bench Press"}]},
                {"setType": "WARMUP", "repetitionCount": 12, "weight": 20000,
                 "exercises": [{"name": "Barbell Bench Press"}]},
                {"setType": "ACTIVE", "repetitionCount": 5, "weight": 100000},
            ]
        }]
        sets = _extract_sets_from_workouts(workouts)
        assert len(sets) == 2  # warmup set skipped
        assert sets[0].exercise_name == "barbell bench press"
        assert sets[0].reps == 8
        assert sets[0].weight_kg == 60.0  # grams → kg
        assert sets[1].exercise_name is None
        assert sets[1].weight_kg == 100.0

    def test_grams_to_kg(self):
        assert _grams_to_kg(60000) == 60.0
        assert _grams_to_kg(None) is None
        assert _grams_to_kg(0) is None

    def test_hrv_extractor(self):
        assert _extract_hrv_personal_api({"lastNightAvg": 42.5}) == 42.5
        assert _extract_hrv_personal_api([{"weeklyAvg": 38}]) == 38.0
        assert _extract_hrv_personal_api(None) is None
        assert _extract_hrv_personal_api({}) is None

    def test_sleep_extractors(self):
        assert _extract_sleep_hours({"sleepTimeSeconds": 27000}) == 7.5
        assert _extract_sleep_hours({"dailySleepDTO": {"sleepTimeSeconds": 18000}}) == 5.0
        assert _extract_sleep_hours(None) is None
        assert _extract_sleep_score(
            {"sleepScores": {"overall": {"value": 83}}}
        ) == 83
        assert _extract_sleep_score(None) is None

    def test_body_battery_extractor_takes_max(self):
        data = [{"bodyBatteryValuesArray": [[0, 40], [1, 88], [2, 75]]}]
        assert _extract_body_battery_personal_api(data) == 88
        assert _extract_body_battery_personal_api([]) is None
        assert _extract_body_battery_personal_api(None) is None

    def test_rhr_extractor(self):
        summary = {"allMetrics": {"metricsMap": {
            "WELLNESS_RESTING_HEART_RATE": [{"value": "58"}]
        }}}
        assert _extract_rhr_from_summary(summary) == 58
        assert _extract_rhr_from_summary({"restingHeartRate": 61}) == 61
        assert _extract_rhr_from_summary(None) is None


# ------------------------------------------------------------------- pull → fold
class TestPullFold:
    def _plan(self):
        from app.coach.planner import generate_plan

        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["build muscle"],
            experience_level=ExperienceLevel.intermediate,
            days_per_week=3,
            session_minutes=45,
            equipment=["barbell", "dumbbell", "machine", "cable"],
            constraints_asked=True,
        )
        return generate_plan(user, get_catalog(), weeks=2)

    def _activity(self, day: date, sets: list[PerformedSet] | None = None, ext: str = "1"):
        return ActivitySummary(
            provider="garmin-personal-api",
            external_id=ext,
            start=datetime(day.year, day.month, day.day, 7, 0, tzinfo=UTC),
            day=day,
            kind=ActivityKind.strength,
            name="strength",
            exercise_sets=sets or [],
        )

    def test_matched_session_done_and_actuals_written(self):
        from app.coach.pull_sync import apply_activities
        from app.models import SessionStatus

        plan = self._plan()
        sess = plan.all_sessions()[0]
        presc = sess.prescriptions[0]
        sets = [PerformedSet(exercise_name=presc.display_name.lower(), reps=8, weight_kg=60.0)]
        report = apply_activities(plan, [self._activity(sess.date, sets)])
        assert report.matched_sessions == 1
        assert report.actuals_written == 1
        assert report.unmatched_activities == 0
        assert sess.status is SessionStatus.done
        assert sess.prescriptions[0].actuals[-1].reps == 8
        assert sess.prescriptions[0].actuals[-1].weight_kg == 60.0

    def test_unmatched_activity_counted_not_dropped(self):
        from app.coach.pull_sync import apply_activities

        plan = self._plan()
        far = date.today() + timedelta(days=365)
        report = apply_activities(plan, [self._activity(far, ext="999")])
        assert report.matched_sessions == 0
        assert report.unmatched_activities == 1
        assert all(s.status.value == "planned" for s in plan.all_sessions())

    def test_fuzzy_match_reschedules_within_window(self):
        from app.coach.pull_sync import apply_activities
        from app.models import SessionStatus

        plan = self._plan()
        sess = plan.all_sessions()[0]
        done_late = sess.date + timedelta(days=1)  # Friday session done Saturday
        report = apply_activities(plan, [self._activity(done_late)])
        assert report.matched_sessions == 1
        assert report.rescheduled == 1
        assert sess.status is SessionStatus.done
        assert f"done {done_late}" in (sess.focus or "")

    def _thursday_and_saturday(self):
        """Two sessions two days apart, like a tester's extra Thursday + Saturday sessions."""
        plan = self._plan()
        thu, sat = plan.all_sessions()[:2]
        sat.date = thu.date + timedelta(days=2)
        return plan, thu, sat

    def test_repull_of_the_same_activity_marks_no_second_session_done(self):
        """Regression: every sync re-sends the window; once Thursday was done the fuzzy
        search gave Thursday's workout to Saturday ("Upper body (done 2026-11-26)")."""
        from app.coach.pull_sync import apply_activities
        from app.models import SessionStatus

        plan, thu, sat = self._thursday_and_saturday()
        presc = thu.prescriptions[0]
        sets = [PerformedSet(exercise_name=presc.display_name.lower(), reps=8, weight_kg=60.0)]
        act = self._activity(thu.date, sets, ext="garmin-42")
        assert apply_activities(plan, [act]).matched_sessions == 1
        version = plan.version

        again = apply_activities(plan, [act])
        assert again.matched_sessions == 0 and again.rescheduled == 0
        assert sat.status is SessionStatus.planned
        assert "(done" not in sat.focus
        assert len(presc.actuals) == 1
        assert plan.version == version

    def test_garmin_pull_after_a_manual_log_claims_that_session(self):
        """Logging the weights by hand first, then syncing the watch workout of the same
        day, must not mark the next session done."""
        from app.coach.pull_sync import apply_activities
        from app.coach.session_log import log_session
        from app.models import SessionStatus
        from app.models.plan import Actual as PlanActual

        plan, thu, sat = self._thursday_and_saturday()
        presc = thu.prescriptions[0]
        log_session(plan, thu.id, {presc.id: PlanActual(sets=1, reps=10, weight_kg=50.0)})
        assert thu.status is SessionStatus.done
        sets = [PerformedSet(exercise_name=presc.display_name.lower(), reps=8, weight_kg=60.0)]

        report = apply_activities(plan, [self._activity(thu.date, sets, ext="garmin-42")])
        assert report.matched_sessions == 0 and report.rescheduled == 0
        assert thu.activity_id == "garmin-42"
        assert sat.status is SessionStatus.planned
        assert [a.source for a in presc.actuals] == ["manual"]  # no double-counted sets

    def test_next_pull_repairs_a_session_an_old_repull_marked_done(self):
        """Plans already hit by the bug get the wrongly-done session back as planned."""
        from app.coach.pull_sync import apply_activities
        from app.models import SessionStatus
        from app.models.plan import Actual as PlanActual

        plan, thu, sat = self._thursday_and_saturday()
        # The state the old matcher left: Thursday done (no activity id recorded),
        # Saturday fuzzy-matched to the same workout with a copy of its Garmin sets.
        thu.status = SessionStatus.done
        thu.prescriptions[0].actuals.append(PlanActual(sets=1, reps=8, source="garmin"))
        focus = sat.focus
        sat.status = SessionStatus.done
        sat.focus = f"{focus} (done {thu.date})"
        sat.prescriptions[0].actuals.append(PlanActual(sets=1, reps=8, source="garmin"))

        report = apply_activities(plan, [self._activity(thu.date, ext="garmin-42")])
        assert report.repaired == 1
        assert sat.status is SessionStatus.planned
        assert sat.focus == focus
        assert not any(p.actuals for p in sat.prescriptions)
        assert thu.status is SessionStatus.done and thu.activity_id == "garmin-42"
        assert len(thu.prescriptions[0].actuals) == 1
        # And it stays repaired on the following pull.
        again = apply_activities(plan, [self._activity(thu.date, ext="garmin-42")])
        assert again.repaired == 0 and sat.status is SessionStatus.planned

    def test_non_strength_activities_ignored(self):
        from app.coach.pull_sync import apply_activities

        plan = self._plan()
        sess = plan.all_sessions()[0]
        run = self._activity(sess.date)
        run.kind = ActivityKind.cardio
        report = apply_activities(plan, [run])
        assert report.matched_sessions == 0
        assert all(s.status.value == "planned" for s in plan.all_sessions())


# --------------------------------------------- adapter store/cursors (real repo)
class TestAdapterObservationStore:
    def _adapter(self):
        settings = Settings(database_url="memory://", garmin_personal_api_key="")
        return GarminAdapter(settings, get_catalog(), repo=InMemoryRepository()), InMemoryRepository

    def _obs(self, ext: str = "1") -> Observation:
        return Observation(
            user_id=SINGLE_USER_ID,
            kind=ObservationKind.activity,
            source="garmin-personal-api",
            external_id=ext,
            payload={"x": 1},
            timestamp=datetime.now(UTC),
            day=date.today(),
        )

    def test_store_and_dedupe_observation(self):
        adapter, _ = self._adapter()
        assert adapter.store_observation(self._obs("9001")) is not None
        assert adapter.store_observation(self._obs("9001")) is None  # dedupe
        assert adapter.store_observation(self._obs("9002")) is not None

    def test_sync_cursors_per_stream(self):
        adapter, _ = self._adapter()
        assert adapter.get_sync_cursor(SINGLE_USER_ID, "activities") is None
        adapter.set_sync_cursor(SINGLE_USER_ID, "activities", "2026-01-05")
        adapter.set_sync_cursor(SINGLE_USER_ID, "health", "2026-01-06")
        assert adapter.get_sync_cursor(SINGLE_USER_ID, "activities") == "2026-01-05"
        assert adapter.get_sync_cursor(SINGLE_USER_ID, "health") == "2026-01-06"

    def test_last_sync_status_roundtrip(self):
        adapter, _ = self._adapter()
        assert adapter.last_sync_status(SINGLE_USER_ID) is None
        adapter.record_last_sync(SINGLE_USER_ID, ok=False, detail="boom")
        status = adapter.last_sync_status(SINGLE_USER_ID)
        assert status is not None and status["ok"] is False and status["detail"] == "boom"


class DeterministicGarminAdapter(GarminAdapter):
    """Replaces only the network pull with canned but real-shaped domain objects.

    Storage, sync cursors, observation mapping, and the code under test all run for
    real against an InMemoryRepository — no mocks.
    """

    def __init__(self, settings, catalog, repo, activities_by_day=None, pull_delay=0.0):
        super().__init__(settings, catalog, repo=repo)
        self._activities_by_day = activities_by_day or {}
        self.pull_delay = pull_delay
        self.pulled_ranges: list[tuple[date, date]] = []

    def pull_activities(self, start: date, end: date) -> list[ActivitySummary]:
        self.pulled_ranges.append((start, end))
        if self.pull_delay:
            time.sleep(self.pull_delay)  # simulate slow blocking network I/O
        out: list[ActivitySummary] = []
        day = start
        while day <= end:
            for ext, kind in self._activities_by_day.get(day, []):
                out.append(ActivitySummary(
                    provider="garmin",
                    external_id=ext,
                    start=datetime(day.year, day.month, day.day, 7, 0, tzinfo=UTC),
                    day=day,
                    kind=kind,
                    name="strength",
                ))
            day += timedelta(days=1)
        return out

    def pull_recovery(self, day: date) -> RecoverySnapshot:
        return RecoverySnapshot(
            provider="garmin", day=day,
            hrv_ms=42.0, resting_hr=55, sleep_hours=7.5, sleep_score=80, body_battery=70,
        )


# ------------------------------------------------------------------- bounded backfill
class TestBoundedBackfill:
    def _adapter(self, activities_by_day=None):
        repo = InMemoryRepository()
        settings = Settings(database_url="memory://", garmin_personal_api_key="test-key")
        return DeterministicGarminAdapter(settings, get_catalog(), repo, activities_by_day), repo

    def test_first_sync_backfills_history_in_bounded_chunks_and_marks_complete(self):
        old = date.today() - timedelta(days=200)
        adapter, repo = self._adapter({old: [("old-1", ActivityKind.strength)]})
        assert adapter.is_backfill_complete(SINGLE_USER_ID) is False

        added = adapter.sync_with_backfill(SINGLE_USER_ID, days=365)

        # the ~12-month window is pulled in <=90-day chunks that tile it without gaps
        assert len(adapter.pulled_ranges) >= 4
        assert all((e - s).days + 1 <= 90 for s, e in adapter.pulled_ranges)
        assert adapter.pulled_ranges[0][0] == date.today() - timedelta(days=365)
        assert adapter.pulled_ranges[-1][1] == date.today()
        # the old activity — far outside any 3-day window — was ingested
        stored = repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID))
        assert any(o.external_id == "old-1" for o in stored)
        assert len(added) == len(stored)
        cursor = repo.get_sync_cursor(SINGLE_USER_ID, "garmin", "activities")
        assert cursor is not None and cursor.backfill_complete is True
        assert adapter.is_backfill_complete(SINGLE_USER_ID) is True

    def test_cursor_without_backfill_flag_does_not_count_as_complete(self):
        """An incremental pull also sets the activities cursor — it must not skip backfill."""
        adapter, repo = self._adapter()
        repo.advance_sync_cursor(
            SINGLE_USER_ID, "garmin", "activities", date.today().isoformat(),
            backfill_complete=False,
        )
        assert adapter.is_backfill_complete(SINGLE_USER_ID) is False

    def test_second_sync_is_incremental_and_deduped(self):
        adapter, _ = self._adapter()
        adapter.sync_with_backfill(SINGLE_USER_ID, days=365)
        adapter.pulled_ranges.clear()

        added = adapter.sync_with_backfill(SINGLE_USER_ID, days=365)

        assert all((e - s).days <= 3 for s, e in adapter.pulled_ranges)
        assert added == []  # everything in the recent window was already ingested


# ------------------------------------------------------------------ deploy wiring
BASE_ENV = {
    "DATABASE_URL": "memory://",
    # No in-app Garmin sign-in tokens unless a test writes some.
    "GARMIN_TOKENSTORE": "",
    "APP_TOKEN": "test-token",
    "LLM_PROVIDER": "anthropic",
    "ANTHROPIC_API_KEY": "",
    "GOOGLE_API_KEY": "",
    "MISTRAL_API_KEY": "",
}


@pytest.fixture
def client():
    made = set(BASE_ENV)
    os.environ.update(BASE_ENV)
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    from app.main import create_app

    c = TestClient(create_app())
    c.headers["Authorization"] = f"Bearer {os.environ['APP_TOKEN']}"
    yield c
    for k in made:
        os.environ.pop(k, None)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def test_dockerfile_ships_personal_api_sdk():
    """The deployed image must include garmin-personal-api, or Personal API reads silently
    degrade to the unofficial login (which needs email/password) and fail."""
    dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
    assert "garmin-personal-api" in dockerfile


def test_all_repository_backends_implement_the_full_protocol():
    """Every Repository protocol member must be implemented by every backend — guards
    against 'works on InMemoryRepository, AttributeError on PostgresRepository'."""
    from app.data.repository import InMemoryRepository, Repository
    from app.data.repository_sql import PostgresRepository, SqliteRepository

    members = getattr(Repository, "__protocol_attrs__", None) or {
        n for n in dir(Repository) if not n.startswith("_")
    }
    assert members, "protocol has no members?"
    for cls in (InMemoryRepository, SqliteRepository, PostgresRepository):
        for name in members:
            impl = getattr(cls, name, None)
            proto = getattr(Repository, name, None)
            assert impl is not None and impl is not proto, (
                f"{cls.__name__} does not implement Repository.{name}"
            )


def test_sqlite_readiness_roundtrip_and_upsert(tmp_path):
    """Readiness CRUD on the durable backend: save, get by day, upsert same day, list order."""
    from app.data.repository_sql import SqliteRepository
    from app.models.readiness import ReadinessEntry

    repo = SqliteRepository(str(tmp_path / "t.db"))
    today = date.today()
    e = repo.save_readiness(ReadinessEntry(user_id=SINGLE_USER_ID, day=today, sleep=4, energy=3))
    assert repo.get_readiness(SINGLE_USER_ID, today.isoformat()) == e
    repo.save_readiness(ReadinessEntry(user_id=SINGLE_USER_ID, day=today, sleep=5, note="better"))
    assert repo.get_readiness(SINGLE_USER_ID, today.isoformat()).sleep == 5
    repo.save_readiness(ReadinessEntry(user_id=SINGLE_USER_ID, day=today - timedelta(days=1), sleep=2))
    days = [str(r.day) for r in repo.list_readiness(SINGLE_USER_ID, limit=14)]
    assert days == [today.isoformat(), (today - timedelta(days=1)).isoformat()]


def test_garmin_sync_status_endpoint_reports_health_and_last_pull(client):
    from app.container import get_container

    r = client.get("/sync/garmin/status")
    assert r.status_code == 200
    body = r.json()
    assert body["key_set"] is False  # keyless test env
    assert "personal_api_sdk" in body
    assert body["last_sync"] is None

    get_container().garmin.record_last_sync(SINGLE_USER_ID, ok=False, detail="boom")
    r = client.get("/sync/garmin/status")
    assert r.status_code == 200
    last = r.json()["last_sync"]
    assert last["ok"] is False and last["detail"] == "boom"

    get_container().settings.garmin_personal_api_key = "test-key"
    assert client.get("/sync/garmin/status").json()["key_set"] is True


def test_scheduler_daily_pull_with_nothing_connected_is_not_a_failure(client):
    """Nothing connected is a state, not an error: the daily pull starts no job and
    records no failure, and the Integrations page lists Garmin as not connected (rather
    than "sync failed" for an account the athlete never linked)."""
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    cont = get_container()
    BackgroundScheduler(cont)._run_daily_pull()
    assert cont.garmin.last_sync_status(SINGLE_USER_ID) is None
    assert cont.sync_jobs.latest(SINGLE_USER_ID) is None
    garmin = next(p for p in client.get("/integrations").json()["providers"] if p["id"] == "garmin")
    assert garmin["state"] == "not_connected"


def test_ingest_endpoint_without_credentials_returns_502_and_records_failure(client):
    """A failing ingest must surface as 502 AND be recorded in last-sync status — never a
    silent dead end."""
    r = client.post("/sync/garmin/ingest", params={"days": 7})
    assert r.status_code == 502
    last = client.get("/sync/garmin/status").json()["last_sync"]
    assert last is not None and last["ok"] is False
    assert "ingest failed" in last["detail"]


def test_scheduler_first_pull_backfills_analyzes_and_builds_profile(client):
    """Fresh connect with existing account history and no plan yet: the first automatic
    pull must ingest the history (not just the last 3 days), run analysis, build the
    profile, and say so in the last-sync detail — instead of surfacing
    '0 observation(s) ingested; no plans to fold into' on the Settings page."""
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    cont = get_container()
    cont.settings.garmin_personal_api_key = "test-key"
    old = date.today() - timedelta(days=120)
    fake = DeterministicGarminAdapter(
        cont.settings, cont.catalog, cont.repo, {old: [("old-1", ActivityKind.strength)]}
    )
    cont.garmin = fake

    BackgroundScheduler(cont)._run_daily_pull()

    last = fake.last_sync_status(SINGLE_USER_ID)
    assert last is not None and last["ok"] is True
    assert "initial backfill" in last["detail"]
    assert "profile built from" in last["detail"]
    assert "no plans to fold into" in last["detail"]
    stored = cont.repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID))
    assert any(o.external_id == "old-1" for o in stored)
    assert fake.is_backfill_complete(SINGLE_USER_ID) is True

    # the profile is actually populated from the ingested history
    from app.coach.profile import ProfileService

    profile = ProfileService(cont.repo).build_profile(SINGLE_USER_ID)
    assert profile.traits

    # the next pull is incremental over the recent window only
    fake.pulled_ranges.clear()
    BackgroundScheduler(cont)._run_daily_pull()
    assert all((e - s).days <= 3 for s, e in fake.pulled_ranges)
    last2 = fake.last_sync_status(SINGLE_USER_ID)
    assert last2 is not None and last2["ok"] is True
    assert "initial backfill" not in last2["detail"]


def test_scheduler_pull_never_blocks_the_event_loop(client):
    """Regression: the first pull at startup does blocking Garmin I/O (including the
    ~12-month backfill on a fresh connect). It must run in a worker thread — otherwise
    uvicorn hangs at 'Waiting for application startup' with the loop blocked."""
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    cont = get_container()
    cont.settings.garmin_personal_api_key = "test-key"
    fake = DeterministicGarminAdapter(cont.settings, cont.catalog, cont.repo, pull_delay=1.5)
    cont.garmin = fake

    async def main():
        sched = BackgroundScheduler(cont)
        task = asyncio.create_task(sched._loop())
        try:
            loop = asyncio.get_running_loop()
            t0 = loop.time()
            await asyncio.sleep(0.3)  # must complete long before the 1.5s pull finishes
            assert loop.time() - t0 < 1.0
            assert fake.pulled_ranges  # the pull did start (in its own thread)
            await asyncio.sleep(1.5)  # let the pull finish
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    asyncio.run(main())
