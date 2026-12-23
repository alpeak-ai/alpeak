"""Admin > Versions (app/versions.py, app/app_clients.py). Pinned:

1. the app's `X-Alpeak-Client` header is recorded per person and kind of device, at most
   once a day unless it changed; a malformed one is ignored;
2. each app's state against the server's release and the live update: up to date, gets it
   next open, waits for the store update (other native parts), must update (too old);
3. groups count people per version, problems first, and leave out apps not seen lately;
4. the Admin endpoint answers with the server's version and the apps (no outside lookups
   outside production), the record goes with the account and is in the download;
5. the stores' release notes for a build, in the reader's language.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import app_clients, versions
from app.data.repository import InMemoryRepository
from app.models import AppClient, JoinMode
from app.version import app_version
from tests.test_auth_oidc import OWNER_SUB, Issuer, signed_in_client
from tests.test_push import FakeGoogle, _settings, google  # noqa: F401 (the fixture)

NOW = datetime(2026, 12, 19, 8, tzinfo=UTC)
PHONE = "platform=android; app=2.4.0; bundle=2.4.1; shell=0123456789abcdef"


# --- 1. the header ------------------------------------------------------------------------

def test_header_is_read_strictly():
    assert app_clients.parse(PHONE) == {
        "platform": "android", "app": "2.4.0", "bundle": "2.4.1", "shell": "0123456789abcdef"}
    assert app_clients.parse("platform=web; bundle=2.4.1; app=9.9.9") == {
        "platform": "web", "bundle": "2.4.1"}
    # Phone without its store version, unknown platform, junk versions: not counted.
    for bad in (None, "", "platform=ios; bundle=2.4.1", "platform=tv; bundle=1.0.0",
                "platform=web; bundle=<script>", "platform=android; app=2; bundle=2.4.1; shell=XYZ!"
                + "x" * 300):
        assert app_clients.parse(bad) is None
    # A shell that isn't a fingerprint is dropped, the rest kept.
    assert "shell" not in (app_clients.parse("platform=ios; app=2.4.0; bundle=2.4.0; shell=nope") or {})


def test_recorded_once_a_day_unless_it_changes():
    repo = InMemoryRepository()
    app_clients.seen(repo, "u1", PHONE, now=NOW)
    first = repo.get_app_client("u1", "android")
    assert first is not None and first.bundle_version == "2.4.1" and first.app_version == "2.4.0"
    app_clients.seen(repo, "u1", PHONE, now=NOW + timedelta(hours=3))
    assert repo.get_app_client("u1", "android") == first  # no write
    app_clients.seen(repo, "u1", PHONE.replace("bundle=2.4.1", "bundle=2.4.2"),
                     now=NOW + timedelta(hours=4))
    later = repo.get_app_client("u1", "android")
    assert later is not None and later.bundle_version == "2.4.2"
    app_clients.seen(repo, "u1", "platform=web; bundle=2.4.2", now=NOW)
    app_clients.seen(repo, "u1", "garbage", now=NOW)
    assert sorted(c.platform for c in repo.list_app_clients()) == ["android", "web"]


# --- 2. states ------------------------------------------------------------------------------

MANIFEST = {"version": "2.4.1", "shell": "aaaaaaaaaaaaaaaa", "oldestApp": "2.0.0"}


def _c(platform="android", app="2.4.0", bundle="2.4.0", shell="aaaaaaaaaaaaaaaa", user="u1",
       seen=NOW) -> AppClient:
    return AppClient(user_id=user, platform=platform, app_version=None if platform == "web" else app,
                     bundle_version=bundle, shell=None if platform == "web" else shell, seen_at=seen)


@pytest.mark.parametrize(("client", "state"), [
    (_c(bundle="2.4.1"), "current"),
    (_c(), "updating"),  # same native parts: takes the live update
    (_c(app="2.3.0", bundle="2.3.5", shell="bbbbbbbbbbbbbbbb"), "store"),  # other native parts
    (_c(app="1.90.0", bundle="1.90.0"), "blocked"),  # older than oldestApp
    (_c(platform="web", bundle="2.4.1"), "current"),
    (_c(platform="web", bundle="2.4.0"), "updating"),
])
def test_app_state(client, state):
    assert versions.app_state(client, "2.4.1", MANIFEST) == state


def test_state_unknown_without_a_live_update_for_this_release():
    assert versions.app_state(_c(), "2.4.1", None) == "unknown"
    assert versions.app_state(_c(), "2.4.1", {**MANIFEST, "version": "2.4.0"}) == "unknown"


def test_versions_compare_by_number():
    assert versions.newer("1.70.0", "1.9.3")
    assert versions.newest(["2.1.1", "2.10.0", "2.9.9", "junk"]) == "2.10.0"


# --- 3. groups ------------------------------------------------------------------------------

def test_groups_count_people_problems_first_and_skip_old_apps():
    clients = [
        _c(user="a", bundle="2.4.1"), _c(user="b", bundle="2.4.1"),
        _c(user="c", app="2.3.0", bundle="2.3.5", shell="bbbbbbbbbbbbbbbb"),
        _c(user="d", platform="web", bundle="2.4.1"),
        _c(user="e", bundle="2.2.0", seen=NOW - timedelta(days=versions.ACTIVE_DAYS + 1)),
    ]
    groups = versions.app_groups(clients, "2.4.1", MANIFEST, now=NOW)
    assert [(g["platform"], g["bundle_version"], g["people"], g["state"]) for g in groups] == [
        ("android", "2.3.5", 1, "store"),
        ("android", "2.4.1", 2, "current"),
        ("web", "2.4.1", 1, "current"),
    ]


# --- 4. the endpoint, delete, download -------------------------------------------------------

@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


@pytest.fixture
def app_client(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token, join=JoinMode.anyone)


def _repo():
    from app.container import get_container

    return get_container().repo


def test_admin_sees_what_people_run_and_it_goes_with_the_account(app_client, issuer):
    h = {"Authorization": f"Bearer {issuer.token('vic')}"}
    app_client.get("/auth/me", headers=h)
    version = app_client.get("/me/consent", headers=h).json()["version"]
    assert app_client.post("/me/consent", json={"version": version, "adult": True},
                           headers=h).status_code == 200
    phone = f"platform=ios; app=2.4.0; bundle={app_version()}; shell=0123456789abcdef"
    app_client.get("/me/plan", headers={**h, app_clients.HEADER: phone})
    (acct,) = [a for a in _repo().list_accounts() if a.subject.endswith("|vic")]

    admin = {"Authorization": f"Bearer {issuer.token(OWNER_SUB)}"}
    body = app_client.get("/admin/versions", headers=admin).json()
    assert body["server"] == app_version()
    assert body["looked_up"] is False and body["latest_release"] is None  # tests read nothing outside
    (row,) = body["apps"]
    assert row["platform"] == "ios" and row["app_version"] == "2.4.0" and row["people"] == 1
    assert row["state"] == "current"
    # Members don't get it.
    assert app_client.get("/admin/versions", headers=h).status_code == 403

    assert app_client.get("/me/export", headers=h).json()["apps"][0]["platform"] == "ios"
    assert app_client.delete("/me", headers=h).status_code == 200
    assert _repo().get_app_client(acct.user_id, "ios") is None


def test_sql_repository_keeps_and_wipes_apps(tmp_path):
    from app.data.repository_sql import SqliteRepository

    repo = SqliteRepository(str(tmp_path / "c.db"))
    repo.save_app_client(_c(user="u1"))
    repo.save_app_client(_c(user="u1", platform="web", bundle="2.4.1"))
    repo.save_app_client(_c(user="u10"))  # a longer id with the same start stays
    kept = repo.get_app_client("u1", "android")
    assert kept is not None and kept.bundle_version == "2.4.0"
    assert len(repo.list_app_clients()) == 3
    repo.wipe_user_data("u1")
    assert [c.user_id for c in repo.list_app_clients()] == ["u10"]


# --- 5. The stores' release notes ----------------------------------------------------------

@pytest.fixture
def fresh_lookups() -> Iterator[None]:
    versions._cache.clear()
    yield
    versions._cache.clear()


def _release(build: str, status: str, **notes: str) -> dict:
    return {"versionCodes": [build], "status": status,
            "releaseNotes": [{"language": k.replace("_", "-"), "text": v} for k, v in notes.items()]}


def test_play_notes_for_the_build_in_their_language(google: FakeGoogle, fresh_lookups: None):  # noqa: F811
    s = _settings(google)
    google.tracks = [
        # The upload itself has no notes; they are written when it goes to the testers.
        {"track": "internal", "releases": [_release("2008000", "completed")]},
        {"track": "alpha", "releases": [
            _release("2009000", "draft", en_US="Not out yet"),
            _release("2008000", "completed", en_US="Rest timer on the lock screen\n", fr_FR="Le repos")]},
        {"track": "production"},
    ]
    assert versions.play_notes(s, "2008000", "fr") == "Le repos"
    assert versions.play_notes(s, "2008000", "en") == "Rest timer on the lock screen"
    assert versions.play_notes(s, "2008000", "de") == "Rest timer on the lock screen"
    assert versions.play_notes(s, "2009000", "en") is None  # a draft
    assert versions.play_notes(s, "1", "en") is None
    assert google.open_edits == 0
    assert versions.play_version(s) is None  # nothing for everyone yet
    google.tracks[-1] = {"track": "production", "releases": [
        _release("2007001", "completed"), _release("2008000", "halted")]}
    versions._cache.clear()
    assert versions.play_version(s) == "2.7.1"


def test_no_play_notes_without_the_account_or_its_invitation(google: FakeGoogle, fresh_lookups: None):  # noqa: F811
    assert versions.play_notes(_settings(), "2008000", "en") is None
    versions._cache.clear()
    assert versions.play_notes(_settings(google), "2008000", "en") is None


def test_app_store_notes_for_the_version_in_their_language(google: FakeGoogle, fresh_lookups: None,  # noqa: F811
                                                           monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(versions, "APPLE_LOOKUP", f"{google.url}/lookup")
    google.app_store = {"gb": {"version": "2.9.0", "releaseNotes": "Rest timer\n"},
                        "fr": {"version": "2.9.0", "releaseNotes": "Le repos"},
                        "it": {"version": "2.8.0", "releaseNotes": "Vecchio"}}
    s = _settings()
    assert versions.store_notes(s, "ios", "2.9.0", "fr") == "Le repos"
    assert versions.store_notes(s, "ios", "2.9.0", "en") == "Rest timer"
    assert versions.store_notes(s, "ios", "2.9.0", "de") == "Rest timer"  # not in that store
    assert versions.store_notes(s, "ios", "2.9.0", "it") == "Rest timer"  # not there yet
    assert versions.store_notes(s, "ios", "3.0.0", "en") is None
    assert versions.store_notes(s, "web", "2.9.0", "en") is None
