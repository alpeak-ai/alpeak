"""Unit tests for the Plan model hierarchy (DESIGN.md §4).

Tests pin the invariants:
1. Plan hierarchy is correctly structured: Plan → Blocks → Weeks → Sessions → Prescriptions → Actuals
2. Plan is versioned and version bumps on mutations
3. Plan can serialize/deserialize correctly
4. all_sessions() returns all sessions across all blocks/weeks
5. Structured emptiness checks (sessions have prescriptions, etc.)
"""

from __future__ import annotations

import os
from datetime import date, datetime

import pytest

from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import (
    Actual,
    Block,
    IntensityType,
    Plan,
    Prescription,
    ProgressionRule,
    Session,
    SessionStatus,
    Week,
)
from app.models.common import SINGLE_USER_ID, new_id, utcnow


# Fixture to ensure we use in-memory repository
@pytest.fixture(autouse=True)
def setup_env():
    """Ensure DATABASE_URL is set to memory:// for all tests."""
    os.environ["DATABASE_URL"] = "memory://"
    yield
    if "DATABASE_URL" in os.environ:
        del os.environ["DATABASE_URL"]


class TestPlanHierarchy:
    """Test the Plan hierarchy structure."""

    def test_plan_has_required_fields(self):
        """Plan should have all required fields from DESIGN.md §4."""
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            version=1,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        assert hasattr(plan, "id")
        assert hasattr(plan, "user_id")
        assert hasattr(plan, "title")
        assert hasattr(plan, "blocks")
        assert hasattr(plan, "version")
        assert hasattr(plan, "created_at")
        assert hasattr(plan, "updated_at")
        assert hasattr(plan, "discipline")

    def test_block_has_required_fields(self):
        """Block should have all required fields."""
        block = Block(
            id=new_id(),
            name="Test Block",
            goal="strength",
            progression=ProgressionRule.double_progression,
            weeks=[],
        )
        assert hasattr(block, "id")
        assert hasattr(block, "name")
        assert hasattr(block, "goal")
        assert hasattr(block, "progression")
        assert hasattr(block, "weeks")

    def test_week_has_required_fields(self):
        """Week should have all required fields."""
        week = Week(index=1, is_deload=False, sessions=[])
        assert hasattr(week, "index")
        assert hasattr(week, "is_deload")
        assert hasattr(week, "note")
        assert hasattr(week, "sessions")

    def test_session_has_required_fields(self):
        """Session should have all required fields."""
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            status=SessionStatus.planned,
            prescriptions=[],
        )
        assert hasattr(session, "id")
        assert hasattr(session, "date")
        assert hasattr(session, "focus")
        assert hasattr(session, "status")
        assert hasattr(session, "prescriptions")
        assert hasattr(session, "garmin_workout_id")

    def test_prescription_has_required_fields(self):
        """Prescription should have all required fields."""
        prescription = Prescription(
            id=new_id(),
            exercise_id="test_exercise",
            display_name="Test Exercise",
            sets=3,
        )
        assert hasattr(prescription, "id")
        assert hasattr(prescription, "exercise_id")
        assert hasattr(prescription, "display_name")
        assert hasattr(prescription, "sets")
        assert hasattr(prescription, "rep_low")
        assert hasattr(prescription, "rep_high")
        assert hasattr(prescription, "intensity_type")
        assert hasattr(prescription, "intensity_value")
        assert hasattr(prescription, "tempo")
        assert hasattr(prescription, "rest_seconds")
        assert hasattr(prescription, "progression")
        assert hasattr(prescription, "superset_group")
        assert hasattr(prescription, "per_side")
        assert hasattr(prescription, "notes")
        assert hasattr(prescription, "actuals")

    def test_actual_has_required_fields(self):
        """Actual should have all required fields."""
        actual = Actual(
            sets=3,
            reps=10,
            weight_kg=50.0,
            rpe=7.0,
            performed_at=utcnow(),
            source="manual",
        )
        assert hasattr(actual, "sets")
        assert hasattr(actual, "reps")
        assert hasattr(actual, "weight_kg")
        assert hasattr(actual, "rpe")
        assert hasattr(actual, "performed_at")
        assert hasattr(actual, "source")


