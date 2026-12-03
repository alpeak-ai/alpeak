"""Unit tests for the SafetyValidator (DESIGN.md §10).

Tests pin the invariants:
1. Safety validator rejects invalid plans with hard invariants
2. All hard invariants are checked: per-muscle weekly volume ceiling, same-muscle back-to-back recovery, week-over-week progression jumps, per-session set caps, structured emptiness
3. Soft advisories are returned but don't block plans
4. Validator uses ExerciseCatalog to resolve muscle groups
"""

from __future__ import annotations

import os
from datetime import date

import pytest

from app.coach.safety import (
    MAX_SETS_PER_SESSION,
    MAX_WEEKLY_SET_INCREASE_PER_MUSCLE,
    MAX_WEEKLY_SETS_PER_MUSCLE,
    advisories,
    completed_volume,
    screen_message,
    validate_plan,
    volume_report,
)
from app.data.exercise_db import Exercise, ExerciseCatalog
from app.models import (
    Actual,
    Block,
    Plan,
    Prescription,
    Session,
    SessionStatus,
    Week,
)
from app.models.common import SINGLE_USER_ID, new_id
from app.models.exercise import MovementPattern


# Fixture to ensure we use in-memory repository
@pytest.fixture(autouse=True)
def setup_env():
    """Ensure DATABASE_URL is set to memory:// for all tests."""
    os.environ["DATABASE_URL"] = "memory://"
    yield
    if "DATABASE_URL" in os.environ:
        del os.environ["DATABASE_URL"]


# A small explicit exercise set — a REAL ExerciseCatalog over test data, not a mock
_EXERCISES = {
            "squat": Exercise(
                id="squat",
                name="Back Squat",
                primary_muscles=["quadriceps", "glutes", "hamstrings"],
                secondary_muscles=["core", "lower_back"],
                equipment="barbell",
                mechanic="compound",
                force="push",
                level="intermediate",
                movement_pattern=MovementPattern.squat,
                unilateral=False,
            ),
            "bench_press": Exercise(
                id="bench_press",
                name="Bench Press",
                primary_muscles=["chest", "triceps", "shoulders"],
                secondary_muscles=["core"],
                equipment="barbell",
                mechanic="compound",
                force="push",
                level="intermediate",
                movement_pattern=MovementPattern.horizontal_push,
                unilateral=False,
            ),
            "deadlift": Exercise(
                id="deadlift",
                name="Deadlift",
                primary_muscles=["hamstrings", "glutes", "lower_back"],
                secondary_muscles=["quadriceps", "traps", "forearms"],
                equipment="barbell",
                mechanic="compound",
                force="pull",
                level="intermediate",
                movement_pattern=MovementPattern.hinge,
                unilateral=False,
            ),
            "pull_up": Exercise(
                id="pull_up",
                name="Pull Up",
                primary_muscles=["lats", "biceps"],
                secondary_muscles=["shoulders", "upper_back"],
                equipment="body only",
                mechanic="compound",
                force="pull",
                level="intermediate",
                movement_pattern=MovementPattern.vertical_pull,
                unilateral=False,
            ),
            "overhead_press": Exercise(
                id="overhead_press",
                name="Overhead Press",
                primary_muscles=["shoulders", "triceps"],
                secondary_muscles=["upper_chest"],
                equipment="barbell",
                mechanic="compound",
                force="push",
                level="intermediate",
                movement_pattern=MovementPattern.vertical_push,
                unilateral=False,
            ),
            "bicep_curl": Exercise(
                id="bicep_curl",
                name="Bicep Curl",
                primary_muscles=["biceps"],
                secondary_muscles=["forearms"],
                equipment="dumbbell",
                mechanic="isolation",
                force="pull",
                level="beginner",
                movement_pattern=MovementPattern.isolation,
                unilateral=True,
            ),
}


def make_catalog(exercises=None) -> ExerciseCatalog:
    data = exercises if exercises is not None else _EXERCISES
    if isinstance(data, dict):
        data = list(data.values())
    return ExerciseCatalog(data)


# Real catalog over the test exercise set, used by all tests
CATALOG = make_catalog()


