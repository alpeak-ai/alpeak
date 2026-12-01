"""Real-API integration tests — these call the LIVE LLM provider and/or the REAL Garmin
Personal API (read-only). Nothing is mocked.

They are skipped automatically unless the matching credentials are present in the
environment (or services/api/.env, which Settings loads):

    uv run pytest -m llm tests/integration        # real LLM (needs LLM_PROVIDER + its *_API_KEY)
    uv run pytest -m garmin tests/integration     # real Garmin read (needs GARMIN_PERSONAL_API_KEY
                                                  #   + `uv sync --extra garmin-personal-api`)

CI never runs them keyless — .github/workflows/eval-live.yml runs them with secrets on the
self-hosted runner only.
"""

from __future__ import annotations

import importlib.util
import os

import pytest

_KEY_VAR = {
    "anthropic": "ANTHROPIC_API_KEY",
    "google": "GOOGLE_API_KEY",
    "mistral": "MISTRAL_API_KEY",
}


def llm_key_present() -> bool:
    provider = os.environ.get("LLM_PROVIDER", "anthropic")
    if provider == "openai_compatible":  # a local server may take no key
        return bool(os.environ.get("OPENAI_COMPATIBLE_BASE_URL")
                    and os.environ.get("OPENAI_COMPATIBLE_MODELS"))
    var = _KEY_VAR.get(provider)
    return bool(var and os.environ.get(var))


def garmin_ready() -> bool:
    return bool(os.environ.get("GARMIN_PERSONAL_API_KEY")) and (
        importlib.util.find_spec("garmin_personal_api") is not None
    )


def pytest_collection_modifyitems(config, items):
    for item in items:
        if "llm" in item.keywords and not llm_key_present():
            item.add_marker(
                pytest.mark.skip(
                    reason="needs a real LLM key: set LLM_PROVIDER + the matching *_API_KEY"
                )
            )
        if "garmin" in item.keywords and not garmin_ready():
            item.add_marker(
                pytest.mark.skip(
                    reason="needs GARMIN_PERSONAL_API_KEY + the garmin-personal-api extra "
                    "(uv sync --extra garmin-personal-api)"
                )
            )


@pytest.fixture
def live_client():
    """Real app via TestClient, in-memory DB, real LLM key from the environment (the live
    chat tests; test_garmin_live.py has its own)."""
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
