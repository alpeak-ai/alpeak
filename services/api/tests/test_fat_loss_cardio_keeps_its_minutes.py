"""Losing fat, the cardio at the end of a workout keeps its minutes when a change runs long.

A change made a fat-loss workout run over the athlete's 45 minutes; the first thing
offered to drop was the stationary bike at the end (it saves the most), and the coach then
cut the ride from ten minutes to five to fit. That cardio is part of the goal
(cardio.weekly_minutes.v1 keeps its full length for fat loss), so trimming takes lift sets.
"""

from __future__ import annotations

from datetime import date

from app.coach import planner, session_length
from app.data.exercise_db import get_catalog
from app.models import SINGLE_USER_ID, UserModel
from app.models.user import ExperienceLevel

CATALOG = get_catalog()
GYM = ["barbell", "dumbbell", "cable", "machine", "body only"]


def _sessions(goal: str):
    user = UserModel(user_id=SINGLE_USER_ID, goals=[goal],
                     experience_level=ExperienceLevel.intermediate, days_per_week=4,
                     session_minutes=45, equipment=GYM, constraints_asked=True)
    plan = planner.generate_plan(user, CATALOG, weeks=2, start=date(2026, 12, 14))
    block = plan.blocks[0]
    return block.goal, [s for w in block.weeks for s in w.sessions]


def _is_cardio(name: str, session) -> bool:
    p = next(p for p in session.prescriptions if p.display_name == name)
    ex = CATALOG.get(p.exercise_id)
    return ex is not None and ex.category == "cardio"


def test_losing_fat_the_cardio_is_never_offered_to_drop():
    goal, sessions = _sessions("lose fat")
    assert any(_is_cardio(p.display_name, s) for s in sessions for p in s.prescriptions)
    for s in sessions:
        options = session_length._drop_options(s, 20, set(), CATALOG, goal)
        assert options, s.date
        assert not [o for o in options if _is_cardio(o["exercise"], s)], (s.date, options)


def test_the_coach_is_told_the_cardio_stays():
    over = [{"day": "Monday 21 Dec", "minutes": 52, "window_minutes": 45, "over_by": 7,
             "drop_options": [], "cardio_stays": True}]
    text = session_length.for_model([{**over[0]}], over)["over_time"]
    assert "never shorten or drop it" in text
