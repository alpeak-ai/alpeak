"""Unit tests for the Planner (DESIGN.md §10).

Tests pin the invariants:
1. Planner produces valid plans (passes safety validation)
2. Planner uses ExerciseCatalog for exercise selection
3. Planner implements periodization logic (blocks, weeks, deloads)
4. Planner assigns sets/reps/intensity correctly
5. Planner respects equipment constraints
6. Planner handles edge cases (empty catalog, no equipment, etc.)
"""

from __future__ import annotations

import os
from datetime import date

import pytest

from app.coach import safety
from app.coach.planner import PlanParams, _build_session, _prescribe, generate_plan
from app.data.exercise_db import Exercise, ExerciseCatalog
from app.models import (
    IntensityType,
    MovementPattern,
    Plan,
    Prescription,
    Session,
    UserModel,
)
from app.models.common import SINGLE_USER_ID
from app.models.user import ExperienceLevel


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
                category="strength",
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
                category="strength",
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
                category="strength",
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
                category="strength",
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
                category="strength",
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
                category="strength",
                movement_pattern=MovementPattern.isolation,
                unilateral=True,
            ),
            "tricep_extension": Exercise(
                id="tricep_extension",
                name="Tricep Extension",
                primary_muscles=["triceps"],
                secondary_muscles=[],
                equipment="cable",
                mechanic="isolation",
                force="push",
                level="beginner",
                category="strength",
                movement_pattern=MovementPattern.isolation,
                unilateral=False,
            ),
            "plank": Exercise(
                id="plank",
                name="Plank",
                primary_muscles=["core"],
                secondary_muscles=[],
                equipment="body only",
                mechanic="isolation",
                force="static",
                level="beginner",
                category="strength",
                movement_pattern=MovementPattern.core,
                unilateral=False,
            ),
}


def make_catalog(exercises=None) -> ExerciseCatalog:
    data = exercises if exercises is not None else _EXERCISES
    if isinstance(data, dict):
        data = list(data.values())
    return ExerciseCatalog(data)


# Real catalog over the test exercise set, used by all tests
CATALOG = make_catalog()


class TestGeneratePlan:
    """Test the generate_plan function."""

    def test_generate_plan_creates_valid_plan(self):
        """generate_plan should create a Plan that passes validation."""
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=["barbell", "dumbbell"],
            experience_level=ExperienceLevel.intermediate,
        )

        plan = generate_plan(user, CATALOG, weeks=4)

        # Verify it's a valid Plan
        assert isinstance(plan, Plan)
        assert plan.user_id == user.user_id
        assert plan.title is not None
        assert len(plan.blocks) > 0

        # Verify it passes validation
        issues = safety.validate_plan(plan, CATALOG)
        assert len(issues) == 0

    def test_generate_plan_creates_correct_number_of_weeks(self):
        """generate_plan should create the specified number of weeks."""
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=["barbell"],
        )

        plan = generate_plan(user, CATALOG, weeks=4)

        total_weeks = sum(len(block.weeks) for block in plan.blocks)
        assert total_weeks == 4

    def test_generate_plan_creates_correct_number_of_sessions(self):
        """generate_plan should create the correct number of sessions per week."""
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=["barbell"],
        )

        plan = generate_plan(user, CATALOG, weeks=2)

        for block in plan.blocks:
            for week in block.weeks:
                # Should have 3 sessions per week (days_per_week=3)
                assert len(week.sessions) == 3

    def test_generate_plan_includes_deload_week(self):
        """generate_plan should include a deload week for blocks >= 4 weeks."""
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=["barbell"],
        )

        plan = generate_plan(user, CATALOG, weeks=4)

        # Check if any week is marked as deload
        has_deload = any(
            week.is_deload for block in plan.blocks for week in block.weeks
        )
        assert has_deload

    def test_generate_plan_no_deload_for_short_block(self):
        """generate_plan should not include deload for blocks < 4 weeks."""
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=["barbell"],
        )

        plan = generate_plan(user, CATALOG, weeks=3)

        # Check that no week is marked as deload
        has_deload = any(
            week.is_deload for block in plan.blocks for week in block.weeks
        )
        assert not has_deload

    def test_generate_plan_uses_user_goals(self):
        """generate_plan should incorporate user goals into the plan title."""
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["hypertrophy"],
            days_per_week=3,
            equipment=["barbell"],
        )

        plan = generate_plan(user, CATALOG, weeks=4)

        assert "hypertrophy" in plan.title.lower() or "Hypertrophy" in plan.title

    def test_generate_plan_respects_equipment(self):
        """generate_plan should only use exercises with available equipment."""
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=["body only"],  # Only bodyweight exercises
            # Pull-ups are rung 4 of the vertical-pull ladder: an intermediate's entry rung,
            # above a beginner's (this small catalog has no easier vertical pull).
            experience_level="intermediate",
        )

        plan = generate_plan(user, CATALOG, weeks=2)

        # All prescriptions should use bodyweight or body only equipment
        for session in plan.all_sessions():
            for prescription in session.prescriptions:
                exercise = CATALOG.get(prescription.exercise_id)
                assert exercise is not None
                assert exercise.equipment in ["body only", None]

    def test_generate_plan_handles_empty_equipment(self):
        """generate_plan should handle users with no equipment specified."""
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=[],  # No equipment
        )

        plan = generate_plan(user, CATALOG, weeks=2)

        # Should still create a valid plan
        assert isinstance(plan, Plan)
        assert len(plan.blocks) > 0


