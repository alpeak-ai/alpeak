"""Canonical trait keys and movement patterns (DESIGN.md §5 "one fact, one key")."""

from __future__ import annotations

from datetime import date

import pytest

from app.coach.extractors import movement_pattern
from app.coach.planner import _preferred_schedule
from app.models import canonical_trait, is_retired_trait_key


@pytest.mark.parametrize(("key", "value", "expected"), [
    ("preferred_workout_days", ["Tuesday"], ("primary_training_days", ["Tuesday"])),
    ("training_days", ["Monday"], ("primary_training_days", ["Monday"])),
    ("typical_frequency", 3, ("avg_sessions_per_week", 3)),
    ("workout_duration", 45, ("session_minutes", 45)),
    ("runs_per_week", 2, ("running_sessions_per_week", 2)),
    ("usual_exercises", ["running", "strength_training", "core (Abs 9 Min)"],
     ("activity_mix", ["running", "strength_training", "core (Abs 9 Min)"])),
    ("preferred_exercises", ["Back squat", "running"], ("preferred_exercises", ["Back squat"])),
    ("training_history", {"recent_race": "Half marathon", "longest_run_minutes": 124},
     ("race_history", "Half marathon")),
    ("training_history", {"longest_run_minutes": 124}, None),
    ("training_history", "Lifted for 5 years", ("lifetime_history", "Lifted for 5 years")),
    ("exercise_freq:lat_pulldown", 2, None),
    ("lat_pulldown_frequency", 2, None),
    ("exercise_diversity", 4, None),
    ("top_muscle_groups", ["chest"], None),
    ("goals", ["get stronger"], ("goals", ["get stronger"])),
    ("avg_sessions_per_week", 3, ("avg_sessions_per_week", 3)),
])
def test_canonical_trait(key, value, expected):
    assert canonical_trait(key, value) == expected


def test_frequency_keys_are_not_retired():
    for key in ("training_frequency", "avg_sessions_per_week", "days_per_week"):
        assert not is_retired_trait_key(key)


@pytest.mark.parametrize(("name", "pattern"), [
    ("Barbell Back Squat", "squat"), ("Leg Press", "squat"), ("Bulgarian Split Squat", "lunge"),
    ("Reverse Lunge", "lunge"), ("Romanian Deadlift", "hinge"), ("Hip Thrust", "hinge"),
    ("Dumbbell Bench Press", "push"), ("Overhead Press", "push"), ("Push Up", "push"),
    ("Lat Pulldown", "pull"), ("Seated Cable Row", "pull"), ("Pull Up", "pull"),
    ("Cable Seated Lateral Raise", "isolation"), ("EZ Bar Curl", "isolation"),
    ("Triceps Pushdown", "isolation"), ("Hanging Leg Raise", "core"), ("Plank", "core"),
    ("Farmer Carry", "carry"), ("Mystery Move", None),
])
def test_movement_pattern(name, pattern):
    assert movement_pattern(name) == pattern


@pytest.mark.parametrize(("days", "named", "expected"), [
    (3, ["Tuesday", "Thursday", "Saturday"], [1, 3, 5]),
    (2, ["Monday", "Tuesday", "Thursday", "Friday"], [0, 3]),
    (3, ["Saturday"], [0, 2, 5]),
    (3, ["someday"], None),
    (3, [], None),
])
def test_preferred_schedule(days, named, expected):
    assert _preferred_schedule(days, named) == expected


def test_recent_window_counts_empty_weeks():
    from app.coach.extractors import recent_window

    days = [date(2026, 1, 5), date(2026, 3, 30)]  # 12 weeks apart, nothing in between
    start, end, n_weeks = recent_window(days)
    assert end == date(2026, 3, 30) and n_weeks == 12 and start > date(2026, 1, 5)
