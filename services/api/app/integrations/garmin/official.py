"""Garmin through Garmin's official developer program (Connect Developer Program, Starter).

The member connects on Garmin's own consent page: OAuth 2.0 with PKCE, so no Garmin
password ever reaches Alpeak. Garmin then *pushes* their new data to us (Starter has no
pulling and no history from before they connected): `POST /integrations/garmin/push/<key>`
with batches of summaries (workouts, nights, daily heart rate, overnight HRV). We store
them as observations, and the usual sync job "pulls" from what was stored, exactly like
the phone health stores (`PhoneHealthProvider`), so plan matching, the profile and the
coach's review treat Garmin like any other source.

- Tokens are kept per member, encrypted with GARMIN_TOKEN_KEY (`token_vault.seal`).
- Garmin doesn't sign its calls. The address it posts to carries a key derived from our
  client secret (`push_key`), which only Garmin and we know; Admin shows the address to
  paste into Garmin's portal.
- Data that arrives for someone who withdrew consent, or who disconnected, is dropped.
- Sending workouts to the Garmin calendar (Training API) comes in a later step.

Garmin's payload fields follow its Health API and Activity API specifications; anything we
don't recognise is skipped, never an error, so a new field or summary type can't break the
address Garmin depends on.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import httpx

from app import i18n
from app.data.observation import activity_to_observations, recovery_to_observations
from app.integrations.phone_health import PhoneHealthProvider
from app.integrations.registry import ProviderStatus
from app.models import ActivityKind, ActivitySummary, RecoverySnapshot

from .token_vault import seal, unseal

if TYPE_CHECKING:
    from app.config import Settings
    from app.data.repository import Repository

logger = logging.getLogger("ai-gym-coach.garmin_official")

NAME = "garmin"  # same source name as before: Garmin's data outranks the phone stores
TIMEOUT = 15.0
STATE_TTL = timedelta(minutes=30)  # how long a started sign-in may take
REFRESH_EARLY = 600  # seconds: refresh an access token this long before it expires

# Garmin activity types (upper case in the push) that are strength work.
STRENGTH_TYPES = frozenset({"STRENGTH_TRAINING", "STRENGTH", "INDOOR_CARDIO_STRENGTH"})
NOT_TRAINING_TYPES = frozenset({"BREATHWORK", "MEDITATION", "TRANSITION", "OTHER"})


class GarminOAuthError(Exception):
    """Garmin refused or couldn't finish the sign-in (the message is for the log only)."""


def is_configured(settings: Settings) -> bool:
    return bool(settings.garmin_client_id and settings.garmin_client_secret)


def push_key(settings: Settings) -> str:
    """The secret part of the address Garmin posts to: derived from the client secret, so
    there's nothing extra to set up, and a new secret means a new address."""
    mac = hmac.new(settings.garmin_client_secret.encode(), b"alpeak-garmin-push-v1", hashlib.sha256)
    return mac.hexdigest()[:40]


def callback_path() -> str:
    return "/integrations/garmin/callback"


def push_path(settings: Settings) -> str:
    return f"/integrations/garmin/push/{push_key(settings)}"


def public_address(settings: Settings, path: str) -> str:
    """The address as Garmin must call it: through the web app's /api/ door."""
    base = (settings.public_url or "").rstrip("/")
    return f"{base}/api{path}"


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    return verifier, challenge.decode()


def activity_kind(activity_type: str) -> ActivityKind:
    t = (activity_type or "").upper()
    if t in STRENGTH_TYPES:
        return ActivityKind.strength
    if not t or t in NOT_TRAINING_TYPES:
        return ActivityKind.other
    return ActivityKind.cardio


def activity_name(activity_type: str) -> str:
    """"STRENGTH_TRAINING" -> "Strength training"."""
    words = (activity_type or "workout").replace("_", " ").lower().strip()
    return words[:1].upper() + words[1:]


