"""Integrations: Garmin is one provider among several (DESIGN.md §9, §13).

No mocks: the real app over HTTP, the real registry, sync runner and repository, with
data uploaded through the phone app's real upload API (tests/sources.py). Garmin itself
is a private add-on of the hosted service.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.container import get_container
from app.integrations.phone_health import PhoneHealthProvider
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
