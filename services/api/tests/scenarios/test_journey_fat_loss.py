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
    assert goal_why["text"].startswith("Built for weight loss"), goal_why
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


# ------------------------------------------------- a workout shaped for losing fat
# Thib (2026-11-30): "lose fat, 3 days, 30 min" opened with Barbell Back Squat, Romanian
# Deadlift and Barbell Bench Press done one at a time with 2-minute rests, then 5 minutes
# on the bike: the same workout "get fitter" gets, three lifts in 23 of the 30 minutes and
# no pulling exercise that day.


def _fat_loss_30(s: Scenario, experience: str = "beginner") -> list[dict]:
    from app.models.user import ExperienceLevel

    s.declare_intake(goals=["lose fat"], session_minutes=30,
                     experience_level=ExperienceLevel(experience))
    plan = s.build_plan()
    return s.sessions(plan)


def _lifts(s: Scenario, session: dict) -> list[dict]:
    return [p for p in session["prescriptions"]
            if s.exercise(p["exercise_id"]).category != "cardio"]


def test_fat_loss_pairs_every_lift_with_one_for_another_body_part(scenario):
    s: Scenario = scenario("new_to_training_fat_loss")
    for session in _fat_loss_30(s):
        lifts = _lifts(s, session)
        paired = [p for p in lifts if p["superset_group"]]
        assert len(paired) >= len(lifts) - 1, (session["date"], lifts)
        by_group: dict[str, list[dict]] = {}
        for p in paired:
            by_group.setdefault(p["superset_group"], []).append(p)
        for group in by_group.values():
            a, b = (s.exercise(p["exercise_id"]) for p in group)
            assert a.movement_pattern != b.movement_pattern, group
            assert group[0]["sets"] == group[1]["sets"], group
        assert any(w["rule"] == "time.paired_sets.v1" for w in session["why"]), session["why"]


def test_fat_loss_fills_its_30_minutes_with_lifting_and_cardio(scenario):
    from app.models.user import ExperienceLevel

    s: Scenario = scenario("new_to_training_fat_loss")
    s.declare_intake(goals=["lose fat"], session_minutes=30,
                     experience_level=ExperienceLevel.beginner)
    plan = s.build_plan()
    regular = [ses for w in s.weeks(plan) if not w["is_deload"] for ses in w["sessions"]]
    for session in regular:
        assert 25 <= session["estimated_minutes"] <= 30, session["estimated_minutes"]
        assert len(_lifts(s, session)) >= 3, session["prescriptions"]
        cardio = [p for p in session["prescriptions"]
                  if s.exercise(p["exercise_id"]).category == "cardio"]
        assert cardio and _cardio_seconds(cardio[0]) >= 9 * 60, cardio


def _cardio_seconds(p: dict) -> int:
    """The finisher's time: steady minutes, or hard efforts plus the easy moving between."""
    return p["sets"] * p["work_seconds"] + (p["sets"] - 1) * (p["rest_seconds"] or 0)


def _finisher(s: Scenario, session: dict) -> dict:
    [cardio] = [p for p in session["prescriptions"]
                if s.exercise(p["exercise_id"]).category == "cardio"]
    return cardio


# ------------------------------------------------- short hard efforts (intervals)
def test_every_other_fat_loss_workout_ends_with_short_hard_efforts(scenario):
    from app.models.effort import cue

    s: Scenario = scenario("new_to_training_fat_loss")
    s.declare_intake(goals=["lose fat"], session_minutes=30, days_per_week=3)
    plan = s.build_plan()
    for week in s.weeks(plan):
        kinds = []
        for session in week["sessions"]:
            f = _finisher(s, session)
            kinds.append("intervals" if f["sets"] > 1 else "steady")
            assert f["keep_moving"] == (f["sets"] > 1), "the app says easy, never rest"
            # Steady minutes are offered after the workout, not done as a set in it;
            # hard efforts stay part of the workout.
            assert f["steady_cardio"] == (f["sets"] == 1), f
            if f["sets"] > 1:
                # Same minutes as the steady finisher, as 30 s hard / 1 min easy, ending
                # on an effort; the athlete is told what hard means.
                assert f["work_seconds"] == 30 and f["rest_seconds"] == 60, f
                assert 9 * 60 <= _cardio_seconds(f) <= 10 * 60, f
                assert f["intensity_type"] == "rpe" and f["intensity_value"] == 8, f
                assert [w["rule"] for w in f["why"]] == ["cardio.intervals_fat_loss.v1"], f["why"]
                from app.models import Prescription
                line = cue(Prescription.model_validate(f))
                assert line.startswith(f"{f['sets']} times: hard for 30 s") and "easy for 1 min" in line
        if week["is_deload"]:
            assert set(kinds) == {"steady"}, "a lighter week stays easy"
        elif len(kinds) == 3:
            assert kinds == ["steady", "intervals", "steady"], kinds
    # The plan never promises easy cardio every workout (each interval day says why itself).
    cardio_why = next(w["text"] for w in plan["blocks"][0]["why"]
                      if w["rule"] == "cardio.weekly_minutes.v1")
    assert "minutes of cardio" in cardio_why and "easy cardio" not in cardio_why, cardio_why


