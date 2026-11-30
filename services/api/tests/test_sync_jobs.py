"""Garmin sync jobs: the UI can follow a sync stage by stage and see how it ended.

No mocks: the real app (TestClient), real repository, real profile/plan code. Only the
Garmin network edge is answered locally, by subclassing the real adapter (as in
tests/test_garmin_sync.py). FastAPI background tasks run before TestClient returns, so a
job started over HTTP has finished by the time the next request reads it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app.coach.sync_jobs import SyncAlreadyRunning, SyncJob, SyncJobRegistry
from app.container import get_container
from app.models import (
    SINGLE_USER_ID,
    ActivityKind,
    ActivitySummary,
    PerformedSet,
    RecoverySnapshot,
    UserModel,
)
from app.models.user import ExperienceLevel

from .test_garmin_sync import DeterministicGarminAdapter, client  # noqa: F401 (fixture)


def _seed_plan(cont, *, started_days_ago: int = 7):
    from app.coach.planner import generate_plan

    user = UserModel(
        user_id=SINGLE_USER_ID, goals=["build muscle"],
        experience_level=ExperienceLevel.intermediate, days_per_week=3, session_minutes=45,
        equipment=["barbell", "dumbbell", "machine", "cable"], constraints_asked=True,
    )
    plan = generate_plan(
        user, cont.catalog, weeks=2, start=date.today() - timedelta(days=started_days_ago)
    )
    cont.repo.save_plan(plan)
    return plan


def _strength(day: date, ext: str, sets: list[PerformedSet]) -> ActivitySummary:
    return ActivitySummary(
        provider="garmin", external_id=ext,
        start=datetime(day.year, day.month, day.day, 7, 0, tzinfo=UTC), day=day,
        kind=ActivityKind.strength, name="strength", exercise_sets=sets,
    )


class ServedGarminAdapter(DeterministicGarminAdapter):
    """Serves full activities (with sets); recovery fails on the listed days."""

    def __init__(self, settings, catalog, repo, activities=(), broken_days=()):
        super().__init__(settings, catalog, repo)
        self.activities = list(activities)
        self.broken_days = set(broken_days)

    def pull_activities(self, start, end):
        self.pulled_ranges.append((start, end))
        return [a for a in self.activities if start <= a.day <= end]

    def pull_recovery(self, day):
        if day in self.broken_days:
            raise RuntimeError("429 Too Many Requests")
        return RecoverySnapshot(provider="garmin", day=day, hrv_ms=45.0, resting_hr=52)


def _stages(job: dict) -> dict[str, dict]:
    return {s["key"]: s for s in job["stages"]}


# ------------------------------------------------------------------ registry unit tests
def test_job_reports_stages_progress_and_outcome():
    job = SyncJob.create("import", SINGLE_USER_ID)
    job.begin("recovery")
    job.add_total("recovery", 4)
    job.advance("recovery", 3)
    d = job.to_dict()
    assert d["state"] == "running"
    assert (_stages(d)["recovery"]["status"], _stages(d)["recovery"]["done"]) == ("running", 3)

    job.warn("one day missing", stage="recovery")
    job.finish("recovery")  # a warned stage stays "warning"
    job.complete("done")
    d = job.to_dict()
    assert d["state"] == "partial"
    assert _stages(d)["recovery"]["status"] == "warning"
    assert _stages(d)["activities"]["status"] == "skipped"  # never started
    assert d["warnings"] == ["one day missing"] and d["finished_at"]


def test_failed_job_marks_where_it_stopped():
    job = SyncJob.create("import", SINGLE_USER_ID)
    job.begin("activities")
    job.fail("Garmin rejected the login")
    d = job.to_dict()
    assert d["state"] == "failed" and d["error"] == "Garmin rejected the login"
    assert _stages(d)["activities"]["status"] == "error"
    assert _stages(d)["recovery"]["status"] == "pending"


def test_registry_allows_one_running_job_per_user():
    reg = SyncJobRegistry()
    first = reg.start("import", SINGLE_USER_ID)
    with pytest.raises(SyncAlreadyRunning) as running:
        reg.start("push", SINGLE_USER_ID)
    assert running.value.job is first
    first.complete("ok")
    second = reg.start("push", SINGLE_USER_ID)
    assert reg.latest(SINGLE_USER_ID) is second and reg.get(first.id) is first


def test_a_busy_hour_for_others_does_not_hide_your_job():
    reg = SyncJobRegistry()
    mine = reg.start("import", "ana")
    for i in range(50):  # everyone else syncs a lot while Ana's job is still running
        reg.start("import", f"user-{i}").complete("ok")
    assert reg.get(mine.id) is mine and reg.latest("ana") is mine
    mine.complete("ok")
    later = []
    for _ in range(SyncJobRegistry._KEEP):
        later.append(reg.start("import", "ana"))
        later[-1].complete("ok")
    assert reg.get(mine.id) is None, "each person keeps only their last few"
    assert reg.latest("ana") is later[-1]


# ------------------------------------------------------------------ import over HTTP
def test_import_job_runs_every_stage_and_matches_the_plan(client):  # noqa: F811
    from app.container import get_container

    cont = get_container()
    plan = _seed_plan(cont)
    sess = next(s for s in plan.all_sessions() if s.date < date.today())
    presc = sess.prescriptions[0]
    sets = [PerformedSet(exercise_name=presc.display_name.lower(), reps=8, weight_kg=60.0)]
    cont.settings.garmin_personal_api_key = "test-key"
    cont.garmin = ServedGarminAdapter(
        cont.settings, cont.catalog, cont.repo, [_strength(sess.date, "a-1", sets)]
    )

    r = client.post("/sync/garmin/jobs", params={"kind": "import", "plan_id": plan.id, "days": 7})
    assert r.status_code == 202, r.text
    assert r.json()["state"] == "running"

    job = client.get("/sync/garmin/jobs/latest").json()
    assert job["id"] == r.json()["id"]
    assert job["state"] == "succeeded", job
    st = _stages(job)
    assert [s["key"] for s in job["stages"]] == ["activities", "recovery", "plan", "profile", "coach"]
    assert job["kind"] == "sync"  # the older "import" runs the two-way sync
    assert st["activities"]["status"] == "done" and "1 new activity" in st["activities"]["detail"]
    assert (st["recovery"]["done"], st["recovery"]["total"]) == (8, 8)
    assert st["plan"]["status"] == "done" and "1 workout matched" in st["plan"]["detail"]
    assert st["profile"]["status"] == "done"
    assert st["coach"]["status"] == "skipped"  # no LLM key in this suite
    assert "1 workout matched to your plan" in job["summary"]
    assert client.get(f"/sync/garmin/jobs/{job['id']}").json()["state"] == "succeeded"

    # the workout landed in the plan and the outcome is the durable last-sync record
    stored = cont.repo.get_plan(plan.id)
    assert stored is not None
    assert next(s for s in stored.all_sessions() if s.id == sess.id).status.value == "done"
    last = client.get("/sync/garmin/status").json()["last_sync"]
    assert last["ok"] is True and "1 workout matched" in last["detail"]


@pytest.mark.logged_errors_expected
def test_missing_recovery_days_finish_as_partial_with_a_warning(client):  # noqa: F811
    from app.container import get_container

    cont = get_container()
    today = date.today()
    cont.settings.garmin_personal_api_key = "test-key"
    cont.garmin = ServedGarminAdapter(
        cont.settings, cont.catalog, cont.repo,
        broken_days={today - timedelta(days=1), today - timedelta(days=2)},
    )

    client.post("/sync/garmin/jobs", params={"kind": "import", "days": 5})
    job = client.get("/sync/garmin/jobs/latest").json()

    assert job["state"] == "partial"
    st = _stages(job)
    assert st["recovery"]["status"] == "warning"
    assert st["plan"]["status"] == "skipped" and st["plan"]["detail"] == "No plan yet"
    assert len(job["warnings"]) == 1
    assert "missing for 2 of 6 days" in job["warnings"][0]
    assert "busy right now" in job["warnings"][0]  # explained, not a raw exception


def test_sync_with_nothing_connected_says_so(client):  # noqa: F811
    r = client.post("/sync/jobs", params={"kind": "import", "days": 3})
    assert r.status_code == 409
    assert "Integrations" in r.json()["detail"]
    assert client.get("/sync/jobs/latest").json() is None  # no job, no failure recorded
    r = client.post("/sync/jobs", params={"kind": "push", "plan_id": _seed_plan(get_container()).id})
    assert r.status_code == 409 and "send workouts" in r.json()["detail"]


@pytest.mark.logged_errors_expected
def test_import_that_cannot_log_in_fails_with_a_plain_reason(client):  # noqa: F811
    """Connected (a key is set) but Garmin can't be reached with it: the job fails at the
    activities stage with a plain reason, and the failure is the last-sync record."""
    get_container().settings.garmin_personal_api_key = "test-key"
    r = client.post("/sync/jobs", params={"kind": "import", "days": 3})
    assert r.status_code == 202
    job = client.get("/sync/jobs/latest").json()
    assert job["state"] == "failed"
    st = _stages(job)
    assert st["activities"]["status"] == "error"
    assert st["recovery"]["status"] == "pending"  # shows exactly where it stopped
    assert job["error"] and "GARMIN_" not in job["error"]
    last = client.get("/sync/garmin/status").json()["last_sync"]
    assert last["ok"] is False and "sync failed" in last["detail"]


def test_manual_import_keeps_the_completed_backfill(client):  # noqa: F811
    """Regression: an ad-hoc import advanced the cursors with backfill_complete=False,
    so the next scheduled pull re-ran the whole ~12-month backfill."""
    from app.container import get_container

    cont = get_container()
    cont.settings.garmin_personal_api_key = "test-key"
    cont.garmin = ServedGarminAdapter(cont.settings, cont.catalog, cont.repo)
    cont.garmin.sync_with_backfill(SINGLE_USER_ID, days=30)
    assert cont.garmin.is_backfill_complete(SINGLE_USER_ID)

    client.post("/sync/garmin/jobs", params={"kind": "import", "days": 3})
    assert client.get("/sync/garmin/jobs/latest").json()["state"] == "succeeded"
    assert cont.garmin.is_backfill_complete(SINGLE_USER_ID)


def test_unknown_plan_and_job_are_404(client):  # noqa: F811
    assert client.post("/sync/garmin/jobs", params={"plan_id": "nope"}).status_code == 404
    assert client.post("/sync/garmin/jobs", params={"kind": "push"}).status_code == 422
    assert client.get("/sync/garmin/jobs/nope").status_code == 404
    assert client.get("/sync/garmin/jobs/latest").json() is None


# ------------------------------------------------------------------ push over HTTP
class LibraryGarminAdapter(DeterministicGarminAdapter):
    """Logged in to the working in-memory Garmin workout library from
    tests/test_garmin_push.py; the rolling-window pusher runs for real."""

    def __init__(self, settings, catalog, repo, library):
        super().__init__(settings, catalog, repo)
        self.library = library

    def _login(self):
        return self.library


def _push_settings(cont, **kw):
    cont.settings.garmin_push_pause_seconds = 0.0
    cont.settings.garmin_push_backoff_seconds = 0.0
    # Sending needs an account login (the read-only key can't write).
    cont.settings.garmin_email = "athlete@example.com"
    cont.settings.garmin_password = "x"
    for k, v in kw.items():
        setattr(cont.settings, k, v)


def test_push_job_reports_progress_and_queued_sessions(client):  # noqa: F811
    from app.container import get_container

    from .test_garmin_push import GarminLibrary

    cont = get_container()
    _push_settings(cont, garmin_max_app_workouts=3)
    plan = _seed_plan(cont, started_days_ago=-1)  # every session upcoming
    lib = GarminLibrary()
    cont.garmin = LibraryGarminAdapter(cont.settings, cont.catalog, cont.repo, lib)

    r = client.post("/sync/garmin/jobs", params={"kind": "push", "plan_id": plan.id})
    assert r.status_code == 202
    job = client.get("/sync/garmin/jobs/latest").json()
    up = _stages(job)["upload"]
    n = len(plan.all_sessions())
    assert job["kind"] == "push" and job["state"] == "succeeded", job
    assert (up["done"], up["total"]) == (3, 3)
    assert up["detail"] == f"3/3 sent · {n - 3} queued for later"
    assert len(lib.scheduled_dates()) == 3


def test_push_job_fails_when_nothing_was_sent(client):  # noqa: F811
    from app.container import get_container

    from .test_garmin_push import GarminLibrary

    cont = get_container()
    _push_settings(cont)
    plan = _seed_plan(cont, started_days_ago=-1)
    lib = GarminLibrary(capacity=0)  # Garmin refuses every upload
    cont.garmin = LibraryGarminAdapter(cont.settings, cont.catalog, cont.repo, lib)

    client.post("/sync/garmin/jobs", params={"kind": "push", "plan_id": plan.id})
    job = client.get("/sync/garmin/jobs/latest").json()
    assert job["state"] == "failed" and job["error"], job
    assert _stages(job)["upload"]["status"] == "error"


# ------------------------------------------------------------------ scheduled pull
def test_scheduled_pull_is_visible_as_a_job(client):  # noqa: F811
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    cont = get_container()
    cont.settings.garmin_personal_api_key = "test-key"
    cont.garmin = ServedGarminAdapter(cont.settings, cont.catalog, cont.repo)

    BackgroundScheduler(cont)._run_daily_pull()

    job = client.get("/sync/garmin/jobs/latest").json()
    assert job["trigger"] == "scheduled"
    assert job["state"] == "succeeded", job
    st = _stages(job)
    assert st["activities"]["status"] == "done"
    assert st["recovery"]["total"] > 300  # first pull = the bounded ~12-month backfill
    assert st["recovery"]["done"] == st["recovery"]["total"]
    assert st["plan"]["status"] == "skipped"

    # while one runs, a second one does not start in parallel
    running = cont.sync_jobs.start("import", SINGLE_USER_ID)
    BackgroundScheduler(cont)._run_daily_pull()
    assert cont.sync_jobs.latest(SINGLE_USER_ID) is running


def test_daily_pulls_after_the_backfill_stay_incremental(client):  # noqa: F811
    """Regression (redeploy 're-reads everything'): every incremental daily pull advanced
    the cursors with backfill_complete=False, so the pull after it — e.g. the one a
    redeploy runs at startup — re-ran the full ~12-month backfill."""
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    cont = get_container()
    cont.settings.garmin_personal_api_key = "test-key"
    fake = ServedGarminAdapter(cont.settings, cont.catalog, cont.repo)
    cont.garmin = fake

    BackgroundScheduler(cont)._run_daily_pull()  # first connect: the backfill
    assert fake.is_backfill_complete(SINGLE_USER_ID)
    for _ in range(3):  # later days / redeploys
        fake.pulled_ranges.clear()
        BackgroundScheduler(cont)._run_daily_pull()
        assert fake.pulled_ranges and all((e - s).days <= 3 for s, e in fake.pulled_ranges)
        assert fake.is_backfill_complete(SINGLE_USER_ID)


def test_push_during_an_import_is_refused_out_loud(client):  # noqa: F811
    """Regression: a push tapped while an import ran got the import job back (200) and
    was dropped without a word."""
    from app.container import get_container

    cont = get_container()
    plan = _seed_plan(cont, started_days_ago=-1)
    running = cont.sync_jobs.start("import", SINGLE_USER_ID)

    r = client.post("/sync/garmin/jobs", params={"kind": "push", "plan_id": plan.id})
    assert r.status_code == 409, r.text
    assert "Busy with a sync" in r.json()["detail"]

    # a double tap of the same kind still attaches to the running job
    again = client.post("/sync/garmin/jobs", params={"kind": "import"})
    assert again.status_code == 200 and again.json()["id"] == running.id


def test_push_job_can_send_a_single_workout(client):  # noqa: F811
    from app.container import get_container

    from .test_garmin_push import GarminLibrary

    cont = get_container()
    _push_settings(cont, garmin_max_app_workouts=7)
    plan = _seed_plan(cont, started_days_ago=-1)
    one = plan.all_sessions()[2]
    lib = GarminLibrary()
    cont.garmin = LibraryGarminAdapter(cont.settings, cont.catalog, cont.repo, lib)

    r = client.post(
        "/sync/garmin/jobs",
        params={"kind": "push", "plan_id": plan.id, "session_id": one.id},
    )
    assert r.status_code == 202, r.text
    assert r.json()["session_id"] == one.id
    job = client.get("/sync/garmin/jobs/latest").json()
    assert job["state"] == "succeeded", job
    assert job["summary"] == "1 workout on your watch"
    assert lib.scheduled_dates() == [one.date.isoformat()]

    bad = client.post(
        "/sync/garmin/jobs", params={"kind": "push", "plan_id": plan.id, "session_id": "nope"}
    )
    assert bad.status_code == 404


def test_a_single_workout_refused_by_garmin_fails_the_job(client):  # noqa: F811
    """Regression: the per-session "Send to Garmin" toasted success whatever Garmin said."""
    from app.container import get_container

    from .test_garmin_push import GarminLibrary

    cont = get_container()
    _push_settings(cont)
    plan = _seed_plan(cont, started_days_ago=-1)
    lib = GarminLibrary(capacity=0)
    cont.garmin = LibraryGarminAdapter(cont.settings, cont.catalog, cont.repo, lib)

    client.post("/sync/garmin/jobs", params={
        "kind": "push", "plan_id": plan.id, "session_id": plan.all_sessions()[0].id,
    })
    job = client.get("/sync/garmin/jobs/latest").json()
    assert job["state"] == "failed" and "full" in job["error"], job


# ------------------------------------------------------------------ the two-way Sync
class TwoWayGarminAdapter(ServedGarminAdapter):
    """Serves activities and recovery like `ServedGarminAdapter` and receives workouts in
    the working in-memory Garmin library (the rolling-window pusher runs for real)."""

    def __init__(self, settings, catalog, repo, library, activities=()):
        super().__init__(settings, catalog, repo, activities)
        self.library = library
        self.recovery_days: list[date] = []

    def pull_recovery(self, day):
        self.recovery_days.append(day)
        return super().pull_recovery(day)

    def _login(self):
        return self.library


def _two_way(cont, *, activities=(), max_workouts=3):
    from .test_garmin_push import GarminLibrary

    # The app dates sessions in the athlete's zone (settings.tz, Paris by default) while
    # these tests seed with date.today(): from 23:00 UTC Paris is already tomorrow, so
    # today's session counted as past and both tests failed every night before midnight.
    _push_settings(cont, garmin_max_app_workouts=max_workouts, tz="UTC")
    lib = GarminLibrary()
    cont.garmin = TwoWayGarminAdapter(cont.settings, cont.catalog, cont.repo, lib, activities)
    return lib


def test_one_sync_pulls_then_brings_the_watch_up_to_date(client):  # noqa: F811
    cont = get_container()
    plan = _seed_plan(cont)
    sess = next(s for s in plan.all_sessions() if s.date < date.today())
    sets = [PerformedSet(exercise_name=sess.prescriptions[0].display_name.lower(), reps=8, weight_kg=60.0)]
    lib = _two_way(cont, activities=[_strength(sess.date, "a-1", sets)])

    r = client.post("/sync/jobs", params={"plan_id": plan.id})  # kind defaults to the two-way sync
    assert r.status_code == 202, r.text
    job = client.get("/sync/jobs/latest").json()
    assert job["kind"] == "sync" and job["state"] == "succeeded", job
    assert [s["key"] for s in job["stages"]][-1] == "send"
    st = _stages(job)
    assert st["plan"]["status"] == "done" and st["send"]["status"] == "done"
    assert "3 workouts updated" in st["send"]["detail"]
    assert "1 workout matched to your plan" in job["summary"]
    assert "3 workouts updated on your watch" in job["summary"]
    upcoming = sorted(s.date.isoformat() for s in plan.all_sessions() if s.date >= date.today())[:3]
    assert lib.scheduled_dates() == upcoming


def test_a_second_sync_reads_only_whats_new_and_resends_nothing(client):  # noqa: F811
    cont = get_container()
    plan = _seed_plan(cont)
    lib = _two_way(cont)

    client.post("/sync/jobs", params={"plan_id": plan.id, "days": 30})
    assert client.get("/sync/jobs/latest").json()["state"] == "succeeded"
    first_reads = len(cont.garmin.recovery_days)
    assert first_reads == 31
    uploads = lib.calls.count("upload")
    assert uploads == 3

    cont.garmin.pulled_ranges.clear()
    cont.garmin.recovery_days.clear()
    client.post("/sync/jobs", params={"plan_id": plan.id, "days": 30})
    job = client.get("/sync/jobs/latest").json()
    assert job["state"] == "succeeded", job
    # only the few days around the last sync are read again...
    assert all((e - s).days <= 3 for s, e in cont.garmin.pulled_ranges)
    assert len(cont.garmin.recovery_days) == 4
    # ...nothing new to match or learn from, and the watch already holds the plan
    st = _stages(job)
    assert st["plan"]["status"] == "skipped" and st["profile"]["status"] == "skipped"
    assert st["send"]["detail"].startswith("Already up to date")
    assert lib.calls.count("upload") == uploads and "delete" not in lib.calls
    assert job["summary"] == "Everything's up to date"


def test_a_sync_resends_only_the_workout_that_changed(client):  # noqa: F811
    from app.coach import plan_service

    cont = get_container()
    plan = _seed_plan(cont, started_days_ago=-1)
    lib = _two_way(cont)
    client.post("/sync/jobs", params={"plan_id": plan.id})
    assert lib.calls.count("upload") == 3

    first = min(plan.all_sessions(), key=lambda s: s.date)

    def _edit(p):
        s = next(x for x in p.all_sessions() if x.id == first.id)
        s.prescriptions[0].sets += 1

    plan_service.update_plan(cont.repo, plan.id, _edit)
    client.post("/sync/jobs", params={"plan_id": plan.id})
    job = client.get("/sync/jobs/latest").json()
    assert job["state"] == "succeeded", job
    assert lib.calls.count("upload") == 4  # just the edited one, replacing its old copy
    assert lib.calls.count("delete") == 1
    assert job["summary"] == "1 workout updated on your watch"
    assert len(lib.scheduled_dates()) == 3


def test_sync_without_a_watch_has_no_send_step(client):  # noqa: F811
    cont = get_container()
    plan = _seed_plan(cont)
    cont.settings.garmin_personal_api_key = "test-key"  # read-only: can't receive workouts
    cont.garmin = ServedGarminAdapter(cont.settings, cont.catalog, cont.repo)
    client.post("/sync/jobs", params={"plan_id": plan.id})
    job = client.get("/sync/jobs/latest").json()
    assert job["state"] == "succeeded", job
    assert "send" not in _stages(job)


def test_tapping_sync_during_the_scheduled_pull_attaches_to_it(client):  # noqa: F811
    cont = get_container()
    cont.settings.garmin_personal_api_key = "test-key"
    cont.garmin = ServedGarminAdapter(cont.settings, cont.catalog, cont.repo)
    running = cont.sync_jobs.start("import", SINGLE_USER_ID, trigger="scheduled")
    r = client.post("/sync/jobs")
    assert r.status_code == 200 and r.json()["id"] == running.id