class TestPlanFullHierarchy:
    """Test the complete Plan hierarchy."""

    def test_create_complete_plan_hierarchy(self):
        """Test creating a complete Plan with all levels of hierarchy."""
        # Create actuals
        actual1 = Actual(sets=3, reps=10, weight_kg=50.0, rpe=7.0, source="manual")
        actual2 = Actual(sets=3, reps=8, weight_kg=45.0, rpe=8.0, source="manual")

        # Create prescriptions with actuals
        prescription1 = Prescription(
            id=new_id(),
            exercise_id="squat",
            display_name="Back Squat",
            sets=4,
            rep_low=5,
            rep_high=8,
            intensity_type=IntensityType.rir,
            intensity_value=2.0,
            rest_seconds=180,
            progression=ProgressionRule.double_progression,
            actuals=[actual1],
        )
        prescription2 = Prescription(
            id=new_id(),
            exercise_id="bench_press",
            display_name="Bench Press",
            sets=3,
            rep_low=8,
            rep_high=10,
            intensity_type=IntensityType.rpe,
            intensity_value=7.0,
            rest_seconds=120,
            actuals=[actual2],
        )

        # Create sessions with prescriptions
        session1 = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            status=SessionStatus.planned,
            prescriptions=[prescription1],
        )
        session2 = Session(
            id=new_id(),
            date=date(2024, 1, 3),
            focus="upper_body",
            status=SessionStatus.done,
            prescriptions=[prescription2],
        )

        # Create weeks with sessions
        week1 = Week(
            index=1,
            is_deload=False,
            note="First week",
            sessions=[session1],
        )
        week2 = Week(
            index=2,
            is_deload=False,
            sessions=[session2],
        )

        # Create blocks with weeks
        block1 = Block(
            id=new_id(),
            name="Strength Block",
            goal="strength",
            progression=ProgressionRule.double_progression,
            weeks=[week1, week2],
        )

        # Create plan with blocks
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Strength Plan",
            blocks=[block1],
            version=1,
            created_at=utcnow(),
            updated_at=utcnow(),
        )

        # Verify hierarchy
        assert len(plan.blocks) == 1
        assert len(plan.blocks[0].weeks) == 2
        assert len(plan.blocks[0].weeks[0].sessions) == 1
        assert len(plan.blocks[0].weeks[0].sessions[0].prescriptions) == 1
        assert len(plan.blocks[0].weeks[0].sessions[0].prescriptions[0].actuals) == 1
        assert len(plan.blocks[0].weeks[1].sessions) == 1
        assert len(plan.blocks[0].weeks[1].sessions[0].prescriptions) == 1

    def test_all_sessions_returns_all_sessions(self):
        """Test that all_sessions() returns all sessions across all blocks/weeks."""
        # Create multiple blocks with multiple weeks and sessions
        session1 = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[],
        )
        session2 = Session(
            id=new_id(),
            date=date(2024, 1, 3),
            focus="full_body",
            prescriptions=[],
        )
        session3 = Session(
            id=new_id(),
            date=date(2024, 1, 5),
            focus="full_body",
            prescriptions=[],
        )

        week1 = Week(index=1, sessions=[session1])
        week2 = Week(index=2, sessions=[session2, session3])

        block1 = Block(id=new_id(), name="Block 1", goal="strength", weeks=[week1])
        block2 = Block(id=new_id(), name="Block 2", goal="strength", weeks=[week2])

        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Multi-block Plan",
            blocks=[block1, block2],
        )

        all_sessions = plan.all_sessions()
        assert len(all_sessions) == 3
        assert session1 in all_sessions
        assert session2 in all_sessions
        assert session3 in all_sessions


class TestPlanVersioning:
    """Test Plan versioning behavior."""

    def test_plan_starts_at_version_1(self):
        """New plans should start at version 1."""
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
        )
        assert plan.version == 1

    def test_plan_version_can_be_incremented(self):
        """Plan version can be incremented manually."""
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            version=1,
        )
        plan.version += 1
        assert plan.version == 2

    def test_plan_updated_at_can_be_set(self):
        """Plan updated_at can be updated."""
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            updated_at=datetime(2024, 1, 1, tzinfo=datetime.now().astimezone().tzinfo),
        )
        old_updated = plan.updated_at
        plan.updated_at = utcnow()
        assert plan.updated_at >= old_updated


