"""Milestone lines (app/coach/milestones.py): one true line on the first workout past the
days people usually give up, only for someone still training, in their language."""

from __future__ import annotations

from datetime import date, timedelta

from app import i18n
from app.coach.milestones import RECENT_DAYS, milestone

START = date(2026, 1, 5)


def _weekly(until_day: int) -> list[date]:
    """A workout every 3 days from START up to (not including) day `until_day`."""
    return [START + timedelta(days=d) for d in range(0, until_day, 3)]


def test_the_first_workout_past_each_day_gets_its_line_once():
    days = _weekly(27)  # last one on day 24
    four = milestone(days, START + timedelta(days=28))
    assert four is not None and four.startswith("Four weeks in. About 1 in 5 people")
    # The next workout after it: nothing more to say.
    assert milestone([*days, START + timedelta(days=28)], START + timedelta(days=30)) is None
    assert milestone(_weekly(64), START + timedelta(days=66)).startswith("66 days since")
    assert milestone(_weekly(90), START + timedelta(days=91)).startswith("Three months in.")
    assert milestone(_weekly(180), START + timedelta(days=182)).startswith("Six months.")
    assert milestone(_weekly(364), START + timedelta(days=365)).startswith("A year.")


def test_after_a_gap_only_the_latest_day_crossed_counts():
    days = _weekly(13)  # last one on day 12
    line = milestone(days, START + timedelta(days=29))
    assert line is not None and line.startswith("Four weeks in.")


def test_nothing_on_the_first_workout_or_after_a_long_break():
    assert milestone([], START) is None
    assert milestone([START], START + timedelta(days=5)) is None
    back = START + timedelta(days=24 + RECENT_DAYS + 1 + 66)
    assert milestone(_weekly(27), back) is None


def test_in_french():
    with i18n.use("fr"):
        line = milestone(_weekly(14), START + timedelta(days=14))
    assert line == ("Deux semaines déjà. C’est pendant le premier mois que la plupart des gens "
                    "lâchent un nouveau programme, et tu en as fait la moitié.")
