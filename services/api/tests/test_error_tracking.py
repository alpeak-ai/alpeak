"""API error tracking (app.error_tracking): off without a DSN; with one, a crash in a
request and a logged exception reach the collector, carrying release, request id and
user, and nothing private. The collector is a real HTTP server on localhost speaking the
Sentry envelope protocol (what Sentry, Bugsink and GlitchTip all accept)."""

from __future__ import annotations

import gzip
import json
import logging
import threading
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.error_tracking import init_error_tracking, scrub_event
from app.models import SINGLE_USER_ID

SECRET_BODY = "my left knee hurts when I squat"
SECRET_TOKEN = "test_token_123"


class _Collector(BaseHTTPRequestHandler):
    received: ClassVar[list[bytes]] = []

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        enc = (self.headers.get("Content-Encoding") or "").lower()
        if enc == "gzip":
            body = gzip.decompress(body)
        elif enc == "deflate":
            body = zlib.decompress(body)
        elif enc == "br":
            import brotli  # type: ignore[import-not-found]

            body = brotli.decompress(body)
        _Collector.received.append(body)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, format: str, *args: object) -> None:
        return


def _events() -> list[dict]:
    out = []
    for raw in _Collector.received:
        lines = raw.decode("utf-8", "replace").split("\n")
        for i, line in enumerate(lines[:-1]):
            try:
                head = json.loads(line)
            except ValueError:
                continue
            if isinstance(head, dict) and head.get("type") == "event":
                out.append(json.loads(lines[i + 1]))
    return out


@pytest.fixture
def collector():
    _Collector.received = []
    server = HTTPServer(("127.0.0.1", 0), _Collector)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://publickey@127.0.0.1:{server.server_port}/1"
    server.shutdown()


@pytest.fixture
def tracked_app(collector, monkeypatch: pytest.MonkeyPatch):
    import sentry_sdk

    monkeypatch.setenv("APP_TOKEN", SECRET_TOKEN)
    monkeypatch.setenv("DATABASE_URL", "memory://")
    monkeypatch.setenv("SENTRY_DSN", collector)
    monkeypatch.setenv("APP_ENV", "test")
    from fastapi import Depends

    import app.auth as auth_mod
    from app.auth import get_user_id
    from app.config import get_settings
    from app.container import get_container
    from app.main import create_app

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    app = create_app()

    async def crash(note: dict, user_id: str = Depends(get_user_id)) -> dict:
        raise RuntimeError("planner blew up")

    app.add_api_route("/test-crash", crash, methods=["POST"])
    yield app
    sentry_sdk.flush(timeout=5)
    sentry_sdk.get_client().close()
    # init() falls back to the SENTRY_DSN env var: drop it first, or later tests report
    # to this (closed) collector.
    monkeypatch.delenv("SENTRY_DSN")
    sentry_sdk.init(dsn=None)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def test_off_without_a_dsn():
    assert init_error_tracking(Settings(sentry_dsn="")) is False


def test_missing_dsn_warns_only_a_server_with_accounts(caplog):
    """A self-hosted server (shared token) is one person's own: no hosted-service warning."""
    with caplog.at_level("WARNING", logger="alpeak.errors"):
        init_error_tracking(Settings(sentry_dsn="", app_env="production", app_token="t" * 40))
    assert "SENTRY_DSN" not in caplog.text
    with caplog.at_level("WARNING", logger="alpeak.errors"):
        init_error_tracking(Settings(
            sentry_dsn="", app_env="production", oidc_issuer="https://auth.example.com"))
    assert "error tracking is off" in caplog.text


@pytest.mark.logged_errors_expected
def test_a_crash_in_a_request_is_reported_without_private_data(tracked_app):
    import sentry_sdk

    client = TestClient(tracked_app, raise_server_exceptions=False)
    res = client.post(
        "/test-crash?search=private-query",
        json={"text": SECRET_BODY},
        headers={"Authorization": f"Bearer {SECRET_TOKEN}", "Cookie": "session=abc"},
    )
    assert res.status_code == 500
    sentry_sdk.flush(timeout=5)

    events = _events()
    crash = next(
        e for e in events
        if any(v.get("value") == "planner blew up" for v in e.get("exception", {}).get("values", []))
    )
    assert crash["environment"] == "test"
    assert crash["release"].startswith("alpeak-api@")
    assert crash["user"] == {"id": SINGLE_USER_ID}
    assert len(crash["tags"]["request_id"]) == 16

    raw = b"".join(_Collector.received).decode("utf-8", "replace")
    for private in (SECRET_BODY, SECRET_TOKEN, "private-query", "session=abc"):
        assert private not in raw, private


