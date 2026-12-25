"""Admin > Versions (app/versions.py, app/app_clients.py). Pinned:

1. the app's `X-Alpeak-Client` header is recorded per person and kind of device, at most
   once a day unless it changed; a malformed one is ignored;
2. each app's state against the server's release and the live update: up to date, gets it
   next open, waits for the store update (other native parts), must update (too old);
3. groups count people per version, problems first, and leave out apps not seen lately;
4. the Admin endpoint answers with the server's version and the apps (no outside lookups
   outside production), the record goes with the account and is in the download;
5. the stores' release notes for a build, in the reader's language;
6. where each store stands (app/stores.py): what people can get, and what is in review.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import app_clients, stores, versions
from app.data.repository import InMemoryRepository
from app.models import AppClient, JoinMode
from app.version import app_version
from tests.test_auth_oidc import OWNER_SUB, Issuer, signed_in_client
from tests.test_push import (  # noqa: F401 (the fixture)
    EC_KEY,
    FakeGoogle,
    _pem,
    _settings,
    google,
)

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
    # The watch app that follows the phone.
    assert (app_clients.parse(PHONE + "; watch=1.19.0") or {}).get("watch") == "1.19.0"
    assert app_clients.parse(PHONE + "; watch=<x>") == app_clients.parse(PHONE)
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
    versions.problems.clear()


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


# --- 6. Where each store stands -------------------------------------------------------------

def _play(code: int, state: str) -> dict:
    return {"activeArtifacts": [{"versionCode": code}],
            "releaseLifecycleState": f"RELEASE_LIFECYCLE_STATE_{state}"}


def test_google_play_tells_what_is_live_and_what_is_in_review(google: FakeGoogle, fresh_lookups: None):  # noqa: F811
    s = _settings(google)
    google.tracks = [{"track": "internal", "releases": [_release("2012000", "completed")]},
                     {"track": "alpha", "releases": [_release("2012000", "draft"), _release("2009000", "completed")]},
                     {"track": "production", "releases": [_release("2009000", "completed")]}]
    google.releases = {"production": [_play(2009000, "IN_REVIEW")]}
    # The first version is in review: nobody can get the app yet.
    assert stores.google_play(s) == {"live": None, "next": {"version": "2.9.0", "state": "review", "since": None},
                                     "tests": [{"track": "internal", "version": "2.12.0"}, {"track": "closed", "version": "2.9.0"}], "sees_review": True}
    versions._cache.clear()
    google.tracks = []
    google.releases = {"production": [_play(2009000, "PUBLISHED"), _play(2008000, "NOT_APPROVED"),
                                      _play(2011000, "QUEUED"), _play(2012000, "DRAFT")]}
    # An older refusal is over; what Google has goes before our own draft.
    assert stores.google_play(s) == {"live": "2.9.0", "next": {"version": "2.11.0", "state": "queued", "since": None},
                                     "tests": [], "sees_review": True}
    assert google.open_edits == 0


def test_a_store_that_cant_be_read_is_none(google: FakeGoogle, fresh_lookups: None):  # noqa: F811
    assert stores.google_play(_settings()) is None  # no account
    versions._cache.clear()
    assert stores.google_play(_settings(google)) is None  # not invited
    assert versions.problems["store:android"] == "The caller does not have permission"
    google.tracks = []
    versions._cache.clear()
    assert stores.google_play(_settings(google)) is not None
    assert "store:android" not in versions.problems


def _apple(google: FakeGoogle, *rows: tuple[str, str], build: str | None = None) -> None:  # noqa: F811
    google.apple = {
        "appStoreVersions": {"data": [
            {"attributes": {"versionString": v, "appVersionState": st}} for v, st in rows]},
        "reviewSubmissions": {"data": [{"attributes": {"submittedDate": "2026-12-20T12:54:49.126Z"}}]},
        "builds": {"data": [], **({"included": [{"attributes": {"version": build}}]} if build else {})}}


def test_the_app_store_with_a_key(google: FakeGoogle, fresh_lookups: None):  # noqa: F811
    import jwt

    s = _settings(asc_private_key=_pem(EC_KEY).replace("\n", "\\n"), asc_key_id="K1",
                  asc_issuer_id="I1", asc_host=google.url)
    _apple(google, ("2.12.0", "WAITING_FOR_REVIEW"), ("2.9.0", "READY_FOR_DISTRIBUTION"),
           ("2.8.0", "REPLACED_WITH_NEW_VERSION"), build="2.12.0")
    assert stores.app_store(s) == {"live": "2.9.0", "next": {"version": "2.12.0", "state": "waiting", "since": "2026-12-20T12:54:49.126Z"},
                                   "tests": [{"track": "testflight", "version": "2.12.0"}], "sees_review": True}
    claims = jwt.decode(google.apple_token, EC_KEY.public_key(), algorithms=["ES256"],
                        audience="appstoreconnect-v1")
    assert claims["iss"] == "I1" and claims["exp"] - claims["iat"] <= 1200
    assert jwt.get_unverified_header(google.apple_token)["kid"] == "K1"
    versions._cache.clear()
    _apple(google, ("2.12.0", "METADATA_REJECTED"))
    assert stores.app_store(s) == {"live": None, "next": {"version": "2.12.0", "state": "rejected", "since": None},
                                   "tests": [], "sees_review": True}


def test_the_app_store_without_a_key_tells_only_what_is_live(google: FakeGoogle, fresh_lookups: None,  # noqa: F811
                                                             monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(versions, "APPLE_LOOKUP", f"{google.url}/lookup")
    nothing = {"live": None, "next": None, "tests": [], "sees_review": False}
    assert stores.app_store(_settings()) == nothing
    versions._cache.clear()
    google.app_store = {"ch": {"version": "2.9.0"}}
    assert stores.app_store(_settings()) == {**nothing, "live": "2.9.0"}
    versions._cache.clear()
    monkeypatch.setattr(versions, "APPLE_LOOKUP", "http://127.0.0.1:1/lookup")
    assert stores.app_store(_settings()) is None


# --- 7. The releases ------------------------------------------------------------------------

def test_releases_with_what_changed_and_where_each_stands(app_client, issuer, fresh_lookups: None,
                                                          monkeypatch: pytest.MonkeyPatch):
    notes = ("Self-hosting: ...\r\n\r\n## What's Changed\r\n"
             "* Walks on the plan by @Someone in https://github.com/alpeak-ai/alpeak/pull/1\r\n"
             "\r\n**Full Changelog**: https://github.com/x")
    row = {"published_at": "2026-12-25T14:52:48Z", "body": notes, "prerelease": False}
    monkeypatch.setattr(versions, "_get_json", lambda url: [
        {**row, "tag_name": "v2.9.0", "body": None}, {**row, "tag_name": "v2.10.0"},
        {**row, "tag_name": "v2.11.0", "prerelease": True}])  # rolled back
    found = versions.releases()
    assert found is not None
    assert [(r["version"], r["changes"]) for r in found] == [("2.10.0", ["Walks on the plan"]), ("2.9.0", [])]

    monkeypatch.setattr(versions, "outside_facts", lambda s: {
        "releases": found, "phone_builds": ["2.9.0"], "android": None,
        "ios": {"live": "2.9.0", "next": None, "tests": [], "sees_review": True}})
    body = app_client.get("/admin/versions",
                          headers={"Authorization": f"Bearer {issuer.token(OWNER_SUB)}"}).json()
    assert body["latest_release"] == "2.10.0"
    assert {w["platform"]: (w["state"], w["build"]) for w in body["releases"][0]["where"]} == {
        "web": ("live", None), "ios": ("live", "2.9.0"), "android": ("unknown", None)}
