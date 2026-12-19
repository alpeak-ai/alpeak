"""Sync jobs: the UI can follow a sync stage by stage and see how it ended.

No mocks: the real app (TestClient), real repository, real profile/plan code; the data
comes in through the phone app's real upload API (tests/sources.py). FastAPI background
tasks run before TestClient returns, so a job started over HTTP has finished by the time
the next request reads it.

Sending workouts to a watch (the sync's "send" step) has no provider until Garmin's
Training API is connected; the step's absence is checked here.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app import clock
from app.coach.sync_jobs import SyncAlreadyRunning, SyncJob, SyncJobRegistry
from app.container import get_container
from app.models import SINGLE_USER_ID, UserModel
from app.models.user import ExperienceLevel

from .sources import client, nights, upload, workout  # noqa: F401 (fixture)


def _seed_plan(cont, *, started_days_ago: int = 7):
    from app.coach.planner import generate_plan

    user = UserModel(
        user_id=SINGLE_USER_ID, goals=["build muscle"],
        experience_level=ExperienceLevel.intermediate, days_per_week=3, session_minutes=45,
        equipment=["barbell", "dumbbell", "machine", "cable"], constraints_asked=True,
    )
    plan = generate_plan(
        user, cont.catalog, weeks=2, start=clock.today() - timedelta(days=started_days_ago)
    )
    cont.repo.save_plan(plan)
    return plan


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


# ------------------------------------------------------------------ sync over HTTP
def test_sync_job_runs_every_stage_and_matches_the_plan(client):  # noqa: F811
    from app.container import get_container

    cont = get_container()
    plan = _seed_plan(cont)
    sess = next(s for s in plan.all_sessions() if s.date < clock.today())
    upload(client, workouts=[workout(sess.date, "a-1")], days=nights(8))

    r = client.post("/sync/jobs", params={"kind": "import", "plan_id": plan.id, "days": 7})
    assert r.status_code == 202, r.text
    assert r.json()["state"] == "running"

    job = client.get("/sync/jobs/latest").json()
    assert job["id"] == r.json()["id"]
    assert job["state"] == "succeeded", job
    st = _stages(job)
    assert [s["key"] for s in job["stages"]] == ["activities", "recovery", "plan", "profile", "coach"]
    assert job["kind"] == "sync"  # the older "import" runs the same sync
    assert st["activities"]["status"] == "done"
    assert st["plan"]["status"] == "done" and "1 workout matched" in st["plan"]["detail"]
    assert st["profile"]["status"] == "done"
    assert st["coach"]["status"] == "skipped"  # no LLM key in this suite
    assert "send" not in st  # nothing connected can receive workouts
    assert "1 workout matched to your plan" in job["summary"]
    assert client.get(f"/sync/jobs/{job['id']}").json()["state"] == "succeeded"

    # the workout landed in the plan
    stored = cont.repo.get_plan(plan.id)
    assert stored is not None
    assert next(s for s in stored.all_sessions() if s.id == sess.id).status.value == "done"


def test_a_second_sync_with_nothing_new_changes_nothing(client):  # noqa: F811
    cont = get_container()
    plan = _seed_plan(cont)
    sess = next(s for s in plan.all_sessions() if s.date < clock.today())
    upload(client, workouts=[workout(sess.date, "a-1")], days=nights(8))
    client.post("/sync/jobs", params={"plan_id": plan.id})
    assert client.get("/sync/jobs/latest").json()["state"] == "succeeded"
    version = cont.repo.get_plan(plan.id).version

    client.post("/sync/jobs", params={"plan_id": plan.id})
    job = client.get("/sync/jobs/latest").json()
    assert job["state"] == "succeeded", job
    st = _stages(job)
    assert st["plan"]["detail"] == "No new workouts to match"
    assert st["profile"]["status"] == "skipped"
    assert job["summary"] == "Everything's up to date"
    assert cont.repo.get_plan(plan.id).version == version


def test_sync_with_nothing_connected_says_so(client):  # noqa: F811
    r = client.post("/sync/jobs", params={"kind": "import", "days": 3})
    assert r.status_code == 409
    assert "Connected apps" in r.json()["detail"]
    assert client.get("/sync/jobs/latest").json() is None  # no job, no failure recorded
    r = client.post("/sync/jobs", params={"kind": "push", "plan_id": _seed_plan(get_container()).id})
    assert r.status_code == 409 and "send workouts" in r.json()["detail"]


def test_unknown_plan_and_job_are_404(client):  # noqa: F811
    assert client.post("/sync/jobs", params={"plan_id": "nope"}).status_code == 404
    assert client.post("/sync/jobs", params={"kind": "push"}).status_code == 422
    assert client.get("/sync/jobs/nope").status_code == 404
    assert client.get("/sync/jobs/latest").json() is None


# ------------------------------------------------------------------ scheduled pull
def test_scheduled_pull_is_visible_as_a_job(client):  # noqa: F811
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    cont = get_container()
    upload(client, workouts=[workout(clock.today() - timedelta(days=2), "w-1")], days=nights(5))

    BackgroundScheduler(cont)._run_daily_pull()

    job = client.get("/sync/jobs/latest").json()
    assert job["trigger"] == "scheduled"
    assert job["state"] == "succeeded", job
    st = _stages(job)
    assert st["activities"]["status"] == "done"
    assert st["plan"]["status"] == "skipped"

    # while one runs, a second one does not start in parallel
    running = cont.sync_jobs.start("import", SINGLE_USER_ID)
    BackgroundScheduler(cont)._run_daily_pull()
    assert cont.sync_jobs.latest(SINGLE_USER_ID) is running


def test_push_during_a_sync_is_refused_out_loud(client):  # noqa: F811
    """Regression: a push tapped while an import ran got the import job back (200) and
    was dropped without a word."""
    from app.container import get_container

    cont = get_container()
    plan = _seed_plan(cont, started_days_ago=-1)
    running = cont.sync_jobs.start("import", SINGLE_USER_ID)

    r = client.post("/sync/jobs", params={"kind": "push", "plan_id": plan.id})
    assert r.status_code == 409, r.text
    assert "Busy with a sync" in r.json()["detail"]

    # a double tap of the same kind still attaches to the running job
    again = client.post("/sync/jobs", params={"kind": "import"})
    assert again.status_code == 200 and again.json()["id"] == running.id


def test_tapping_sync_during_the_scheduled_pull_attaches_to_it(client):  # noqa: F811
    cont = get_container()
    upload(client, days=nights(2))
    running = cont.sync_jobs.start("import", SINGLE_USER_ID, trigger="scheduled")
    r = client.post("/sync/jobs")
    assert r.status_code == 200 and r.json()["id"] == running.id
