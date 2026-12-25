"""Admin > Versions: what runs where, in one place.

* the server: the release it runs, and the newest release (a newer one is not live yet);
* the phone apps: the newest phone build (a release that changed the phone app's native
  parts is tagged `app-vX.Y.Z`, which sends it to TestFlight and Play internal testing)
  and where each store stands (app.stores);
* the apps people really run (app.app_clients), grouped by version, each with what
  happens to it: up to date, gets the update when it next opens, waits for the store
  update (the live update doesn't fit its native parts), or must update from the store
  (older than `oldestApp`).

The outside facts come from public addresses, no key needed: GitHub's API for the
alpeak repo (releases, tags), Apple's public lookup for the App Store version, and the
server's own `/app-updates/latest.json` (the live update the phones read). Each is kept
for a few minutes (`_KEEP`) and is simply missing when it can't be read. Only production
reads them: tests and previews have no releases of their own.

`store_notes` are the release notes written in the store, which the phone app shows under
"A new version of Alpeak is on ...". Apple's come with its public lookup; Google Play's need
its key.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt

from app import clock, push
from app.config import Settings
from app.models import AppClient

logger = logging.getLogger(__name__)

REPO = "alpeak-ai/alpeak"
BUNDLE_ID = "ai.alpeak.app"
APP_STORE_COUNTRY = "ch"
# Apple's lookup answers in the language of the country asked for.
APP_STORE_BY_LANGUAGE = {"en": "gb", "fr": "fr", "de": "de", "it": "it"}
APPLE_LOOKUP = "https://itunes.apple.com/lookup"
ACTIVE_DAYS = 30  # apps seen within this many days are counted
_KEEP = 300.0
_cache: dict[str, tuple[float, Any]] = {}
# Why the last read of something failed, for the admin's eyes: the other side's own words.
problems: dict[str, str] = {}


def version_key(v: str) -> tuple[int, ...]:
    """"1.70.0" > "1.9.3": compared number by number."""
    out: list[int] = []
    for part in v.split("."):
        try:
            out.append(int(part))
        except ValueError:
            out.append(0)
    return tuple(out)


def newer(a: str, b: str) -> bool:
    return version_key(a) > version_key(b)


# --- Outside facts --------------------------------------------------------------------------

def _get_json(url: str) -> Any:
    with httpx.Client(timeout=5.0, follow_redirects=True,
                      headers={"User-Agent": "alpeak-server", "Accept": "application/json"}) as http:
        r = http.get(url)
        r.raise_for_status()
        return r.json()


def _reason(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        try:
            return str(exc.response.json()["error"]["message"])
        except (ValueError, KeyError, TypeError):
            return f"HTTP {exc.response.status_code}"
    return type(exc).__name__


def kept(key: str, read: Callable[[], Any], keep: float = _KEEP) -> Any:
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < keep:
        return hit[1]
    problems.pop(key, None)
    try:
        value = read()
    except (httpx.HTTPError, jwt.PyJWTError, ValueError, KeyError, TypeError, IndexError) as exc:
        logger.warning("versions: can't read %s (%s)", key, exc)
        problems[key] = _reason(exc)
        value = None
    _cache[key] = (time.monotonic(), value)
    return value


def _changes(notes: str) -> list[str]:
    """The merged pull requests' titles, from the notes GitHub writes for a release."""
    return re.findall(r"^\* (.+?) by @\S+ in https://\S+$", notes, re.MULTILINE)


def releases() -> list[dict[str, Any]] | None:
    """The newest releases, newest first (one marked as a pre-release was rolled back)."""
    def read() -> list[dict[str, Any]]:
        rows = [{"version": str(r["tag_name"]).removeprefix("v"), "at": str(r["published_at"]),
                 "changes": _changes(str(r.get("body") or "").replace("\r", ""))}
                for r in _get_json(f"https://api.github.com/repos/{REPO}/releases?per_page=30")
                if not r.get("prerelease")]
        return sorted(rows, key=lambda r: version_key(r["version"]), reverse=True)
    return kept("releases", read)


def phone_builds() -> list[str] | None:
    """The versions built for the stores (`app-v*` tags), oldest first."""
    def read() -> list[str]:
        refs = _get_json(f"https://api.github.com/repos/{REPO}/git/matching-refs/tags/app-v")
        return sorted((str(r["ref"]).rsplit("/app-v", 1)[-1] for r in refs), key=version_key)
    return kept("phone-builds", read)


def _app_store(country: str) -> dict[str, Any]:
    """The app as one country's App Store shows it (`version`, `releaseNotes`), or empty."""
    def read() -> dict[str, Any]:
        r = _get_json(f"{APPLE_LOOKUP}?bundleId={BUNDLE_ID}&country={country}")
        return (r.get("results") or [{}])[0]
    return kept(f"app-store:{country}", read) or {}


def app_store_lookup() -> dict[str, Any] | None:
    """Our own country's App Store: empty when the app isn't there, None when not read."""
    _app_store(APP_STORE_COUNTRY)
    return _cache[f"app-store:{APP_STORE_COUNTRY}"][1]


def live_update(public_url: str) -> dict[str, Any] | None:
    if not public_url.strip():
        return None
    url = public_url.rstrip("/") + "/app-updates/latest.json"
    return kept(f"live-update:{url}", lambda: _get_json(url))


def play_releases(settings: Settings) -> list[dict[str, Any]]:
    return kept("play", lambda: _play_releases(settings)) or []


