"""Integrations: Garmin is one provider among several (DESIGN.md §9, §13).

No mocks: the real app over HTTP, the real registry, sync runner and repository. A
second provider is a real `GarminAdapter` subclass registered under another id that
answers its pulls locally, so the sync flow is exercised across two providers.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app.container import get_container
from app.integrations.garmin.sign_in import token_file
from app.models import SINGLE_USER_ID, ActivityKind, ActivitySummary, RecoverySnapshot

from .test_garmin_sync import DeterministicGarminAdapter, client  # noqa: F401 (fixture)


def _providers(client) -> dict[str, dict]:  # noqa: F811
    return {p["id"]: p for p in client.get("/integrations").json()["providers"]}


class LocalProvider(DeterministicGarminAdapter):
    """A second live provider (think Health Connect): its own id, cursors and last sync;
    workouts + recovery only (it can't receive workouts)."""

    name = "local_health"
    display_name = "Local Health"
    capabilities = ("workouts", "recovery")

    def __init__(self, settings, catalog, repo, *, fail: bool = False):
        super().__init__(settings, catalog, repo)
        self.fail = fail

    def is_connected(self, user_id: str) -> bool:
        return not self._switched_off(user_id)

    def can_send_workouts(self, user_id: str) -> bool:
        return False

    def pull_activities(self, start, end):
        if self.fail:
            raise RuntimeError("401 Unauthorized")
        day = end - timedelta(days=1)
        return [ActivitySummary(
            provider=self.name, external_id=f"lh-{day.isoformat()}",
            start=datetime(day.year, day.month, day.day, 18, 0, tzinfo=UTC), day=day,
            kind=ActivityKind.cardio, name="walk", duration_s=1800,
        )]

    def pull_recovery(self, day: date) -> RecoverySnapshot:
        return RecoverySnapshot(provider=self.name, day=day, resting_hr=50)


def test_page_lists_garmin_and_the_two_phone_health_stores(client):  # noqa: F811
    body = client.get("/integrations").json()
    ids = [p["id"] for p in body["providers"]]
    assert ids == ["garmin", "apple_health", "health_connect"]
    garmin = body["providers"][0]
    assert garmin["state"] == "not_connected" and garmin["connect_method"] == "sign_in"
    assert set(garmin["capabilities"]) == {"workouts", "recovery", "send_workouts"}
    for pid in ("apple_health", "health_connect"):
        p = _providers(client)[pid]
        assert p["state"] == "not_connected" and p["connect_method"] == "phone_app"
    assert body["any_connected"] is False and body["workout_target"] is None


def test_in_app_tokens_connect_garmin_and_disconnect_forgets_them(client, tmp_path):  # noqa: F811
    cont = get_container()
    cont.settings.garmin_tokenstore = str(tmp_path / "garmin")
    tokens = token_file(cont.settings.garmin_tokenstore)
    tokens.parent.mkdir(parents=True)
    tokens.write_text('{"di_token": "t"}')

    garmin = _providers(client)["garmin"]
    assert garmin["state"] == "connected" and garmin["can_send_workouts"] is True
    assert client.get("/integrations").json()["workout_target"] == "garmin"

    after = client.delete("/integrations/garmin").json()
    assert not tokens.exists()
    assert after["providers"][0]["state"] == "not_connected"
    assert after["workout_target"] is None


def test_disconnect_wins_over_server_configuration(client):  # noqa: F811
    """A self-hosted server may connect Garmin through its settings; the athlete turning
    it off in the app still stops every sync."""
    cont = get_container()
    cont.settings.garmin_personal_api_key = "server-key"
    assert _providers(client)["garmin"]["state"] == "connected"

    client.delete("/integrations/garmin")
    assert _providers(client)["garmin"]["state"] == "not_connected"
    r = client.post("/sync/jobs", params={"kind": "import"})
    assert r.status_code == 409 and "Integrations" in r.json()["detail"]


def test_sign_in_needs_an_email_and_password_and_a_pending_code(client):  # noqa: F811
    r = client.post("/integrations/garmin/sign-in", json={"email": " ", "password": ""})
    assert r.status_code == 400 and "email and password" in r.json()["detail"]
    r = client.post("/integrations/garmin/sign-in/code", json={"code": "123456"})
    assert r.status_code == 400 and "Sign in again" in r.json()["detail"]
    assert client.delete("/integrations/nope").status_code == 404


def test_a_failed_sync_needs_attention_with_a_plain_reason(client):  # noqa: F811
    cont = get_container()
    cont.settings.garmin_personal_api_key = "server-key"
    cont.garmin.record_last_sync(SINGLE_USER_ID, ok=False, detail="import failed: boom")
    garmin = _providers(client)["garmin"]
    assert garmin["state"] == "needs_attention" and garmin["summary"] == "Last sync failed"


def test_sync_pulls_every_connected_provider(client):  # noqa: F811
    cont = get_container()
    cont.settings.garmin_personal_api_key = "server-key"
    cont.garmin = DeterministicGarminAdapter(cont.settings, cont.catalog, cont.repo)
    other = LocalProvider(cont.settings, cont.catalog, cont.repo)
    cont.other_providers = [other]

    r = client.post("/sync/jobs", params={"kind": "import", "days": 3})
    assert r.status_code == 202, r.text
    job = client.get("/sync/jobs/latest").json()
    assert job["state"] == "succeeded", job
    assert "1 new activity" in job["summary"]
    # each provider keeps its own last-sync record
    assert cont.garmin.last_sync_status(SINGLE_USER_ID)["ok"] is True
    assert other.last_sync_status(SINGLE_USER_ID)["ok"] is True
    assert _providers(client)["local_health"]["state"] == "connected"


@pytest.mark.logged_errors_expected
def test_one_provider_failing_is_a_warning_while_another_synced(client):  # noqa: F811
    cont = get_container()
    cont.settings.garmin_personal_api_key = "server-key"
    cont.garmin = DeterministicGarminAdapter(cont.settings, cont.catalog, cont.repo)
    broken = LocalProvider(cont.settings, cont.catalog, cont.repo, fail=True)
    cont.other_providers = [broken]

    client.post("/sync/jobs", params={"kind": "import", "days": 3})
    job = client.get("/sync/jobs/latest").json()
    assert job["state"] == "partial", job
    assert any(w.startswith("Local Health:") for w in job["warnings"])
    assert broken.last_sync_status(SINGLE_USER_ID)["ok"] is False
    assert cont.garmin.last_sync_status(SINGLE_USER_ID)["ok"] is True
    assert _providers(client)["local_health"]["state"] == "needs_attention"


def test_sending_goes_to_the_provider_that_receives_workouts(client):  # noqa: F811
    """Only a provider that can receive workouts is a target: one that can't (here the
    phone-health-like provider) never makes "Send to watch" available."""
    cont = get_container()
    cont.garmin = DeterministicGarminAdapter(cont.settings, cont.catalog, cont.repo)
    cont.other_providers = [LocalProvider(cont.settings, cont.catalog, cont.repo)]
    assert client.get("/integrations").json()["workout_target"] is None

    cont.settings.garmin_email, cont.settings.garmin_password = "athlete@example.com", "x"
    assert client.get("/integrations").json()["workout_target"] == "garmin"
