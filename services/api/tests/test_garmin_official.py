"""Garmin through its official developer program (app/integrations/garmin/official.py).

No mocks: the real app over HTTP, and a small local web server standing in for Garmin's
sign-in and API addresses (like tests/test_stripe.py does for Stripe). It checks what we
send Garmin (the PKCE verifier, the client secret, the refresh) and answers as Garmin's
specifications describe.
"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet

from app.container import get_container
from app.data.observation import ObservationQuery
from app.integrations.garmin import official
from app.models import ActivityKind, ObservationKind

from .test_tenancy import AS_BOB, BOB, OWNER, two_user_client

CLIENT_ID = "alpeak-client"
CLIENT_SECRET = "alpeak-secret"
TOKEN_KEY = Fernet.generate_key().decode()  # made at run time, never a fixed key


class GarminStandIn:
    """Garmin's token and wellness addresses, recording every call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.codes: dict[str, str] = {}  # code -> PKCE challenge it was issued for
        self.user_id = "garmin-user-1"
        self.expires_in = 86400
        api = self

        class Handler(BaseHTTPRequestHandler):
            def _form(self) -> dict:
                n = int(self.headers.get("Content-Length") or 0)
                return {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}

            def do_POST(self):
                form = self._form()
                api.calls.append(("POST", self.path, form))
                if self.path != "/token":
                    return self._send(404, {})
                if form.get("client_id") != CLIENT_ID or form.get("client_secret") != CLIENT_SECRET:
                    return self._send(401, {"error": "invalid_client"})
                if form.get("grant_type") == "authorization_code":
                    verifier = form.get("code_verifier", "")
                    challenge = base64.urlsafe_b64encode(
                        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
                    if api.codes.get(form.get("code", "")) != challenge:
                        return self._send(400, {"error": "invalid_grant"})
                    return self._send(200, {"access_token": "at-1", "refresh_token": "rt-1",
                                            "expires_in": api.expires_in,
                                            "refresh_token_expires_in": 7776000})
                if form.get("grant_type") == "refresh_token" and form.get("refresh_token") == "rt-1":
                    return self._send(200, {"access_token": "at-2", "refresh_token": "rt-2",
                                            "expires_in": 86400})
                return self._send(400, {"error": "unsupported_grant_type"})

            def do_GET(self):
                api.calls.append(("GET", self.path, {"auth": self.headers.get("Authorization")}))
                if self.path == "/wellness-api/rest/user/id" and self.headers.get(
                        "Authorization", "").startswith("Bearer at-"):
                    return self._send(200, {"userId": api.user_id})
                return self._send(401, {})

            def do_DELETE(self):
                api.calls.append(("DELETE", self.path, {"auth": self.headers.get("Authorization")}))
                return self._send(204, None)

            def _send(self, code: int, body) -> None:
                raw = b"" if body is None else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def garmin() -> Iterator[GarminStandIn]:
    g = GarminStandIn()
    yield g
    g.close()


def _env(g: GarminStandIn) -> dict[str, str]:
    return {
        "GARMIN_CLIENT_ID": CLIENT_ID, "GARMIN_CLIENT_SECRET": CLIENT_SECRET,
        "GARMIN_TOKEN_KEY": TOKEN_KEY, "PUBLIC_URL": "https://app.example.test",
        "GARMIN_OAUTH_AUTHORIZE_URL": "https://connect.example.test/oauth2Confirm",
        "GARMIN_OAUTH_TOKEN_URL": f"{g.url}/token", "GARMIN_API_URL": g.url,
    }


@pytest.fixture
def client(garmin: GarminStandIn):
    yield from two_user_client(env=_env(garmin))


@pytest.fixture
def unset_client():
    yield from two_user_client(env={"GARMIN_CLIENT_ID": "", "GARMIN_CLIENT_SECRET": ""})


def _connect(client, garmin: GarminStandIn, headers=AS_BOB) -> str:
    """Bob goes through Garmin's consent page: returns where Garmin's return lands him."""
    url = client.post("/integrations/garmin/connect", headers=headers).json()["url"]
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    assert url.startswith("https://connect.example.test/oauth2Confirm?")
    assert q["client_id"] == CLIENT_ID and q["code_challenge_method"] == "S256"
    assert q["redirect_uri"] == "https://app.example.test/api/integrations/garmin/callback"
    garmin.codes["code-1"] = q["code_challenge"]
    r = client.get("/integrations/garmin/callback", params={"state": q["state"], "code": "code-1"},
                   follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"]


def _push_url() -> str:
    return official.push_path(get_container().settings)


def _providers(client, headers=AS_BOB) -> dict[str, dict]:
    return {p["id"]: p for p in client.get("/integrations", headers=headers).json()["providers"]}


def test_without_the_program_set_up_garmin_is_nowhere(unset_client):
    assert "garmin" not in _providers(unset_client)
    assert unset_client.post("/integrations/garmin/connect", headers=AS_BOB).status_code == 404
    assert unset_client.post("/integrations/garmin/push/anything", json={}).status_code == 404
    setup = unset_client.get("/admin/garmin", headers=OWNER).json()
    assert setup["configured"] is False and setup["push_url"] == ""


def test_a_member_connects_on_garmins_page_and_the_tokens_are_kept_sealed(client, garmin):
    p = _providers(client)["garmin"]
    assert p["state"] == "not_connected" and p["connect_method"] == "garmin_consent"
    assert _connect(client, garmin) == "/settings/integrations?garmin=connected"
    assert _providers(client)["garmin"]["state"] == "connected"
    repo = get_container().repo
    raw = repo.get_sync_cursor(BOB, "garmin", "tokens").cursor_value
    assert raw.startswith("alpeak-sealed:v1:") and "at-1" not in raw and "rt-1" not in raw
    assert repo.get_sync_cursor(BOB, "garmin", "garmin_user").cursor_value == "garmin-user-1"
    # The secret went to Garmin's token address only, never in an address.
    token_call = next(c for c in garmin.calls if c[1] == "/token")
    assert token_call[2]["client_secret"] == CLIENT_SECRET


def test_a_sign_in_state_works_once_and_a_bad_code_fails_plainly(client, garmin):
    url = client.post("/integrations/garmin/connect", headers=AS_BOB).json()["url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    bad = client.get("/integrations/garmin/callback", params={"state": state, "code": "nope"},
                     follow_redirects=False)
    assert bad.headers["location"] == "/settings/integrations?garmin=failed"
    again = client.get("/integrations/garmin/callback", params={"state": state, "code": "nope"},
                       follow_redirects=False)
    assert again.headers["location"] == "/settings/integrations?garmin=failed"
    declined = client.get("/integrations/garmin/callback", params={"error": "access_denied"},
                          follow_redirects=False)
    assert declined.headers["location"] == "/settings/integrations?garmin=declined"
    assert _providers(client)["garmin"]["state"] == "not_connected"


def _push(day: date) -> dict:
    start = int(datetime(day.year, day.month, day.day, 17, 0, tzinfo=UTC).timestamp())
    return {
        "activities": [{"userId": "garmin-user-1", "summaryId": "s-1", "activityId": 1,
                        "activityType": "STRENGTH_TRAINING", "startTimeInSeconds": start,
                        "startTimeOffsetInSeconds": 3600, "durationInSeconds": 2700,
                        "activeKilocalories": 280, "deviceName": "forerunner 265"},
                       {"userId": "someone-else", "summaryId": "s-9",
                        "activityType": "RUNNING", "startTimeInSeconds": start}],
        "sleeps": [{"userId": "garmin-user-1", "calendarDate": day.isoformat(),
                    "durationInSeconds": 27000}],
        "dailies": [{"userId": "garmin-user-1", "calendarDate": day.isoformat(),
                     "restingHeartRateInBeatsPerMinute": 52}],
        "hrv": [{"userId": "garmin-user-1", "calendarDate": day.isoformat(), "lastNightAvg": 61}],
        "stressDetails": [{"userId": "garmin-user-1", "calendarDate": day.isoformat(),
                           "timeOffsetBodyBatteryValues": {"0": 40, "21600": 82, "43200": 65}}],
        "somethingNew": [{"userId": "garmin-user-1"}],
    }


def test_garmins_pushes_land_as_workouts_and_recovery_for_the_right_member(client, garmin):
    _connect(client, garmin)
    day = date.today() - timedelta(days=1)
    assert client.post("/integrations/garmin/push/wrong-key", json=_push(day)).status_code == 404
    r = client.post(_push_url(), json=_push(day))
    assert r.status_code == 200
    repo = get_container().repo
    acts = repo.query_observations(ObservationQuery(
        user_id=BOB, kind=ObservationKind.activity, source="garmin"))
    assert len(acts) == 1
    a = acts[0]
    assert a.day == day and a.payload["kind"] in (ActivityKind.strength, "strength")
    assert a.timestamp.hour == 18  # the watch's local time (17:00 UTC + 1 h)
    metrics = {o.payload["metric"]: o.payload["value"] for o in repo.query_observations(
        ObservationQuery(user_id=BOB, kind=ObservationKind.health, source="garmin"))}
    assert metrics == {"sleep_hours": 7.5, "resting_heart_rate": 52, "hrv": 61,
                       "body_battery": 82}
    # The same push again adds nothing (Garmin retries).
    client.post(_push_url(), json=_push(day))
    assert len(repo.query_observations(ObservationQuery(
        user_id=BOB, kind=ObservationKind.activity, source="garmin"))) == 1
    assert _providers(client)["garmin"]["last_sync_ok"] is True


def test_nothing_is_kept_after_consent_is_withdrawn(client, garmin):
    _connect(client, garmin)
    assert client.delete("/me/consent", headers=AS_BOB).status_code in (200, 204)
    client.post(_push_url(), json=_push(date.today()))
    assert get_container().repo.query_observations(ObservationQuery(
        user_id=BOB, kind=ObservationKind.activity, source="garmin")) == []


def test_disconnecting_tells_garmin_and_forgets_the_tokens(client, garmin):
    _connect(client, garmin)
    r = client.delete("/integrations/garmin", headers=AS_BOB)
    assert r.status_code == 200
    assert ("DELETE", "/wellness-api/rest/user/registration", {"auth": "Bearer at-1"}) in garmin.calls
    repo = get_container().repo
    assert not repo.get_sync_cursor(BOB, "garmin", "tokens").cursor_value
    assert _providers(client)["garmin"]["state"] == "not_connected"
    client.post(_push_url(), json=_push(date.today()))
    assert repo.query_observations(ObservationQuery(user_id=BOB, source="garmin")) == []


def test_garmin_saying_they_disconnected_us_disconnects_them(client, garmin):
    _connect(client, garmin)
    client.post(_push_url(), json={"deregistrations": [{"userId": "garmin-user-1"}]})
    assert _providers(client)["garmin"]["state"] == "not_connected"


def test_an_expiring_token_is_refreshed_and_kept(client, garmin):
    garmin.expires_in = 60  # inside the refresh margin
    _connect(client, garmin)
    provider = get_container().garmin_official
    assert provider.access_token(BOB) == "at-2"
    assert any(c[2].get("grant_type") == "refresh_token" for c in garmin.calls)
    assert provider.access_token(BOB) == "at-2"  # kept, not refreshed again
    assert provider._tokens(BOB)["refresh_token"] == "rt-2"


def test_one_garmin_account_belongs_to_one_member(client, garmin):
    _connect(client, garmin, headers=AS_BOB)
    _connect(client, garmin, headers=OWNER)
    assert _providers(client, AS_BOB)["garmin"]["state"] == "not_connected"
    assert _providers(client, OWNER)["garmin"]["state"] == "connected"


def test_admin_shows_the_addresses_to_paste_into_garmins_portal(client):
    setup = client.get("/admin/garmin", headers=OWNER).json()
    assert setup["configured"] is True
    assert setup["callback_url"] == "https://app.example.test/api/integrations/garmin/callback"
    assert setup["push_url"].startswith("https://app.example.test/api/integrations/garmin/push/")
    assert CLIENT_SECRET not in setup["push_url"]
    assert client.get("/admin/garmin", headers=AS_BOB).status_code == 403


def test_a_started_sign_in_expires(client, garmin):
    url = client.post("/integrations/garmin/connect", headers=AS_BOB).json()["url"]
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    provider = get_container().garmin_official
    old = json.dumps({"verifier": "x", "at": (datetime.now(UTC) - timedelta(hours=1)).isoformat()})
    provider._set_cursor(BOB, "oauth_pending", old)
    garmin.codes["code-1"] = q["code_challenge"]
    r = client.get("/integrations/garmin/callback", params={"state": q["state"], "code": "code-1"},
                   follow_redirects=False)
    assert r.headers["location"] == "/settings/integrations?garmin=failed"
