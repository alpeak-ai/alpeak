"""Suite-wide guard: a swallowed exception fails the test that triggered it.

The app deliberately catches failures on best-effort paths (one profile extractor, a
scheduler job, a Garmin pull) so one bug cannot take the whole sync down. The flip side is
that those bugs never reach pytest: the code logs them and carries on, and the suite stays
green while production logs fill with tracebacks. Both 2026-11-24 sync bugs (an extractor
building a trait with value=None, the periodic synthesis reading a config field that does
not exist) were exactly that.

So every test fails if anything logs an ERROR with a traceback (`logger.exception`, or
`logger.error(..., exc_info=True)`) while it runs. A test that exercises a failure path on
purpose says so with `@pytest.mark.logged_errors_expected`.
"""

from __future__ import annotations

import logging
import os
import zlib
from collections.abc import Iterator

import pytest

# A server without APP_ENV is production (app.config); the suite is a test run.
os.environ.setdefault("APP_ENV", "test")
# The suite never touches the server's default SQLite file (./data/coach.db): parallel
# workers sharing it lock each other out ("database is locked").
os.environ.setdefault("DATABASE_URL", "memory://")


class _SwallowedExceptions(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.exc_info:
            self.records.append(record)


# The weekday every test runs on (tests never depend on the day CI happens to run). CI also
# runs the suite on each of the seven (TEST_WEEKDAY=mon..sun), so a weekday the app gets
# wrong still fails, as an app bug to fix rather than a test to patch.
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_WEEKDAY = "wed"


def _pin_today() -> None:
    from datetime import date, timedelta

    from app import clock

    wanted = _WEEKDAYS.index(os.environ.get("TEST_WEEKDAY", DEFAULT_WEEKDAY).strip().lower()[:3])
    real = date.today()
    clock.set_today(real + timedelta(days=wanted - real.weekday()))


class _Loggers(dict):
    """The logging module's loggers, safe to walk while a thread adds one. pytest walks them
    around every test without the lock, so an app thread still at work from an earlier test
    (alerts, a background sync) that logged for the first time just then failed whatever
    test was next: "dictionary changed size during iteration"."""

    def values(self):  # type: ignore[override]
        return list(super().values())


def pytest_configure(config: pytest.Config) -> None:
    manager = logging.root.manager
    manager.loggerDict = _Loggers(manager.loggerDict)
    _pin_today()
    config.addinivalue_line(
        "markers",
        "logged_errors_expected: the test exercises a failure path, so an ERROR log with a "
        "traceback is expected and does not fail it (tests/conftest.py)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """TEST_SHARD=2/4 runs only that part of the suite (CI splits it across runners).
    A test's part comes from a hash of its id, so it is the same on every run and every
    xdist worker, and a new test lands in one part without touching the others."""
    shard = os.environ.get("TEST_SHARD")
    if not shard:
        return
    index, total = (int(n) for n in shard.split("/"))
    keep: list[pytest.Item] = []
    drop: list[pytest.Item] = []
    for item in items:
        part = zlib.crc32(item.nodeid.encode()) % total + 1
        (keep if part == index else drop).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


@pytest.fixture(autouse=True)
def _environment_restored() -> Iterator[None]:
    """Every test ends with the environment it started with. A test that set or deleted a
    variable (e.g. DATABASE_URL) and cleaned up by deleting it left the next tests on
    another worker's database file."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


@pytest.fixture(autouse=True)
def _fail_on_swallowed_exceptions(request: pytest.FixtureRequest) -> Iterator[None]:
    handler = _SwallowedExceptions()
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield
    finally:
        root.removeHandler(handler)
    if handler.records and request.node.get_closest_marker("logged_errors_expected") is None:
        formatter = logging.Formatter()
        details = "\n\n".join(
            f"[{r.name}] {r.getMessage()}\n{formatter.formatException(r.exc_info)}"
            for r in handler.records
            if r.exc_info
        )
        pytest.fail(
            "the app logged an exception and carried on (a best-effort path swallowed it); "
            "fix the bug, or mark the test logged_errors_expected if the failure is the "
            f"point of the test:\n\n{details}",
            pytrace=False,
        )


def pytest_report_header(config: pytest.Config) -> str:
    from app import clock

    return f"today (app clock): {clock.today():%A %Y-%m-%d}"