def _play_releases(settings: Settings) -> list[dict[str, Any]]:
    """Every release people can get, on every track, as Google Play has them now. Its API
    reads them through an "edit" (a draft of changes), dropped again without changes."""
    from app import stores

    account = push.fcm_account(settings)
    if account is None:
        return []
    edits = f"{settings.play_host.rstrip('/')}/androidpublisher/v3/applications/{BUNDLE_ID}/edits"
    token = push.google_access_token(account, stores.PLAY_SCOPE)
    with httpx.Client(timeout=5.0, headers={"Authorization": f"Bearer {token}"}) as http:
        r = http.post(edits)
        r.raise_for_status()
        edit = f"{edits}/{r.json()['id']}"
        try:
            r = http.get(f"{edit}/tracks")
            r.raise_for_status()
        finally:
            http.delete(edit)
    return [{**rel, "track": track.get("track")} for track in r.json().get("tracks", []) for rel in track.get("releases", [])
            if rel.get("status") in ("completed", "inProgress")]


def app_store_notes(version: str, locale: str) -> str | None:
    """The App Store's release notes for `version`, from the store of a country that speaks
    `locale`, else the English one, else our own."""
    for country in (APP_STORE_BY_LANGUAGE.get(locale), APP_STORE_BY_LANGUAGE["en"], APP_STORE_COUNTRY):
        app = _app_store(country) if country else {}
        if app.get("version") == version and str(app.get("releaseNotes", "")).strip():
            return str(app["releaseNotes"]).strip()
    return None


def store_notes(settings: Settings, platform: str, build: str, locale: str) -> str | None:
    if platform == "ios":
        return app_store_notes(build, locale)
    return play_notes(settings, build, locale) if platform == "android" else None


def play_notes(settings: Settings, build: str, locale: str) -> str | None:
    """Google Play's release notes for one build (its version code), in `locale`, else in
    English, else none."""
    notes = [n for rel in play_releases(settings)
             if build in rel.get("versionCodes", []) for n in rel.get("releaseNotes", [])]
    for lang in (locale, "en"):
        for n in notes:
            if str(n.get("language", "")).split("-")[0] == lang and str(n.get("text", "")).strip():
                return str(n["text"]).strip()
    return None


def newest(versions: Iterable[str]) -> str | None:
    vs = [v for v in versions if v and v[0].isdigit()]
    return max(vs, key=version_key) if vs else None


def outside_facts(settings: Settings) -> dict[str, Any]:
    """What GitHub, the stores and our own live update say, read side by side (each at most
    a few seconds). Empty outside production."""
    from app import stores

    if not settings.is_production:
        return {}
    jobs: dict[str, Callable[[], Any]] = {
        "releases": releases, "phone_builds": phone_builds,
        "live_update": lambda: live_update(settings.public_url),
        "ios": lambda: stores.app_store(settings), "android": lambda: stores.google_play(settings),
    }
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {k: pool.submit(f) for k, f in jobs.items()}
        return {k: f.result() for k, f in futures.items()}


# --- What happens to each app ----------------------------------------------------------------

def app_state(c: AppClient, server: str, manifest: dict[str, Any] | None) -> str:
    """`current`: runs the server's release. `updating`: gets it the next time it opens
    (the website reloads; a phone takes the live update). `store`: keeps working on the
    screens it has, and needs the store update for the newer ones (its native parts don't
    fit the live update). `blocked`: older than the oldest store app the server still
    serves: it shows "Update Alpeak". `unknown`: no live update to compare with."""
    if c.platform == "web":
        return "current" if c.bundle_version == server else "updating"
    oldest = (manifest or {}).get("oldestApp") or ""
    if oldest and c.app_version and newer(oldest, c.app_version):
        return "blocked"
    if c.bundle_version == server:
        return "current"
    if not manifest or manifest.get("version") != server:
        return "unknown"
    if c.shell and manifest.get("shell") and c.shell != manifest["shell"]:
        return "store"
    return "updating"


def app_groups(clients: Iterable[AppClient], server: str, manifest: dict[str, Any] | None,
               now: datetime | None = None) -> list[dict[str, Any]]:
    """Apps seen in the last `ACTIVE_DAYS`, one row per platform + store version + screens,
    with how many people and what happens to them. Problems first, then newest."""
    now = now or clock.now()
    since = now - timedelta(days=ACTIVE_DAYS)
    groups: dict[tuple[str, str | None, str], dict[str, Any]] = {}
    for c in clients:
        seen = c.seen_at if c.seen_at.tzinfo else c.seen_at.replace(tzinfo=UTC)
        if seen < since:
            continue
        key = (c.platform, c.app_version, c.bundle_version)
        g = groups.setdefault(key, {
            "platform": c.platform, "app_version": c.app_version,
            "bundle_version": c.bundle_version, "people": 0, "last_seen": seen,
            "state": app_state(c, server, manifest)})
        g["people"] += 1
        g["last_seen"] = max(g["last_seen"], seen)
        # A group mixing native parts (shouldn't happen for one store version): the worst wins.
        state = app_state(c, server, manifest)
        if _RANK[state] < _RANK[g["state"]]:
            g["state"] = state
    return sorted(groups.values(), key=lambda g: (
        _RANK[g["state"]], g["platform"], tuple(-n for n in version_key(g["bundle_version"]))))


_RANK = {"blocked": 0, "store": 1, "unknown": 2, "updating": 3, "current": 4}
