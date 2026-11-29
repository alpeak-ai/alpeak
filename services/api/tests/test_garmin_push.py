"""Garmin push: every upcoming session created AND scheduled, as a rolling window that
makes room by deleting only the app's own workouts (DESIGN.md §9 push).

No mocks: `GarminLibrary` below is a small working in-memory Garmin Connect workout
library + calendar (the python-garminconnect calls the push uses: upload / schedule /
delete), with Garmin's behaviours that matter here — a cap on stored workouts, 404 on a
missing workout, 429 rate limiting. The adapter, registry and router run for real on an
`InMemoryRepository`.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.coach.planner import generate_plan
from app.config import Settings
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.integrations.garmin.adapter import GarminAdapter
from app.integrations.garmin.push import APP_MARKER, PushRegistry
from app.models import SINGLE_USER_ID, SessionStatus, UserModel

CATALOG = get_catalog()


class GarminError(Exception):
    """Shaped like garminconnect's GarminConnectConnectionError (carries .response)."""

    class _Resp:
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code

    def __init__(self, status: int, msg: str) -> None:
        super().__init__(f"API Error {status} - {msg}")
        self.response = self._Resp(status)


class GarminLibrary:
    def __init__(self, *, capacity: int = 100) -> None:
        self.capacity = capacity
        self.workouts: dict[int, dict] = {}
        self.calendar: dict[int, tuple[int, str]] = {}  # schedule id -> (workout, date)
        self._next = 1000
        self.rate_limit_next = 0  # fail this many upcoming calls with 429
        self.refuse_schedules = False  # calendar rejects scheduling (400)
        self.calls: list[str] = []

    def _id(self) -> int:
        self._next += 1
        return self._next

    def _gate(self, name: str) -> None:
        self.calls.append(name)
        if self.rate_limit_next:
            self.rate_limit_next -= 1
            raise GarminError(429, "Too Many Requests")

    def add_user_workout(self, name: str) -> int:
        wid = self._id()
        self.workouts[wid] = {"workoutId": wid, "workoutName": name, "description": None}
        return wid

    def upload_workout(self, payload: dict) -> dict:
        self._gate("upload")
        if len(self.workouts) >= self.capacity:
            raise GarminError(400, "Exceeded maximum number of workouts")
        wid = self._id()
        self.workouts[wid] = {**payload, "workoutId": wid}
        return {"workoutId": wid, "workoutName": payload["workoutName"]}

    def schedule_workout(self, workout_id: int, date_str: str) -> dict:
        self._gate("schedule")
        if self.refuse_schedules:
            raise GarminError(400, "Bad Request")
        if workout_id not in self.workouts:
            raise GarminError(404, "Not Found")
        sid = self._id()
        self.calendar[sid] = (workout_id, date_str)
        return {"workoutScheduleId": sid, "workout": {"workoutId": workout_id},
                "calendarDate": date_str}

    def delete_workout(self, workout_id: int) -> None:
        self._gate("delete")
        if workout_id not in self.workouts:
            raise GarminError(404, "Not Found")
        del self.workouts[workout_id]
        self.calendar = {k: v for k, v in self.calendar.items() if v[0] != workout_id}

    def get_scheduled_workouts_by_period(self, start: str, end: str) -> list[dict]:
        self._gate("calendar")
        return [
            {"workoutScheduleId": sid, "workout": {"workoutId": wid}, "date": d}
            for sid, (wid, d) in self.calendar.items() if start <= d <= end
        ]

    def user_deletes_in_connect(self, workout_id: int) -> None:
        """The athlete removes a workout in the Garmin Connect app (not through us)."""
        del self.workouts[workout_id]
        self.calendar = {k: v for k, v in self.calendar.items() if v[0] != workout_id}

    def user_unschedules_in_connect(self, workout_id: int) -> None:
        self.calendar = {k: v for k, v in self.calendar.items() if v[0] != workout_id}

    def scheduled_dates(self) -> list[str]:
        return sorted(d for _, d in self.calendar.values())


class LibraryAdapter(GarminAdapter):
    """The real adapter, logged in to the in-memory library instead of garminconnect."""

    def __init__(self, settings, catalog, repo, library: GarminLibrary, today: date):
        super().__init__(settings, catalog, repo=repo)
        self.library = library
        self.today = today

    def _login(self):
        return self.library

    def _today(self) -> date:
        return self.today


