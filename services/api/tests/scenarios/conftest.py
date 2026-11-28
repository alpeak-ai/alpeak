"""Fixtures for scenario tests: a fresh real app (memory DB, no LLM key) per scenario."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient

from .harness import Scenario
from .personas import PERSONAS

BASE_ENV = {
    "DATABASE_URL": "memory://",
    "APP_TOKEN": "scenario-token",
    "LLM_PROVIDER": "anthropic",
    "ANTHROPIC_API_KEY": "",
    "GOOGLE_API_KEY": "",
    "MISTRAL_API_KEY": "",
    "GARMIN_PERSONAL_API_KEY": "",
    "KNOWLEDGE_STATE_PATH": "",
}


def _reset_singletons() -> None:
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


@pytest.fixture
def scenario() -> Iterator[Callable[[str], Scenario]]:
    """`scenario("steady_intermediate")` → a Scenario on a brand-new app instance."""
    saved = {k: os.environ.get(k) for k in BASE_ENV}
    os.environ.update(BASE_ENV)
    _reset_singletons()

    def make(name: str) -> Scenario:
        from app.container import get_container
        from app.main import create_app

        _reset_singletons()
        client = TestClient(create_app())
        client.headers["Authorization"] = f"Bearer {BASE_ENV['APP_TOKEN']}"
        persona = PERSONAS[name]
        return Scenario(
            persona=persona,
            client=client,
            container=get_container(),
            history=persona.history.generate(),
        )

    yield make

    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    _reset_singletons()
