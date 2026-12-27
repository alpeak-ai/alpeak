"""pytest walks every logger around each test; a thread may add one meanwhile."""

from __future__ import annotations

import logging


def test_a_logger_added_during_the_walk_breaks_nothing():
    seen = 0
    for _ in logging.root.manager.loggerDict.values():
        if seen == 0:
            logging.getLogger("tests.added_during_the_walk")
        seen += 1
    assert seen
