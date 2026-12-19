"""Alert emails to whoever runs the server: hear about a broken coach before members do.

No extra service or account: the app's own mailbox (app.mail, the SMTP settings) sends
them. On in production when email is set up; `ALERT_EMAIL` picks the address (default:
the mailbox the app signs in to, `SMTP_USERNAME`, else the `MAIL_FROM` address), and
`ALERT_EMAIL=off` turns alerts off.

What sends a mail:
- every ERROR log line (an unhandled exception, a `logger.exception`, a failed request);
- the model service refusing to answer because of the account: out of credit or a spend
  cap reached (HTTP 402), or a key it doesn't accept (401/403). One failed call is enough,
  since every chat turn after it fails too;
- the model failing many calls in a short time (timeouts, outages): `MODEL_FAILURE_BURST`
  failures within `MODEL_FAILURE_WINDOW_SECONDS`.

How often: lines are grouped by what went wrong. The first mail goes out within a minute,
then at most one every `GAP_SECONDS`; the same problem is mailed again at most once an
hour while it keeps happening, with how many times it happened meanwhile. So an empty
wallet sends a mail, then an hourly reminder, never one per chat turn.

What a mail holds: the log line's message (emails and quoted inputs removed, as in
app.error_tracking), the error's type and where in the app's code it happened, counts,
times and up to three request ids to search the logs with. Never chat text, tracebacks'
values or anything a member wrote. These mails are for the operator, like the logs, so
they are in English and not translated.
"""

from __future__ import annotations

import atexit
import logging
import re
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parseaddr

from app import mail
from app.config import Settings
from app.error_tracking import clean_text, serves_accounts
from app.models import MailKind

logger = logging.getLogger("alpeak.alerts")

GAP_SECONDS = 300.0
REPEAT_SECONDS = 3600.0
TICK_SECONDS = 30.0
MODEL_FAILURE_BURST = 5
MODEL_FAILURE_WINDOW_SECONDS = 600.0
_MAX_GROUPS = 50
_MAX_REQUEST_IDS = 3

# HTTP codes from the model service that mean the account, not the moment, is the problem.
ACCOUNT_CODES = {
    402: "out of credit or a spend limit was reached (HTTP 402): top up or raise the limit",
    401: "the API key was refused (HTTP 401): check the key",
    403: "the API key is not allowed to do this (HTTP 403): check the key and its workspace",
}
_HTTP_CODE = re.compile(r"\bHTTP (\d{3})\b|\bStatus (\d{3})\b|\bstatus[_ ]code[=: ]+(\d{3})\b")


def recipient(settings: Settings) -> str:
    """The address alerts go to, or "" when alerts are off."""
    chosen = settings.alert_email.strip()
    if chosen.lower() in ("off", "none", "false", "0"):
        return ""
    if chosen:
        return chosen
    if "@" in settings.smtp_username:
        return settings.smtp_username.strip()
    return parseaddr(settings.mail_from)[1]


@dataclass
class _Group:
    title: str
    detail: str
    count: int = 0  # since it was last mailed
    total: int = 0
    first: float = 0.0  # wall clock
    last: float = 0.0
    mailed_at: float | None = None  # monotonic
    request_ids: deque[str] = field(default_factory=lambda: deque(maxlen=_MAX_REQUEST_IDS))


class AlertMailer:
    """Groups what went wrong and sends it as one mail now and then."""

    def __init__(self, settings: Settings, to: str, *, gap_seconds: float = GAP_SECONDS,
                 repeat_seconds: float = REPEAT_SECONDS) -> None:
        self.settings = settings
        self.to = to
        self.gap = gap_seconds
        self.repeat = repeat_seconds
        self._groups: dict[tuple[str, str], _Group] = {}
        self._lock = threading.Lock()
        self._sent_at: float | None = None
        self.sent = 0

    def add(self, key: tuple[str, str], title: str, detail: str = "",
            request_id: str | None = None) -> None:
        now = time.time()
        with self._lock:
            group = self._groups.get(key)
            if group is None:
                if len(self._groups) >= _MAX_GROUPS:
                    return
                group = self._groups[key] = _Group(title=title, detail=detail, first=now)
            group.count += 1
            group.total += 1
            group.last = now
            if request_id and request_id not in group.request_ids:
                group.request_ids.append(request_id)

    def _due(self, now: float) -> list[_Group]:
        return [g for g in self._groups.values()
                if g.count and (g.mailed_at is None or now - g.mailed_at >= self.repeat)]

    def flush(self) -> bool:
        """Send what is due, if the last mail is old enough. True when a mail went out."""
        now = time.monotonic()
        with self._lock:
            if self._sent_at is not None and now - self._sent_at < self.gap:
                return False
            due = self._due(now)
            if not due:
                return False
            subject, body = self._compose(due)
            # Taken off before sending: a failed send is logged, not retried in a loop.
            for g in due:
                g.mailed_at = now
                g.count = 0
                g.request_ids.clear()
            self._sent_at = now
        try:
            mail.send(self.settings, self.to, subject, body, kind=MailKind.alert)
        except mail.MailError as exc:
            # A warning, not an error: an error here would queue another alert.
            logger.warning("alert email not sent: %s", exc)
            return False
        self.sent += 1
        return True

    def _compose(self, due: list[_Group]) -> tuple[str, str]:
        due = sorted(due, key=lambda g: g.first)
        head = due[0].title
        more = f" (+{len(due) - 1} more)" if len(due) > 1 else ""
        subject = f"[{self.settings.app_name} {self.settings.env}] {head[:90]}{more}"
        lines = [f"Something needs a look on {self.settings.public_url or 'the server'}.", ""]
        for g in due:
            when = _time(g.first) if g.count == 1 else f"{_time(g.first)} to {_time(g.last)}"
            again = " (still happening)" if g.mailed_at is not None else ""
            lines.append(f"- {g.title}{again}")
            lines.append(f"  {g.count} time{'s' if g.count != 1 else ''}, {when}"
                         + (f", {g.total} in all" if g.total != g.count else ""))
            if g.detail:
                lines.append(f"  {g.detail}")
            if g.request_ids:
                lines.append(f"  request ids: {', '.join(g.request_ids)}")
            lines.append("")
        lines.append("Search the API logs in Coolify for a request id to see what happened. "
                     "The same problem is mailed again at most once an hour.")
        return subject, "\n".join(lines)