def test_the_short_finisher_gets_fewer_rounds(scenario):
    from app.coach import planner

    assert planner.interval_rounds(10) == 7  # 7 x 30 s hard + 6 x 1 min easy = 9:30
    assert planner.interval_rounds(5) == 4   # 4 x 30 s + 3 x 1 min = 5:00


@pytest.mark.parametrize("goal", ["feel healthier, move better"])
def test_other_goals_keep_steady_cardio(scenario, goal):
    # Getting fitter gets short hard efforts too (cardio.hard_efforts.v1,
    # tests/test_hard_efforts.py).
    s: Scenario = scenario("new_to_training_fat_loss")
    s.declare_intake(goals=[goal], session_minutes=45, days_per_week=3)
    for session in s.sessions(s.build_plan()):
        cardio = [p for p in session["prescriptions"]
                  if s.exercise(p["exercise_id"]).category == "cardio"]
        assert all(p["sets"] == 1 for p in cardio), (goal, cardio)


@pytest.mark.parametrize("experience", ["beginner", "intermediate", "advanced"])
def test_every_fat_loss_workout_trains_legs_pushing_and_pulling(scenario, experience):
    s: Scenario = scenario("new_to_training_fat_loss")
    from app.models import MovementPattern as MP

    legs = {MP.squat, MP.hinge, MP.lunge}
    push = {MP.horizontal_push, MP.vertical_push}
    pull = {MP.horizontal_pull, MP.vertical_pull}
    for session in _fat_loss_30(s, experience):
        patterns = {s.exercise(p["exercise_id"]).movement_pattern for p in _lifts(s, session)}
        assert patterns & legs and patterns & push and patterns & pull, (
            session["date"], patterns)


def test_new_to_lifting_gets_lifts_that_set_up_quickly(scenario):
    s: Scenario = scenario("new_to_training_fat_loss")
    for session in _fat_loss_30(s):
        gear = [s.exercise(p["exercise_id"]).equipment for p in _lifts(s, session)]
        assert "barbell" not in gear, (session["date"], gear)


def test_an_experienced_lifter_on_a_cut_keeps_a_barbell_main_lift_on_its_own(scenario):
    s: Scenario = scenario("new_to_training_fat_loss")
    sessions = _fat_loss_30(s, "advanced")
    firsts = [ses["prescriptions"][0] for ses in sessions]
    barbell = [p for p in firsts if s.exercise(p["exercise_id"]).equipment == "barbell"]
    assert barbell, [p["display_name"] for p in firsts]
    for p in barbell:
        if s.exercise(p["exercise_id"]).movement_pattern.value in ("squat", "hinge"):
            assert p["superset_group"] is None, p


def test_fat_loss_and_get_fitter_are_no_longer_the_same_workout(scenario):
    def first(goal: str) -> list[str]:
        s: Scenario = scenario("new_to_training_fat_loss")
        s.declare_intake(goals=[goal], session_minutes=30)
        return [p["exercise_id"] for p in s.sessions(s.build_plan())[0]["prescriptions"]]

    assert first("lose fat") != first("get fitter")


# ------------------------------------------------- what does most of the work
@pytest.mark.parametrize("activity,start", [("inactive", 60), ("light", 100), ("active", 150),
                                            (None, 100)])