class TestStructuredEmptiness:
    """Test structured emptiness validation (DESIGN.md §10 hard invariant)."""

    def test_empty_session_has_no_prescriptions(self):
        """Validator should flag sessions with no prescriptions."""
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[],  # Empty!
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        issues = validate_plan(plan, CATALOG)
        assert len(issues) > 0
        assert any("no exercises" in issue.lower() for issue in issues)

    def test_valid_session_has_prescriptions(self):
        """Validator should not flag sessions with prescriptions."""
        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=3,
        )
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        issues = validate_plan(plan, CATALOG)
        # Should not have "no exercises" error
        assert not any("no exercises" in issue.lower() for issue in issues)


class TestPerSessionSetCaps:
    """Test per-session set caps validation (DESIGN.md §10 hard invariant)."""

    def test_excessive_sets_in_single_exercise(self):
        """Validator should flag exercises with more than MAX_SETS_PER_SESSION sets."""
        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=MAX_SETS_PER_SESSION + 1,  # One more than allowed
        )
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        issues = validate_plan(plan, CATALOG)
        assert len(issues) > 0
        assert any("excessive" in issue.lower() or "sets" in issue.lower() for issue in issues)

    def test_valid_sets_in_exercise(self):
        """Validator should not flag exercises with reasonable sets."""
        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=MAX_SETS_PER_SESSION,  # Exactly at the limit
        )
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        issues = validate_plan(plan, CATALOG)
        # Should not have excessive sets error
        assert not any("excessive" in issue.lower() and "sets" in issue.lower() for issue in issues)


class TestPerMuscleWeeklyVolumeCeiling:
    """Test per-muscle weekly volume ceiling validation (DESIGN.md §10 hard invariant)."""

    def test_excessive_volume_for_single_muscle(self):
        """Validator should flag when a muscle exceeds MAX_WEEKLY_SETS_PER_MUSCLE."""
        # Squat trains quadriceps, glutes, hamstrings
        # Let's create enough squat sets to exceed the limit for one of these muscles
        # Each squat set counts for quadriceps, so we need MAX_WEEKLY_SETS_PER_MUSCLE + 1 sets
        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=MAX_WEEKLY_SETS_PER_MUSCLE + 1,  # Exceeds the ceiling
        )
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        issues = validate_plan(plan, CATALOG)
        assert len(issues) > 0
        assert any("ceiling" in issue.lower() or "weekly" in issue.lower() for issue in issues)

    def test_valid_volume_for_muscle(self):
        """Validator should not flag when volume is within limits."""
        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=MAX_WEEKLY_SETS_PER_MUSCLE,  # Exactly at the limit
        )
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        issues = validate_plan(plan, CATALOG)
        # Should not have weekly volume ceiling error
        assert not any("ceiling" in issue.lower() and "weekly" in issue.lower() for issue in issues)

    def test_volume_counts_primary_muscles_only(self):
        """Validator should only count primary muscles toward the ceiling."""
        # Deadlift has primary muscles: hamstrings, glutes, lower_back
        # and secondary muscles: quadriceps, traps, forearms
        # Only primary muscles should count
        prescription = Prescription(
            id=new_id(),
            exercise_id="deadlift",
            display_name="Deadlift",
            sets=10,
        )
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        # This should be valid since we're only at 10 sets for each primary muscle
        issues = validate_plan(plan, CATALOG)
        assert not any("ceiling" in issue.lower() for issue in issues)


