"""What went wrong for one member, kept on their account so Admin can show it.

Every ERROR log line written while the app works for someone (a failed request, a
`logger.exception` in their sync, a crash in their phone app, app.routers.health) is
noted on their account for 30 days: when, the line's first line (cleaned like every log line,
app.observability) and the request id to search the logs and the error tracker with.
Never anything they wrote. Admin shows it on the member beside their emails, the export
holds it, and it is deleted with the account.

The handler only queues: a log line can be written while the store is busy (its lock is
not re-entrant), so a thread saves the queue every few seconds, like app.alerts.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from datetime import UTC, datetime, timedelta

from app import clock
from app.models import Problem, Problems
from app.observability import clean_text, current_request_id
from app.tenancy import _current_user

logger = logging.getLogger("alpeak.problems")

# Per account, newest kept: enough to see what keeps going wrong, small enough to never matter.
KEPT = 50
# The privacy notice says technical notes are deleted after 30 days.
MAX_AGE = timedelta(days=30)
TICK_SECONDS = 5.0
_MAX_WHAT = 160

_queue: deque[tuple[str, Problem]] = deque(maxlen=1000)


class ProblemHandler(logging.Handler):
    """Queues every ERROR line written for a member."""

    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)

    def emit(self, record: logging.LogRecord) -> None:
        user_id = getattr(record, "user_id", None) or _current_user.get()
        if not user_id:
            return
        what = clean_text(record.getMessage().split("\n", 1)[0], _MAX_WHAT)
        rid = getattr(record, "request_id", None) or current_request_id()
        _queue.append((user_id, Problem(at=clock.now(), what=what, request_id=rid)))


def flush(repo) -> None:
    """Save what was queued. A failed request logs twice (the error, then its request
    line): one note per request id."""
    by_user: dict[str, list[Problem]] = {}
    while _queue:
        user_id, problem = _queue.popleft()
        by_user.setdefault(user_id, []).append(problem)
    for user_id, new in by_user.items():
        try:
            # Only a live account's: never a note that outlives a deleted one.
            if not any(a.deleted_at is None for a in repo.accounts_for_user(user_id)):
                continue
            kept = repo.get_problems(user_id) or Problems(user_id=user_id)
            for p in new:
                last = kept.items[-1] if kept.items else None
                if not (p.request_id and last and last.request_id == p.request_id):
                    kept.items.append(p)
            kept.items = recent(kept)[-KEPT:]
            repo.save_problems(kept)
        except Exception:  # a warning, never an error: an error would queue itself
            logger.warning("problems for an account could not be saved", exc_info=True)


def recent(problems: Problems | None, now: datetime | None = None) -> list[Problem]:
    """The notes from the last 30 days, oldest first."""
    cutoff = (now or clock.now()) - MAX_AGE
    return [p for p in (problems.items if problems else [])
            if (p.at if p.at.tzinfo else p.at.replace(tzinfo=UTC)) > cutoff]


_installed: tuple[ProblemHandler, threading.Event] | None = None


def install(repo_of) -> None:
    """Start noting problems; `repo_of()` gives the store at save time. Idempotent: a new
    install starts from an empty queue, so nothing queued for another app is saved here."""
    global _installed
    uninstall()
    _queue.clear()
    handler = ProblemHandler()
    logging.getLogger().addHandler(handler)
    stop = threading.Event()

    def tick() -> None:
        while not stop.wait(TICK_SECONDS):
            flush(repo_of())

    threading.Thread(target=tick, name="problems", daemon=True).start()
    _installed = (handler, stop)


def uninstall() -> None:
    global _installed
    if _installed is None:
        return
    handler, stop = _installed
    stop.set()
    logging.getLogger().removeHandler(handler)
    _installed = None
