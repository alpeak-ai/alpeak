"""Journey — "Every trait in my profile is something the coach can plan with" (DESIGN.md §5, §9).

A tester's You screen (2026-11-25) listed "Cable seated lateral raise frequency 2", "Lat
pulldown frequency 2", "Exercise variety 4", a "Training history" blob mixing a race with
a run, activity types as "Usual exercises", and two "preferred days" traits that disagreed
(Mon/Wed/Fri vs Tue/Thu/Sat). None of it reached the planner. The profile now describes
training in the terms a plan is built from: how often (sessions/week, consistency,
weekdays), how much (sets/session, weekly sets per movement pattern, patterns left
untrained), strength on key lifts, and the endurance base. Per-exercise detail stays raw
data the coach reads through a tool. One fact lives under one key, whoever wrote it.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.coach.profile_suggester import ProfileSuggester, ProfileSuggestionSet, SuggestedTrait
from app.models import (
    SINGLE_USER_ID,
    ProfileTrait,
    TraitSource,
    TraitStatus,
    canonical_trait,
    is_retired_trait_key,
)
from app.models.profile import TRAINING_DAY_KEYS, TRAIT_KEY_ALIASES

from .harness import Scenario
from .personas import NO_HISTORY, PERSONAS

# watch_no_sets logs no sets; the no-history personas have nothing to learn from.
LIFTERS = [n for n in PERSONAS if n != "watch_no_sets" and n not in NO_HISTORY]
DAY_KEYS = TRAINING_DAY_KEYS | {k for k, v in TRAIT_KEY_ALIASES.items() if v == "primary_training_days"}


def _weekday_names(dates: list[str]) -> set[str]:
    return {date.fromisoformat(d).strftime("%A") for d in dates}


def _seed_old_profile(s: Scenario) -> None:
    """What older builds left in a tester's profile: per-exercise counts, a variety count,
    muscle tallies, an LLM day trait under an invented key, a history blob and activity
    categories stored as usual lifts."""
    rows = [
        ("exercise_freq:cable_seated_lateral_raise", 2, TraitSource.inferred_activity),
        ("exercise_freq:lat_pulldown", 2, TraitSource.inferred_activity),
        ("exercise_diversity", 4, TraitSource.derived),
        ("top_muscle_groups", ["shoulders", "chest", "triceps"], TraitSource.derived),
        ("muscle_group_imbalance", 3.5, TraitSource.derived),
        ("lat_pulldown_frequency", 2, TraitSource.inferred_llm),
        ("preferred_workout_days", ["Monday", "Wednesday", "Friday"], TraitSource.inferred_llm),
        ("training_history", {"recent_race": "2026-05-24 Semi Marathon", "longest_run_minutes": 124},
         TraitSource.inferred_llm),
        ("usual_exercises", ["running", "strength training", "core"], TraitSource.inferred_llm),
    ]
    for key, value, source in rows:
        s.container.repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key=key, value=value, source=source,
            confidence=0.85, status=TraitStatus.active,
        ))


# ------------------------------------------------------------- what the profile holds
@pytest.mark.parametrize("name", list(PERSONAS))
def test_no_per_exercise_noise_in_the_profile(scenario, name):
    s: Scenario = scenario(name)
    s.connect_garmin()
    keys = set(s.traits())
    noise = sorted(k for k in keys if is_retired_trait_key(k))
    assert not noise, f"raw per-exercise / tally keys in the profile: {noise}"
    assert len(keys & DAY_KEYS) <= 1, sorted(keys & DAY_KEYS)
    assert all(canonical_trait(k, None) is None or canonical_trait(k, None)[0] == k for k in keys), keys


@pytest.mark.parametrize("name", LIFTERS)
def test_profile_holds_what_the_planner_plans_with(scenario, name):
    s: Scenario = scenario(name)
    s.connect_garmin()
    weekly = s.value("weekly_sets_by_pattern")
    assert isinstance(weekly, dict), weekly
    assert {"squat", "hinge", "push", "pull"} <= set(weekly), weekly
    assert isinstance(s.value("avg_sessions_per_week"), (int, float))
    consistency = s.value("training_consistency")
    assert isinstance(consistency, (int, float)) and 0 < consistency <= 1, consistency
    inputs = s.planning_inputs()
    assert inputs["weekly_sets_by_pattern"] == weekly
    assert inputs["training_days"], inputs


def test_steady_lifter_volume_reads_like_their_program(scenario):
    """A/B full body 3×/week: squat 5×5 + bench 5×5 + row 4×8 / deadlift 3×5 + OHP 4×6 +
    pull-ups 4×8, so per week ~7.5 squat, ~4.5 hinge, ~13.5 push and ~12 pull sets."""
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    weekly = s.value("weekly_sets_by_pattern")
    assert 6 <= weekly["squat"] <= 9, weekly
    assert 3 <= weekly["hinge"] <= 6, weekly
    assert 11 <= weekly["push"] <= 16, weekly
    assert 10 <= weekly["pull"] <= 14, weekly
    assert s.value("undertrained_patterns") == []
    assert s.value("training_consistency") >= 0.9


def test_missing_squat_and_hinge_are_flagged(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.connect_garmin()
    assert s.value("undertrained_patterns") == ["squat", "hinge"]
    assert s.planning_inputs()["undertrained_patterns"] == ["squat", "hinge"]
    weekly = s.value("weekly_sets_by_pattern")
    assert weekly["lunge"] > 0 and weekly["isolation"] > 0, weekly


def test_usual_lifts_are_lifts(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.connect_garmin()
    lifts = s.value("preferred_exercises")
    assert lifts and set(lifts) <= {
        "Dumbbell Bench Press", "Lat Pulldown", "Cable Seated Lateral Raise",
        "Reverse Lunge", "Seated Cable Row", "Dumbbell Shoulder Press",
    }, lifts


# ---------------------------------------------------------- one fact, one key
def test_old_noise_is_cleaned_up_on_the_next_sync(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.connect_garmin()
    _seed_old_profile(s)

    s.daily_pull()

    keys = set(s.traits())
    assert not {k for k in keys if is_retired_trait_key(k)}, sorted(keys)
    for old in ("preferred_workout_days", "training_history", "usual_exercises"):
        assert old not in keys, old
    # One training-days trait, and it is the measured one (Tue/Thu/Sat), not the LLM's.
    days = s.trait("primary_training_days")
    assert days["value"] == ["Tuesday", "Thursday", "Saturday"], days
    assert days["source"] == "inferred_activity", days
    # The blob keeps what it said about the race; the run number is the extractor's.
    assert s.value("race_history") == "2026-05-24 Semi Marathon"
    # Activity categories are the activity mix, not lifts.
    assert s.value("activity_mix") == ["running", "strength training", "core"]
    assert "running" not in (s.value("preferred_exercises") or [])


def test_llm_cannot_add_a_second_day_trait(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.connect_garmin()
    ProfileSuggester(s.container.gateway, s.container.repo).apply(
        SINGLE_USER_ID,
        ProfileSuggestionSet(suggestions=[
            SuggestedTrait(key="preferred_workout_days", value=["Monday", "Wednesday", "Friday"],
                           confidence=0.9, rationale="from the data"),
            SuggestedTrait(key="lat_pulldown_frequency", value=2, confidence=0.9),
            SuggestedTrait(key="exercise_diversity", value=4, confidence=0.9),
        ]),
    )
    keys = set(s.traits())
    assert keys & DAY_KEYS == {"primary_training_days"}, sorted(keys & DAY_KEYS)
    assert s.value("primary_training_days") == ["Tuesday", "Thursday", "Saturday"]
    assert not {"lat_pulldown_frequency", "exercise_diversity"} & keys


def test_athletes_declared_days_win_over_the_measurement(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.connect_garmin()
    r = s.client.post("/profile/traits", json={"key": "training_days", "value": ["Monday", "Thursday"]})
    assert r.status_code == 200, r.text
    s.daily_pull()
    keys = set(s.traits())
    assert keys & DAY_KEYS == {"primary_training_days"}, sorted(keys & DAY_KEYS)
    t = s.trait("primary_training_days")
    assert t["source"] == "declared" and t["value"] == ["Monday", "Thursday"], t


# ------------------------------------------------------------ the planner uses it
def test_plan_lands_on_the_days_they_train(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()
    for week in s.weeks(plan):
        days = _weekday_names([ses["date"] for ses in week["sessions"]])
        assert days == {"Tuesday", "Thursday", "Saturday"}, (week["index"], days)
    assert s.report(plan["id"])["issues"] == []


def test_plan_follows_declared_days(scenario):
    s: Scenario = scenario("home_dumbbell_beginner")
    s.connect_garmin()
    s.declare_intake()
    r = s.client.post("/profile/traits", json={"key": "training_days", "value": ["Wednesday", "Sunday"]})
    assert r.status_code == 200, r.text
    plan = s.build_plan()
    for week in s.weeks(plan):
        days = _weekday_names([ses["date"] for ses in week["sessions"]])
        assert days == {"Wednesday", "Sunday"}, (week["index"], days)


def test_days_that_break_recovery_fall_back_to_a_safe_spread(scenario):
    """Full body on back-to-back days would hammer the same muscles: the plan keeps the
    count but spreads the sessions, and still validates."""
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    r = s.client.post(
        "/profile/traits", json={"key": "training_days", "value": ["Monday", "Tuesday", "Wednesday"]},
    )
    assert r.status_code == 200, r.text
    plan = s.build_plan()
    for week in s.weeks(plan):
        assert len(week["sessions"]) == 3
    assert s.report(plan["id"])["issues"] == []


# ------------------------------------------------ raw detail stays one tool call away
def test_coach_reads_per_exercise_history_through_a_tool(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    out = s.coach_tool("get_training_history", {"exercise": "bench"})
    assert out["ok"], out
    assert [e["exercise"] for e in out["exercises"]] == ["Barbell Bench Press"]
    bench = out["exercises"][0]
    assert bench["pattern"] == "push"
    assert bench["sessions"] >= 15 and bench["sets"] >= 5 * 15, bench
    assert bench["best_set"]["reps"] == 5 and bench["e1rm_kg"] > bench["best_set"]["weight_kg"]
    everything = s.coach_tool("get_training_history", {"weeks": 4})
    assert {e["exercise"] for e in everything["exercises"]} >= {"Barbell Back Squat", "Barbell Deadlift"}
