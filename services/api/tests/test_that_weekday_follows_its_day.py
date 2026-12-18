""""That Saturday" lands in the week of the day it follows (week writer, checked in code).

The week writer's prompt already says a weekday named after another day is in that day's
week, but twice the model read "Next week I'm climbing on Wednesday" then "I'm flying out
that Saturday" as the Saturday before. The answer is now checked, and a miss is sent back
with the reason, like any other wrong answer.
"""

from __future__ import annotations

from app.coach.week_writer import WriterDay, WriterOut, _that_day_problems


def _out(*days: dict) -> WriterOut:
    return WriterOut(days=[WriterDay(**d) for d in days], workouts=[], summary="")


CLIMB = {"date": "2026-12-23", "kind": "sport", "label": "climbing"}


def test_that_saturday_a_week_early_is_sent_back():
    out = _out(CLIMB, {"date": "2026-12-19", "kind": "off"})
    assert _that_day_problems(out, "And I'm flying out that Saturday, I can't train.")
    assert _that_day_problems(out, "Et je prends l'avion ce samedi-là.")


def test_the_same_week_passes():
    out = _out(CLIMB, {"date": "2026-12-26", "kind": "off"})
    assert not _that_day_problems(out, "And I'm flying out that Saturday.")


def test_this_saturday_and_that_day_are_not_checked():
    out = _out(CLIMB, {"date": "2026-12-19", "kind": "off"})
    assert not _that_day_problems(out, "Je prends l'avion ce samedi.")
    assert not _that_day_problems(out, "I can't train that day.")
    assert not _that_day_problems(_out({"date": "2026-12-19", "kind": "off"}),
                                  "flying out that Saturday")
