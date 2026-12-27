"""The few lines a change card leads with when it touches several workouts."""

from __future__ import annotations

from app.coach import card_summary


def _op(day: str, *rows: dict, date: str = "") -> dict:
    return {"op": "set_exercises", "card": {"day": day, "date": date, "rows": list(rows)}}


def _more(name: str, n: int = 1) -> dict:
    return {"kind": "dose", "name": name, "from_dose": "3×8", "to_dose": f"{3 + n}×8",
            "sets_more": n}


def test_one_workout_keeps_its_rows():
    assert card_summary.lines([_op("Monday 7 Dec", _more("Bench Press"))], []) == []


def test_days_with_nothing_changed_dont_count():
    ops = [_op("Monday 7 Dec", _more("Bench Press")), _op("Wednesday 9 Dec")]
    assert card_summary.lines(ops, []) == []


def test_the_same_change_everywhere_reads_per_workout():
    ops = [_op(f"Day {i}", _more("Bench Press"), _more("Row"), _more("Press")) for i in range(6)]
    lengths = [{"day": f"Day {i}", "minutes": 50, "minutes_before": 44, "window_minutes": 60}
               for i in range(6)]
    assert card_summary.lines(ops, lengths, upcoming=6) == [
        "One more set on 3 exercises", "In each of your 6 workouts",
        "About 6 min longer each"]


def test_one_or_two_exercises_are_named_and_only_some_workouts():
    ops = [_op("Monday 14 Dec", _more("Pull-Up"), date="2026-12-14"),
           _op("Monday 7 Dec", _more("Pull-Up"), date="2026-12-07")]
    assert card_summary.lines(ops, [], upcoming=8) == [
        "One more set on Pull-Up", "In 2 workouts, from Monday 7 Dec"]


def test_mixed_changes_lead_with_the_most_common():
    ops = [
        _op("A", _more("Bench Press"), {"kind": "add", "name": "Face Pull", "dose": "2×15"}),
        _op("B", _more("Bench Press")),
        _op("C", _more("Bench Press")),
    ]
    out = card_summary.lines(ops, [], upcoming=3)
    assert out[0] == "One more set on Bench Press"
    assert out[1] == "Added: Face Pull"
    assert out[2] == "Across all 3 workouts"


def test_running_over_the_usual_length_says_the_longest():
    ops = [_op("A", _more("Bench Press")), _op("B", _more("Bench Press"))]
    lengths = [{"day": "A", "minutes": 47, "minutes_before": 40, "window_minutes": 45},
               {"day": "B", "minutes": 55, "minutes_before": 43, "window_minutes": 45}]
    assert card_summary.lines(ops, lengths)[-1] == (
        "7 to 12 min longer each, up to 55 min (your usual is 45)")
