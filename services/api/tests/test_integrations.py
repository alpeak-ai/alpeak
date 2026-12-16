"""Integrations: Garmin is one provider among several (DESIGN.md §9, §13).

No mocks: the real app over HTTP, the real registry, sync runner and repository, with
data uploaded through the phone app's real upload API (tests/sources.py). Garmin itself
is a private add-on of the hosted service.
"""

from __future__ import annotations

from datetime import date, timedelta
from itertools import pairwise

import pytest

from app.container import get_container
from app.integrations.phone_health import PhoneHealthProvider
from app.integrations.registry import integrations_of
from app.models import SINGLE_USER_ID

from .sources import client, nights, upload, workout  # noqa: F401 (fixture)


def _providers(client) -> dict[str, dict]:  # noqa: F811
    return {p["id"]: p for p in client.get("/integrations").json()["providers"]}


class BrokenStore(PhoneHealthProvider):
    """A real store whose reading fails (its data can't be read back)."""

    def pull_activities(self, start, end):
        raise RuntimeError("401 Unauthorized")


def _store(name: str) -> PhoneHealthProvider:
    return next(p for p in get_container().phone_health if p.name == name)


def test_page_lists_the_two_phone_health_stores(client):  # noqa: F811
    body = client.get("/integrations").json()
    ids = [p["id"] for p in body["providers"]]
    # Garmin is listed only once Garmin's official program is set up on the server.
    assert ids == ["apple_health", "health_connect"]
    for p in body["providers"]:
        assert p["state"] == "not_connected" and p["connect_method"] == "phone_app"
        assert "send_workouts" not in p["capabilities"]
    assert body["any_connected"] is False and body["workout_target"] is None


def test_disconnect_stops_every_sync(client):  # noqa: F811
    upload(client, days=nights(2))
    assert _providers(client)["health_connect"]["state"] == "connected"

    after = client.delete("/integrations/health_connect").json()
    assert next(p for p in after["providers"] if p["id"] == "health_connect")["state"] == "not_connected"
    r = client.post("/sync/jobs", params={"kind": "import"})
    assert r.status_code == 409 and "Connected apps" in r.json()["detail"]
    assert client.delete("/integrations/nope").status_code == 404


def test_a_failed_sync_needs_attention_with_a_plain_reason(client):  # noqa: F811
    upload(client, days=nights(1))
    _store("health_connect").record_last_sync(SINGLE_USER_ID, ok=False, detail="import failed: boom")
    p = _providers(client)["health_connect"]
    assert p["state"] == "needs_attention" and p["summary"] == "Last sync failed"


def test_sync_pulls_every_connected_provider(client):  # noqa: F811
    yesterday = date.today() - timedelta(days=1)
    upload(client, workouts=[workout(yesterday, "hc-1")], days=nights(3))
    upload(client, workouts=[workout(yesterday, "ah-1", sport="running", hour=18)],
           store="apple_health")

    r = client.post("/sync/jobs", params={"kind": "import", "days": 3})
    assert r.status_code == 202, r.text
    job = client.get("/sync/jobs/latest").json()
    assert job["state"] == "succeeded", job
    # each provider keeps its own last-sync record
    for name in ("health_connect", "apple_health"):
        assert _store(name).last_sync_status(SINGLE_USER_ID)["ok"] is True
        assert _providers(client)[name]["state"] == "connected"


@pytest.mark.logged_errors_expected
def test_one_provider_failing_is_a_warning_while_another_synced(client):  # noqa: F811
    cont = get_container()
    upload(client, workouts=[workout(date.today() - timedelta(days=1), "hc-1")], days=nights(3))
    broken = BrokenStore("broken", "Broken Health", "android", hrv_method="rmssd",
                         repo=lambda: cont.repo)
    broken.connect(SINGLE_USER_ID)
    cont.other_providers = [broken]

    client.post("/sync/jobs", params={"kind": "import", "days": 3})
    job = client.get("/sync/jobs/latest").json()
    assert job["state"] == "partial", job
    assert any(w.startswith("Broken Health:") for w in job["warnings"])
    assert broken.last_sync_status(SINGLE_USER_ID)["ok"] is False
    assert _store("health_connect").last_sync_status(SINGLE_USER_ID)["ok"] is True
    assert _providers(client)["broken"]["state"] == "needs_attention"