class TestGeneratePlanDefaults:
    """generate_plan uses the fixed science-based default parameters."""

    def test_generate_plan_uses_supersets_by_default(self):
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=["barbell"],
        )

        plan = generate_plan(user, CATALOG, weeks=2)

        has_supersets = any(
            p.superset_group is not None
            for session in plan.all_sessions()
            for p in session.prescriptions
        )
        assert has_supersets

    def test_generate_plan_produces_valid_plan(self):
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=["machine", "barbell"],
        )

        plan = generate_plan(user, CATALOG, weeks=2)

        assert isinstance(plan, Plan)
        issues = safety.validate_plan(plan, CATALOG)
        assert len(issues) == 0


class TestBuildSession:
    """Test the _build_session function."""

    def test_build_session_creates_valid_session(self):
        """_build_session should create a Session with prescriptions."""

        params = PlanParams(
            sets=3,
            rep_low=8,
            rep_high=10,
            rir=2.0,
            tempo="2-1-2",
            exercises_per_session=3,
            include_power=False,
        )

        session = _build_session(
            session_date=date(2024, 1, 1),
            slot=0,
            catalog=CATALOG,
            equipment=["barbell"],
            params=params,
            is_deload=False,
        )

        assert isinstance(session, Session)
        assert session.date == date(2024, 1, 1)
        assert len(session.prescriptions) > 0

    def test_build_session_with_deload(self):
        """_build_session should reduce sets during deload."""

        params = PlanParams(
            sets=4,
            rep_low=5,
            rep_high=8,
            rir=2.0,
            tempo="3-1-1",
            exercises_per_session=3,
            include_power=False,
        )

        session = _build_session(
            session_date=date(2024, 1, 1),
            slot=0,
            catalog=CATALOG,
            equipment=["barbell"],
            params=params,
            is_deload=True,
        )

        # During deload, sets should be reduced
        for prescription in session.prescriptions:
            assert prescription.sets < params.sets or prescription.sets == max(2, params.sets - 1)

    def test_build_session_with_supersets(self):
        """_build_session should superset the trailing accessories."""

        params = PlanParams(
            sets=3,
            rep_low=8,
            rep_high=10,
            rir=2.0,
            tempo="2-1-2",
            exercises_per_session=4,  # Need enough exercises for supersets
            include_power=False,
        )

        session = _build_session(
            session_date=date(2024, 1, 1),
            slot=0,
            catalog=CATALOG,
            equipment=["barbell"],
            params=params,
            is_deload=False,
        )

        # Should have at least some prescriptions with superset_group
        has_supersets = any(p.superset_group is not None for p in session.prescriptions)
        assert has_supersets


