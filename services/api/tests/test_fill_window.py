"""Workouts fill the time the athlete gave (rule time.exercise_count.v1).

The 2026-11-27 live eval: a lifter of many years with 60 minutes, 4 days a week, got 5
exercises and about 35 minutes; build muscle at 60 minutes got 41. An upper or lower day
has only five movement patterns, so the count now fills with staple accessories, one per
muscle the day hasn't trained, then the session is trimmed to the window as before."""

from __future__ import annotations

from collections import Counter
from datetime import date

import pytest

from app.coach import planner, safety
from app.coach.intake import IntakeTurn
from app.coach.reply_guard import claims_plan_built
from app.data.exercise_db import get_catalog
from app.models.user import ExperienceLevel, UserModel

GYM = ["barbell", "dumbbell", "machine", "cable", "kettlebell", "body only"]


def _plan(**kw):
    return planner.generate_plan(UserModel(**kw), get_catalog(), start=date(2026, 11, 30))


@pytest.mark.parametrize("days,goal,level", [
    (4, "hypertrophy", ExperienceLevel.advanced),
    (3, "hypertrophy", ExperienceLevel.intermediate),
])
def test_a_60_minute_window_gets_close_to_60_minutes(days, goal, level):
    plan = _plan(goals=[goal], experience_level=level, days_per_week=days,
                 session_minutes=60, equipment=GYM)
    assert safety.validate_plan(plan, get_catalog()) == []
    week = next(w for b in plan.blocks for w in b.weeks if w.index == 1)
    for s in week.sessions:
        assert 48 <= s.estimated_minutes <= 60, (s.focus, s.estimated_minutes)


def test_fill_accessories_train_different_muscles():
    plan = _plan(goals=["hypertrophy"], experience_level=ExperienceLevel.advanced,
                 days_per_week=4, session_minutes=60, equipment=GYM)
    catalog = get_catalog()
    for s in plan.all_sessions()[:4]:
        ids = [p.exercise_id for p in s.prescriptions]
        assert len(ids) == len(set(ids))
        iso = Counter(m for i in ids if (ex := catalog.get(i)) and ex.mechanic == "isolation"
                      for m in ex.primary_muscles)
        assert all(n <= 2 for n in iso.values()), (s.focus, iso)


def test_short_windows_stay_short():
    plan = _plan(goals=["general_fitness"], experience_level=ExperienceLevel.beginner,
                 days_per_week=3, session_minutes=30, equipment=["body only"])
    assert all(s.estimated_minutes <= 30 for s in plan.all_sessions())


def test_no_kit_fill_never_needs_kit():
    from app.data.exercise_db import fits
    plan = _plan(goals=["hypertrophy"], experience_level=ExperienceLevel.intermediate,
                 days_per_week=4, session_minutes=60, equipment=["body only"])
    catalog = get_catalog()
    for s in plan.all_sessions():
        for p in s.prescriptions:
            assert fits(catalog.get(p.exercise_id), ["body only"]), p.display_name


@pytest.mark.parametrize("reply", [
    "Done — your 4-week plan is set. First workout is Monday.",
    "Building your plan now.",
    "Your plan is ready: 4 weeks, 3 workouts a week.",
    "I've built your plan around Mondays.",
])
def test_setup_replies_that_claim_a_plan(reply):
    assert claims_plan_built(reply)


@pytest.mark.parametrize("reply", ["45 minutes it is.", "Good to hear.",
                                   "Got it, Monday works.", "Full gym, noted."])
def test_setup_replies_that_dont(reply):
    assert not claims_plan_built(reply)


def test_the_intake_turn_reads_a_go_ahead():
    assert IntakeTurn.model_validate({"reply": "Great!", "build_now": True}).build_now
    assert not IntakeTurn.model_validate({"reply": "Great!"}).build_now
