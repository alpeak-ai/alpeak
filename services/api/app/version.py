"""The app's semantic version, read from the repo-root `VERSION` file (the single source).

Every PR bumps it (AGENTS.md rule 6, enforced by `scripts/version.py check` in CI); the web
app shows it in Settings next to the API's, so a glance tells which build is live.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path


def _find_version_file() -> Path:
    # Repo checkout: <repo>/services/api/app/version.py → <repo>/VERSION.
    # Docker image: /app/app/version.py → /app/VERSION (copied by services/api/Dockerfile).
    for parent in Path(__file__).resolve().parents:
        cand = parent / "VERSION"
        if cand.is_file():
            return cand
    raise FileNotFoundError("VERSION file not found above services/api/app")


@lru_cache
def app_version() -> str:
    return _find_version_file().read_text().strip()
