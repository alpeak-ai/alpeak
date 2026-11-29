"""Journey — "I want to lose fat" (DESIGN.md §7 intake, §9-10 goal-driven planning).

A tester's 2026-11-27 report: they said their goal was fat loss and the coach sold the plan as
"each muscle gets ~2x/week stimulation, which is ideal for growth and strength". The plan
itself (conditioning dose) was right; the reasons were written for a muscle-gain athlete.

The athlete reads three deterministic texts before any LLM touches them: the onboarding
recap card (app/coach/onboarding.py), the plan-ready message once the plan is built, and
the plan's Why? menu. Each must explain the plan against fat loss, and every common way of saying "fat
loss" must reach the fat-loss dose.
"""

from __future__ import annotations

import re

import pytest

from app.coach import rest
from app.models import SINGLE_USER_ID

from .harness import Scenario

#: Words that sell a plan as built for muscle growth or maximal strength.
GROWTH_PITCH = re.compile(
    r"\b(growth|hypertrophy|building muscle|build muscle|built for muscle|built for strength|"
    r"getting stronger|heavy for fewer reps)\b",
    re.IGNORECASE,
)

FAT_LOSS_GOALS = ["lose fat", "fat loss", "lose weight", "weight loss", "get lean",
                  "cut", "tone up", "slim down", "lose 5 kg"]


def _intake(s: Scenario, **overrides) -> None:
    s.declare_intake(**overrides)


def _user(s: Scenario):
    return s.container.repo.get_user_model(SINGLE_USER_ID)


def _recap(s: Scenario) -> str:
    """The recap card the athlete reads before building, as text (onboarding.recap)."""
    from app.coach import onboarding

    repo = s.container.repo
    user = _user(s)
    r = onboarding.recap(user, onboarding.prepare(repo, user), repo)
    return onboarding.recap_text(r)


@pytest.mark.parametrize("goal", FAT_LOSS_GOALS)
def test_every_way_of_saying_fat_loss_gets_the_fat_loss_plan(goal):
    assert rest.goal_band(goal) == rest.CONDITIONING, goal
    assert rest.goal_focus(goal) == rest.FAT_LOSS, goal


@pytest.mark.parametrize("goal,focus", [
    ("general fitness", rest.CONDITIONING), ("build muscle", rest.HYPERTROPHY),
    ("get stronger", rest.STRENGTH), ("lose fat and get strong", rest.STRENGTH),
])
def test_other_goals_keep_their_own_focus(goal, focus):
    assert rest.goal_focus(goal) == focus


@pytest.mark.parametrize("days", [2, 3, 4])
def test_proposal_explains_the_plan_against_fat_loss(scenario, days):
    s: Scenario = scenario("fat_loss_beginner")
    _intake(s, days_per_week=days)
    text = _recap(s)

    assert not GROWTH_PITCH.search(text), text
    assert "fat" in text.lower(), text
    # Nutrition drives the loss; the coach says so in a line rather than promising the
    # lifting alone will strip fat.
    assert re.search(r"eating|calorie|deficit", text, re.IGNORECASE), text


def test_proposal_names_the_shape_the_planner_builds(scenario):
    s: Scenario = scenario("fat_loss_beginner")
    _intake(s, days_per_week=4)
    text = _recap(s)
    assert "upper-body and lower-body" in text and "whole-body" not in text, text
    plan = s.build_plan()
    assert plan["title"].endswith("upper and lower body"), plan["title"]


def test_plan_carries_the_fat_loss_dose(scenario):
    s: Scenario = scenario("fat_loss_beginner")
    s.connect_garmin()
    _intake(s)
    plan = s.build_plan()
    fat = rest.REST_TABLE[rest.CONDITIONING]
    muscle = rest.REST_TABLE[rest.HYPERTROPHY]
    for ses in s.sessions(plan):
        for p in ses["prescriptions"]:
            # Weighted lifts carry the fat-loss dose. Timed holds have no reps, and a
            # bodyweight exercise's reps follow what the athlete can do, not the goal
            # alone (test_journey_workouts_fit_me): the push-up a beginner can't do ten of.
            if p["rep_low"] is None or p["intensity_type"] != "rir":
                continue
            assert p["rep_low"] >= 10, f"{p['display_name']}: {p['rep_low']}-{p['rep_high']}"
            assert p["intensity_value"] >= 2, p["display_name"]
    assert fat["compound"] < muscle["compound"]


def test_plan_why_says_fat_loss_not_muscle(scenario):
    s: Scenario = scenario("fat_loss_beginner")
    _intake(s)
    plan = s.build_plan()
    goal_why = next(w for w in plan["blocks"][0]["why"] if w["rule"] == "goal.bands.v1")
    assert goal_why["text"].startswith("Built for fat loss"), goal_why
    assert not GROWTH_PITCH.search(goal_why["text"]), goal_why


def test_narration_after_building_talks_fat_loss(scenario):
    from app.coach.orchestrator import _latest_plan

    s: Scenario = scenario("fat_loss_beginner")
    _intake(s)
    s.build_plan()
    plan = _latest_plan(s.container.repo, SINGLE_USER_ID)
    assert plan is not None
    from app.coach.orchestrator import _plan_ready

    text = _plan_ready(plan, can_sync=False)
    assert not GROWTH_PITCH.search(text), text
    # The fat-loss reason is on the recap card, said once: not repeated when it's built.
    from app.coach import goal_copy

    assert goal_copy.goal_reason(plan.blocks[0].goal) not in text
    assert "Calendar tab" not in text, "the app has no Calendar tab any more"


@pytest.mark.parametrize("name,goal,word", [
    ("steady_intermediate", "get stronger", "stronger"),
    ("returning_after_layoff", "build muscle", "muscle"),
    ("home_dumbbell_beginner", "general fitness", "fitness"),
])
def test_other_goals_get_their_own_reasons(scenario, name, goal, word):
    s: Scenario = scenario(name)
    _intake(s)
    text = _recap(s)
    assert word in text.lower(), text
    assert "fat" not in text.lower(), text
