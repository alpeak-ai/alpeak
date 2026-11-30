"""Every image, font, audio or video file is recorded in assets.toml with where it comes
from (scripts/check_assets.py, AGENTS.md rule 10)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def _load():
    spec = importlib.util.spec_from_file_location("check_assets", REPO / "scripts" / "check_assets.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_assets"] = mod
    spec.loader.exec_module(mod)
    return mod


ca = _load()


def test_every_media_file_in_the_repo_is_recorded():
    assert ca.main() == []


def test_unrecorded_and_unapproved_files_are_caught(tmp_path):
    (tmp_path / "LICENSES").mkdir()
    (tmp_path / "LICENSES" / "OFL.txt").write_text("licence")
    entries = [
        {"paths": ["docs/screenshots/**"], "origin": "own"},
        {"paths": ["fonts/*.woff2"], "origin": "third-party", "source": "https://example.org",
         "licence": "OFL-1.1", "licence_file": "LICENSES/OFL.txt"},  # no approval
        {"paths": ["art/*.png"], "origin": "third-party", "source": "https://example.org",
         "licence": "CC0", "licence_file": "LICENSES/missing.txt", "approved": "owner"},
    ]
    files = ["docs/screenshots/a/b.png", "fonts/x.woff2", "art/y.png", "apps/web/public/exercises/z.webp"]
    problems = ca.check(entries, files, root=tmp_path)
    assert any("needs approved" in p for p in problems)
    assert any("LICENSES/missing.txt is missing" in p for p in problems)
    assert any(p.startswith("apps/web/public/exercises/z.webp: not in assets.toml") for p in problems)
    assert not any(p.startswith("docs/screenshots") for p in problems)


def test_glob_rules():
    assert ca._matches("a/b/c/d.png", "a/**/*.png")
    assert ca._matches("a/d.png", "a/**/*.png")
    assert not ca._matches("a/b/d.png", "a/*.png")
    assert ca._matches("docs/screenshots/x/y.jpg", "docs/screenshots/**")
