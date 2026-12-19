"""What a connected source sends, for tests: the phone app's Health Connect upload (no
mocks: the real upload API stores it and the real sync reads it back), and the app over
HTTP to send it to."""

from __future__ import annotations

import os
from collections.abc import Iterable
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock

STORE = "health_connect"

BASE_ENV = {
    "DATABASE_URL": "memory://",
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


def workout(day: date, ext: str, *, sport: str = "strengthTraining", hour: int = 7,
            minutes: int = 45) -> dict:
    """One workout as the phone app uploads it (local time, with the phone's offset)."""
    start = datetime(day.year, day.month, day.day, hour, 0)
    return {"id": ext, "start": f"{start.isoformat()}+01:00",
            "end": f"{(start + timedelta(minutes=minutes)).isoformat()}+01:00", "sport": sport}


def night(day: date, *, hrv: float = 45.0, rhr: int = 52, sleep: float = 7.5) -> dict:
    return {"day": day.isoformat(), "hrv_ms": hrv, "resting_hr": rhr, "sleep_hours": sleep}


def nights(days: int, *, end: date | None = None) -> list[dict]:
    """A reading for each of the last `days` days up to `end` (today)."""
    end = end or clock.today()
    return [night(end - timedelta(days=i)) for i in range(days)]


def upload(client: TestClient, *, workouts: Iterable[dict] = (), days: Iterable[dict] = (),
           store: str = STORE, headers: dict | None = None) -> dict:
    """The phone app connects the store and uploads what it read."""
    assert client.post(f"/integrations/{store}/connect", headers=headers).status_code == 200
    r = client.post(f"/integrations/{store}/upload", headers=headers,
                    json={"workouts": list(workouts), "days": list(days)})
    assert r.status_code == 200, r.text
    return r.json()