def _local_start(item: dict) -> datetime | None:
    """The workout's start as the watch's local wall-clock time (tagged UTC), like every
    other source, so it lands on the athlete's own day."""
    try:
        start = int(item["startTimeInSeconds"]) + int(item.get("startTimeOffsetInSeconds") or 0)
    except (KeyError, TypeError, ValueError):
        return None
    return datetime.fromtimestamp(start, UTC)


def _day(item: dict) -> date | None:
    try:
        return date.fromisoformat(str(item["calendarDate"]))
    except (KeyError, ValueError):
        return None


def _num(item: dict, key: str) -> float | None:
    value = item.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        return None
    return float(value)


class GarminOfficialProvider(PhoneHealthProvider):
    """Garmin as a provider: connected through Garmin's consent page, fed by Garmin's pushes."""

    def __init__(self, settings: Settings, repo: Callable[[], Repository],
                 client: Callable[[], httpx.Client] | None = None) -> None:
        super().__init__(NAME, "Garmin", "android", hrv_method="rmssd", repo=repo)  # platform unused: own status()
        self.settings = settings
        self._client = client or (lambda: httpx.Client(timeout=TIMEOUT))

    # ------------------------------------------------------------------ status
    def available_to(self, user_id: str) -> bool:
        return is_configured(self.settings)

    def status(self, user_id: str) -> ProviderStatus:
        connected = self.is_connected(user_id)
        last = self.last_sync_status(user_id) if connected else None
        if connected:
            state, summary = "connected", i18n._("Connected")
        else:
            state, summary = "not_connected", i18n._("Not connected")
        return ProviderStatus(
            id=self.name, name=self.display_name, capabilities=list(self.capabilities),
            state=state, connect_method="garmin_consent", summary=summary,
            last_sync_at=(last or {}).get("ts"), last_sync_ok=(last or {}).get("ok"),
            last_sync_detail=str((last or {}).get("detail") or ""),
            can_disconnect=connected,
        )

    # ------------------------------------------------------------------ tokens
    def _key(self) -> str:
        return self.settings.garmin_token_key or ""

    def _save_tokens(self, user_id: str, tokens: dict[str, Any]) -> None:
        text = json.dumps(tokens)
        self._set_cursor(user_id, "tokens", seal(text, self._key()) if self._key() else text)

    def _tokens(self, user_id: str) -> dict[str, Any] | None:
        raw = self._cursor(user_id, "tokens")
        if not raw:
            return None
        try:
            return json.loads(unseal(raw, self._key()))
        except Exception:
            logger.warning("garmin tokens for a member couldn't be opened", exc_info=True)
            return None

    def _token_request(self, form: dict[str, str]) -> dict[str, Any]:
        form = {**form, "client_id": self.settings.garmin_client_id,
                "client_secret": self.settings.garmin_client_secret}
        with self._client() as http:
            r = http.post(self.settings.garmin_oauth_token_url, data=form)
        if r.status_code != 200:
            raise GarminOAuthError(f"token endpoint answered {r.status_code}")
        body = r.json()
        if not body.get("access_token"):
            raise GarminOAuthError("token endpoint gave no access token")
        now = int(time.time())
        return {
            "access_token": body["access_token"],
            "refresh_token": body.get("refresh_token", ""),
            "expires_at": now + int(body.get("expires_in") or 0),
            "refresh_expires_at": now + int(body.get("refresh_token_expires_in") or 0),
        }

    def access_token(self, user_id: str) -> str | None:
        """A valid access token for the member, refreshed when it's about to expire."""
        tokens = self._tokens(user_id)
        if not tokens:
            return None
        if int(tokens.get("expires_at") or 0) - REFRESH_EARLY > time.time():
            return tokens["access_token"]
        if not tokens.get("refresh_token"):
            return None
        fresh = self._token_request({"grant_type": "refresh_token",
                                     "refresh_token": tokens["refresh_token"]})
        fresh["garmin_user_id"] = tokens.get("garmin_user_id", "")
        fresh["refresh_token"] = fresh["refresh_token"] or tokens["refresh_token"]
        self._save_tokens(user_id, fresh)
        return fresh["access_token"]

    # ------------------------------------------------------------------ connecting
    def start_sign_in(self, user_id: str) -> str:
        """Garmin's consent page address for this member. The state names the member when
        Garmin sends them back (the callback carries no sign-in of ours)."""
        verifier, challenge = _pkce()
        state = secrets.token_urlsafe(32)
        self._set_cursor(user_id, "oauth_state", state)
        pending = json.dumps({"verifier": verifier, "at": datetime.now(UTC).isoformat()})
        self._set_cursor(user_id, "oauth_pending",
                         seal(pending, self._key()) if self._key() else pending)
        query = urlencode({
            "response_type": "code", "client_id": self.settings.garmin_client_id,
            "code_challenge": challenge, "code_challenge_method": "S256",
            "redirect_uri": public_address(self.settings, callback_path()), "state": state,
        })
        return f"{self.settings.garmin_oauth_authorize_url}?{query}"

    def finish_sign_in(self, state: str, code: str) -> str:
        """Garmin sent the member back with a code: trade it for tokens. Returns our user id."""
        if not state or not code:
            raise GarminOAuthError("callback without state or code")
        owners = self._repo().find_sync_cursors(NAME, "oauth_state", state)
        if len(owners) != 1:
            raise GarminOAuthError("unknown or reused sign-in state")
        user_id = owners[0].user_id
        pending_raw = self._cursor(user_id, "oauth_pending") or ""
        self._set_cursor(user_id, "oauth_state", "")  # one use only
        self._set_cursor(user_id, "oauth_pending", "")
        try:
            pending = json.loads(unseal(pending_raw, self._key()))
            started = datetime.fromisoformat(pending["at"])
        except Exception as exc:
            raise GarminOAuthError("no sign-in was started") from exc
        if datetime.now(UTC) - started > STATE_TTL:
            raise GarminOAuthError("sign-in took too long")
        tokens = self._token_request({
            "grant_type": "authorization_code", "code": code,
            "code_verifier": pending["verifier"],
            "redirect_uri": public_address(self.settings, callback_path()),
        })
        garmin_user = self._garmin_user_id(tokens["access_token"])
        # One Garmin account belongs to one member: a second member connecting the same
        # watch takes it over (the first is disconnected, their data stays).
        for other in self._repo().find_sync_cursors(NAME, "garmin_user", garmin_user):
            if other.user_id != user_id:
                self._forget(other.user_id)
        tokens["garmin_user_id"] = garmin_user
        self._save_tokens(user_id, tokens)
        self._set_cursor(user_id, "garmin_user", garmin_user)
        self.connect(user_id)
        return user_id

    def _api(self, method: str, path: str, token: str) -> httpx.Response:
        with self._client() as http:
            return http.request(method, f"{self.settings.garmin_api_url.rstrip('/')}{path}",
                                headers={"Authorization": f"Bearer {token}"})

    def _garmin_user_id(self, token: str) -> str:
        r = self._api("GET", "/wellness-api/rest/user/id", token)
        if r.status_code != 200 or not r.json().get("userId"):
            raise GarminOAuthError(f"user id endpoint answered {r.status_code}")
        return str(r.json()["userId"])

    def _forget(self, user_id: str) -> None:
        """Drop the connection on our side (tokens and the Garmin id); data stays."""
        self._set_cursor(user_id, "tokens", "")
        self._set_cursor(user_id, "garmin_user", "")
        super().disconnect(user_id)

    def disconnect(self, user_id: str) -> None:
        """Tell Garmin to stop sending (best effort), then forget the tokens."""
        try:
            token = self.access_token(user_id)
            if token:
                r = self._api("DELETE", "/wellness-api/rest/user/registration", token)
                if r.status_code not in (200, 204):
                    logger.warning("garmin deregistration answered %s", r.status_code)
        except Exception:
            logger.warning("garmin deregistration failed", exc_info=True)
        self._forget(user_id)

    # ------------------------------------------------------------------ Garmin's pushes
    def _member(self, garmin_user: Any) -> str | None:
        if not garmin_user:
            return None
        found = self._repo().find_sync_cursors(NAME, "garmin_user", str(garmin_user))
        return found[0].user_id if len(found) == 1 else None

    def _accepts(self, user_id: str) -> bool:
        from app.coach import consent

        return self.is_connected(user_id) and consent.has_consented(self._repo(), user_id)

    def to_activity_summary(self, item: dict) -> ActivitySummary | None:
        start = _local_start(item)
        ext = item.get("summaryId") or item.get("activityId")
        if start is None or not ext:
            return None
        kind_type = str(item.get("activityType") or "")
        duration = _num(item, "durationInSeconds")
        calories = _num(item, "activeKilocalories")
        return ActivitySummary(
            provider=NAME, external_id=str(ext), start=start, day=start.date(),
            kind=activity_kind(kind_type),
            name=str(item.get("activityName") or activity_name(kind_type))[:120],
            sport=kind_type.lower() or None,
            duration_seconds=int(duration) if duration else None,
            calories=int(calories) if calories else None,
            origin=str(item["deviceName"])[:120] if item.get("deviceName") else None,
        )

    def receive(self, body: Any) -> dict[str, int]:
        """One push from Garmin. Returns how many items were stored, per kind (for the log).
        Never raises on content: Garmin retries failed pushes, and a bad item must not
        hold back the rest of the batch."""
        stored = {"activities": 0, "days": 0, "skipped": 0}
        if not isinstance(body, dict):
            return stored
        repo = self._repo()
        touched: set[str] = set()

        def items(key: str):
            for item in body.get(key) or []:
                if not isinstance(item, dict):
                    stored["skipped"] += 1
                    continue
                uid = self._member(item.get("userId"))
                if uid is None or not self._accepts(uid):
                    stored["skipped"] += 1
                    continue
                yield uid, item

        for key in ("activities", "manuallyUpdatedActivities"):
            for uid, item in items(key):
                summary = self.to_activity_summary(item)
                if summary is None:
                    stored["skipped"] += 1
                    continue
                if repo.add_observations(activity_to_observations(summary, uid)):
                    stored["activities"] += 1
                    touched.add(uid)

        def day_reading(uid: str, item: dict, **values: float | None) -> None:
            day = _day(item)
            if day is None or not any(v is not None for v in values.values()):
                stored["skipped"] += 1
                return
            snap = RecoverySnapshot(provider=NAME, day=day, **values)
            obs = recovery_to_observations(snap, uid)
            for o in obs:
                if o.payload.get("metric") == "hrv":
                    o.payload["method"] = self.hrv_method
            if repo.add_observations(obs):
                stored["days"] += 1
                touched.add(uid)

        for uid, item in items("sleeps"):
            seconds = _num(item, "durationInSeconds")
            day_reading(uid, item, sleep_hours=round(seconds / 3600, 2) if seconds else None)
        for uid, item in items("dailies"):
            rhr = _num(item, "restingHeartRateInBeatsPerMinute")
            day_reading(uid, item, resting_hr=int(rhr) if rhr else None)
        for uid, item in items("hrv"):
            day_reading(uid, item, hrv_ms=_num(item, "lastNightAvg"))
        # Body Battery comes in Garmin's stress feed: keep the day's highest level, the
        # charge after sleep, as the other Garmin connection does.
        for uid, item in items("stressDetails"):
            levels = item.get("timeOffsetBodyBatteryValues")
            values = [v for v in levels.values() if isinstance(v, int | float) and 0 <= v <= 100] \
                if isinstance(levels, dict) else []
            day_reading(uid, item, body_battery=int(max(values)) if values else None)

        # Garmin tells us when someone disconnects us from their Garmin account.
        for item in body.get("deregistrations") or []:
            uid = self._member(item.get("userId")) if isinstance(item, dict) else None
            if uid is not None:
                self._forget(uid)
        for uid in touched:
            self.record_last_sync(uid, ok=True, detail="New data from Garmin", force=True)
        return stored


def official_provider(settings: Settings, repo: Callable[[], Repository]) -> GarminOfficialProvider | None:
    return GarminOfficialProvider(settings, repo) if is_configured(settings) else None
