"""The pull→fold (provider-neutral: whatever a source brought in is matched into the plan),
the daily pull over connected sources, and deploy-wiring guards.

No mocks anywhere: the fold runs on real model objects; the wiring tests run the real app
(TestClient) and the real scheduler entrypoint, with data uploaded through the phone
app's real upload API (tests/sources.py).
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, date, datetime, timedelta

from app.data.exercise_db import get_catalog
from app.data.observation import ObservationQuery
from app.models import (
    SINGLE_USER_ID,
    ActivityKind,
    ActivitySummary,
    PerformedSet,
    UserModel,
)
from app.models.user import ExperienceLevel

from .sources import client, upload, workout  # noqa: F401 (fixture)


# ------------------------------------------------------------------ pull → fold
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


# ------------------------------------------------------------------ deploy wiring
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


def test_scheduler_daily_pull_with_nothing_connected_is_not_a_failure(client):  # noqa: F811
    """Nothing connected is a state, not an error: the daily pull starts no job and
    records no failure, and the Integrations page lists the stores as not connected."""
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    cont = get_container()
    BackgroundScheduler(cont)._run_daily_pull()
    assert cont.sync_jobs.latest(SINGLE_USER_ID) is None
    providers = client.get("/integrations").json()["providers"]
    assert providers and all(p["state"] == "not_connected" for p in providers)
    assert "garmin" not in {p["id"] for p in providers}  # Garmin's program isn't set up here


def test_scheduler_first_pull_analyzes_and_builds_profile(client):  # noqa: F811
    """Fresh connect with history and no plan yet: the first automatic pull brings in what
    the phone sent, runs the analysis, builds the profile, and says so in the last-sync
    detail, instead of '0 observation(s) ingested; no plans to fold into'."""
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    cont = get_container()
    old = date.today() - timedelta(days=60)
    upload(client, workouts=[workout(old + timedelta(days=i * 2), f"old-{i}") for i in range(12)])

    BackgroundScheduler(cont)._run_daily_pull()

    job = cont.sync_jobs.latest(SINGLE_USER_ID)
    assert job is not None and job.to_dict()["state"] == "succeeded", job.to_dict()
    stored = cont.repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID))
    assert any(o.external_id == "old-0" for o in stored)
    store = next(p for p in cont.phone_health if p.name == "health_connect")
    last = store.last_sync_status(SINGLE_USER_ID)
    assert last is not None and last["ok"] is True

    from app.coach.profile import ProfileService

    assert ProfileService(cont.repo).build_profile(SINGLE_USER_ID).traits


def test_scheduler_pull_never_blocks_the_event_loop(client, monkeypatch):  # noqa: F811
    """Regression: the first pull at startup can be slow (reading months of history, a
    slow database). It must run in a worker thread, or uvicorn hangs at 'Waiting for
    application startup' with the loop blocked."""
    import app.scheduler
    from app.container import get_container
    # The pull is due at any hour (the upload below counts as a sync, so before the
    # daily pull hour nothing would be due and the test would fail between 0:00 and then).
    monkeypatch.setattr(app.scheduler, "_PULL_HOUR", 0)
    from app.integrations.phone_health import PhoneHealthProvider
    from app.scheduler import BackgroundScheduler

    cont = get_container()
    upload(client, workouts=[workout(date.today() - timedelta(days=1), "w-1")])
    started: list[float] = []

    class SlowStore(PhoneHealthProvider):
        """The real store, reading its data slowly (time.sleep: blocking I/O)."""

        def pull_and_store_observations(self, *args, **kwargs):
            started.append(time.monotonic())
            time.sleep(1.5)
            return super().pull_and_store_observations(*args, **kwargs)

    cont.phone_health = [SlowStore("health_connect", "Health Connect", "android",
                                   hrv_method="rmssd", repo=lambda: cont.repo)]

    async def main():
        sched = BackgroundScheduler(cont)
        task = asyncio.create_task(sched._loop())
        try:
            loop = asyncio.get_running_loop()
            t0 = loop.time()
            await asyncio.sleep(0.3)  # must complete long before the 1.5s read finishes
            assert loop.time() - t0 < 1.0
            assert started  # the pull did start (in its own thread)
            await asyncio.sleep(1.5)  # let the pull finish
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    asyncio.run(main())
