"""Journey — "what I write and my health data never end up in Alpeak's logs".

The privacy promise (app.observability): logs hold ids, counts and outcomes, never what
the athlete wrote. Here the athlete puts the same marker words everywhere they can type
or say something (check-in note, feedback, a coach chat turn, a tool call the model got
wrong) and takes the usual paths, failures included; every line the app logs while that
happens, at every level and through the real formatter, is read back and must not hold
the words.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import date

import pytest

from app.observability import JsonFormatter

from .harness import Scenario

MARKER = "zebra-tulip ache under my kneecap"
EMAIL = "zebra.tulip@example.com"


class _Lines(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.setFormatter(JsonFormatter())
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


@pytest.fixture
def log_lines() -> Iterator[list[str]]:
    handler = _Lines()
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield handler.lines
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


def test_what_the_athlete_writes_is_never_logged(scenario, log_lines: list[str]) -> None:
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    s.build_plan()
    words = f"{MARKER}, write to me at {EMAIL}"

    r = s.client.post("/readiness", json={"day": date.today().isoformat(), "sleep": 1,
                                          "soreness": 5, "energy": 1, "note": words})
    assert r.status_code == 200, r.text
    r = s.client.post("/feedback", json={"rating": 2, "text": words})
    assert r.status_code == 204, r.text
    # Too long: refused by validation, which quotes the input it refused.
    r = s.client.post("/readiness", json={"day": date.today().isoformat(),
                                          "note": words * 200})
    assert r.status_code == 422
    # The model's tool calls, a good one and two it got wrong, on the athlete's words.
    s.coach_tool("record_exercise_preference",
                 {"avoid": ["Barbell Back Squat"], "reason": words}, athlete_words=words)
    s.coach_tool("record_exercise_preference", {"avoid": words}, athlete_words=words)
    s.coach_tool("propose_plan_change", {"ops": [{"op": words}]}, athlete_words=words)
    # Chat with no model behind it is refused, with the message in hand.
    s.client.post("/chat", json={"message": words})

    assert log_lines, "nothing was logged: the check would prove nothing"
    leaked = [line for line in log_lines if "zebra" in line.lower()]
    assert not leaked, "the athlete's words reached the logs:\n" + "\n".join(leaked)
