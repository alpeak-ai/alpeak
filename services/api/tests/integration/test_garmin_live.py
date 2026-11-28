"""Integration tests against the REAL Garmin Personal API (marker `garmin`).

Read-only: activities + recovery pulls only — never a push. Skipped unless
GARMIN_PERSONAL_API_KEY is set and the `garmin-personal-api` extra is installed:

    uv sync --extra garmin-personal-api
    uv run pytest -m garmin tests/integration/test_garmin_live.py

What is pinned: the official Personal API adapter maps real account data into
provider-neutral models, the full HTTP stack (ingest / pull / status / recovery)
works against the real API, matched activities fold into the plan, and the last-sync
status records success. Assertions are on mechanics (status codes, mapping, wiring),
not on how much data the account happens to have.
"""

from __future__ import annotations

import os
from datetime import date, timedelta

import pytest

pytestmark = pytest.mark.garmin

from app.data.exercise_db import get_catalog
from app.integrations.garmin.personal_api_adapter import GarminPersonalApiAdapter
from app.models import SINGLE_USER_ID, UserModel
from app.models.user import ExperienceLevel


def _adapter() -> GarminPersonalApiAdapter:
    key = os.environ["GARMIN_PERSONAL_API_KEY"]
    return GarminPersonalApiAdapter(key, get_catalog())


class TestLivePersonalApiAdapter:
    def test_pull_activities_last_14_days_maps_to_neutral_models(self):
        from app.models import ActivityKind

        adapter = _adapter()
        end = date.today()
        start = end - timedelta(days=14)
        activities = adapter.pull_activities(start, end)
        assert isinstance(activities, list)
        for a in activities:
            assert a.provider == "garmin-personal-api"
            assert a.external_id
            assert a.day is not None
            assert a.kind in set(ActivityKind)
            if a.kind is ActivityKind.strength and a.exercise_sets:
                for s in a.exercise_sets:
                    assert s.weight_kg is None or s.weight_kg >= 0

    def test_pull_recovery_today_returns_snapshot(self):
        snap = _adapter().pull_recovery(date.today())
        assert snap.provider == "garmin-personal-api"
        assert snap.day == date.today()
        # fields are optional (absent endpoints = None), but the snapshot is well-formed
        assert snap.hrv_ms is None or snap.hrv_ms > 0


@pytest.fixture
def live_client():
    os.environ["DATABASE_URL"] = "memory://"
    os.environ.setdefault("APP_TOKEN", "integration-token")
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    from fastapi.testclient import TestClient

    from app.main import create_app

    client = TestClient(create_app())
    client.headers["Authorization"] = f"Bearer {os.environ['APP_TOKEN']}"
    yield client
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def _seed_plan(cont) -> None:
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
    cont.repo.save_user_model(user)
    cont.repo.save_plan(generate_plan(user, cont.catalog, weeks=4))


class TestLiveGarminHttp:
    def test_status_reports_key_and_sdk(self, live_client):
        body = live_client.get("/sync/garmin/status").json()
        assert body["key_set"] is True
        assert body["personal_api_sdk"] is True

    def test_ingest_pulls_real_observations_and_records_success(self, live_client):
        from app.container import get_container

        _seed_plan(get_container())
        r = live_client.post("/sync/garmin/ingest", params={"days": 14})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["observations_added"] >= 0
        last = live_client.get("/sync/garmin/status").json()["last_sync"]
        assert last is not None and last["ok"] is True

    def test_pull_folds_real_activities_into_plan(self, live_client):
        from app.container import get_container

        cont = get_container()
        _seed_plan(cont)
        plan = cont.repo.list_plans(SINGLE_USER_ID)[-1]
        end = date.today()
        start = end - timedelta(days=14)
        r = live_client.post(
            "/sync/garmin/pull",
            params={"plan_id": plan.id, "start": start.isoformat(), "end": end.isoformat()},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["activities_pulled"] >= 0
        assert body["matched_sessions"] >= 0
        assert body["actuals_written"] >= 0
        assert body["unmatched_activities"] >= 0
        last = live_client.get("/sync/garmin/status").json()["last_sync"]
        assert last["ok"] is True

    def test_recovery_endpoint_returns_real_snapshot(self, live_client):
        r = live_client.get("/recovery", params={"day": date.today().isoformat()})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["provider"] == "garmin-personal-api"
        assert body["day"] == date.today().isoformat()