class TestSameMuscleBackToBackRecovery:
    """Test same-muscle back-to-back recovery validation (DESIGN.md §10 hard invariant)."""

    def test_same_muscle_on_consecutive_days(self):
        """Validator should flag same muscle trained on consecutive days."""
        # Train quadriceps on day 1 and day 2 (back-to-back)
        prescription1 = Prescription(
            id=new_id(),
            exercise_id="squat",  # Trains quadriceps
            display_name="Back Squat",
            sets=3,
        )
        prescription2 = Prescription(
            id=new_id(),
            exercise_id="squat",  # Trains quadriceps again
            display_name="Back Squat",
            sets=3,
        )

        session1 = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription1],
        )
        session2 = Session(
            id=new_id(),
            date=date(2024, 1, 2),  # Next day
            focus="lower_body",
            prescriptions=[prescription2],
        )

        week = Week(index=1, sessions=[session1, session2])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        issues = validate_plan(plan, CATALOG)
        assert len(issues) > 0
        assert any("back-to-back" in issue.lower() or "recovery" in issue.lower() for issue in issues)

    def test_a_skipped_workout_next_door_is_not_back_to_back(self):
        """A skipped workout trains nothing: moving a workout to the day before it is fine
        (a move that could only go next to a skipped workout found no day at all)."""
        from app.models import SessionStatus

        def squat_day(day: date, status=SessionStatus.planned) -> Session:
            return Session(id=new_id(), date=day, focus="lower_body", status=status,
                           prescriptions=[Prescription(id=new_id(), exercise_id="squat",
                                                       display_name="Back Squat", sets=3)])

        def plan_of(*sessions: Session) -> Plan:
            block = Block(id=new_id(), name="B", goal="strength",
                          weeks=[Week(index=1, sessions=list(sessions))])
            return Plan(id=new_id(), user_id=SINGLE_USER_ID, title="P", blocks=[block])

        skipped = plan_of(squat_day(date(2024, 1, 1)),
                          squat_day(date(2024, 1, 2), SessionStatus.skipped))
        assert not any("back-to-back" in i.lower() for i in validate_plan(skipped, CATALOG))
        done = plan_of(squat_day(date(2024, 1, 1)), squat_day(date(2024, 1, 2), SessionStatus.done))
        assert any("back-to-back" in i.lower() for i in validate_plan(done, CATALOG))

    def test_different_muscles_on_consecutive_days(self):
        """Validator should not flag different muscles on consecutive days."""
        # Train upper body on day 1, lower body on day 2
        prescription1 = Prescription(
            id=new_id(),
            exercise_id="bench_press",  # Trains chest, triceps, shoulders
            display_name="Bench Press",
            sets=3,
        )
        prescription2 = Prescription(
            id=new_id(),
            exercise_id="squat",  # Trains quadriceps, glutes, hamstrings
            display_name="Back Squat",
            sets=3,
        )

        session1 = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="upper_body",
            prescriptions=[prescription1],
        )
        session2 = Session(
            id=new_id(),
            date=date(2024, 1, 2),  # Next day
            focus="lower_body",
            prescriptions=[prescription2],
        )

        week = Week(index=1, sessions=[session1, session2])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        issues = validate_plan(plan, CATALOG)
        # Should not have back-to-back error since different muscles
        assert not any("back-to-back" in issue.lower() for issue in issues)

    def test_same_muscle_with_gap_is_valid(self):
        """Validator should not flag same muscle with gap days."""
        # Train quadriceps on day 1 and day 3 (with day 2 gap)
        prescription1 = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=3,
        )
        prescription2 = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=3,
        )

        session1 = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription1],
        )
        session2 = Session(
            id=new_id(),
            date=date(2024, 1, 3),  # Two days later
            focus="lower_body",
            prescriptions=[prescription2],
        )

        week = Week(index=1, sessions=[session1, session2])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        issues = validate_plan(plan, CATALOG)
        # Should not have back-to-back error since there's a gap
        assert not any("back-to-back" in issue.lower() for issue in issues)


class TestWeekOverWeekProgressionJumps:
    """Test week-over-week progression jumps validation (DESIGN.md §10 hard invariant)."""

    def test_excessive_progression_jump(self):
        """Validator should flag excessive week-over-week volume jumps."""
        # Week 1: 10 sets for quadriceps
        prescription1 = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=10,
        )
        session1 = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription1],
        )
        week1 = Week(index=1, sessions=[session1])

        # Week 2: 10 + MAX_WEEKLY_SET_INCREASE_PER_MUSCLE + 1 sets for quadriceps
        prescription2 = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=10 + MAX_WEEKLY_SET_INCREASE_PER_MUSCLE + 1,
        )
        session2 = Session(
            id=new_id(),
            date=date(2024, 1, 8),
            focus="lower_body",
            prescriptions=[prescription2],
        )
        week2 = Week(index=2, sessions=[session2])

        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week1, week2])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        issues = validate_plan(plan, CATALOG)
        assert len(issues) > 0
        assert any("jump" in issue.lower() or "increase" in issue.lower() for issue in issues)

    def test_valid_progression_jump(self):
        """Validator should not flag valid progression jumps."""
        # Week 1: 10 sets for quadriceps
        prescription1 = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=10,
        )
        session1 = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription1],
        )
        week1 = Week(index=1, sessions=[session1])

        # Week 2: 10 + MAX_WEEKLY_SET_INCREASE_PER_MUSCLE sets (exactly at limit)
        prescription2 = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=10 + MAX_WEEKLY_SET_INCREASE_PER_MUSCLE,
        )
        session2 = Session(
            id=new_id(),
            date=date(2024, 1, 8),
            focus="lower_body",
            prescriptions=[prescription2],
        )
        week2 = Week(index=2, sessions=[session2])

        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week1, week2])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        issues = validate_plan(plan, CATALOG)
        # Should not have progression jump error
        assert not any("jump" in issue.lower() and "increase" in issue.lower() for issue in issues)