class TestPrescribe:
    """Test the _prescribe function."""

    def test_prescribe_creates_valid_prescription(self):
        """_prescribe should create a valid Prescription."""

        exercise = CATALOG.get("squat")
        params = PlanParams(
            sets=4,
            rep_low=5,
            rep_high=8,
            rir=2.0,
            tempo="3-1-1",
            exercises_per_session=3,
            include_power=False,
        )

        prescription = _prescribe(exercise, params, is_deload=False, power=False)

        assert isinstance(prescription, Prescription)
        assert prescription.exercise_id == exercise.id
        assert prescription.display_name == exercise.name
        assert prescription.sets == params.sets

    def test_prescribe_with_isolation_exercise(self):
        """_prescribe should adjust reps for isolation exercises."""

        exercise = CATALOG.get("bicep_curl")  # Isolation exercise
        params = PlanParams(
            sets=3,
            rep_low=8,
            rep_high=10,
            rir=2.0,
            tempo="2-1-2",
            exercises_per_session=3,
            include_power=False,
        )

        prescription = _prescribe(exercise, params, is_deload=False, power=False)

        # Isolation exercises should have higher reps
        if prescription.rep_low is not None:
            assert prescription.rep_low >= params.rep_low + 2

    def test_prescribe_with_bodyweight_exercise(self):
        """_prescribe should use bodyweight intensity for bodyweight exercises."""

        exercise = CATALOG.get("pull_up")  # Bodyweight exercise
        params = PlanParams(
            sets=3,
            rep_low=8,
            rep_high=10,
            rir=2.0,
            tempo="2-1-2",
            exercises_per_session=3,
            include_power=False,
        )

        prescription = _prescribe(exercise, params, is_deload=False, power=False)

        assert prescription.intensity_type == IntensityType.bodyweight

    def test_prescribe_with_power_exercise(self):
        """_prescribe should add power notes for power exercises."""

        exercise = CATALOG.get("squat")
        params = PlanParams(
            sets=3,
            rep_low=5,
            rep_high=8,
            rir=2.0,
            tempo="explosive",
            exercises_per_session=3,
            include_power=True,
        )

        prescription = _prescribe(exercise, params, is_deload=False, power=True)

        # Should have power-related notes
        assert prescription.notes is not None
        assert "power" in prescription.notes.lower() or "explosive" in prescription.notes.lower()


class TestPlannerEdgeCases:
    """Test edge cases for the planner."""

    def test_generate_plan_with_no_exercises_in_catalog(self):
        """generate_plan should handle empty catalog gracefully."""
        empty_catalog = make_catalog({})
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=["barbell"],
        )

        # This might fail or create an empty plan, but shouldn't crash
        try:
            plan = generate_plan(user, empty_catalog, weeks=2)
            # If it succeeds, it should be a valid Plan object
            assert isinstance(plan, Plan)
        except ValueError as e:
            # It's acceptable to raise an error if no exercises are available
            assert "validation" in str(e).lower() or "exercise" in str(e).lower()

    def test_generate_plan_with_start_date(self):
        """generate_plan should respect custom start date."""
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=["barbell"],
        )

        start_date = date(2024, 2, 1)
        plan = generate_plan(user, CATALOG, weeks=2, start=start_date)

        # Check that sessions start on or after the start date
        for session in plan.all_sessions():
            assert session.date >= start_date

    def test_generate_plan_with_returning_experience(self):
        """generate_plan should create ramp-up block for returning users."""
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=["barbell"],
            experience_level=ExperienceLevel.returning,
        )

        plan = generate_plan(user, CATALOG, weeks=4)

        # Should have a ramp-up block
        assert any("ramp" in block.name.lower() for block in plan.blocks)


