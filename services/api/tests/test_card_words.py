"""A change card's reason reads as the athlete's line (app/coach/card_words.py)."""

from __future__ import annotations

import pytest

from app.coach.card_words import reason


@pytest.mark.parametrize(("model_wrote", "athlete_reads"), [
    (
        ("Swap barbell lifts for dumbbell alternatives to match the athlete's preference for "
        "dumbbells over barbells. Replace the unavailable 'Dumbbell Romanian Deadlift' with "
        "'Stiff-Legged Dumbbell Deadlift'."),
        ("Swap barbell lifts for dumbbell alternatives to match your preference for "
        "dumbbells over barbells."),
    ),
    ("The athlete prefers machines, so the rows move to the seated row.",
     "You prefer machines, so the rows move to the seated row."),
    ("The user has a sore knee: lunges become 'Leg Press'.",
     "You have a sore knee: lunges become Leg Press."),
    ("More arm work, as you asked.", "More arm work, as you asked."),
    ("You're tired, so it's a lighter day.", "You're tired, so it's a lighter day."),
    ("Bench Press is not in the catalog.", ""),
    ("", ""),
])
def test_reason_speaks_to_you_without_internals(model_wrote, athlete_reads):
    assert reason(model_wrote) == athlete_reads