def test_nothing_connected_receives_workouts(client):  # noqa: F811
    """Only a provider that can receive workouts is a target; the phone stores can't, so
    "Send to watch" is never offered (Garmin's Training API comes later)."""
    upload(client, days=nights(1))
    upload(client, days=nights(1), store="apple_health")
    assert client.get("/integrations").json()["workout_target"] is None


# --- Sync automatically (Thib, 2026-12-09: on by default, with a way to turn it off) ------
class WatchStore(PhoneHealthProvider):
    """A real store that also receives workouts, the way the hosted Garmin does: it keeps
    what it holds per session and only "sends" what differs."""

    capabilities = ("workouts", "recovery", "send_workouts")

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.held: dict[str, str] = {}
        self.sends = 0
        self.calls = 0
        self.refusing = ""  # set: every send fails with this, the way a busy Garmin does

    def can_send_workouts(self, user_id: str) -> bool:
        return self.is_connected(user_id)

    def push_plan(self, plan, *, dry_run: bool = False, progress=None):
        from app.integrations.base import PushResult

        self.calls += 1
        if self.refusing:
            return [PushResult(s.id, s.date, status="error", detail=self.refusing)
                    for s in plan.all_sessions()]
        out = []
        for s in plan.all_sessions():
            key = repr([(p.exercise_id, p.sets) for p in s.prescriptions]) + s.date.isoformat()
            changed = self.held.get(s.id) != key
            if changed:
                self.held[s.id] = key
                self.sends += 1
            out.append(PushResult(s.id, s.date, status="scheduled", changed=changed))
        return out


def _watch(cont) -> WatchStore:
    watch = WatchStore("watch", "Watch", "android", hrv_method="rmssd", repo=lambda: cont.repo)
    watch.connect(SINGLE_USER_ID)
    cont.other_providers = [watch]
    return watch


def test_every_connection_syncs_on_its_own_until_switched_off(client):  # noqa: F811
    upload(client, days=nights(1))
    assert _providers(client)["health_connect"]["auto_sync"] is True
    body = client.put("/integrations/health_connect/auto-sync", json={"on": False}).json()
    assert next(p for p in body["providers"] if p["id"] == "health_connect")["auto_sync"] is False
    assert _providers(client)["health_connect"]["auto_sync"] is False
    client.put("/integrations/health_connect/auto-sync", json={"on": True})
    assert _providers(client)["health_connect"]["auto_sync"] is True
    assert client.put("/integrations/nope/auto-sync", json={"on": False}).status_code == 404


def _add_a_set(cont, plan) -> None:
    session = next(s for s in plan.all_sessions() if s.prescriptions)
    session.prescriptions[0].sets += 1
    cont.repo.save_plan(plan)


def test_plan_changes_reach_the_watch_without_a_tap_unless_switched_off(client):  # noqa: F811
    from app.scheduler import _QUIET, BackgroundScheduler

    from .test_tenancy import _seed_plan

    cont = get_container()
    watch = _watch(cont)
    plan = _seed_plan(SINGLE_USER_ID)
    scheduler = BackgroundScheduler(cont)
    scheduler._run_auto_send(now=0)
    first = watch.sends
    assert first > 0  # the plan went out on its own, at the first look
    scheduler._run_auto_send(now=60)
    assert watch.sends == first and watch.calls == 1  # nothing changed, not even a call

    # The coach adds a set: it goes out once the plan has been still for a minute.
    _add_a_set(cont, plan)
    scheduler._run_auto_send(now=120)
    assert watch.sends == first
    scheduler._run_auto_send(now=120 + _QUIET)
    assert watch.sends == first + 1  # just that workout

    # Switched off: changes wait for a tap on Sync, and the daily pull leaves it alone.
    client.put("/integrations/watch/auto-sync", json={"on": False})
    _add_a_set(cont, plan)
    scheduler._run_auto_send(now=1000)
    scheduler._run_auto_send(now=2000)
    scheduler._run_push_top_up()
    assert watch.sends == first + 1
    assert integrations_of(cont).auto_sources(SINGLE_USER_ID) == [
        p for p in integrations_of(cont).sources(SINGLE_USER_ID) if p.name != "watch"]


