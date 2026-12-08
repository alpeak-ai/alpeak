"""Journey — "I train at home with bands and light dumbbells, no bench" (first-user
feedback 2026-11-29, findings F13 to F18).

The first outside tester got a dumbbell bench press, a chest-supported row and a rear-delt
raise "with head on bench" with no bench; "0 reps in the tank" in the ramp-up week; a plan
titled "Full-body fat_loss — 4-week block"; a 20-minute workout in a 30-minute window; and
no leg work at all for a knee that only hurts when running.

Pinned here on an invented persona of the same shape (`home_light_kit`), through the real
planner and catalog:
- no exercise needs kit the athlete doesn't have (a bench above all);
- every workout fills most of the chosen time;
- leg work every workout, and each week a squat the knee tolerates, kept to a pain-free
  depth (a sore knee drops deep knee bends, not legs);
- nothing the athlete reads says "0 reps", an internal value or "block".
"""

from __future__ import annotations

import re
from datetime import date

from app.coach.safety import KNEE_FRIENDLY_IDS
from app.data.exercise_db import fits

from .harness import Scenario

LEG_PATTERNS = {"squat", "lunge", "hinge"}
KNEE_DOMINANT = {"squat", "lunge"}


def _plan(scenario) -> tuple[Scenario, dict]:
    s: Scenario = scenario("home_light_kit")
    s.declare_intake()
    return s, s.build_plan(from_day=date.today())


def _strength(s: Scenario, session: dict) -> list:
    return [s.exercise(p["exercise_id"]) for p in session["prescriptions"]
            if s.exercise(p["exercise_id"]).category == "strength"]


def test_no_exercise_needs_kit_the_athlete_does_not_have(scenario):
    s, plan = _plan(scenario)
    kit = ["bands", "body only", "dumbbell"]
    for session in s.sessions(plan):
        for p in session["prescriptions"]:
            ex = s.exercise(p["exercise_id"])
            assert fits(ex, kit), f"{ex.name} needs {ex.equipment} {ex.needs}"
            assert "bench" not in ex.needs, ex.name


def test_every_workout_fills_most_of_the_chosen_time(scenario):
    s, plan = _plan(scenario)
    for session in s.sessions(plan):
        week = next(w for w in s.weeks(plan) if session in w["sessions"])
        if week["is_deload"]:
            continue
        assert session["estimated_minutes"] >= 0.8 * 30, (
            session["date"], session["estimated_minutes"],
            [p["exercise_id"] for p in session["prescriptions"]])


def test_legs_every_workout_and_knee_friendly_squats_each_week(scenario):
    s, plan = _plan(scenario)
    for week in s.weeks(plan):
        knee_work = []
        for session in week["sessions"]:
            patterns = {getattr(e.movement_pattern, "value", e.movement_pattern)
                        for e in _strength(s, session)}
            assert patterns & LEG_PATTERNS, (session["date"], patterns)
            knee_work += [p for p in session["prescriptions"]
                          if getattr(s.exercise(p["exercise_id"]).movement_pattern, "value",
                                     None) in KNEE_DOMINANT]
        if len(week["sessions"]) < 2:
            continue  # a short lead-in week may hold one hinge day
        assert knee_work, f"week {week['index']}: no squat or lunge the knee tolerates"
        for p in knee_work:
            assert p["exercise_id"] in KNEE_FRIENDLY_IDS, p["exercise_id"]
            assert "knee" in (p.get("notes") or ""), "says to keep it pain-free"


def test_what_the_athlete_reads_is_plain(scenario):
    _, plan = _plan(scenario)
    assert plan["title"] == "Lose weight: 4 weeks, whole body", plan["title"]
    texts = [plan["title"]]
    for b in plan["blocks"]:
        texts += [w["text"] for w in b["why"]]
        for week in b["weeks"]:
            texts.append(week.get("note") or "")
            for session in week["sessions"]:
                texts += [w["text"] for w in session["why"]]
                for p in session["prescriptions"]:
                    texts += [w["text"] for w in p["why"]] + [p.get("notes") or ""]
    joined = "\n".join(texts)
    assert not re.search(r"\b0 reps?\b", joined), "a ramp-up week never says 0 reps in the tank"
    assert "_" not in joined and not re.search(r"\bblock\b", joined, re.IGNORECASE)
