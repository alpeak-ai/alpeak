"""App version: one semver source (repo-root VERSION), reported by the API, and the bump
tooling main's release workflow runs after each merge (AGENTS.md rule 6)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.version import app_version

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts" / "version.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("version_script", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["version_script"] = mod
    spec.loader.exec_module(mod)
    return mod


vs = _load_script()


def test_app_version_is_the_version_file_and_semver():
    v = app_version()
    assert v == (REPO / "VERSION").read_text().strip()
    vs.parse(v)  # raises if not MAJOR.MINOR.PATCH


def test_api_reports_the_version(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "memory://")
    app = create_app()
    assert app.version == app_version()
    body = TestClient(app).get("/healthz").json()
    assert body["version"] == app_version()
    # How the server is set up is the owner's business (/healthz/details, test_auth).
    assert "database_backend" not in body and "llm_provider" not in body


def test_manifests_mirror_the_version_file():
    assert set(vs.manifest_versions().values()) == {app_version()}


@pytest.mark.parametrize(
    ("v", "part", "expected"),
    [
        ("0.2.0", "patch", "0.2.1"),
        ("0.2.9", "patch", "0.2.10"),
        ("0.2.3", "minor", "0.3.0"),
        ("0.2.3", "major", "1.0.0"),
        ("1.9.9", "minor", "1.10.0"),
    ],
)
def test_bump(v, part, expected):
    assert vs.bumped(v, part) == expected


@pytest.mark.parametrize("bad", ["1.2", "v1.2.3", "1.2.3-rc1", "01.2.3", ""])
def test_parse_rejects_non_semver(bad):
    with pytest.raises(ValueError):
        vs.parse(bad)


@pytest.mark.parametrize(
    ("labels", "part"),
    [
        ([], "patch"),
        (["ui", "preview"], "patch"),
        (["minor"], "minor"),
        (["Minor", "ui"], "minor"),
        (["minor", "major"], "major"),  # the bigger one wins
        (["patch"], "patch"),
    ],
)
def test_merged_pr_label_picks_the_bump(labels, part):
    assert vs.part_from_labels(labels) == part


def test_a_release_numbers_the_features_that_ship_in_it(tmp_path, monkeypatch):
    f = tmp_path / "features.py"
    f.write_text('works=Works(web=None, ios="next", android="2.8.0")  # "next" stays here\n')
    monkeypatch.setattr(vs, "FEATURES", f)
    vs.stamp_features("2.9.0")
    assert f.read_text() == 'works=Works(web=None, ios="2.9.0", android="2.8.0")  # "next" stays here\n'


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def _commit_version(repo: Path, v: str, msg: str) -> str:
    (repo / "VERSION").write_text(v + "\n")
    _git(repo, "add", "VERSION")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg)
    return _git(repo, "rev-parse", "HEAD")


def test_release_skips_a_commit_that_bumped_by_hand(tmp_path, monkeypatch):
    """A PR opened before main bumped by itself still carries its own bump: main keeps
    it instead of bumping twice. Any other merge gets bumped."""
    _git(tmp_path, "init", "-q")
    _commit_version(tmp_path, "0.4.0", "start")
    hand = _commit_version(tmp_path, "0.5.0", "PR that bumped by hand")
    (tmp_path / "other.txt").write_text("x")
    _git(tmp_path, "add", "other.txt")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "plain PR")
    plain = _git(tmp_path, "rev-parse", "HEAD")
    monkeypatch.setattr(vs, "ROOT", tmp_path)
    assert vs.changed_by_hand(hand) is True
    assert vs.changed_by_hand(plain) is False
    assert vs.version_at("no-such-ref") is None
    monkeypatch.setattr(vs, "VERSION_FILE", tmp_path / "VERSION")
    assert vs.release(hand, ["minor"]) == ("0.5.0", False)
    written: list[str] = []
    monkeypatch.setattr(vs, "write_all", written.append)
    assert vs.release(plain, ["minor"]) == ("0.6.0", True)
    assert written == ["0.6.0"]


def test_check_cli_passes_on_this_tree():
    r = subprocess.run([sys.executable, str(SCRIPT), "check"], check=False, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("memory://", "memory"),
        ("", "memory"),
        ("sqlite:////data/coach.db", "sqlite"),
        ("postgresql+psycopg://coach:secret@db:5432/coach", "postgres"),
    ],
)
def test_healthz_names_the_store_kind_never_the_url(url, kind):
    from app.routers.health import _backend

    assert _backend(url) == kind
