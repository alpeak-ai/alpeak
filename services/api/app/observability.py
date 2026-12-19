"""Logs the operator can read (DESIGN.md §2.10 observable from day one).

Before this module the API never configured Python logging: uvicorn sets up its own
loggers only, so every `logger.info` in the app (daily Garmin pull, push outcomes,
sign-ins, waitlist imports) was dropped in production, and warnings reached stderr
through Python's last-resort handler with no timestamp or context.

`configure_logging` installs one handler on the root logger, at `LOG_LEVEL`:

- `json` (the default on a deployed server): one JSON object per line, with time, level,
  logger, message, the request id and the user the work is for. Coolify's log viewer,
  `docker logs | jq`, and any log store read it as is.
- `text` (the default in dev and tests): the same fields on one readable line.

uvicorn's error logger goes through the same handler. Its access log is replaced by
`RequestLogMiddleware`, which logs one line per request (method, route, status, time)
with the same request id, and never the query string (it can carry search text).

What never goes in a log line: chat text, model replies, health data, emails, tokens.
Log ids, counts and outcomes instead. As a net under that rule, both formatters pass
every line through `clean_text` (the same scrub error reports get, app.error_tracking):
an exception logged with `%s` that quotes an email address or a validated input is
cleaned before it is written. tests/test_no_private_text_in_logs.py checks the rule.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import sys
import time
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

import sentry_sdk
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.tenancy import _current_user

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

# A caller-sent X-Request-ID is kept only when it looks like an id (the phone app or a
# proxy may send one); anything else is replaced, so a header can't inject log text.
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

REQUEST_ID_HEADER = "X-Request-ID"
_QUIET_LIBRARIES = ("httpx", "httpx2", "httpcore", "urllib3", "mistralai", "anthropic",
                    "google_genai")
DEPLOYED_ENVS = ("production", "preview")

# Fields of a LogRecord that aren't caller-supplied `extra=`.
_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message", "asctime", "taskName",
}


# Pydantic and friends quote the offending value: "input_value='I hurt my knee...'".
_QUOTED_INPUT = re.compile(r"input_value=(?:'[^']*'|\"[^\"]*\"|\S+)", re.DOTALL)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def clean_text(text: str, limit: int | None = None) -> str:
    """Remove email addresses and quoted inputs from a line; cap it at `limit` if given."""
    text = _QUOTED_INPUT.sub("input_value=[removed]", text)
    text = _EMAIL.sub("[email]", text)
    return text if limit is None or len(text) <= limit else text[:limit] + "…"


def current_request_id() -> str | None:
    return _request_id.get()


def new_request_id() -> str:
    return secrets.token_hex(8)


class _ContextFilter(logging.Filter):
    """Stamp each record with the request and the user the work is for."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            record.request_id = _request_id.get()
        if not hasattr(record, "user_id"):
            record.user_id = _current_user.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": clean_text(record.getMessage()),
        }
        for key in ("request_id", "user_id"):
            value = getattr(record, key, None)
            if value:
                out[key] = value
        for key, value in vars(record).items():
            if key not in _STANDARD and key not in out and key not in ("request_id", "user_id"):
                out[key] = (value if isinstance(value, (int, float, bool))
                            else clean_text(str(value)))
        if record.exc_info:
            out["exc"] = clean_text(self.formatException(record.exc_info))
        return json.dumps(out, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s%(ctx)s: %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        parts = []
        if rid := getattr(record, "request_id", None):
            parts.append(f"req={rid}")
        if uid := getattr(record, "user_id", None):
            parts.append(f"user={uid}")
        record.ctx = f" [{' '.join(parts)}]" if parts else ""
        return clean_text(super().format(record))


class _AppHandler(logging.StreamHandler):
    """Writes to whatever sys.stderr is now (not the one at setup), and marks the handler
    this module installed, so a second call replaces it."""

    def emit(self, record: logging.LogRecord) -> None:
        self.stream = sys.stderr
        super().emit(record)


def configure_logging(level: str = "INFO", fmt: str = "", app_env: str = "dev") -> None:
    """Install the app's log handler (idempotent; leaves other handlers alone, such as
    pytest's)."""
    fmt = (fmt or "").strip().lower() or (
        "json" if app_env.strip().lower() in DEPLOYED_ENVS else "text"
    )
    handler = _AppHandler()
    handler.setFormatter(JsonFormatter() if fmt == "json" else TextFormatter())
    handler.addFilter(_ContextFilter())

    root = logging.getLogger()
    for old in [h for h in root.handlers if isinstance(h, _AppHandler)]:
        root.removeHandler(old)
    root.addHandler(handler)
    root.setLevel(logging.getLevelNamesMapping().get(level.strip().upper(), logging.INFO))

    # Chatty libraries that log every outbound call at INFO, full URL with its query
    # string (Garmin, the model provider, the sign-in provider): warnings only.
    for name in _QUIET_LIBRARIES:
        logging.getLogger(name).setLevel(logging.WARNING)

    # uvicorn's own loggers: errors through our handler; its access log is replaced by
    # RequestLogMiddleware (same request id, no query string).
    for name in ("uvicorn", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    access.disabled = True


_request_logger = logging.getLogger("alpeak.request")

# Polled every 30 s by Docker and by uptime checks: logged only when they fail.
_QUIET_PATHS = ("/healthz", "/api/healthz")


class RequestLogMiddleware:
    """Give each request an id (echoed in X-Request-ID) and log one line when it ends.

    Plain ASGI rather than BaseHTTPMiddleware: the route runs in this same task, so the
    user the auth dependency sets is visible here when the line is written."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        sent = _header(scope, REQUEST_ID_HEADER)
        rid = sent if sent and _SAFE_ID.match(sent) else new_request_id()
        token = _request_id.set(rid)
        user_token = _current_user.set(None)
        started = time.perf_counter()
        status = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = list(message.get("headers", []))
                headers.append((REQUEST_ID_HEADER.lower().encode(), rid.encode()))
                message = {**message, "headers": headers}
            await send(message)

        # Error reports (app.error_tracking) are taken outside this middleware, after
        # the context below is reset: put the ids on the request's own report scope.
        sentry_sdk.set_tag("request_id", rid)
        try:
            await self.app(scope, receive, send_with_id)
        finally:
            if uid := _current_user.get():
                sentry_sdk.set_user({"id": uid})
            ms = round((time.perf_counter() - started) * 1000)
            path = scope.get("path", "")
            if not (path in _QUIET_PATHS and status < 400):
                route = scope.get("route")
                template = getattr(route, "path", None)
                # A path that carries someone's email address, or a secret that is the
                # only proof asked (a calendar link's token, a webhook address's key), is
                # logged as its route template, and so is anything that looks like an email.
                if (template and any(p in template for p in _PRIVATE_PARAMS)) \
                        or "@" in path or "%40" in path:
                    path = template or _EMAIL_IN_PATH.sub("[email]", path)
                level = logging.ERROR if status >= 500 else logging.INFO
                _request_logger.log(
                    level, "%s %s %d %dms", scope.get("method", ""), path, status, ms,
                    extra={
                        "method": scope.get("method", ""),
                        # The route template (/plans/{plan_id}) groups requests; the path
                        # is kept too, since ids in it aren't personal data.
                        "route": template or path,
                        "status": status,
                        "duration_ms": ms,
                    },
                )
            _current_user.reset(user_token)
            _request_id.reset(token)


#: Path parameters never written to a log line (the route template is logged in their place).
_PRIVATE_PARAMS = ("{email", "{token", "{key")
_EMAIL_IN_PATH = re.compile(r"[^/]*(?:@|%40)[^/]*")


def _header(scope: Scope, name: str) -> str | None:
    key = name.lower().encode()
    for k, v in scope.get("headers", []):
        if k == key:
            return v.decode("latin-1").strip()
    return None