TODAY = date(2026, 11, 24)  # a Tuesday


def _settings(**kw) -> Settings:
    base = {"garmin_push_pause_seconds": 0.0, "garmin_push_backoff_seconds": 0.0}
    return Settings(**{**base, **kw})


def _plan(start: date, weeks: int = 4):
    user = UserModel(goals=["build muscle"], days_per_week=3,
                     equipment=["barbell", "dumbbell", "cable", "machine", "body only"])
    return generate_plan(user, CATALOG, weeks=weeks, start=start)


def _adapter(library: GarminLibrary, *, today: date = TODAY, **kw) -> LibraryAdapter:
    return LibraryAdapter(_settings(**kw), CATALOG, InMemoryRepository(), library, today)


class TestPushEveryUpcomingSession:
    def test_every_upcoming_session_is_created_and_scheduled_on_its_date(self):
        lib = GarminLibrary()
        adapter = _adapter(lib, garmin_max_app_workouts=50)
        plan = _plan(TODAY - timedelta(days=1), weeks=2)  # started yesterday (Monday)

        results = adapter.push_plan(plan)

        upcoming = [s for s in plan.all_sessions() if s.date >= TODAY]
        assert len(upcoming) > 1
        assert [r.status for r in results] == ["scheduled"] * len(upcoming), results
        assert lib.scheduled_dates() == sorted(s.date.isoformat() for s in upcoming)
        assert len(lib.workouts) == len(upcoming)
        assert all(w["description"] == APP_MARKER for w in lib.workouts.values())

    def test_past_and_finished_sessions_are_not_pushed(self):
        lib = GarminLibrary()
        adapter = _adapter(lib, garmin_max_app_workouts=50)
        plan = _plan(TODAY - timedelta(days=7), weeks=2)
        future = [s for s in plan.all_sessions() if s.date >= TODAY]
        future[0].status = SessionStatus.skipped

        results = adapter.push_plan(plan)

        pushed = {r.session_id for r in results}
        assert pushed == {s.id for s in future[1:]}
        assert min(lib.scheduled_dates()) >= TODAY.isoformat()

    def test_repush_of_an_unchanged_plan_makes_no_writes(self):
        lib = GarminLibrary()
        adapter = _adapter(lib, garmin_max_app_workouts=50)
        plan = _plan(TODAY, weeks=1)
        adapter.push_plan(plan)
        before, lib.calls = dict(lib.workouts), []

        results = adapter.push_plan(plan)

        assert lib.calls == ["calendar"]  # one read to verify, no writes
        assert lib.workouts == before
        assert {r.status for r in results} == {"scheduled"}

    def test_workouts_deleted_in_garmin_connect_are_pushed_again(self):
        """Regression (push "does nothing"): the registry still listed workouts the user
        had deleted in Connect, so every re-push answered "already on Garmin" and sent
        nothing while the job reported success."""
        lib = GarminLibrary()
        adapter = _adapter(lib, garmin_max_app_workouts=50)
        plan = _plan(TODAY, weeks=1)
        adapter.push_plan(plan)
        for wid in list(lib.workouts):
            lib.user_deletes_in_connect(wid)

        results = adapter.push_plan(plan)

        upcoming = [s for s in plan.all_sessions() if s.date >= TODAY]
        assert [r.status for r in results] == ["scheduled"] * len(upcoming), results
        assert not any("already on Garmin" in (r.detail or "") for r in results)
        assert lib.scheduled_dates() == sorted(s.date.isoformat() for s in upcoming)
        assert len(lib.workouts) == len(upcoming)

    def test_a_workout_taken_off_the_calendar_is_replaced_not_duplicated(self):
        lib = GarminLibrary()
        adapter = _adapter(lib, garmin_max_app_workouts=50)
        plan = _plan(TODAY, weeks=1)
        adapter.push_plan(plan)
        first = next(iter(lib.workouts))
        lib.user_unschedules_in_connect(first)

        adapter.push_plan(plan)

        upcoming = [s for s in plan.all_sessions() if s.date >= TODAY]
        assert first not in lib.workouts  # the stale copy was deleted, then re-pushed
        assert len(lib.workouts) == len(upcoming)
        assert lib.scheduled_dates() == sorted(s.date.isoformat() for s in upcoming)

    def test_unreadable_calendar_re_pushes_instead_of_trusting_the_registry(self):
        lib = GarminLibrary()
        adapter = _adapter(lib, garmin_max_app_workouts=50)
        plan = _plan(TODAY, weeks=1)
        adapter.push_plan(plan)

        def broken(start: str, end: str) -> list[dict]:
            raise GarminError(400, "Bad Request")

        lib.get_scheduled_workouts_by_period = broken  # type: ignore[method-assign]
        results = adapter.push_plan(plan)

        upcoming = [s for s in plan.all_sessions() if s.date >= TODAY]
        assert [r.status for r in results] == ["scheduled"] * len(upcoming)
        assert len(lib.workouts) == len(upcoming)  # replaced, never duplicated

    def test_every_push_is_logged_with_its_failures(self, caplog: pytest.LogCaptureFixture):
        lib = GarminLibrary(capacity=0)
        adapter = _adapter(lib, garmin_max_app_workouts=50)
        with caplog.at_level("INFO", logger="ai-gym-coach.garmin.push"):
            adapter.push_plan(_plan(TODAY, weeks=1))
        text = caplog.text
        assert "garmin push:" in text and "error" in text
        assert "not on the calendar" in text and "workout library is full" in text

    def test_a_changed_session_replaces_its_previous_workout(self):
        lib = GarminLibrary()
        adapter = _adapter(lib, garmin_max_app_workouts=50)
        plan = _plan(TODAY, weeks=1)
        adapter.push_plan(plan)
        s = plan.all_sessions()[0]
        old_ids = set(lib.workouts)
        s.date = s.date + timedelta(days=1)

        adapter.push_plan(plan)

        assert len(lib.workouts) == len(old_ids)  # replaced, not duplicated
        assert s.date.isoformat() in lib.scheduled_dates()

    def test_single_session_push_replaces_its_previous_copy(self):
        lib = GarminLibrary()
        adapter = _adapter(lib)
        plan = _plan(TODAY, weeks=1)
        s = plan.all_sessions()[0]
        first = adapter.push_session(s, plan_id="p", user_id=plan.user_id)
        second = adapter.push_session(s, plan_id="p", user_id=plan.user_id)
        assert first.status == second.status == "scheduled"
        assert list(lib.workouts) == [second.workout_id]


