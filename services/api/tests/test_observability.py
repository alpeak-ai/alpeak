"""Operator logs (app.observability): the API's own log lines reach the output, as JSON
on a server, each carrying the request id and the user; one line per request; no query
strings or model text. Real app through TestClient, real log output read back."""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.models import SINGLE_USER_ID
from app.observability import configure_logging


@pytest.fixture
def server_app(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_TOKEN", "test_token_123")
    monkeypatch.setenv("DATABASE_URL", "memory://")
    monkeypatch.setenv("LOG_FORMAT", "json")
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container
    from app.main import create_app

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    yield create_app()
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    configure_logging("INFO", "text", "test")


def _lines(err: str) -> list[dict]:
    out = []
    for line in err.splitlines():
        line = line.strip()
        if line.startswith("{"):
            out.append(json.loads(line))
    return out


def test_info_lines_from_the_app_are_written(server_app, capsys):
    """Before: no logging config, so logger.info from the app went nowhere."""
    logging.getLogger("alpeak.sync").info("daily pull starting (last: %s)", "none")
    lines = _lines(capsys.readouterr().err)
    line = next(item for item in lines if item["logger"] == "alpeak.sync")
    assert line["level"] == "INFO"
    assert line["msg"] == "daily pull starting (last: none)"
    assert line["ts"].endswith("+00:00")


def test_each_request_gets_an_id_and_one_line_with_the_user(server_app, capsys):
    client = TestClient(server_app)
    res = client.get(
        "/usage?q=private-search-text",
        headers={"Authorization": "Bearer test_token_123"},
    )
    assert res.status_code == 200
    rid = res.headers["X-Request-ID"]
    assert len(rid) == 16

    err = capsys.readouterr().err
    assert "private-search-text" not in err
    reqs = [item for item in _lines(err) if item["logger"] == "alpeak.request"]
    assert len(reqs) == 1
    line = reqs[0]
    assert line["request_id"] == rid
    assert line["user_id"] == SINGLE_USER_ID
    assert line["method"] == "GET"
    assert line["route"] == "/usage"
    assert line["status"] == 200
    assert isinstance(line["duration_ms"], int)


def test_log_lines_inside_a_request_carry_its_id(server_app, capsys):
    """A line the app logs while serving a request is stamped with that request's id."""
    client = TestClient(server_app)
    res = client.get("/usage", headers={"Authorization": "Bearer nope"})
    assert res.status_code == 401
    rid = res.headers["X-Request-ID"]
    lines = [item for item in _lines(capsys.readouterr().err) if item.get("request_id") == rid]
    assert lines, "the request line carries the id"
    assert all("user_id" not in item for item in lines), "a refused request has no user"


def test_a_sane_caller_request_id_is_kept_and_junk_is_replaced(server_app):
    client = TestClient(server_app)
    kept = client.get("/healthz", headers={"X-Request-ID": "phone-abc123de"})
    assert kept.headers["X-Request-ID"] == "phone-abc123de"
    junk = client.get("/healthz", headers={"X-Request-ID": 'x" injected\n{"level":"ERROR"}'})
    assert junk.headers["X-Request-ID"] != 'x" injected\n{"level":"ERROR"}'
    assert len(junk.headers["X-Request-ID"]) == 16


def test_a_secret_in_the_address_is_not_logged(server_app, capsys):
    """A calendar link's token is the only key to someone's workouts: the request line
    names the route, never the token."""
    TestClient(server_app).get("/calendar/a-secret-token-that-opens-a-calendar.ics")
    out = capsys.readouterr().err
    assert "a-secret-token" not in out
    (line,) = [item for item in _lines(out) if item["logger"] == "alpeak.request"]
    assert "/calendar/{token}.ics" in line["msg"]


def test_health_polls_are_not_logged(server_app, capsys):
    """Docker and uptime checks poll /healthz every 30 s: a healthy answer is noise."""
    TestClient(server_app).get("/healthz")
    reqs = [
        item for item in _lines(capsys.readouterr().err)
        if item["logger"] == "alpeak.request"
    ]
    assert reqs == []


def test_exceptions_are_one_json_object_with_the_traceback(server_app, capsys):
    logger = logging.getLogger("alpeak.test")
    try:
        raise ValueError("boom")
    except ValueError:
        # Not logger.exception: the suite guard (conftest) fails tests that log those.
        logger.warning("scheduled job failed", exc_info=True)
    line = next(i for i in _lines(capsys.readouterr().err) if i["logger"] == "alpeak.test")
    assert "ValueError: boom" in line["exc"]


def test_configuring_twice_keeps_one_handler():
    configure_logging("INFO", "json", "production")
    configure_logging("DEBUG", "text", "dev")
    from app.observability import _AppHandler

    root = logging.getLogger()
    assert sum(isinstance(h, _AppHandler) for h in root.handlers) == 1
    assert root.level == logging.DEBUG
    configure_logging("INFO", "text", "test")


@pytest.mark.parametrize("fmt", ["json", "text"])
def test_an_email_or_quoted_input_in_a_logged_error_is_cleaned(server_app, capsys, fmt):
    """Code logs a failure with `%s`, and the error quotes what it was given (an SMTP
    refusal names the address, a validation error the input): neither is written."""
    import smtplib

    configure_logging("INFO", fmt, "production")
    logger = logging.getLogger("alpeak.test")
    refused = smtplib.SMTPRecipientsRefused({"ana@example.com": (550, b"no such user")})
    try:
        raise refused
    except smtplib.SMTPRecipientsRefused as exc:
        logger.warning("the welcome email could not be sent: %s", exc, exc_info=True,
                       extra={"to": "ana@example.com"})
    logger.warning("bad input: input_value='my left knee hurts'")
    err = capsys.readouterr().err
    assert "ana@example.com" not in err
    assert "knee" not in err
    assert "[email]" in err
