"""Every full-body workout trains the core (selection.trunk_every_full_day.v1).

Core sat 8th in the full-body pattern order and a workout holds 5 to 7 exercises, so it
never made the cut: a fresh "build muscle, full body 3 times a week" programme had no core
work at all, and 13 of 15 full-body scenario personas had none either (2026-12-08).
Guidelines count the abdomen among the major muscle groups, so every full-body day with
room for 5 or more lifts now keeps one trunk exercise, last in the workout
(selection.core_last.v1).

Swept over fresh setups (no history): every goal, 1-3 days a week, every workout length
and several kits, the experience levels cycling alongside. Keyless, in memory.
"""

from __future__ import annotations

import itertools
from datetime import date

import pytest

from app.coach import planner
from app.data.exercise_db import get_catalog
from app.models import SINGLE_USER_ID, UserModel
from app.models.user import ExperienceLevel

CATALOG = get_catalog()
TRUNK = {"core", "rotation", "carry"}
FINISHERS = {"cardio", "mobility", "balance"}
START = date(2026, 12, 7)  # a Monday

GOALS = ["build muscle", "get stronger", "lose fat", "general fitness", "health"]
LEVELS = list(ExperienceLevel)
DAYS = [1, 2, 3]
MINUTES = [20, 30, 45, 60]
KITS = [
    ["barbell", "dumbbell", "cable", "machine", "body only"],
    ["dumbbell", "body only"],
    ["body only"],
    ["bands", "body only"],
]


def _lifts(session) -> list:
    out = []
    for p in session.prescriptions:
        ex = CATALOG.get(p.exercise_id)
        if ex is None or ex.category in FINISHERS or ex.movement_pattern is None:
            continue
        if ex.id in (planner.BALANCE_FINISHER, planner.PELVIC_FLOOR_FINISHER):
            continue
        out.append(ex)
    return out


def _no_trunk_days(goal, level, days, minutes, kit) -> list[str]:
    user = UserModel(user_id=SINGLE_USER_ID, goals=[goal], experience_level=level,
                     days_per_week=days, session_minutes=minutes, equipment=kit,
                     constraints_asked=True)
    plan = planner.generate_plan(user, CATALOG, weeks=2, start=START)
    missing = []
    for week in (w for b in plan.blocks for w in b.weeks):
        for ses in week.sessions:
            if ses.focus != "full_body":
                continue
            lifts = _lifts(ses)
            if len(lifts) < 5:
                continue  # a short day keeps its big lifts
            if not any(ex.movement_pattern.value in TRUNK for ex in lifts):
                missing.append(f"{ses.date}: {[ex.name for ex in lifts]}")
    return missing


@pytest.mark.parametrize("goal", GOALS)
def test_every_setup_full_body_day_has_core_work(goal):
    failures = []
    combos = itertools.product(DAYS, MINUTES, KITS)
    for n, (days, minutes, kit) in enumerate(combos):
        level = LEVELS[n % len(LEVELS)]
        missing = _no_trunk_days(goal, level, days, minutes, kit)
        if missing:
            failures.append(f"{goal}/{level.value}/{days}d/{minutes}m/{kit}: {missing[0]}")
    assert not failures, f"{len(failures)} setups without core:\n" + "\n".join(failures[:20])


def test_thibs_shape_build_muscle_full_body_three_days():
    """The report that found it: build muscle, full body 3 times a week, a full gym."""
    user = UserModel(user_id=SINGLE_USER_ID, goals=["build muscle"],
                     experience_level=ExperienceLevel.intermediate, days_per_week=3,
                     session_minutes=60, equipment=KITS[0], constraints_asked=True)
    plan = planner.generate_plan(user, CATALOG, weeks=4, start=START)
    week = next(w for b in plan.blocks for w in b.weeks if len(w.sessions) == 3)
    for ses in week.sessions:
        lifts = _lifts(ses)
        trunk = [ex for ex in lifts if ex.movement_pattern.value in TRUNK]
        assert len(trunk) == 1, f"{ses.date}: {[ex.name for ex in lifts]}"
        # Last of the lifts (selection.core_last.v1).
        assert lifts[-1].movement_pattern.value in TRUNK, [ex.name for ex in lifts]
        why = [w.rule for p in ses.prescriptions if p.exercise_id == trunk[0].id for w in p.why]
        assert "selection.trunk_every_full_day.v1" in why or len(lifts) > 6, why
    # The week's core picks vary.
    picks = {ex.id for ses in week.sessions for ex in _lifts(ses)
             if ex.movement_pattern.value in TRUNK}
    assert len(picks) >= 2, picks