class TestRollingWindow:
    def test_only_the_next_n_sessions_are_pushed_the_rest_queued(self):
        lib = GarminLibrary()
        adapter = _adapter(lib, garmin_max_app_workouts=4)
        plan = _plan(TODAY, weeks=4)

        results = adapter.push_plan(plan)

        statuses = [r.status for r in results]
        assert statuses[:4] == ["scheduled"] * 4
        assert set(statuses[4:]) == {"deferred"}
        assert len(lib.workouts) == 4

    def test_window_rolls_forward_deleting_past_app_workouts_only(self):
        lib = GarminLibrary(capacity=6)
        mine = lib.add_user_workout("My own run")
        theirs = lib.add_user_workout("Coach's intervals")
        repo = InMemoryRepository()
        plan = _plan(TODAY, weeks=4)
        settings = _settings(garmin_max_app_workouts=4)
        LibraryAdapter(settings, CATALOG, repo, lib, TODAY).push_plan(plan)
        assert len(lib.workouts) == 6  # library now full

        later = TODAY + timedelta(days=8)
        results = LibraryAdapter(settings, CATALOG, repo, lib, later).push_plan(plan)

        assert mine in lib.workouts and theirs in lib.workouts  # user workouts untouched
        assert min(lib.scheduled_dates()) >= later.isoformat()
        assert [r.status for r in results][:4] == ["scheduled"] * 4
        registry = PushRegistry(LibraryAdapter(settings, CATALOG, repo, lib, later),
                                SINGLE_USER_ID)
        assert {e.workout_id for e in registry.entries} == set(lib.workouts) - {mine, theirs}

    def test_pushing_a_new_plan_removes_the_old_plans_workouts(self):
        lib = GarminLibrary()
        repo = InMemoryRepository()
        settings = _settings(garmin_max_app_workouts=50)
        adapter = LibraryAdapter(settings, CATALOG, repo, lib, TODAY)
        old, new = _plan(TODAY, weeks=1), _plan(TODAY, weeks=1)
        adapter.push_plan(old)
        adapter.push_plan(new)
        assert len(lib.workouts) == len(new.all_sessions())

    def test_full_library_stops_with_an_actionable_message(self):
        lib = GarminLibrary(capacity=2)
        for i in range(2):
            lib.add_user_workout(f"user {i}")
        adapter = _adapter(lib, garmin_max_app_workouts=5)

        results = adapter.push_plan(_plan(TODAY, weeks=2))

        assert lib.calls.count("upload") == 1  # stops instead of retrying every session
        errors = [r for r in results if r.status == "error"]
        assert len(errors) == 5
        assert "library is full" in errors[0].detail