def _time(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%d %b %H:%M UTC")


def _where(record: logging.LogRecord) -> str:
    """The error's type and the deepest line of the app's own code it passed through."""
    if not record.exc_info or record.exc_info[1] is None:
        return ""
    exc = record.exc_info[1]
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if "/app/" in f.filename and "-packages/" not in f.filename]
    spot = ""
    if frames:
        f = frames[-1]
        spot = f" in {f.filename.rsplit('/app/', 1)[-1]}:{f.lineno} ({f.name})"
    return f"{type(exc).__name__}{spot}"


class AlertHandler(logging.Handler):
    """Hands every ERROR line to the mailer."""

    def __init__(self, mailer: AlertMailer) -> None:
        super().__init__(level=logging.ERROR)
        self.mailer = mailer

    def emit(self, record: logging.LogRecord) -> None:
        if record.name == logger.name:
            return
        try:
            from app.observability import current_request_id

            where = _where(record)
            template = str(record.msg)
            self.mailer.add(
                (record.name, template + "|" + where.split(" in ")[-1]),
                clean_text(record.getMessage()),
                where,
                getattr(record, "request_id", None) or current_request_id(),
            )
        except Exception:  # noqa: BLE001 - logging's own convention for a failing handler
            self.handleError(record)


_installed: tuple[AlertMailer, AlertHandler, threading.Event] | None = None


def install(settings: Settings, *, tick_seconds: float = TICK_SECONDS,
            gap_seconds: float = GAP_SECONDS) -> AlertMailer | None:
    """Start alert emails when the settings allow them. Idempotent: a second call replaces
    the first. Returns the mailer, or None when alerts are off."""
    global _installed
    uninstall()
    to = recipient(settings)
    if not (settings.is_production and mail.enabled(settings) and to):
        # A server without account sign-in is one person's own: no warning to chase.
        if settings.is_production and serves_accounts(settings):
            logger.warning("alert emails are off: set up email (SMTP_HOST, MAIL_FROM, "
                           "PUBLIC_URL) to hear about errors and an unreachable coach")
        return None
    mailer = AlertMailer(settings, to, gap_seconds=gap_seconds)
    handler = AlertHandler(mailer)
    logging.getLogger().addHandler(handler)
    stop = threading.Event()

    def tick() -> None:
        while not stop.wait(tick_seconds):
            try:
                mailer.flush()
            except Exception:
                logger.warning("alert email round failed", exc_info=True)

    threading.Thread(target=tick, name="alert-mail", daemon=True).start()
    _installed = (mailer, handler, stop)
    logger.info("alert emails on")
    return mailer


def uninstall() -> None:
    global _installed
    if _installed is None:
        return
    _, handler, stop = _installed
    stop.set()
    logging.getLogger().removeHandler(handler)
    _installed = None


@atexit.register
def _last_flush() -> None:
    # A copy stopping during a deploy sends what it still holds.
    if _installed is not None:
        _installed[0].gap = 0.0
        _installed[0].flush()


# The model service ----------------------------------------------------------------------

_model_lock = threading.Lock()
_model_failures: deque[float] = deque()
_burst_reported_at: float | None = None
_model_logger = logging.getLogger("alpeak.model-service")


def status_code(exc: BaseException) -> int | None:
    """The HTTP status a failed model call got back, if it says."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        for value in (getattr(cur, "status_code", None),
                      getattr(getattr(cur, "response", None), "status_code", None)):
            if isinstance(value, int) and 100 <= value <= 599:
                return value
        if m := _HTTP_CODE.search(str(cur)):
            return int(next(g for g in m.groups() if g))
        cur = cur.__cause__ or cur.__context__
    return None


def note_model_failure(exc: BaseException, provider: str, *,
                       now: float | None = None) -> None:
    """Called for every failed model call. Logs an ERROR (and so an alert) when the
    account is the problem, or when calls fail in a burst."""
    global _burst_reported_at
    code = status_code(exc)
    if code in ACCOUNT_CODES:
        _model_logger.error("the coach can't reach the model service (%s): %s",
                            provider, ACCOUNT_CODES[code])
        return
    t = time.monotonic() if now is None else now
    with _model_lock:
        _model_failures.append(t)
        while _model_failures and t - _model_failures[0] > MODEL_FAILURE_WINDOW_SECONDS:
            _model_failures.popleft()
        burst = len(_model_failures) >= MODEL_FAILURE_BURST and (
            _burst_reported_at is None
            or t - _burst_reported_at > MODEL_FAILURE_WINDOW_SECONDS)
        if burst:
            _burst_reported_at = t
            count = len(_model_failures)
    if burst:
        _model_logger.error(
            "the model service (%s) failed %d calls in %d minutes (last: %s%s): members "
            "may be getting \"couldn't answer\" replies", provider, count,
            int(MODEL_FAILURE_WINDOW_SECONDS // 60), type(exc).__name__,
            f", HTTP {code}" if code else "")


def reset_model_failures() -> None:
    """Tests: forget earlier failures."""
    global _burst_reported_at
    with _model_lock:
        _model_failures.clear()
        _burst_reported_at = None