class TestPlanSerialization:
    """Test Plan serialization/deserialization."""

    def test_plan_serializes_to_dict(self):
        """Plan should serialize to a dictionary."""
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

        plan_dict = plan.model_dump()
        assert isinstance(plan_dict, dict)
        assert "id" in plan_dict
        assert "title" in plan_dict
        assert "blocks" in plan_dict
        assert len(plan_dict["blocks"]) == 1

    def test_plan_deserializes_from_dict(self):
        """Plan should deserialize from a dictionary."""
        plan_data = {
            "id": new_id(),
            "user_id": SINGLE_USER_ID,
            "title": "Test Plan",
            "blocks": [
                {
                    "id": new_id(),
                    "name": "Test Block",
                    "goal": "strength",
                    "weeks": [
                        {
                            "index": 1,
                            "sessions": [
                                {
                                    "id": new_id(),
                                    "date": "2024-01-01",
                                    "focus": "full_body",
                                    "prescriptions": [],
                                }
                            ],
                        }
                    ],
                }
            ],
        }

        plan = Plan.model_validate(plan_data)
        assert plan.title == "Test Plan"
        assert len(plan.blocks) == 1
        assert plan.blocks[0].name == "Test Block"


class TestPlanStructuredEmptiness:
    """Test structured emptiness checks."""

    def test_empty_plan_has_no_blocks(self):
        """Empty plan should have no blocks."""
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Empty Plan",
        )
        assert len(plan.blocks) == 0

    def test_empty_block_has_no_weeks(self):
        """Empty block should have no weeks."""
        block = Block(id=new_id(), name="Empty Block", goal="strength", weeks=[])
        assert len(block.weeks) == 0

    def test_empty_week_has_no_sessions(self):
        """Empty week should have no sessions."""
        week = Week(index=1, sessions=[])
        assert len(week.sessions) == 0

    def test_empty_session_has_no_prescriptions(self):
        """Empty session should have no prescriptions."""
        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="full_body",
            prescriptions=[],
        )
        assert len(session.prescriptions) == 0

    def test_empty_prescription_has_no_actuals(self):
        """Empty prescription should have no actuals."""
        prescription = Prescription(
            id=new_id(),
            exercise_id="test",
            display_name="Test",
            sets=3,
            actuals=[],
        )
        assert len(prescription.actuals) == 0


class TestSessionStatus:
    """Test SessionStatus enum."""

    def test_session_status_values(self):
        """SessionStatus should have all required values."""
        assert SessionStatus.planned.value == "planned"
        assert SessionStatus.synced.value == "synced"
        assert SessionStatus.done.value == "done"
        assert SessionStatus.skipped.value == "skipped"


class TestIntensityType:
    """Test IntensityType enum."""

    def test_intensity_type_values(self):
        """IntensityType should have all required values."""
        assert IntensityType.rpe.value == "rpe"
        assert IntensityType.rir.value == "rir"
        assert IntensityType.percent_1rm.value == "percent_1rm"
        assert IntensityType.bodyweight.value == "bodyweight"
        assert IntensityType.none.value == "none"


class TestProgressionRule:
    """Test ProgressionRule enum."""

    def test_progression_rule_values(self):
        """ProgressionRule should have all required values."""
        assert ProgressionRule.double_progression.value == "double_progression"
        assert ProgressionRule.linear_load.value == "linear_load"
        assert ProgressionRule.rpe_autoregulated.value == "rpe_autoregulated"
        assert ProgressionRule.none.value == "none"


class TestPlanWithInMemoryRepository:
    """Test Plan with InMemoryRepository."""

    def test_save_and_retrieve_plan(self):
        """Test saving and retrieving a plan from InMemoryRepository."""
        repo = InMemoryRepository()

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

        saved_plan = repo.save_plan(plan)
        assert saved_plan.id == plan.id

        retrieved_plan = repo.get_plan(plan.id)
        assert retrieved_plan is not None
        assert retrieved_plan.id == plan.id
        assert retrieved_plan.title == plan.title
        assert len(retrieved_plan.blocks) == 1

    def test_list_plans_for_user(self):
        """Test listing plans for a specific user."""
        repo = InMemoryRepository()

        plan1 = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Plan 1",
        )
        plan2 = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Plan 2",
        )
        plan3 = Plan(
            id=new_id(),
            user_id="other_user",
            title="Other User Plan",
        )

        repo.save_plan(plan1)
        repo.save_plan(plan2)
        repo.save_plan(plan3)

        user_plans = repo.list_plans(SINGLE_USER_ID)
        assert len(user_plans) == 2
        assert plan1 in user_plans
        assert plan2 in user_plans
        assert plan3 not in user_plans