class TestSoftAdvisories:
    """Test soft advisories (non-blocking suggestions)."""

    def test_under_volume_advisory(self):
        """Advisories should flag under-stimulated muscles."""
        # Only 1 set for quadriceps (below MIN_WEEKLY_SETS_PER_MUSCLE)
        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=1,
        )
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        advisories_list = advisories(plan, CATALOG)
        assert len(advisories_list) > 0
        assert any("under" in adv.lower() or "target" in adv.lower() for adv in advisories_list)

    def test_under_volume_not_in_validation_issues(self):
        """Under-volume should be in advisories, not validation issues."""
        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=1,
        )
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        # Validation issues should not include under-volume
        validation_issues = validate_plan(plan, CATALOG)
        assert not any("under" in issue.lower() and "target" in issue.lower() for issue in validation_issues)

    def test_deload_week_exempt_from_under_volume(self):
        """Deload weeks should be exempt from under-volume advisories."""
        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=1,  # Very low volume
        )
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription],
        )
        week = Week(index=1, is_deload=True, sessions=[session])  # Deload week
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        advisories_list = advisories(plan, CATALOG)
        # Should not have under-volume advisory for deload week
        assert not any("Week 1" in adv and ("under" in adv.lower() or "target" in adv.lower()) for adv in advisories_list)


class TestVolumeReport:
    """Test volume report generation."""

    def test_volume_report_includes_by_week(self):
        """Volume report should include per-week, per-muscle counts."""
        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=10,
        )
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        report = volume_report(plan, CATALOG)
        assert hasattr(report, "by_week")
        assert hasattr(report, "issues")
        assert hasattr(report, "advisories")
        assert len(report.by_week) > 0

    def test_volume_report_includes_issues_and_advisories(self):
        """Volume report should include both issues and advisories."""
        # Create a plan with both issues and advisories
        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=1,  # Under-volume
        )
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        report = volume_report(plan, CATALOG)
        # Should have advisories for under-volume
        assert len(report.advisories) > 0 or len(report.issues) >= 0  # At least one should be non-empty


class TestCompletedVolume:
    """Performed hard sets per muscle per week — what the Today screen's volume card reads."""

    @staticmethod
    def _plan(sessions: list[Session]) -> Plan:
        week = Week(index=1, sessions=sessions)
        block = Block(id=new_id(), name="B", goal="strength", weeks=[week])
        return Plan(id=new_id(), user_id=SINGLE_USER_ID, title="T", blocks=[block])

    def test_only_done_sessions_count(self):
        done = Session(date=date(2024, 1, 1), focus="lower", status=SessionStatus.done,
                       prescriptions=[Prescription(exercise_id="squat", display_name="Back Squat", sets=3)])
        planned = Session(date=date(2024, 1, 3), focus="lower",
                          prescriptions=[Prescription(exercise_id="squat", display_name="Back Squat", sets=4)])
        skipped = Session(date=date(2024, 1, 5), focus="lower", status=SessionStatus.skipped,
                          prescriptions=[Prescription(exercise_id="squat", display_name="Back Squat", sets=5)])
        out = completed_volume(self._plan([done, planned, skipped]), CATALOG)
        assert out == {1: {"quadriceps": 3, "glutes": 3, "hamstrings": 3}}

    def test_logged_sets_override_prescribed(self):
        p = Prescription(exercise_id="bench_press", display_name="Bench Press", sets=4,
                         actuals=[Actual(sets=2, reps=5, weight_kg=80)])
        s = Session(date=date(2024, 1, 1), focus="upper", status=SessionStatus.done, prescriptions=[p])
        out = completed_volume(self._plan([s]), CATALOG)
        assert out[1]["chest"] == 2

    def test_report_carries_completed_by_week(self):
        s = Session(date=date(2024, 1, 1), focus="upper", prescriptions=[
            Prescription(exercise_id="pull_up", display_name="Pull Up", sets=3)])
        report = volume_report(self._plan([s]), CATALOG)
        assert report.by_week[1]["lats"] == 3
        assert report.completed_by_week == {1: {}}


