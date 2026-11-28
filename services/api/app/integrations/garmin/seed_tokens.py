"""Seed the Garmin OAuth tokenstore interactively (run once).

The web app pushes workouts from a server process that has no stdin, so it can't answer
an MFA prompt. Run this once from a terminal to authenticate (email + password, plus MFA
if your account needs it); it caches OAuth tokens to the tokenstore, after which the
server reuses them with no MFA until they expire.

Usage (from services/api):

    uv run --extra garmin python -m app.integrations.garmin.seed_tokens

Reads GARMIN_EMAIL / GARMIN_PASSWORD / GARMIN_TOKENSTORE from the environment or `.env`.
Requires network access to: connect.garmin.com, connectapi.garmin.com, sso.garmin.com,
diauth.garmin.com, mobile.integration.garmin.com.
"""

from __future__ import annotations

from app.config import get_settings
from app.integrations.garmin.uploader import login


def main() -> int:
    s = get_settings()
    if not (s.garmin_email and s.garmin_password):
        print("GARMIN_EMAIL / GARMIN_PASSWORD are not set (check services/api/.env).")
        return 1
    try:
        client = login(
            email=s.garmin_email,
            password=s.garmin_password,
            tokenstore=s.garmin_tokenstore or None,
            force=True,
        )
    except Exception as exc:  # noqa: BLE001 — CLI: show the reason and exit non-zero
        print(f"Login failed: {exc}")
        return 1
    name = getattr(client, "display_name", None) or getattr(client, "full_name", "") or "?"
    print(f"Logged in as {name}. Tokens cached to {s.garmin_tokenstore!r}.")
    print("The server can now push workouts without an MFA prompt.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