class TestPlannerDeterminism:
    """Test that planner produces deterministic results."""

    def test_generate_plan_is_deterministic(self):
        """generate_plan should produce the same plan given the same inputs."""
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["strength"],
            days_per_week=3,
            equipment=["barbell"],
            experience_level=ExperienceLevel.intermediate,
        )

        # Generate the same plan twice
        plan1 = generate_plan(user, CATALOG, weeks=2, start=date(2024, 1, 1))
        plan2 = generate_plan(user, CATALOG, weeks=2, start=date(2024, 1, 1))

        # The structure should be the same (though IDs may differ)
        assert len(plan1.blocks) == len(plan2.blocks)
        assert len(plan1.all_sessions()) == len(plan2.all_sessions())

        # Total number of prescriptions should be the same
        total_prescriptions1 = sum(
            len(session.prescriptions) for session in plan1.all_sessions()
        )
        total_prescriptions2 = sum(
            len(session.prescriptions) for session in plan2.all_sessions()
        )
        assert total_prescriptions1 == total_prescriptions2


# ------------------------------------------------- every frequency × equipment is buildable
_EQUIPMENT_SETS = {
    "full_gym": ["barbell", "dumbbell", "machine", "cable"],
    "dumbbell_only": ["dumbbell"],
    "barbell_only": ["barbell"],
    "bodyweight": [],
}


@pytest.mark.parametrize("days", [1, 2, 3, 4, 5, 6])
@pytest.mark.parametrize("equipment", list(_EQUIPMENT_SETS))
def test_every_frequency_and_equipment_builds_a_valid_plan(days, equipment):
    from app.data.exercise_db import get_catalog

    catalog = get_catalog()
    user = UserModel(
        user_id=SINGLE_USER_ID, goals=["strength"], experience_level=ExperienceLevel.intermediate,
        days_per_week=days, equipment=_EQUIPMENT_SETS[equipment],
    )
    plan = generate_plan(user, catalog, weeks=4, start=date(2026, 1, 5))
    assert safety.validate_plan(plan, catalog) == []
    assert all(len(w.sessions) == days for w in plan.blocks[0].weeks)
    if days >= 4:
        assert {s.focus for s in plan.all_sessions()} == {"upper_body", "lower_body"}


@pytest.mark.parametrize("region", ["knee", "shoulder", "lower back"])
def test_declared_injury_keeps_its_patterns_and_muscles_out(region):
    from app.data.exercise_db import get_catalog

    catalog = get_catalog()
    user = UserModel(
        user_id=SINGLE_USER_ID, goals=["strength"], experience_level=ExperienceLevel.intermediate,
        days_per_week=3, equipment=_EQUIPMENT_SETS["full_gym"], injuries=[region],
    )
    plan = generate_plan(user, catalog, weeks=4, start=date(2026, 1, 5))
    for p in (p for s in plan.all_sessions() for p in s.prescriptions):
        ex = catalog.get(p.exercise_id)
        if region == "lower back" and safety.spares_lower_back(ex):
            # Machine isolation (leg curl, leg extension) puts no load through the spine.
            continue
        if region == "knee" and safety.spares_knee(ex):
            # Knee-friendly leg work, kept to a pain-free depth (first-user feedback).
            assert p.notes and "knee" in p.notes, p.display_name
            continue
        assert ex.movement_pattern not in safety.REGION_PATTERNS[region], p.display_name
        assert not set(ex.primary_muscles) & safety.REGION_MUSCLES[region], p.display_name


def test_a_lower_back_still_gets_machine_leg_work():
    """2026-11-28: with a sore or injured lower back, every leg exercise was kept out, so
    lower-body days filled with core and calves, and a chat swap for a deadlift found
    only core and calf moves (the coach ran out of tool rounds). Machine isolation work
    spares the spine: leg curls and leg extensions stay, hinges and squats don't."""
    from app.coach.session_edit import Screen, safe_alternatives
    from app.data.exercise_db import get_catalog

    catalog = get_catalog()
    user = UserModel(
        user_id=SINGLE_USER_ID, goals=["muscle"], experience_level=ExperienceLevel.intermediate,
        days_per_week=3, equipment=_EQUIPMENT_SETS["full_gym"], injuries=["lower back"],
    )
    plan = generate_plan(user, catalog, weeks=4, start=date(2026, 1, 5))
    picked = {catalog.get(p.exercise_id).name for s in plan.all_sessions() for p in s.prescriptions}
    assert picked & {"Lying Leg Curls", "Seated Leg Curl", "Leg Extensions",
                     "Single-Leg Leg Extension", "Standing Leg Curl"}, picked

    screen = Screen.for_user(user, injuries=("lower back",))
    rdl = next(e for e in catalog.all() if e.name == "Romanian Deadlift")
    assert screen.why_not(rdl) is not None
    alts = [a.name for a in safe_alternatives(catalog, screen, like=rdl)]
    assert alts and all("Leg Curl" in a for a in alts), alts

    # A knee too: the leg extension (a squat pattern, quads) stays out for the knee.
    both = Screen.for_user(user, injuries=("lower back", "knee"))
    ext = next(e for e in catalog.all() if e.name == "Leg Extensions")
    assert both.why_not(ext) is not None