class TestPlanWithExerciseCatalog:
    """Test Plan integration with ExerciseCatalog."""

    def test_plan_prescriptions_reference_exercises(self):
        """Test that plan prescriptions can reference exercises from catalog."""
        # This test verifies the integration pattern without loading the actual catalog
        # (which requires the seed file to be present)
        prescription = Prescription(
            id=new_id(),
            exercise_id="squat",  # Would be a real exercise ID from catalog
            display_name="Back Squat",
            sets=4,
            rep_low=5,
            rep_high=8,
        )

        session = Session(
            id=new_id(),
            date=date(2024, 1, 1),
            focus="lower_body",
            prescriptions=[prescription],
        )

        week = Week(index=1, sessions=[session])
        block = Block(id=new_id(), name="Strength Block", goal="strength", weeks=[week])
        plan = Plan(
            id=new_id(),
            user_id=SINGLE_USER_ID,
            title="Test Plan",
            blocks=[block],
        )

        # Verify the plan has prescriptions with exercise references
        assert len(plan.all_sessions()) == 1
        assert len(plan.all_sessions()[0].prescriptions) == 1
        assert plan.all_sessions()[0].prescriptions[0].exercise_id == "squat"


def test_load_per_names_the_implement_a_weight_counts():
    """Dumbbell / kettlebell weights are per implement (2 x 20 kg -> 20), so the UI and the
    coach can say so; barbell, machine and unknown ad hoc names are whole loads."""
    def rx(ex_id: str) -> Prescription:
        return Prescription(exercise_id=ex_id, display_name=ex_id)

    assert rx("dumbbell_bench_press").load_per == "dumbbell"
    assert rx("goblet_squat").load_per == "dumbbell"
    assert rx("barbell_bench_press_medium_grip").load_per is None
    assert rx("not_in_the_catalog").load_per is None
    kb = next(e.id for e in get_catalog().all() if e.equipment == "kettlebell")
    assert rx(kb).load_per == "kettlebell"


def test_load_per_is_serialised_and_round_trips():
    p = Prescription(exercise_id="dumbbell_bench_press", display_name="DB bench")
    dumped = p.model_dump(mode="json")
    assert dumped["load_per"] == "dumbbell"
    assert Prescription.model_validate(dumped).load_per == "dumbbell"


class TestSides:
    """What a set's number counts on a one-sided exercise: each side, one after the other."""

    @staticmethod
    def _timed(exercise_id: str, **kw):
        from app.models.plan import Prescription

        return Prescription(exercise_id=exercise_id, display_name=exercise_id, work_seconds=40, **kw)

    def test_the_catalog_knows_every_exercise_its_how_to_does_side_by_side(self):
        """Read from our own how-tos: "Do all reps, then switch sides"."""
        import re

        from app.data.exercise_db import get_catalog

        switch = re.compile(r"\b(do all reps|hold|hold for the time set), then switch\b", re.IGNORECASE)
        found = [e for e in get_catalog().all() if switch.search(" ".join(e.instructions))]
        assert "dumbbell_side_bend" in {e.id for e in found}
        assert [e.id for e in found if not e.unilateral or e.alternates] == []
        assert [e.id for e in get_catalog().all() if e.alternates and not e.unilateral] == []

    def test_a_plan_stored_without_it_gets_it_and_it_follows_a_swap(self):
        from app.models.plan import Prescription, set_seconds

        p = Prescription.model_validate({"exercise_id": "dumbbell_side_bend", "per_side": False,
                                         "display_name": "Dumbbell Side Bend", "work_seconds": 40})
        assert p.per_side and p.switch_sides and p.cue.endswith("40 s each side")
        assert set_seconds(p) == 80
        p.exercise_id = "russian_twist"
        assert not p.per_side and not p.switch_sides and set_seconds(p) == 40

    def test_sides_that_take_turns_share_a_timed_set_but_not_the_reps(self):
        from app.models.plan import set_seconds

        p = self._timed("walking_lunge")
        assert not p.switch_sides and set_seconds(p) == 40 and "each side" not in p.cue
        p.work_seconds, p.rep_low, p.rep_high = None, 10, 10
        assert p.per_side and set_seconds(p) == 80
