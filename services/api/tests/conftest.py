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
from collections.abc import Iterator

import pytest

# A server without APP_ENV is production (app.config); the suite is a test run.
os.environ.setdefault("APP_ENV", "test")
# Garmin is off by default until the official program; the suite keeps covering the
# owner's own Garmin login (tests that need it off say so).
os.environ.setdefault("GARMIN_UNOFFICIAL_ENABLED", "true")
# The slim coach experiment is on by default on its branch; the suite tests the full
# coach (tests/test_slim_chat.py covers the slim one).
os.environ.setdefault("COACH_SLIM", "false")


class _SwallowedExceptions(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.exc_info:
            self.records.append(record)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "logged_errors_expected: the test exercises a failure path, so an ERROR log with a "
        "traceback is expected and does not fail it (tests/conftest.py)",
    )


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
