"""Where the phone app stands in each store: the version people can get, and the one on its
way there (being prepared, in review, approved, refused).

* Google Play: its Developer API, with the notifications' service account once it is invited
  in Play Console (view only). The public track lists its releases with their review state.
* App Store: the App Store Connect API, with a key of its own (ASC_*, role Developer: it can
  read, not submit). Without one, only the version people can get is known, from Apple's
  public lookup.

Garmin has no such API for its store.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from typing import Any

import httpx
import jwt

from app import push, versions
from app.config import Settings

APPLE_APP_ID = "6844726779"
PLAY_SCOPE = "https://www.googleapis.com/auth/androidpublisher"
PLAY_KEEP = 1200.0  # seconds: see the limit in _google_play

# Both stores' words in ours. `draft`: not sent. `waiting`: sent, the review hasn't begun.
# `queued`: sent after the review that is running. `approved`: waits for us to publish it.
_PLAY = {
    "DRAFT": "draft", "NOT_SENT_FOR_REVIEW": "draft", "IN_REVIEW": "review", "QUEUED": "queued",
    "APPROVED_NOT_PUBLISHED": "approved", "NOT_APPROVED": "rejected", "PUBLISHED": "live",
}
_APPLE = {
    "PREPARE_FOR_SUBMISSION": "draft", "READY_FOR_REVIEW": "draft", "DEVELOPER_REJECTED": "draft",
    "WAITING_FOR_REVIEW": "waiting", "IN_REVIEW": "review", "ACCEPTED": "review",
    "WAITING_FOR_EXPORT_COMPLIANCE": "review", "PENDING_DEVELOPER_RELEASE": "approved",
    "PENDING_APPLE_RELEASE": "publishing", "PROCESSING_FOR_DISTRIBUTION": "publishing",
    "REJECTED": "rejected", "METADATA_REJECTED": "rejected", "INVALID_BINARY": "rejected",
    "READY_FOR_DISTRIBUTION": "live",
}
_PLAY_TESTS = {"internal": "internal", "alpha": "closed", "beta": "open"}
_UNDER_WAY = ("waiting", "review", "queued", "approved", "publishing")


def _get(url: str, token: str, **params: str) -> dict[str, Any]:
    r = httpx.get(url, params=params, headers={"Authorization": f"Bearer {token}"}, timeout=5.0)
    r.raise_for_status()
    return r.json() if r.content else {}  # Google: a track without releases has no body


def _next(releases: list[tuple[str, str]], live: str | None) -> dict[str, Any] | None:
    """The version on its way: newer than the live one, one with the store before one that
    waits for us, then the newest."""
    coming = [(state in _UNDER_WAY, versions.version_key(v), v, state) for v, state in releases
              if state != "live" and (live is None or versions.newer(v, live))]
    return {"version": max(coming)[2], "state": max(coming)[3], "since": None} if coming else None


def _play_version(codes: Iterable[Any]) -> str | None:
    """Google Play's builds are numbered 2008000 for 2.8.0 (scripts/version.py build_number)."""
    b = max((int(c) for c in codes), default=0)
    return f"{b // 1_000_000}.{b // 1_000 % 1_000}.{b % 1_000}" if b else None


def _google_play(settings: Settings) -> dict[str, Any] | None:
    account = push.fcm_account(settings)
    if account is None:
        return None
    token = push.google_access_token(account, PLAY_SCOPE)
    app = f"{settings.play_host.rstrip('/')}/androidpublisher/v3/applications/{versions.BUNDLE_ID}"

    production = []
    # Google allows only a few of these reads an hour: the public track, and no other.
    for r in _get(f"{app}/tracks/production/releases", token).get("releases", []):
        state = _PLAY.get(str(r.get("releaseLifecycleState")).removeprefix("RELEASE_LIFECYCLE_STATE_"))
        if state and (v := _play_version(a["versionCode"] for a in r.get("activeArtifacts", []))):
            production.append((v, state))
    live = versions.newest(v for v, state in production if state == "live")
    tests = [{"track": track, "version": v} for r in versions.play_releases(settings)
             if (track := _PLAY_TESTS.get(str(r["track"]))) and (v := _play_version(r.get("versionCodes", [])))]
    return {"live": live, "next": _next(production, live), "tests": tests, "sees_review": True}


def _app_store(settings: Settings) -> dict[str, Any] | None:
    if not (settings.asc_private_key and settings.asc_key_id and settings.asc_issuer_id):
        found = versions.app_store_lookup()
        return None if found is None else {
            "live": found.get("version"), "next": None, "tests": [], "sees_review": False}
    now = int(time.time())
    token = jwt.encode(
        {"iss": settings.asc_issuer_id, "iat": now, "exp": now + 600, "aud": "appstoreconnect-v1"},
        settings.asc_private_key.replace("\\n", "\n"), algorithm="ES256",
        headers={"kid": settings.asc_key_id})
    api = f"{settings.asc_host.rstrip('/')}/v1"
    rows = _get(f"{api}/apps/{APPLE_APP_ID}/appStoreVersions", token, limit="20",
                **{"filter[platform]": "IOS",
                   "fields[appStoreVersions]": "versionString,appVersionState"})["data"]
    found = [(str(a["versionString"]), state) for r in rows if (a := r["attributes"])
             and (state := _APPLE.get(str(a.get("appVersionState"))))]
    builds = _get(f"{api}/builds", token, limit="1", sort="-uploadedDate",
                  include="preReleaseVersion",
                  **{"filter[app]": APPLE_APP_ID, "filter[processingState]": "VALID",
                     "fields[preReleaseVersions]": "version"}).get("included", [])
    live = versions.newest(v for v, state in found if state == "live")
    coming = _next(found, live)
    if coming and coming["state"] in ("waiting", "review"):
        sent = _get(f"{api}/reviewSubmissions", token, limit="1",
                    **{"filter[app]": APPLE_APP_ID, "filter[state]": "WAITING_FOR_REVIEW,IN_REVIEW",
                       "fields[reviewSubmissions]": "submittedDate"})["data"]
        coming["since"] = sent[0]["attributes"].get("submittedDate") if sent else None
    return {"live": live, "next": coming,
            "tests": [{"track": "testflight", "version": b["attributes"]["version"]} for b in builds],
            "sees_review": True}


def app_store(settings: Settings) -> dict[str, Any] | None:
    """`live`, `next` ({version, state, since: when it was sent, where the store says}),
    `tests` (the newest build on each test track) and `sees_review`; None when the store
    can't be read."""
    return versions.kept("store:ios", lambda: _app_store(settings))


def google_play(settings: Settings) -> dict[str, Any] | None:
    return versions.kept("store:android", lambda: _google_play(settings), keep=PLAY_KEEP)
