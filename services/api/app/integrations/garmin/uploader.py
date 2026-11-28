"""Garmin Connect uploader: auth + list/dump existing workouts + upload new ones.

Auth flow:
- First run: uses the provided email + password, prompts for MFA on stdin if needed, then
  dumps OAuth tokens to the tokenstore so subsequent runs don't re-auth.
- Subsequent runs: loads tokens from the tokenstore, no creds/MFA needed unless they expire.

Credentials are passed in (from Settings, which loads `.env`); we fall back to the
GARMIN_* environment variables when they aren't. The authenticated client is cached for
the process so a multi-session push reuses one session instead of re-authenticating (and
re-fetching the social profile) on every call — Garmin rate-limits auth/profile endpoints
hard, and repeated logins trigger 429s that surface as "Failed to retrieve social profile".
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from garminconnect import Garmin

_DEFAULT_TOKENSTORE = str(Path.home() / ".garminconnect")

_client: Garmin | None = None


def _prompt_mfa() -> str:
    """Ask for the MFA code on a terminal only. The server has no one at stdin: an
    `input()` there blocks the request forever (or dies with EOFError), so a push that
    needed a fresh login just hung with no result. Fail fast with the fix instead."""
    if not sys.stdin or not sys.stdin.isatty():
        raise RuntimeError(
            "Garmin asked for an MFA code, which the server can't answer — re-seed the "
            "tokenstore from a terminal: uv run --extra garmin python -m "
            "app.integrations.garmin.seed_tokens"
        )
    return input("Garmin MFA code: ").strip()


def _settings_tokenstore() -> str | None:
    """Tokenstore from Settings (which loads `.env`) — so token-only logins work even when
    the GARMIN_* vars aren't exported to the shell environment."""
    try:
        from app.config import get_settings

        return get_settings().garmin_tokenstore or None
    except Exception:  # noqa: BLE001 — best-effort fallback; never block login on this
        return None


def login(
    *,
    email: str | None = None,
    password: str | None = None,
    tokenstore: str | None = None,
    force: bool = False,
) -> Garmin:
    """Return an authenticated Garmin client, cached per process.

    Credentials default to the GARMIN_* environment variables when not passed. On first
    run we use email + password + (interactive) MFA and the library auto-saves OAuth
    tokens to the tokenstore. Subsequent runs load tokens from disk and skip SSO entirely
    (which matters because Garmin's login endpoint is aggressively rate-limited). The
    returned client is reused across calls so a single push authenticates once, not once
    per workout.
    """
    global _client
    if _client is not None and not force:
        return _client

    email = email or os.environ.get("GARMIN_EMAIL")
    password = password or os.environ.get("GARMIN_PASSWORD")
    store = tokenstore or os.environ.get("GARMIN_TOKENSTORE") or _settings_tokenstore() or _DEFAULT_TOKENSTORE

    from garminconnect import Garmin  # lazy: the module imports without the garmin extra

    client = Garmin(email=email, password=password, prompt_mfa=_prompt_mfa)
    from .token_vault import protect

    protect(client.client)  # tokens encrypted at rest when GARMIN_TOKEN_KEY is set
    # Passing tokenstore: tries to load existing tokens first, falls back to
    # credentials only if absent/expired, and on success writes tokens back.
    client.login(tokenstore=store)
    _client = client
    return client


def reset_login() -> None:
    """Drop the cached client (e.g. after an auth error) so the next call re-authenticates."""
    global _client
    _client = None


def list_workouts(limit: int = 50) -> list[dict[str, Any]]:
    return login().get_workouts(start=0, limit=limit)


def dump_workout(workout_id: int) -> dict[str, Any]:
    return login().get_workout_by_id(workout_id)


def upload_workout(payload: dict[str, Any]) -> dict[str, Any]:
    """Create a new workout in the user's Connect library."""
    return login().upload_workout(payload)