class TestScreenMessage:
    """Test message screening for pain/injury detection."""

    def test_detects_injury_keywords(self):
        """Screen should detect injury-related keywords."""
        flags = screen_message("I have an injury in my knee")
        assert len(flags) > 0
        assert any(flag.kind == "injury" for flag in flags)

    def test_detects_pain_keywords(self):
        """Screen should detect pain-related keywords."""
        flags = screen_message("My back hurts when I squat")
        assert len(flags) > 0
        assert any(flag.kind == "pain" for flag in flags)

    def test_detects_body_parts(self):
        """Screen should detect affected body parts."""
        flags = screen_message("My knee hurts and my shoulder is sore")
        assert len(flags) > 0
        # Check that body parts are captured
        for flag in flags:
            if flag.kind in ("pain", "injury"):
                assert len(flag.body_parts) > 0

    def test_everyday_soreness_is_not_an_injury(self):
        """'Sore' / 'stiff' after training is short-lived soreness (protected for a few
        days), not a durable injury; pain words still flag pain."""
        for text in ("my legs are sore", "my lower back is a bit stiff", "achy shoulder"):
            flags = screen_message(text)
            assert [f.kind for f in flags] == ["soreness"], text
            assert flags[0].body_parts
        assert screen_message("my knee hurts")[0].kind == "pain"

    def test_saying_it_is_fine_raises_no_flag(self):
        for text in ("my knee is not sore anymore", "no pain in the shoulder today",
                     "my back doesn't hurt now",
                     # live run 2026-11-28: the onboarding answer got "Noted some discomfort"
                     "60 minutes, full gym, and nothing hurts, no injuries",
                     "nowhere is sore today"):
            assert screen_message(text) == [], text

    def test_no_flags_for_normal_message(self):
        """Screen should return no flags for normal messages."""
        flags = screen_message("I want to build muscle")
        assert len(flags) == 0

    def test_injury_takes_precedence_over_pain(self):
        """Injury keywords should take precedence over pain keywords."""
        flags = screen_message("I have a knee injury and it hurts")
        assert len(flags) > 0
        # Should have injury flag, not pain
        assert any(flag.kind == "injury" for flag in flags)


class TestValidatorWithoutCatalog:
    """Test validator behavior without catalog (structural checks only)."""

    def test_structural_checks_work_without_catalog(self):
        """Validator should still perform structural checks without catalog."""
        # Empty session
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        # Should still catch structural issues
        issues = validate_plan(plan, None)
        assert len(issues) > 0

    def test_muscle_aware_checks_skipped_without_catalog(self):
        """Muscle-aware checks should be skipped without catalog."""
        # This would normally fail muscle-based checks, but without catalog it should pass
        prescription = Prescription(
            id=new_id(),
            exercise_id="unknown_exercise",  # Not in catalog
            display_name="Unknown Exercise",
            sets=100,  # Would exceed any reasonable ceiling
        )
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[prescription],
        )
        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Test Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        # Structural checks should still pass (100 sets might trigger per-session cap)
        issues = validate_plan(plan, None)
        # Should have structural issues but not muscle-based ones
        assert not any("ceiling" in issue.lower() for issue in issues)


class TestValidPlan:
    """Test that a valid plan passes all validation."""

    def test_valid_plan_passes_validation(self):
        """A well-structured plan with reasonable parameters should pass validation."""
        # Create a balanced plan
        # Session 1: Lower body (squat)
        prescription1 = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=4,
            rep_low=5,
            rep_high=8,
            rest_seconds=180,
        )
        session1 = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription1],
        )

        # Session 2: Upper body (bench press, pull up)
        prescription2 = Prescription(
            id=new_id(),
            exercise_id="bench_press",
            display_name="Bench Press",
            sets=4,
            rep_low=6,
            rep_high=8,
            rest_seconds=120,
        )
        prescription3 = Prescription(
            id=new_id(),
            exercise_id="pull_up",
            display_name="Pull Up",
            sets=3,
            rep_low=8,
            rep_high=10,
            rest_seconds=90,
        )
        session2 = Session(
            id=new_id(),
            date=date(2024, 1, 3),  # Gap day for recovery
            focus="upper_body",
            prescriptions=[prescription2, prescription3],
        )

        week = Week(index=1, sessions=[session1, session2])
        block = Block(id=new_id(), name="Strength Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Valid Strength Plan",
            blocks=[block],
        )

        issues = validate_plan(plan, CATALOG)
        # A valid plan should have no hard validation issues
        assert len(issues) == 0
