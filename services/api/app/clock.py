"""What day it is, for the whole app: every "today" goes through `today()`.

Reading the real date in many places made every test depend on the weekday CI happened to
run on (red on Fridays, then Mondays, Sundays, Saturdays). Now tests choose the day
(`set_today`, done once for the whole run in tests/conftest.py), and the browser tests'
API reads it from ALPEAK_TODAY outside production, so the browser and the API agree.

The chosen day is a whole number of days away from the real one, and `now()` moves with it,
so a date and a timestamp taken together always agree; both keep running in real time.
Only signed tokens (push.py) read the real time: the services that check them use theirs.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, tzinfo

_offset = timedelta(0)


def today() -> date:
    """Today's date: the real one, or the one a test or the e2e server chose."""
    return date.today() + _offset


def now(tz: tzinfo = UTC) -> datetime:
    """The current time, on the same day as `today()`."""
    return datetime.now(tz) + _offset


def from_timestamp(seconds: float) -> datetime:
    """A real-world moment from outside (a sign-in token's time, in seconds) on this clock,
    so it compares with the times the app stored."""
    return datetime.fromtimestamp(seconds, UTC) + _offset


def set_today(day: date | None) -> None:
    """Make `day` today from now on (None: back to the real date)."""
    global _offset
    _offset = day - date.today() if day is not None else timedelta(0)
