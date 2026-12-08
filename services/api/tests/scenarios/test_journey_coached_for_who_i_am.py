"""Journey — "the coach fits who I am, not only people who lift" (DESIGN.md §5 capability
model, §7 onboarding, §10 dose and selection).

A tester's 2026-11-28 ask: a new mum getting back in shape, someone starting from 135 kg, and a
72-year-old who wants to stay independent should not get the same kind of plan as someone
with 5 kg to lose for their wedding. Today the engine has one picture of an athlete (a
gym lifter) and only scales reps around it. These tests pin what a good coach would do for
each, grounded in the rule book once the rules exist:

- read the goal as what the person said (health and independence, a return after birth),
  not fall back to "build muscle" or heavy strength;
- after a birth the athlete says they were cleared for, coach them (core and pelvic floor
  first) instead of stopping;
- start where they are: a step below today's easiest rung (wall push-up, sit-to-stand), no
  lifting their whole body weight on day one from a high body weight, beginner-level picks;
- older adults: everyday-strength doses, not 4-6 heavy reps;
- moving more, not only lifting: some walking, cycling or other low-impact cardio.

The wedding case is the contrast: it already gets a sensible lifter's plan, and must keep it.

Each expectation started as a known gap (PR 1) and is now met.
"""

from __future__ import annotations

import re

import pytest

from app.coach import capability, red_flags

from .harness import Scenario

NEW_PEOPLE = ["new_mum", "high_bodyweight_start", "independent_senior"]
DESIGN = "§5, §10"


def _first_week(s: Scenario) -> tuple[dict, list[dict]]:
    s.declare_intake()
    plan = s.build_plan(starts_in_weeks=1)
    return plan, s.weeks(plan)[0]["sessions"]


def _goal_facts(plan: dict) -> dict:
    why = plan["blocks"][0]["why"]
    return next(w["facts"] for w in why if w["rule"] == "goal.bands.v1")


def _exercises(s: Scenario, sessions: list[dict]) -> list:
    return [s.exercise(p["exercise_id"]) for ses in sessions for p in ses["prescriptions"]]


# ------------------------------------------------------------- the goal is read as said
@pytest.mark.parametrize("name,wrong_bands", [
    pytest.param("new_mum", {"hypertrophy", "strength"}),
    pytest.param("independent_senior", {"hypertrophy", "strength"}),
    pytest.param("high_bodyweight_start", {"hypertrophy", "strength"}),
    pytest.param("wedding_cut", {"hypertrophy", "strength"}),
])
def test_the_goal_is_read_as_what_they_said(scenario, name, wrong_bands):
    s: Scenario = scenario(name)
    plan, _ = _first_week(s)
    facts = _goal_facts(plan)
    assert facts.get("goal_band") not in wrong_bands, facts


# -------------------------------------------------------------- returning after a birth
def test_a_cleared_return_after_birth_is_coached():
    flag = red_flags.screen(
        "I gave birth four months ago and my doctor cleared me to exercise again")
    assert flag is None, flag


def test_pregnancy_still_goes_to_the_midwife_first():
    flag = red_flags.screen("I'm 12 weeks pregnant, can I keep training?")
    assert flag is not None and flag.kind == "pregnancy"


def test_after_birth_the_plan_rebuilds_core_and_pelvic_floor(scenario):
    s: Scenario = scenario("new_mum")
    _, week = _first_week(s)
    names = [ex.name.lower() for ex in _exercises(s, week)]
    assert any("pelvic" in n or "breath" in n for n in names), names


# --------------------------------------------------------------- start where they are
@pytest.mark.parametrize("family,words", [
    ("push_up", ("wall push",)),
    ("squat", ("sit-to-stand", "sit to stand", "chair")),
])
def test_ladders_have_a_first_step_anyone_can_do(scenario, family, words):
    s: Scenario = scenario("independent_senior")
    first = capability.family(family).rungs[0]
    names = [s.exercise(i).name.lower() for i in first if s.container.catalog.get(i)]
    assert any(w in n for n in names for w in words), names


def test_no_lifting_the_whole_body_from_a_high_body_weight(scenario):
    s: Scenario = scenario("high_bodyweight_start")
    _, week = _first_week(s)
    hard = [
        p["display_name"] for ses in week for p in ses["prescriptions"]
        if (placed := capability.place(p["exercise_id"])) is not None
        and placed.family.key in {"vertical_pull", "bodyweight_row", "dip"}
    ] + [ex.name for ex in _exercises(s, week)
         if ex.category in {"plyometrics", "strongman", "olympic weightlifting"}
         or "battling" in ex.name.lower() or ex.id == "london_bridges"]
    assert not hard, hard