def test_detraining_ramps_week_one_and_e1rm_sets_starting_loads():
    from app.data.exercise_db import get_catalog
    from app.models import PlanningInputs

    catalog = get_catalog()
    user = UserModel(
        user_id=SINGLE_USER_ID, goals=["strength"], experience_level=ExperienceLevel.intermediate,
        days_per_week=3, equipment=_EQUIPMENT_SETS["full_gym"],
    )
    inputs = PlanningInputs(
        detraining_flag=True, ramp=0.5, e1rm_estimates={"e1rm:barbell_back_squat": 140.0}
    )
    plan = generate_plan(user, catalog, weeks=4, start=date(2026, 1, 5), inputs=inputs)
    w1, w2 = plan.blocks[0].weeks[:2]
    total = [sum(p.sets for s in w.sessions for p in s.prescriptions) for w in (w1, w2)]
    assert total[0] < total[1] and plan.blocks[0].name == "Ramp-up block"
    squat = next(p for s in w2.sessions for p in s.prescriptions
                 if p.display_name == "Barbell Back Squat")
    # Strength goal: 4-6 reps @RIR2. Epley inverted at 4 reps + 2 RIR:
    # 140 / (1 + 6/30) ≈ 116.7 → 117.5 kg
    assert squat.start_kg == 117.5 and squat.start_from == "measured"
    assert squat.cue == "Start at 117.5 kg, bar included · stop when you could do 2 to 3 more"


# --- the goal, session length and profile shape the plan (DESIGN.md §9) ---------------

def _main_lifts(plan):
    return [s.prescriptions[0] for s in plan.all_sessions() if s.prescriptions]


def test_goal_sets_reps_and_intensity():
    from app.data.exercise_db import get_catalog

    catalog = get_catalog()
    base = {"user_id": SINGLE_USER_ID, "experience_level": ExperienceLevel.intermediate,
                "days_per_week": 3, "equipment": _EQUIPMENT_SETS["full_gym"]}
    strength = generate_plan(UserModel(goals=["get stronger"], **base), catalog,
                             start=date(2026, 1, 5))
    muscle = generate_plan(UserModel(goals=["build muscle"], **base), catalog,
                           start=date(2026, 1, 5))
    fitness = generate_plan(UserModel(goals=["general fitness"], **base), catalog,
                            start=date(2026, 1, 5))
    s_main = [p for p in _main_lifts(strength) if p.rep_high is not None]
    assert s_main and all(p.rep_high <= 6 and p.sets == 4 for p in s_main
                          if p.intensity_type.value == "rir" and p.sets >= 3)
    # Weighted lifts: bodyweight work at a guessed level asks for reachable reps instead
    # (dose.guessed_level.v1).
    m_main = [p for p in _main_lifts(muscle)
              if p.rep_high is not None and p.intensity_type.value == "rir"]
    assert m_main and all(p.rep_low == 6 and p.rep_high == 12 for p in m_main)
    f_all = [p for s in fitness.all_sessions() for p in s.prescriptions
             if p.rep_low and p.intensity_type.value == "rir"]
    assert min(p.rep_low for p in f_all) >= 10