def test_a_fat_loss_plan_says_what_happens_outside_the_workouts(scenario, activity, start):
    from app.coach.orchestrator import plan_ready_message
    from app.models.body import ActivityLevel

    s: Scenario = scenario("new_to_training_fat_loss")
    s.declare_intake(activity_level=ActivityLevel(activity) if activity else None)
    plan = s.build_plan()
    why = next(w for w in plan["blocks"][0]["why"] if w["rule"] == "goal.fat_loss_outside.v1")
    assert why["facts"]["weekly_minutes"] == start
    assert "eating a little less" in why["text"]
    stored = s.container.repo.get_plan(plan["id"])
    msg = plan_ready_message(stored, can_sync=False)
    assert "eating a little less and moving more every day" in msg
    assert f"about {start} minutes a week" in msg


@pytest.mark.parametrize("goal", ["feel healthier and stay independent", "general fitness"])
@pytest.mark.parametrize("activity,start", [("inactive", 60), ("light", 100), (None, 100)])
def test_health_and_fitness_plans_set_a_walking_target_to_build_up_to(
        scenario, goal, activity, start):
    from app.coach.orchestrator import plan_ready_message
    from app.models.body import ActivityLevel

    s: Scenario = scenario("new_to_training_fat_loss")
    s.declare_intake(goals=[goal],
                     activity_level=ActivityLevel(activity) if activity else None)
    plan = s.build_plan()
    why = next(w for w in plan["blocks"][0]["why"] if w["rule"] == "cardio.weekly_minutes.v1")
    assert f"about {start} minutes of walking a week" in why["text"] and "150" in why["text"]
    msg = plan_ready_message(s.container.repo.get_plan(plan["id"]), can_sync=False)
    assert f"20 minutes, {start // 20} times a week" in msg and "until you reach 150" in msg
    assert "eating" not in msg and "fat" not in msg


def test_someone_already_active_keeps_moving_rather_than_building_up(scenario):
    from app.coach.orchestrator import plan_ready_message
    from app.models.body import ActivityLevel

    s: Scenario = scenario("new_to_training_fat_loss")
    s.declare_intake(goals=["general fitness"], activity_level=ActivityLevel.active)
    plan = s.build_plan()
    msg = plan_ready_message(s.container.repo.get_plan(plan["id"]), can_sync=False)
    assert "about 150 minutes a week" in msg and "What you already do counts" in msg
    assert "to start" not in msg


@pytest.mark.parametrize("own,seated", [(("Running twice a week",), False), ((), True)])
def test_walking_target_fits_who_they_are(own, seated):
    """A sport of their own counts from the start; someone who trains seated isn't told to walk."""
    from app.coach.planner import _Constraints, moving_why

    why = moving_why("general fitness",
                     _Constraints(activity="inactive", own_activity=own, seated=seated))
    assert why.facts.get("start_minutes") == (150 if own else None)
    assert "of walking a week" not in why.text


def test_other_goals_get_no_walking_target(scenario):
    from app.coach.orchestrator import plan_ready_message

    s: Scenario = scenario("new_to_training_muscle")
    plan = s.build_plan()
    assert not any(w["rule"] == "goal.fat_loss_outside.v1" for w in plan["blocks"][0]["why"])
    assert "eating a little less" not in plan_ready_message(
        s.container.repo.get_plan(plan["id"]), can_sync=False)
    assert not any(w["facts"].get("start_minutes") for w in plan["blocks"][0]["why"])


def test_upper_and_lower_days_pair_lifts_for_different_muscles(scenario):
    """Four days a week (upper / lower): most lifts share a body part, so they pair with a
    lift for other muscles (a squat with a hamstring curl, a fly with a lateral raise).
    A lift stays alone only when no other one left alone is done in the same spot
    (time.same_spot_pairs.v1: a calf raise machine and a plank aren't paired)."""
    from app.coach import planner

    s: Scenario = scenario("wedding_cut")
    s.declare_intake()
    catalog = s.container.catalog
    for session in s.weeks(s.build_plan())[1]["sessions"]:
        lifts = _lifts(s, session)
        alone = [p for p in lifts if not p["superset_group"]]
        exs = [catalog.get(p["exercise_id"]) for p in alone[1:]]
        pairable = [(a.name, b.name) for i, a in enumerate(exs) for b in exs[i + 1:]
                    if planner.same_spot(a, b)]
        assert not pairable, (session["focus"], [p["display_name"] for p in alone])
