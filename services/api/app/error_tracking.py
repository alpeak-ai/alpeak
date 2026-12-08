"""API error tracking (DESIGN.md §2.10 observable from day one).

Off unless `SENTRY_DSN` is set. Any Sentry-compatible service works with the same DSN:
Sentry itself (pick the EU data region), or a self-hosted Bugsink or GlitchTip.

What is reported: unhandled exceptions in a request, and every `logger.exception` /
`logger.error` (the scheduler's, a failed Garmin pull's), each with the release, the
environment, the request id (matches the log line) and the internal user id.

What never leaves the server: request bodies (chat text, logs, health data), cookies,
query strings, the Authorization header and every other header except a short allowlist,
local variables, the host name, email addresses and validation inputs that quote what
the model or the athlete wrote. `scrub_event` is the gate and is tested on its own.
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.config import Settings
from app.observability import current_request_id
from app.tenancy import _current_user
from app.version import app_version

logger = logging.getLogger("ai-gym-coach.errors")

_KEEP_HEADERS = {"user-agent", "content-type", "content-length", "x-request-id"}
# Pydantic and friends quote the offending value: "input_value='I hurt my knee...'".
_QUOTED_INPUT = re.compile(r"input_value=(?:'[^']*'|\"[^\"]*\"|\S+)", re.DOTALL)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_MAX_MESSAGE = 500


def serves_accounts(settings: Settings) -> bool:
    from app.auth import auth_mode

    return auth_mode(settings) == "oidc"


def init_error_tracking(settings: Settings) -> bool:
    """Start reporting to `SENTRY_DSN`. Returns whether it is on."""
    dsn = settings.sentry_dsn.strip()
    if not dsn:
        if settings.is_production and serves_accounts(settings):
            # Easy to miss: without it a crash is only a line in the container log. A
            # server without account sign-in is one person's own: no warning to chase.
            logger.warning("error tracking is off: SENTRY_DSN is not set")
        return False
    import os

    import sentry_sdk
    from sentry_sdk.integrations.logging import LoggingIntegration

    # The SDK prints setup advice for developers on start; not in the server's logs.
    os.environ.setdefault("SENTRY_AGENT_HINTS", "0")
    sentry_sdk.init(
        dsn=dsn,
        environment=settings.app_env.strip().lower() or "dev",
        release=f"alpeak-api@{app_version()}",
        # Collect nothing personal: no user details, bodies, headers, cookies, query
        # strings, AI text or local variables. The user id and request id are set
        # by the request middleware, and _before_send scrubs what is left.
        data_collection={
            "user_info": False,
            "http_bodies": [],
            "http_headers": {"request": {"mode": "allowlist", "terms": []},
                             "response": {"mode": "allowlist", "terms": []}},
            "cookies": {"mode": "allowlist", "terms": []},
            "url_query_params": {"mode": "allowlist", "terms": []},
            "gen_ai": {"inputs": False, "outputs": False},
            "mcp": {"inputs": False, "outputs": False},
            "graphql": {"document": False, "variables": False},
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": False,
        },
        server_name="api",
        traces_sample_rate=0.0,
        # A logged error becomes an event and info lines become breadcrumbs, as in SDK
        # 2.x; no log lines are shipped as Sentry logs.
        integrations=[LoggingIntegration(event_level=logging.ERROR, breadcrumb_level=logging.INFO, level=None)],
        # Errors only: no session or client-report pings.
        auto_session_tracking=False,
        send_client_reports=False,
        before_send=_before_send,
        before_breadcrumb=_before_breadcrumb,
    )
    logger.info("error tracking on (%s)", urlsplit(dsn).hostname)
    return True


def _before_send(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    return scrub_event(event, request_id=current_request_id(), user_id=_current_user.get())


def scrub_event(
    event: dict[str, Any], *, request_id: str | None = None, user_id: str | None = None
) -> dict[str, Any]:
    """Strip an event down to what's safe to send (see the module doc)."""
    request = event.get("request")
    if isinstance(request, dict):
        headers = request.get("headers") or {}
        event["request"] = {
            "method": request.get("method"),
            "url": _no_query(request.get("url")),
            "headers": {k: v for k, v in headers.items() if k.lower() in _KEEP_HEADERS},
        }
    # Only the internal id: never an email, name or IP (set by the request middleware
    # on the report scope, or by the work's own context).
    known = event.get("user")
    uid = user_id or (known.get("id") if isinstance(known, dict) else None)
    event["user"] = {"id": uid} if uid else {}
    event.pop("server_name", None)
    if request_id:
        event.setdefault("tags", {})["request_id"] = request_id
    tags = event.get("tags")
    if isinstance(tags, dict):
        tags.pop("server_name", None)

    for exc in (event.get("exception") or {}).get("values") or []:
        if isinstance(exc.get("value"), str):
            # An error raised by a library that talks to the outside (the model, Garmin,
            # the sign-in provider, the database driver) can quote what it was sent or
            # got back: only its type is reported.
            exc["value"] = (clean_text(exc["value"]) if _is_ours(exc.get("module"))
                            else OUTSIDE_ERROR_TEXT)
        for frame in (exc.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    log_entry = event.get("logentry")
    if isinstance(log_entry, dict):
        for key in ("message", "formatted"):
            if isinstance(log_entry.get(key), str):
                log_entry[key] = clean_text(log_entry[key])
        log_entry.pop("params", None)
    if isinstance(event.get("message"), str):
        event["message"] = clean_text(event["message"])
    event.pop("extra", None)
    return event


OUTSIDE_ERROR_TEXT = "[message removed: raised outside the app's own code]"


def _is_ours(module: Any) -> bool:
    """The app's own errors and Python's built-in ones (their text is ours)."""
    return module in (None, "", "builtins") or str(module).split(".")[0] == "app"


def _before_breadcrumb(crumb: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    data = crumb.get("data")
    if isinstance(data, dict) and "url" in data:
        data["url"] = _no_query(data["url"])
        data.pop("http.query", None)
        data.pop("http.fragment", None)
    if isinstance(crumb.get("message"), str):
        crumb["message"] = clean_text(crumb["message"])
    return crumb


def clean_text(text: str) -> str:
    """Remove emails and quoted inputs from a message and cap its length."""
    text = _QUOTED_INPUT.sub("input_value=[removed]", text)
    text = _EMAIL.sub("[email]", text)
    return text if len(text) <= _MAX_MESSAGE else text[:_MAX_MESSAGE] + "…"


def _no_query(url: Any) -> Any:
    if not isinstance(url, str) or not url:
        return url
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