def test_a_burst_of_edits_goes_out_once(client):  # noqa: F811
    """Edits a few seconds apart go out once, as the plan ends up; edits then Undo send
    nothing at all."""
    from app.scheduler import _QUIET, BackgroundScheduler

    from .test_tenancy import _seed_plan

    cont = get_container()
    watch = _watch(cont)
    plan = _seed_plan(SINGLE_USER_ID)
    scheduler = BackgroundScheduler(cont)
    scheduler._run_auto_send(now=0)
    calls = watch.calls

    session = next(s for s in plan.all_sessions() if s.prescriptions)
    before = session.prescriptions[0].sets
    for t in (100, 120, 140):  # each wake sees a different plan: nothing goes out yet
        session.prescriptions[0].sets += 1
        cont.repo.save_plan(plan)
        scheduler._run_auto_send(now=t)
    assert watch.calls == calls
    scheduler._run_auto_send(now=140 + _QUIET)
    assert watch.calls == calls + 1  # still for a minute: the three edits go out as one
    calls = watch.calls
    session.prescriptions[0].sets += 1
    cont.repo.save_plan(plan)
    scheduler._run_auto_send(now=300)
    session.prescriptions[0].sets = before + 3  # ...then Undo, back where it was
    cont.repo.save_plan(plan)
    scheduler._run_auto_send(now=160)
    scheduler._run_auto_send(now=160 + _QUIET)
    assert watch.calls == calls  # back to what the watch holds: nothing to send at all


@pytest.mark.logged_errors_expected
def test_a_refused_send_backs_off_quietly_then_catches_up(client, caplog):  # noqa: F811
    from app.scheduler import _RETRY_FIRST, _RETRY_MAX, BackgroundScheduler

    from .test_tenancy import _seed_plan

    cont = get_container()
    watch = _watch(cont)
    _seed_plan(SINGLE_USER_ID)
    scheduler = BackgroundScheduler(cont)
    watch.refusing = "Garmin is busy. Try again in a few minutes."

    t, tries = 0.0, []
    while t < 6 * 3600:  # a minute-by-minute loop for six hours
        before = watch.calls
        scheduler._run_auto_send(now=t)
        if watch.calls > before:
            tries.append(t)
        t += 60
    gaps = [b - a for a, b in pairwise(tries)]
    assert gaps[0] >= _RETRY_FIRST and gaps == sorted(gaps) and max(gaps) <= _RETRY_MAX + 60
    assert len(tries) < 15  # not 360
    warnings = [r for r in caplog.records if r.name == "alpeak.scheduler" and r.levelname == "WARNING"]
    assert len(warnings) == 1  # said once, not on every try

    # Garmin answers again: the next try sends it all, and then it's quiet.
    watch.refusing = ""
    scheduler._run_auto_send(now=t + _RETRY_MAX)
    assert watch.sends > 0
    calls = watch.calls
    scheduler._run_auto_send(now=t + _RETRY_MAX + 60)
    assert watch.calls == calls


def test_sync_is_offered_after_a_new_plan_only_when_it_waits_for_it(client):  # noqa: F811
    cont = get_container()
    upload(client, days=nights(1))
    assert integrations_of(cont).waits_for_sync(SINGLE_USER_ID) is False  # receives no workouts
    _watch(cont)
    assert integrations_of(cont).waits_for_sync(SINGLE_USER_ID) is False  # sends on its own
    client.put("/integrations/watch/auto-sync", json={"on": False})
    assert integrations_of(cont).waits_for_sync(SINGLE_USER_ID) is True
    assert cont.orchestrator._can_sync(SINGLE_USER_ID) is True