def test_session_length_sets_how_much_fits():
    from app.data.exercise_db import get_catalog

    catalog = get_catalog()
    base = {"user_id": SINGLE_USER_ID, "goals": ["build muscle"], "days_per_week": 3,
                "experience_level": ExperienceLevel.intermediate,
                "equipment": _EQUIPMENT_SETS["full_gym"]}
    short = generate_plan(UserModel(session_minutes=30, **base), catalog, start=date(2026, 1, 5))
    long = generate_plan(UserModel(session_minutes=90, **base), catalog, start=date(2026, 1, 5))
    regular = [w for w in short.blocks[0].weeks if not w.is_deload]
    assert all(s.estimated_minutes <= 30 or len(s.prescriptions) == 3
               for w in regular for s in w.sessions)
    n_short = max(len(s.prescriptions) for s in short.all_sessions())
    n_long = min(len(s.prescriptions) for s in long.all_sessions())
    assert n_short < n_long, (n_short, n_long)


def test_undertrained_patterns_lead_every_full_body_session():
    """A tester's shape: an upper-body gym-goer whose history has no squat or hinge. The
    full-body day 3 used to rotate both out; now every session brings them in."""
    from app.data.exercise_db import get_catalog
    from app.models import MovementPattern, PlanningInputs

    catalog = get_catalog()
    user = UserModel(user_id=SINGLE_USER_ID, goals=["build muscle"], days_per_week=3,
                     experience_level=ExperienceLevel.intermediate,
                     equipment=_EQUIPMENT_SETS["full_gym"])
    inputs = PlanningInputs(undertrained_patterns=["squat", "hinge"])
    plan = generate_plan(user, catalog, start=date(2026, 1, 5), inputs=inputs)
    for s in plan.blocks[0].weeks[0].sessions:
        patterns = {catalog.get(p.exercise_id).movement_pattern for p in s.prescriptions}
        assert {MovementPattern.squat, MovementPattern.hinge} <= patterns, s.date


def test_lifts_the_athlete_does_are_picked_first():
    from app.data.exercise_db import get_catalog
    from app.models import PlanningInputs

    catalog = get_catalog()
    user = UserModel(user_id=SINGLE_USER_ID, goals=["build muscle"], days_per_week=3,
                     experience_level=ExperienceLevel.intermediate,
                     equipment=_EQUIPMENT_SETS["full_gym"])
    default = generate_plan(user, catalog, start=date(2026, 1, 5))
    names = {p.display_name for p in default.all_sessions()[0].prescriptions}
    inputs = PlanningInputs(exercise_prior=["Lat Pulldown", "Seated Cable Row"])
    liked = generate_plan(user, catalog, start=date(2026, 1, 5), inputs=inputs)
    all_names = {p.display_name for s in liked.all_sessions() for p in s.prescriptions}
    assert {"Lat Pulldown", "Seated Cable Row"} <= all_names
    assert names  # the default plan still builds


def test_a_ramp_up_week_never_asks_for_zero_reps_in_the_tank():
    """First-user feedback 2026-11-29: body-weight sets have no effort target, and the
    ramp-up week printed "0 reps in the tank" (train to failure) on them."""
    import re

    from app.coach.planner import generate_plan
    from app.data.exercise_db import get_catalog
    from app.models import ExperienceLevel, UserModel

    user = UserModel(user_id="u", goals=["lose fat"], experience_level=ExperienceLevel.returning,
                     days_per_week=3, session_minutes=30, equipment=["body only"],
                     constraints_asked=True)
    plan = generate_plan(user, get_catalog())
    ramp = [w.text for s in plan.blocks[0].weeks[0].sessions for p in s.prescriptions
            for w in p.why if w.rule == "ramp.return.v1"]
    assert ramp, "the ramp-up week explains itself"
    assert not any(re.search(r"\b0 reps?\b", t) for t in ramp), ramp


def test_the_plan_title_reads_as_the_goal_in_plain_words():
    from app.coach.planner import plan_goal_words

    assert plan_goal_words("fat_loss") == "Lose weight"
    assert plan_goal_words("lose weight") == "Lose weight"
    assert plan_goal_words("run a half marathon in May") == "Run a half marathon in May"