@pytest.mark.logged_errors_expected
def test_a_logged_exception_is_reported(tracked_app):
    import sentry_sdk

    try:
        raise ValueError("garmin pull failed")
    except ValueError:
        logging.getLogger("alpeak.sync").exception("scheduled pull failed for a user")
    sentry_sdk.flush(timeout=5)
    assert any(
        v.get("value") == "garmin pull failed"
        for e in _events()
        for v in e.get("exception", {}).get("values", [])
    )


def test_a_crash_in_the_app_is_reported_like_the_servers_own(tracked_app):
    """The web or phone app sends what broke (apps/web/src/crashReport.ts): it reaches
    the tracker with the member's id, each crash on its own, cleaned like the rest."""
    import sentry_sdk

    client = TestClient(tracked_app)
    res = client.post("/app-errors", headers={"Authorization": f"Bearer {SECRET_TOKEN}"},
                      json={"message": "TypeError: x is undefined (ana@example.com)",
                            "stack": "at Today (index-abc.js:1:2)", "where": "/today",
                            "platform": "ios", "version": "1.90.0"})
    assert res.status_code == 204
    res = client.post("/app-errors", headers={"Authorization": f"Bearer {SECRET_TOKEN}"},
                      json={"message": "x" * 301})
    assert res.status_code == 422
    sentry_sdk.flush(timeout=5)
    [event] = [e for e in _events() if "app crashed" in json.dumps(e)]
    text = json.dumps(event)
    assert "TypeError: x is undefined" in text and "/today" in text
    assert "ana@example.com" not in text
    assert event["user"] == {"id": SINGLE_USER_ID}


def test_one_account_reports_only_so_many_app_crashes_a_day(tracked_app):
    """The text of a crash report is whatever the sender wrote: one account can't fill the
    tracker, the alert emails and the error triage with it."""
    import sentry_sdk

    from app.coach.turn_limits import APP_ERRORS_PER_DAY

    client = TestClient(tracked_app)
    for n in range(APP_ERRORS_PER_DAY + 5):
        res = client.post("/app-errors", headers={"Authorization": f"Bearer {SECRET_TOKEN}"},
                          json={"message": f"Error: made up {n}"})
        assert res.status_code == 204
    sentry_sdk.flush(timeout=5)
    assert len([e for e in _events() if "made up" in json.dumps(e)]) == APP_ERRORS_PER_DAY


def test_scrub_keeps_only_safe_request_fields():
    event = {
        "server_name": "host-1",
        "request": {
            "method": "POST",
            "url": "https://gym.example/api/chat?q=knee",
            "query_string": "q=knee",
            "data": {"text": SECRET_BODY},
            "cookies": {"session": "abc"},
            "headers": {"Authorization": "Bearer x", "User-Agent": "Alpeak/1", "Cookie": "a"},
        },
        "exception": {"values": [{
            "type": "ValidationError",
            "value": f"1 validation error: input_value='{SECRET_BODY}', mail someone@example.com",
            "stacktrace": {"frames": [{"function": "f", "vars": {"text": SECRET_BODY}}]},
        }]},
        "extra": {"payload": SECRET_BODY},
    }
    out = scrub_event(event, request_id="abcd1234abcd1234", user_id="u1")
    assert out["request"] == {
        "method": "POST",
        "url": "https://gym.example/api/chat",
        "headers": {"User-Agent": "Alpeak/1"},
    }
    assert "server_name" not in out and "extra" not in out
    assert out["user"] == {"id": "u1"}
    assert out["tags"]["request_id"] == "abcd1234abcd1234"
    text = json.dumps(out)
    assert SECRET_BODY not in text and "someone@example.com" not in text