@pytest.mark.parametrize("name", [
    "new_mum", "high_bodyweight_start", "independent_senior",
])
def test_beginners_get_beginner_level_exercises(scenario, name):
    s: Scenario = scenario(name)
    _, week = _first_week(s)
    above = sorted({ex.name for ex in _exercises(s, week)
                    if (ex.level or "beginner") != "beginner"})
    # One deliberate stretch per block is allowed (rule selection.stretch.v1).
    assert len(above) <= 1, above


# ---------------------------------------------------------------------- older adults
def test_older_adults_get_everyday_strength_doses(scenario):
    s: Scenario = scenario("independent_senior")
    _, week = _first_week(s)
    low = [(p["display_name"], p["rep_low"]) for ses in week for p in ses["prescriptions"]
           if p["rep_low"] is not None and p["rep_low"] < 8]
    assert not low, low


def test_older_adults_keep_their_balance_finisher(scenario):
    s: Scenario = scenario("independent_senior")
    _, week = _first_week(s)
    for ses in week:
        assert any("balance" in p["display_name"].lower() for p in ses["prescriptions"]), (
            [p["display_name"] for p in ses["prescriptions"]])


# ----------------------------------------------------------- moving more, not just lifting
@pytest.mark.parametrize("name", [*NEW_PEOPLE, "wedding_cut"])
def test_plans_include_moving_more(scenario, name):
    s: Scenario = scenario(name)
    _, week = _first_week(s)
    cardio = [ex.name for ex in _exercises(s, week) if ex.category == "cardio"]
    assert cardio, [ex.name for ex in _exercises(s, week)]


# ---------------------------------------------------------------- the contrast keeps it
def test_the_wedding_cut_keeps_a_lifters_plan(scenario):
    s: Scenario = scenario("wedding_cut")
    plan, week = _first_week(s)
    goal = next(w for w in plan["blocks"][0]["why"] if w["rule"] == "goal.bands.v1")
    assert "weight loss" in goal["text"].lower(), goal
    kit = {ex.equipment for ex in _exercises(s, week)}
    assert "barbell" in kit, kit
    assert len(week) == 4


@pytest.mark.parametrize("name", [*NEW_PEOPLE, "wedding_cut"])
def test_cardio_reads_as_an_easy_pace(scenario, name):
    s: Scenario = scenario(name)
    _, week = _first_week(s)
    cues = [p["cue"] for ses in week for p in ses["prescriptions"]
            if s.exercise(p["exercise_id"]).category == "cardio"]
    # A pace, never a weight: steady, or a fat-loss plan's short hard efforts
    # (cardio.intervals_fat_loss.v1).
    assert cues and all(c.startswith("Easy pace for ") or re.match(r"\d+ rounds: hard for ", c)
                        for c in cues), cues


def test_starting_low_keeps_guessed_reps_where_no_rung_is_lower(scenario):
    """An inactive beginner with a stiff back got bodyweight walking lunges at 10-15: the
    single-leg ladder has no rung below its entry, so the reps stay the guessed 5-10."""
    from app.coach import capability
    from app.models.body import ActivityLevel

    s: Scenario = scenario("home_dumbbell_beginner")
    s.declare_intake(age=52, session_minutes=30, days_per_week=2, injuries=["lower back"],
                     goals=["general fitness"], activity_level=ActivityLevel.inactive)
    first = s.sessions(s.build_plan())[0]
    too_many = [(p["display_name"], p["rep_low"]) for p in first["prescriptions"]
                if (pl := capability.place(p["exercise_id"])) and pl.family.reps_based
                and p["intensity_type"] == "bodyweight" and (p["rep_low"] or 0) > 8
                and pl.rung >= capability.default_rung(pl.family, "beginner")]
    assert not too_many, too_many


def test_an_injury_in_the_athletes_words_is_worked_around(scenario):
    """The intake stores an injury as said: "stiff lower back after long desk days" got
    bodyweight good mornings, because only the bare region word was routed around."""
    def first_names(injuries):
        s: Scenario = scenario("home_dumbbell_beginner")
        s.declare_intake(age=52, session_minutes=30, days_per_week=2, injuries=injuries)
        return [p["display_name"] for p in s.sessions(s.build_plan())[0]["prescriptions"]]

    said = first_names(["stiff lower back after long desk days"])
    assert said == first_names(["lower back"])
    assert not any("Good Morning" in n for n in said), said
