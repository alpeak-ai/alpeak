#!/usr/bin/env python3
"""Every image, font, audio or video file in the repo is recorded in assets.toml.

    python3 scripts/check_assets.py      # exit 1 and list every problem

Guards AGENTS.md rule 10 (2026-11-30: exercise pictures labelled "public domain" turned out
to be copied from elsewhere): a new media file fails CI until someone records where it comes
from. Third-party entries also need a source, a licence, a licence file in the repo and who
approved it. Run by services/api/tests/test_third_party_assets.py. Standard library only.
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MANIFEST = REPO / "assets.toml"

MEDIA = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg", ".ico", ".bmp", ".tif", ".tiff",
    ".heic", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp3", ".wav", ".ogg", ".m4a",
    ".mp4", ".webm", ".mov", ".lottie",
}
# Generated, installed or local-only folders (never committed).
SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__", ".pytest_cache",
    "test-results", "playwright-report", "Pods", ".gradle", "DerivedData", "coverage",
    ".ruff_cache", ".mypy_cache", ".wrangler", "public-dist",
}
THIRD_PARTY_FIELDS = ("source", "licence", "licence_file", "approved")


def media_files(root: Path = REPO) -> list[str]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if Path(name).suffix.lower() in MEDIA:
                out.append(Path(dirpath, name).relative_to(root).as_posix())
    return sorted(out)


def _matches(path: str, pattern: str) -> bool:
    """Glob match on the whole path: `**` crosses folders, `*` and `?` don't."""
    rx = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            rx, i = rx + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            rx, i = rx + ".*", i + 2
        elif pattern[i] == "*":
            rx, i = rx + "[^/]*", i + 1
        elif pattern[i] == "?":
            rx, i = rx + "[^/]", i + 1
        else:
            rx, i = rx + re.escape(pattern[i]), i + 1
    return re.fullmatch(rx, path) is not None


def check(entries: list[dict], files: list[str], root: Path = REPO) -> list[str]:
    problems = []
    for e in entries:
        label = ", ".join(e.get("paths", [])) or "(no paths)"
        if e.get("origin") not in ("own", "third-party"):
            problems.append(f"assets.toml {label}: origin must be 'own' or 'third-party'")
        if e.get("origin") == "third-party":
            missing = [f for f in THIRD_PARTY_FIELDS if not e.get(f)]
            if missing:
                problems.append(f"assets.toml {label}: third-party entry needs {', '.join(missing)}")
            elif not (root / e["licence_file"]).is_file():
                problems.append(f"assets.toml {label}: licence file {e['licence_file']} is missing")
    patterns = [p for e in entries for p in e.get("paths", [])]
    for f in files:
        if not any(_matches(f, p) for p in patterns):
            problems.append(
                f"{f}: not in assets.toml. Record where it comes from; anything not made for "
                "this project needs the project owner's explicit approval first (AGENTS.md rule 10)."
            )
    return problems


def main() -> list[str]:
    entries = tomllib.loads(MANIFEST.read_text()).get("asset", [])
    return check(entries, media_files())


if __name__ == "__main__":
    found = main()
    for p in found:
        print(p)
    sys.exit(1 if found else 0)
