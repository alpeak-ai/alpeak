"""The shell guard the release workflow leans on (security re-audit 2026-11-28: L21).

Real git, real scripts, a throwaway repository:

* `.github/scripts/unreleased-merges.sh` recognises a release commit by what it changes,
  not by an author name or a subject a pull request can imitate.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
UNRELEASED = REPO / ".github/scripts/unreleased-merges.sh"
RULES = "services/api/app/rulebook/rules.json"
CODE = "services/api/app/rulebook/pack.py"
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def git(repo: Path, *args: str, env: dict | None = None) -> str:
    return subprocess.run(["git", *args], cwd=repo, env=env or ENV, check=True,
                          capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "master")
    for path, text in {RULES: '{"rules": []}\n', CODE: "X = 1\n", "VERSION": "1.0.0\n",
                       ".github/CODEOWNERS": "* @owner\n"}.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "start")
    return tmp_path


def test_only_a_real_release_commit_is_skipped(repo):
    base = git(repo, "rev-parse", "HEAD").strip()
    bot = {**ENV, "GIT_AUTHOR_NAME": "github-actions[bot]", "GIT_COMMITTER_NAME": "github-actions[bot]"}
    # The release job's commit: only version files, subject "Release X.Y.Z".
    (repo / "VERSION").write_text("1.0.1\n")
    git(repo, "commit", "-qam", "Release 1.0.1", env=bot)
    # A change dressed up as one: same author name and subject, but it touches code.
    (repo / CODE).write_text("X = 2\n")
    (repo / "VERSION").write_text("1.0.2\n")
    git(repo, "commit", "-qam", "Release 1.0.2", env=bot)
    disguised = git(repo, "rev-parse", "HEAD").strip()
    # An ordinary merge.
    (repo / CODE).write_text("X = 3\n")
    git(repo, "commit", "-qam", "Merge pull request #1")
    merge = git(repo, "rev-parse", "HEAD").strip()

    out = subprocess.run([str(UNRELEASED), f"{base}..HEAD"], cwd=repo, env=ENV, check=True,
                         capture_output=True, text=True).stdout
    assert [line.split()[0] for line in out.splitlines()] == [merge, disguised]
    assert subprocess.run([str(UNRELEASED), f"{base}..{base}"], cwd=repo, env=ENV, check=True,
                          capture_output=True, text=True).stdout == ""


def test_a_release_named_commit_that_changes_a_dependency_is_not_a_release(repo):
    """Third audit L30: only the lock files, subject "Release X.Y.Z": it shipped without
    its own green run."""
    lock = repo / "services/api/uv.lock"
    lock.write_text('name = "app"\nversion = "1.0.0"\n\nname = "dep"\nversion = "2.0.0"\n'
                    'sdist = { url = "https://files.example/dep-2.0.0.tar.gz" }\n')
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "add a lock file")
    base = git(repo, "rev-parse", "HEAD").strip()

    def unreleased() -> list[str]:
        out = subprocess.run([str(UNRELEASED), f"{base}..HEAD"], cwd=repo, env=ENV,
                             check=True, capture_output=True, text=True).stdout
        return [line.split()[0] for line in out.splitlines()]

    # A real one: VERSION and the project's own version line.
    (repo / "VERSION").write_text("1.0.1\n")
    lock.write_text(lock.read_text().replace('version = "1.0.0"', 'version = "1.0.1"'))
    git(repo, "commit", "-qam", "Release 1.0.1")
    assert unreleased() == []
    # Only the lock file, pointing a dependency somewhere else.
    lock.write_text(lock.read_text().replace("files.example", "evil.example"))
    git(repo, "commit", "-qam", "Release 1.0.2")
    swapped = git(repo, "rev-parse", "HEAD").strip()
    assert unreleased() == [swapped]
    # VERSION too, but a dependency's version line moved with it.
    (repo / "VERSION").write_text("1.0.3\n")
    lock.write_text(lock.read_text().replace('version = "2.0.0"', 'version = "9.9.9"'))
    git(repo, "commit", "-qam", "Release 1.0.3")
    bumped = git(repo, "rev-parse", "HEAD").strip()
    assert unreleased() == [bumped, swapped]
