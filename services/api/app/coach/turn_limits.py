"""Per-user limits on the routes that call the model.

Two guards, in front of the coaching allowance (app.coach.allowance), which bounds money
but not how fast it goes:

* **One model turn at a time** per user. A second chat message (or message-driven adapt
  preview) while one is still running is refused with 409 `busy`, so a burst of parallel
  requests can't run many turns on the same balance.
* **A rolling window**: each member starts at most `LLM_RATE_LIMIT_TURNS` model turns per
  `LLM_RATE_LIMIT_WINDOW_SECONDS` (429 `slow_down`). Included (app.coach.allowance) is exempt from the window.

Both are process local: the API runs as one process. They reset on restart, which is fine
for a guard measured in minutes.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from app import i18n
from app.config import Settings

BUSY_MESSAGE = i18n.N_("Your coach is still answering your last message. Send this one when it's done.")
TROUBLE_MESSAGE = (i18n.N_("Your coach is having trouble answering right now. Give it a few "
                   "minutes, then try again."))
SLOW_DOWN_MESSAGE = (i18n.N_("That's a lot of messages in a short time. Give your coach a few "
                     "minutes, then try again."))


@dataclass
class TurnRefusedError(Exception):
    """A model turn that may not start now: `reason` is "busy" or "slow_down"."""

    reason: str
    message: str
    retry_after_seconds: int = 0

    @property
    def status_code(self) -> int:
        return 409 if self.reason == "busy" else 429

    def detail(self) -> dict:
        return {"reason": self.reason, "message": i18n._(self.message)}

    def headers(self) -> dict[str, str] | None:
        if self.retry_after_seconds <= 0:
            return None
        return {"Retry-After": str(self.retry_after_seconds)}


def _nobody(_: str) -> bool:
    return False


class TurnLimiter:
    def __init__(self, settings: Settings, exempt: Callable[[str], bool] = _nobody) -> None:
        self._settings = settings
        self._exempt = exempt
        self._lock = threading.Lock()
        self._running: set[str] = set()
        self._started: dict[str, deque[float]] = {}
        self._failed: dict[str, deque[float]] = {}

    def failed(self, user_id: str) -> None:
        """One model call for `user_id` failed at the provider."""
        with self._lock:
            self._failed.setdefault(user_id, deque()).append(time.monotonic())

    @contextmanager
    def turn(self, user_id: str) -> Iterator[None]:
        """Run one model turn for `user_id`, or raise `TurnRefusedError`."""
        self._start(user_id)
        try:
            yield
        finally:
            with self._lock:
                self._running.discard(user_id)

    def in_turn(self, user_id: str) -> bool:
        """A model turn of theirs is running now."""
        with self._lock:
            return user_id in self._running

    def _start(self, user_id: str) -> None:
        now = time.monotonic()
        limit = self._settings.llm_rate_limit_turns
        window = self._settings.llm_rate_limit_window_seconds
        exempt = self._exempt(user_id)
        with self._lock:
            if user_id in self._running:
                raise TurnRefusedError("busy", BUSY_MESSAGE)
            failed_limit = self._settings.llm_failed_calls_limit
            if not exempt and failed_limit > 0 and window > 0:
                failed = self._failed.setdefault(user_id, deque())
                while failed and now - failed[0] >= window:
                    failed.popleft()
                if len(failed) >= failed_limit:
                    wait = math.ceil(window - (now - failed[0]))
                    raise TurnRefusedError("slow_down", TROUBLE_MESSAGE, max(1, wait))
            if not exempt and limit > 0 and window > 0:
                started = self._started.setdefault(user_id, deque())
                while started and now - started[0] >= window:
                    started.popleft()
                if len(started) >= limit:
                    wait = math.ceil(window - (now - started[0]))
                    raise TurnRefusedError("slow_down", SLOW_DOWN_MESSAGE, max(1, wait))
                started.append(now)
            self._running.add(user_id)


TOO_MANY_WRITES_MESSAGE = i18n.N_("That's a lot of changes in a short time. Please try again in a few minutes.")


class WriteLimiter:
    """A rolling window on a member's changing requests (anything but a read). The model
    routes have their own, tighter guard above; this one bounds everything else that
    stores data (logs, profile facts, notes, taps), so one account can't fill the
    database or keep the store busy for everyone. Process local, like `TurnLimiter`."""

    def __init__(self, settings: Settings, exempt: Callable[[str], bool] = _nobody) -> None:
        self._settings = settings
        self._exempt = exempt
        self._lock = threading.Lock()
        self._started: dict[str, deque[float]] = {}

    def check(self, user_id: str) -> None:
        """Count one changing request for `user_id`, or raise `TurnRefusedError`."""
        limit = self._settings.write_rate_limit_requests
        window = self._settings.write_rate_limit_window_seconds
        if limit <= 0 or window <= 0 or self._exempt(user_id):
            return
        now = time.monotonic()
        with self._lock:
            started = self._started.setdefault(user_id, deque())
            while started and now - started[0] >= window:
                started.popleft()
            if len(started) >= limit:
                wait = math.ceil(window - (now - started[0]))
                raise TurnRefusedError("slow_down", TOO_MANY_WRITES_MESSAGE, max(1, wait))
            started.append(now)


TOO_MANY_READS_MESSAGE = i18n.N_("That's a lot of requests in a short time. Please try again in a few minutes.")
TOO_MUCH_DATA_MESSAGE = i18n.N_("That's a lot of health data for one day. Please try again tomorrow.")

# Reads that rebuild or dump everything a member has: far fewer are ever needed.
HEAVY_READ_PATHS = ("/profile", "/me/export")


class ReadLimiter:
    """Per-member cap on reading requests (reads had no limit at all, and
    opening the profile rebuilds it from every stored record). `heavy` paths have their
    own, lower cap. Far above what using the app does. Process local; Included is
    exempt."""

    def __init__(self, settings: Settings, exempt: Callable[[str], bool] = _nobody) -> None:
        self._settings = settings
        self._exempt = exempt
        self._lock = threading.Lock()
        self._started: dict[tuple[str, bool], deque[float]] = {}

    def check(self, user_id: str, path: str) -> None:
        heavy = path in HEAVY_READ_PATHS
        limit = (self._settings.heavy_read_rate_limit_requests if heavy
                 else self._settings.read_rate_limit_requests)
        window = self._settings.read_rate_limit_window_seconds
        if limit <= 0 or window <= 0 or self._exempt(user_id):
            return
        now = time.monotonic()
        with self._lock:
            started = self._started.setdefault((user_id, heavy), deque())
            while started and now - started[0] >= window:
                started.popleft()
            if len(started) >= limit:
                wait = math.ceil(window - (now - started[0]))
                raise TurnRefusedError("slow_down", TOO_MANY_READS_MESSAGE, max(1, wait))
            started.append(now)


TOO_MANY_SEARCHES_MESSAGE = i18n.N_("That's a lot of searches for one day. Please try again tomorrow.")


# Crashes one account's app may report a day (POST /app-errors); the app itself sends five
# per page at most.
APP_ERRORS_PER_DAY = 20


class DailyBudget:
    """Per-member cap on something counted by the day: records stored by bulk uploads (the
    write limiter counts requests, and one request can carry 1,400 of the phone's health
    records), gym searches (each one is paid for), crash reports. `limit` 0 = none. Process local;
    Included is exempt."""

    def __init__(self, limit: int, message: str, exempt: Callable[[str], bool] = _nobody) -> None:
        self._limit = limit
        self._message = message
        self._exempt = exempt
        self._lock = threading.Lock()
        self._used: dict[str, tuple[str, int]] = {}

    def spend(self, user_id: str, amount: int, today: str) -> None:
        if self._limit <= 0 or amount <= 0 or self._exempt(user_id):
            return
        with self._lock:
            day, used = self._used.get(user_id, (today, 0))
            if day != today:
                used = 0
            if used + amount > self._limit:
                raise TurnRefusedError("slow_down", self._message, 3600)
            self._used[user_id] = (today, used + amount)
