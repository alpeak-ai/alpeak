"""What came in from a watch or phone shows on the plan (app/coach/activity_feed.py,
GET /activities) and in the sync's own report (SyncJob.activities).

No mocks: the real app over HTTP, the phone store's upload, the real sync job, matcher and
repository.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app import clock
from app.container import get_container
from app.data.observation import activity_to_observations
from app.models import ActivityKind, ActivitySummary, SessionStatus

from .sources import client  # noqa: F401 (fixture)
from .test_phone_health import U, _garmin_stored, _phone_workout, _plan


def _legs_day_ahead(plan):
    """An upcoming open workout that trains the legs, and the day before it."""
    cat = get_container().catalog
    for s in plan.all_sessions():
        # Two days out at least: the day before it must still be ahead of today.
        if s.date <= clock.today() + timedelta(days=1) or s.status != SessionStatus.planned:
            continue
        muscles = {m for p in s.prescriptions if (ex := cat.get(p.exercise_id)) for m in ex.primary_muscles or []}
        if "quadriceps" in muscles:
            return s
    raise AssertionError("no legs workout ahead")


def test_imported_workouts_show_on_the_plan_with_what_they_changed(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    done_day = next(s for s in plan.all_sessions() if s.date < clock.today()).date
    legs = _legs_day_ahead(plan)
    client.post("/integrations/health_connect/connect")
    r = client.post("/integrations/health_connect/upload", json={"workouts": [
        _phone_workout(done_day, wid="hc-lift"),
        # An hour-long run the day before a legs workout (in the future: uploads are
        # what the phone has, the feed doesn't judge dates).
        _phone_workout(legs.date - timedelta(days=1), 7, 60, wid="hc-run", sport="running"),
        # A short walk: loads nothing worth planning around.
        _phone_workout(done_day, 12, 25, wid="hc-walk", sport="walking"),
    ]})
    assert r.status_code == 200, r.text

    assert client.post("/sync/jobs", params={"kind": "sync", "plan_id": plan.id, "days": 14}).status_code == 202
    job = client.get("/sync/jobs/latest").json()
    assert job["state"] in ("succeeded", "partial"), job
    names = {a["name"] for a in job["activities"]}
    # The sync reads up to today: the run (ahead, in this test) isn't part of it.
    assert names == {"Traditional strength training", "Walking"}
    assert all(a["source"] == "Health Connect" for a in job["activities"])

    start = min(s.date for s in plan.all_sessions())
    end = max(s.date for s in plan.all_sessions())
    feed = client.get("/activities", params={"start": start.isoformat(), "end": end.isoformat(),
                                             "plan_id": plan.id}).json()["activities"]
    by_id = {a["id"]: a for a in feed}
    lift = by_id["health_connect:hc-lift"]
    matched = next(s for s in cont.repo.get_plan(plan.id).all_sessions() if s.activity_id == "hc-lift")
    assert lift["session_id"] == matched.id and lift["overlap"] is None
    assert lift["source_name"] == "Health Connect" and lift["minutes"] == 50 and lift["kind"] == "strength"
    run = by_id["health_connect:hc-run"]
    assert run["session_id"] is None
    assert run["overlap"]["session_id"] == legs.id and "quadriceps" in run["overlap"]["muscles"]
    walk = by_id["health_connect:hc-walk"]
    assert walk["session_id"] is None and walk["overlap"] is None
    # Newest first.
    assert [a["start"] for a in feed] == sorted((a["start"] for a in feed), reverse=True)


def test_each_workout_once_and_no_in_app_logs(client):  # noqa: F811
    cont = get_container()
    day = clock.today() - timedelta(days=2)
    _garmin_stored(cont, day)
    client.post("/integrations/health_connect/connect")
    # Garmin's copy in the phone store is the same workout.
    client.post("/integrations/health_connect/upload",
                json={"workouts": [_phone_workout(day, 18, 48, offset="+00:00", wid="hc-copy")]})
    cont.repo.add_observations(activity_to_observations(ActivitySummary(
        provider="manual", external_id="log-1", day=day, kind=ActivityKind.strength,
        start=datetime(day.year, day.month, day.day, 9, tzinfo=UTC), name="Logged in the app",
    ), U))
    feed = client.get("/activities").json()["activities"]
    assert [a["id"] for a in feed] == [f"garmin:g-{day.isoformat()}"]
    assert feed[0]["session_id"] is None and feed[0]["overlap"] is None


def test_someone_elses_plan_is_not_found(client):  # noqa: F811
    assert client.get("/activities", params={"plan_id": "nope"}).status_code == 404
    assert client.get("/activities", params={"start": "2026-02-01", "end": "2026-01-01"}).status_code == 422


def _sync(client, plan):  # noqa: F811
    assert client.post("/sync/jobs", params={"kind": "sync", "plan_id": plan.id, "days": 14}).status_code == 202
    assert client.get("/sync/jobs/latest").json()["state"] in ("succeeded", "partial")


def _upload(client, *workouts):  # noqa: F811
    client.post("/integrations/health_connect/connect")
    assert client.post("/integrations/health_connect/upload", json={"workouts": list(workouts)}).status_code == 200


def _ids(client):  # noqa: F811
    return [a["id"] for a in client.get("/activities").json()["activities"]]


def test_a_deleted_workout_reopens_its_plan_workout_and_never_comes_back(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    day = next(s for s in plan.all_sessions() if s.date < clock.today()).date
    # An id that starts like the deleted one's is another workout: it stays.
    lift, other = _phone_workout(day, wid="hc-1"), _phone_workout(day, 12, 25, wid="hc-12", sport="cycling")
    _upload(client, lift, other)
    _sync(client, plan)
    counted = next(s for s in cont.repo.get_plan(plan.id).all_sessions() if s.activity_id == "hc-1")
    assert counted.status == SessionStatus.done

    assert client.delete("/activities/health_connect:hc-1").status_code == 204
    for again in (False, True):
        if again:  # the phone sends its whole window at each sync
            _upload(client, lift, other)
            _sync(client, plan)
        s = cont.repo.get_plan(plan.id).find_session(counted.id)
        assert s.status == SessionStatus.planned and s.activity_id is None
        assert _ids(client) == ["health_connect:hc-12"]
    assert "hc-1" not in {o["external_id"] for o in client.get("/me/export").json()["workouts_and_health"]}
    assert client.delete("/activities/health_connect:hc-1").status_code == 404


def test_deleting_the_watch_workout_hides_the_phones_copy_too(client):  # noqa: F811
    cont = get_container()
    day = clock.today() - timedelta(days=2)
    _garmin_stored(cont, day)
    copy = _phone_workout(day, 18, 48, offset="+00:00", wid="hc-copy")
    _upload(client, copy)
    plan = _plan(cont)
    assert client.delete(f"/activities/garmin:g-{day.isoformat()}").status_code == 204
    _garmin_stored(cont, day)  # Garmin sends it again
    _upload(client, copy)
    _sync(client, plan)
    assert _ids(client) == []
    assert not any(s.activity_id for s in cont.repo.get_plan(plan.id).all_sessions())


def test_what_was_logged_by_hand_stays_when_the_import_is_deleted(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont)
    session = next(s for s in plan.all_sessions() if s.date < clock.today())
    r = client.post(f"/plans/{plan.id}/sessions/{session.id}/log", json={
        "entries": [{"prescription_id": session.prescriptions[0].id, "sets": 3, "reps": 8, "weight_kg": 40}],
        "mark_done": True})
    assert r.status_code == 200, r.text
    cont.repo.add_observations(activity_to_observations(ActivitySummary(
        provider="garmin", external_id="g-1", day=session.date, kind=ActivityKind.strength,
        start=datetime(session.date.year, session.date.month, session.date.day, 18, tzinfo=UTC),
        duration_seconds=3000, name="Strength"), U))

    def _claim(p):
        p.find_session(session.id).activity_id = "g-1"
        p.version += 1

    from app.coach import plan_service

    plan_service.update_plan(cont.repo, plan.id, _claim)
    assert client.delete("/activities/garmin:g-1").status_code == 204
    s = cont.repo.get_plan(plan.id).find_session(session.id)
    assert s.status == SessionStatus.done and s.activity_id is None
    assert [a.weight_kg for p in s.prescriptions for a in p.actuals] == [40]


def test_only_imported_workouts_of_your_own_can_be_deleted(client):  # noqa: F811
    cont = get_container()
    day = clock.today() - timedelta(days=2)
    for user, source in ((U, "manual"), ("someone-else", "garmin")):
        cont.repo.add_observations(activity_to_observations(ActivitySummary(
            provider=source, external_id="x-1", day=day, kind=ActivityKind.strength,
            start=datetime(day.year, day.month, day.day, 9, tzinfo=UTC), name="Strength"), user))
        assert client.delete(f"/activities/{source}:x-1").status_code == 404