class TestRateLimits:
    def test_transient_429_is_retried(self):
        lib = GarminLibrary()
        lib.rate_limit_next = 2
        adapter = _adapter(lib, garmin_max_app_workouts=3)

        results = adapter.push_plan(_plan(TODAY, weeks=1))

        assert {r.status for r in results} == {"scheduled"}

    def test_persistent_rate_limit_aborts_instead_of_hammering(self):
        lib = GarminLibrary()
        lib.rate_limit_next = 10_000
        adapter = _adapter(lib, garmin_max_app_workouts=3)

        results = adapter.push_plan(_plan(TODAY, weeks=1))

        assert len(lib.calls) == 4  # one call + 3 retries, then stop
        assert {r.status for r in results} == {"error"}
        assert "busy right now" in results[0].detail

    def test_schedule_failure_keeps_the_workout_owned_and_retries_next_push(self):
        lib = GarminLibrary()
        repo = InMemoryRepository()
        settings = _settings(garmin_max_app_workouts=1)
        adapter = LibraryAdapter(settings, CATALOG, repo, lib, TODAY)
        plan = _plan(TODAY, weeks=1)
        lib.refuse_schedules = True
        first = adapter.push_plan(plan)
        assert first[0].status == "uploaded" and "not scheduled" in first[0].detail
        lib.refuse_schedules = False

        second = adapter.push_plan(plan)

        assert second[0].status == "scheduled"
        assert len(lib.workouts) == 1  # the unscheduled copy was replaced, not leaked


class TestSyncEndpointSummary:
    def test_summary_counts_calendar_and_queue(self):
        from app.integrations.base import PushResult
        from app.routers.sync import _summary

        rs = [
            PushResult("a", TODAY, status="scheduled"),
            PushResult("b", TODAY, status="uploaded", detail="uploaded but not scheduled: x"),
            PushResult("c", TODAY, status="deferred"),
        ]
        detail = _summary("p", False, rs).detail
        assert detail.startswith("1/2 upcoming sessions on your Garmin calendar")
        assert "1 uploaded but not scheduled" in detail
        assert "1 later session(s) queued" in detail


def test_server_login_never_blocks_on_an_mfa_prompt(monkeypatch: pytest.MonkeyPatch):
    """A server push that needs a fresh login must fail fast, not block on input()."""
    import io
    import sys

    from app.integrations.garmin.uploader import _prompt_mfa

    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    with pytest.raises(RuntimeError, match="seed_tokens"):
        _prompt_mfa()


def test_daily_scheduler_rolls_the_window_forward():
    """Once a plan was pushed, the daily job deletes passed workouts and tops up."""
    from types import SimpleNamespace

    from app.scheduler import BackgroundScheduler

    lib = GarminLibrary()
    repo = InMemoryRepository()
    settings = _settings(garmin_max_app_workouts=3, garmin_email="a@b.c", garmin_password="x")
    plan = _plan(TODAY, weeks=4)
    repo.save_plan(plan)
    LibraryAdapter(settings, CATALOG, repo, lib, TODAY).push_plan(plan)
    first_dates = lib.scheduled_dates()

    later = TODAY + timedelta(days=7)
    container = SimpleNamespace(
        settings=settings, repo=repo,
        garmin=LibraryAdapter(settings, CATALOG, repo, lib, later),
    )
    BackgroundScheduler(container)._run_garmin_top_up()  # type: ignore[arg-type]

    assert lib.scheduled_dates() != first_dates
    assert len(lib.workouts) == 3
    assert min(lib.scheduled_dates()) >= later.isoformat()


def test_daily_scheduler_never_pushes_before_the_user_did():
    from types import SimpleNamespace

    from app.scheduler import BackgroundScheduler

    lib = GarminLibrary()
    repo = InMemoryRepository()
    settings = _settings(garmin_email="a@b.c", garmin_password="x")
    repo.save_plan(_plan(TODAY, weeks=1))
    container = SimpleNamespace(
        settings=settings, repo=repo, garmin=LibraryAdapter(settings, CATALOG, repo, lib, TODAY),
    )
    BackgroundScheduler(container)._run_garmin_top_up()  # type: ignore[arg-type]
    assert lib.calls == []


def test_a_failed_login_is_not_reported_as_rate_limiting():
    """"strategies" contains "rate": an exhausted login was told to wait and retry."""
    from app.integrations.garmin.adapter import _explain

    msg = _explain(RuntimeError(
        "Login failed: All login strategies exhausted: ProxyError: tunnel refused"
    ))
    assert "busy right now" not in msg
    assert "Couldn't log in to Garmin" in msg
    assert "busy right now" in _explain(RuntimeError("API Error 429 - Too Many Requests"))


class TestSingleWorkoutPushStaysInTheCap:
    def test_a_single_push_never_takes_garmin_over_the_cap(self):
        lib = GarminLibrary()
        adapter = _adapter(lib, garmin_max_app_workouts=3)
        plan = _plan(TODAY, weeks=4)
        adapter.push_plan(plan)
        assert len(lib.workouts) == 3
        window = sorted(lib.scheduled_dates())
        far = plan.all_sessions()[-1]  # well past the window

        r = adapter.push_session(far, plan_id=plan.id, user_id=plan.user_id)

        assert r.status == "scheduled", r
        assert len(lib.workouts) == 3  # made room instead of growing
        dates = lib.scheduled_dates()
        assert far.date.isoformat() in dates
        assert window[0] in dates and window[-1] not in dates  # the furthest one went

    def test_user_workouts_are_never_deleted_to_make_room(self):
        lib = GarminLibrary()
        mine = lib.add_user_workout("my own routine")
        adapter = _adapter(lib, garmin_max_app_workouts=1)
        plan = _plan(TODAY, weeks=1)
        first, second = plan.all_sessions()[:2]

        adapter.push_session(first, plan_id=plan.id, user_id=plan.user_id)
        adapter.push_session(second, plan_id=plan.id, user_id=plan.user_id)

        assert mine in lib.workouts
        assert lib.scheduled_dates() == [second.date.isoformat()]


def test_default_window_is_about_two_weeks():
    assert Settings().garmin_max_app_workouts == 7


class TestPushDisabledOnThisDeployment:
    """GARMIN_PUSH_ENABLED=false (a PR preview): nothing reaches Garmin, and every push
    says why instead of looking like a login failure."""

    def test_plan_push_sends_nothing_and_says_why(self):
        lib = GarminLibrary()
        adapter = _adapter(lib, garmin_max_app_workouts=50, garmin_push_enabled=False)
        plan = _plan(TODAY - timedelta(days=1), weeks=2)

        results = adapter.push_plan(plan)

        assert results and all(r.status == "error" for r in results)
        assert all("turned off on this server" in r.detail for r in results)
        assert lib.workouts == {} and lib.calendar == {}

    def test_single_session_push_sends_nothing(self):
        lib = GarminLibrary()
        adapter = _adapter(lib, garmin_push_enabled=False)
        plan = _plan(TODAY, weeks=1)
        session = next(s for s in plan.all_sessions() if s.date >= TODAY)

        result = adapter.push_session(session, plan_id=plan.id, user_id=plan.user_id)

        assert result.status == "error" and "turned off on this server" in result.detail
        assert lib.workouts == {}

    def test_dry_run_preview_still_works(self):
        adapter = _adapter(GarminLibrary(), garmin_push_enabled=False)
        plan = _plan(TODAY, weeks=1)

        results = adapter.push_plan(plan, dry_run=True)

        assert results and all(r.status == "dry_run" for r in results)
