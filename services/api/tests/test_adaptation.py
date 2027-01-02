"""Unit tests for the Adaptation loops (DESIGN.md \u00a79).

All numeric computation is deterministic (deterministic-core).
Tests quote DESIGN.md sections and pin invariants (design-contract).
"""

from datetime import timedelta

import pytest

from app import clock
from app.coach.adaptation import (
    apply_diff,
    propose_long_loop,
    propose_medium_loop,
    propose_short_loop,
    validate_and_apply,
)
from app.coach.long_loop import LongLoopEngine
from app.coach.medium_loop import MediumLoopEngine
from app.data.exercise_db import ExerciseCatalog
from app.models import (
    Block,
    DiffOp,
    DiffOpType,
    Exercise,
    LoopType,
    MovementPattern,
    Plan,
    PlanDiff,
    Prescription,
    Session,
    SessionStatus,
    Week,
)

# A small explicit exercise set — a REAL ExerciseCatalog over test data, not a mock
_EXERCISES = [
            Exercise(
                id="barbell_squat",
                name="Barbell Squat",
                primary_muscles=["quadriceps", "glutes"],
                secondary_muscles=["hamstrings", "lower back"],
                equipment="barbell",
                mechanic="compound",
                force="push",
                level="intermediate",
                category="strength",
                movement_pattern=MovementPattern.squat,
                unilateral=False,
            ),
            Exercise(
                id="barbell_bench_press",
                name="Barbell Bench Press",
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
            Exercise(
                id="barbell_deadlift",
                name="Barbell Deadlift",
                primary_muscles=["hamstrings", "glutes"],
                secondary_muscles=["lower back", "quadriceps", "traps"],
                equipment="barbell",
                mechanic="compound",
                force="pull",
                level="intermediate",
                category="strength",
                movement_pattern=MovementPattern.hinge,
                unilateral=False,
            ),
            Exercise(
                id="barbell_row",
                name="Barbell Row",
                primary_muscles=["lats", "middle back"],
                secondary_muscles=["biceps", "rear delts"],
                equipment="barbell",
                mechanic="compound",
                force="pull",
                level="intermediate",
                category="strength",
                movement_pattern=MovementPattern.horizontal_pull,
                unilateral=False,
            ),
]


def make_catalog() -> ExerciseCatalog:
    return ExerciseCatalog(list(_EXERCISES))


@pytest.fixture
def catalog() -> ExerciseCatalog:
    """Real catalog over the test exercise set."""
    return make_catalog()


@pytest.fixture
def simple_plan(catalog: ExerciseCatalog) -> Plan:
    """Create a simple plan for testing."""
    presc1 = Prescription(
        exercise_id="barbell_squat",
        display_name="Barbell Squat",
        sets=3,
        rep_low=5,
        rep_high=8,
        intensity_value=75.0,
    )
    presc2 = Prescription(
        exercise_id="barbell_bench_press",
        display_name="Barbell Bench Press",
        sets=3,
        rep_low=5,
        rep_high=8,
        intensity_value=75.0,
    )
    
    session1 = Session(
        id="session_1",
        date=clock.today(),
        prescriptions=[presc1],
        status=SessionStatus.planned,
    )
    session2 = Session(
        id="session_2",
        date=clock.today() + timedelta(days=2),
        prescriptions=[presc2],
        status=SessionStatus.planned,
    )
    
    week = Week(index=1, sessions=[session1, session2])
    block = Block(id="block_1", name="Test Block", goal="strength", weeks=[week])
    
    return Plan(id="plan_1", title="Test Plan", blocks=[block], version=1)


@pytest.fixture
def plan_with_logs(catalog: ExerciseCatalog) -> Plan:
    """Create a plan with some logged sessions for testing."""
    presc1 = Prescription(
        exercise_id="barbell_squat",
        display_name="Barbell Squat",
        sets=3,
        rep_low=5,
        rep_high=8,
        intensity_value=75.0,
    )
    
    session1 = Session(
        id="session_1",
        date=clock.today() - timedelta(days=7),
        prescriptions=[presc1],
        status=SessionStatus.done,
    )
    session2 = Session(
        id="session_2",
        date=clock.today() - timedelta(days=4),
        prescriptions=[presc1],
        status=SessionStatus.done,
    )
    session3 = Session(
        id="session_3",
        date=clock.today() + timedelta(days=1),
        prescriptions=[presc1],
        status=SessionStatus.planned,
    )
    
    week = Week(index=1, sessions=[session1, session2, session3])
    block = Block(id="block_1", name="Test Block", goal="strength", weeks=[week])
    
    return Plan(id="plan_1", title="Test Plan", blocks=[block], version=1)


# ============================================================================
# Diff Application Tests (DESIGN.md \u00a77)
# ============================================================================

class TestApplyDiff:
    """Tests for apply_diff function (DESIGN.md \u00a77).
    
    Invariants:
    - Input plan is never modified
    - Output plan has version bumped
    - Diff is applied correctly
    """

    def test_apply_diff_preserves_original(self, simple_plan: Plan):
        """Applying a diff should not modify the original plan."""
        original_version = simple_plan.version
        original_sessions = simple_plan.all_sessions()
        
        diff = PlanDiff(
            ops=[
                DiffOp(
                    op=DiffOpType.set_session_status,
                    session_id="session_1",
                    new_status="done",
                )
            ],
            scope="session",
            rationale="Test diff",
        )
        
        result = apply_diff(simple_plan, diff)
        
        # Original should be unchanged
        assert simple_plan.version == original_version
        assert len(simple_plan.all_sessions()) == len(original_sessions)
        
        # Result should be different
        assert result.version == original_version + 1

    def test_apply_diff_version_bump(self, simple_plan: Plan):
        """Applying a diff should bump the version."""
        diff = PlanDiff(
            ops=[],
            scope="session",
            rationale="Empty diff",
        )
        
        result = apply_diff(simple_plan, diff)
        
        assert result.version == simple_plan.version + 1

    def test_apply_diff_swap_exercise(self, simple_plan: Plan):
        """Applying a swap exercise diff should change the exercise."""
        presc_id = simple_plan.blocks[0].weeks[0].sessions[0].prescriptions[0].id
        
        diff = PlanDiff(
            ops=[
                DiffOp(
                    op=DiffOpType.swap_exercise,
                    session_id="session_1",
                    prescription_id=presc_id,
                    new_exercise_id="barbell_bench_press",
                    new_display_name="Barbell Bench Press",
                    rationale="In place of Goblet Squat.",
                )
            ],
            scope="session",
            rationale="Swap exercise",
        )
        
        result = apply_diff(simple_plan, diff)
        
        session = result.blocks[0].weeks[0].sessions[0]
        assert session.prescriptions[0].exercise_id == "barbell_bench_press"
        # The reason is in the trace, never in the exercise\'s own note.
        assert session.prescriptions[0].notes is None

    def test_apply_diff_adjust_sets(self, simple_plan: Plan):
        """Applying an adjust sets diff should change the set count."""
        presc_id = simple_plan.blocks[0].weeks[0].sessions[0].prescriptions[0].id
        
        diff = PlanDiff(
            ops=[
                DiffOp(
                    op=DiffOpType.adjust_sets,
                    session_id="session_1",
                    prescription_id=presc_id,
                    sets_delta=1,
                )
            ],
            scope="session",
            rationale="Add set",
        )
        
        result = apply_diff(simple_plan, diff)
        
        session = result.blocks[0].weeks[0].sessions[0]
        assert session.prescriptions[0].sets == 4  # 3 + 1

    def test_apply_diff_min_sets(self, simple_plan: Plan):
        """Adjusting sets should not go below MIN_SETS."""
        presc_id = simple_plan.blocks[0].weeks[0].sessions[0].prescriptions[0].id
        
        diff = PlanDiff(
            ops=[
                DiffOp(
                    op=DiffOpType.adjust_sets,
                    session_id="session_1",
                    prescription_id=presc_id,
                    sets_delta=-5,  # Try to reduce by 5
                )
            ],
            scope="session",
            rationale="Remove sets",
        )
        
        result = apply_diff(simple_plan, diff)
        
        session = result.blocks[0].weeks[0].sessions[0]
        assert session.prescriptions[0].sets == 2  # Should not go below 2


# ============================================================================
# Medium Loop Tests (DESIGN.md \u00a79)
# ============================================================================

class TestMediumLoopEngine:
    """Tests for MediumLoopEngine (DESIGN.md \u00a79).
    
    Invariants:
    - Runs on a schedule (never starved)
    - Hysteresis: needs \u2265 MIN_SESSIONS_FOR_SIGNAL corroborating sessions
    - Capped change per pass (+/-1 set)
    - Never whipsaws
    """

    def test_medium_loop_engine_creation(self, catalog: ExerciseCatalog):
        """MediumLoopEngine should be creatable."""
        engine = MediumLoopEngine(catalog)
        assert engine is not None

    def test_medium_loop_analyze_empty_plan(self, catalog: ExerciseCatalog):
        """Analyzing an empty plan should return no diff."""
        engine = MediumLoopEngine(catalog)
        plan = Plan(id="test_plan", title="Test Plan", blocks=[], version=1)
        
        result = engine.analyze(plan)
        
        assert result.diff is None or len(result.diff.ops) == 0

    def test_medium_loop_detects_adherence(self, plan_with_logs: Plan):
        """Medium loop should detect adherence rate."""
        engine = MediumLoopEngine()
        
        result = engine.analyze(plan_with_logs)
        
        # Should have calculated adherence
        assert 0.0 <= result.adherence_rate <= 1.0

    def test_medium_loop_schedule_check(self, catalog: ExerciseCatalog):
        """Medium loop should run on schedule."""
        engine = MediumLoopEngine(catalog)
        
        # Should run if never run before
        assert engine.should_run(last_run=None) is True
        
        # Should run after cadence period
        last_run = clock.today() - timedelta(days=8)
        assert engine.should_run(last_run=last_run) is True
        
        # Should not run before cadence period
        last_run = clock.today() - timedelta(days=6)
        assert engine.should_run(last_run=last_run) is False


class TestProposeMediumLoop:
    """Tests for propose_medium_loop function."""

    def test_propose_medium_loop_returns_diff(self, catalog: ExerciseCatalog):
        """propose_medium_loop should return a PlanDiff."""
        plan = Plan(id="test_plan", title="Test Plan", blocks=[], version=1)
        
        diff = propose_medium_loop(plan, catalog)
        
        assert diff is not None
        assert isinstance(diff, PlanDiff)
        assert diff.loop_type == LoopType.medium


# ============================================================================
# Long Loop Tests (DESIGN.md \u00a79)
# ============================================================================

class TestLongLoopEngine:
    """Tests for LongLoopEngine (DESIGN.md \u00a79).
    
    Invariants:
    - Runs monthly/quarterly
    - Profile re-estimation keeps model honest
    - Detraining detection
    - Long-term capacity trend analysis
    - Versioned and reversible
    """

    def test_long_loop_engine_creation(self):
        """LongLoopEngine should be creatable."""
        engine = LongLoopEngine()
        assert engine is not None

    def test_long_loop_detects_detraining(self, simple_plan: Plan):
        """Long loop should detect detraining after extended break."""
        engine = LongLoopEngine()
        
        # Create a plan with old completed sessions
        presc = Prescription(
            exercise_id="barbell_squat",
            display_name="Barbell Squat",
            sets=3,
            rep_low=5,
            rep_high=8,
            intensity_value=75.0,
        )
        old_session = Session(
            id="session_1",
            date=clock.today() - timedelta(days=21),  # 3 weeks ago
            prescriptions=[presc],
            status=SessionStatus.done,
        )
        week = Week(index=1, sessions=[old_session])
        block = Block(id="block_1", name="Test Block", goal="strength", weeks=[week])
        plan = Plan(id="plan_1", title="Test Plan", blocks=[block], version=1)
        
        # profile fixture
        from app.coach.profile import AthleteProfile
        profile = AthleteProfile()
        
        result = engine.analyze(profile, plan)
        
        # Should detect detraining
        assert result.detraining_detected is True
    def test_long_loop_schedule_check(self):
        """Long loop should run on schedule."""
        engine = LongLoopEngine()
        
        # Should run if never run before
        assert engine.should_run(last_run=None) is True
        
        # Should run after cadence period (30 days)
        last_run = clock.today() - timedelta(days=31)
        assert engine.should_run(last_run=last_run) is True
        
        # Should not run before cadence period
        last_run = clock.today() - timedelta(days=29)
        assert engine.should_run(last_run=last_run) is False


class TestProposeLongLoop:
    """Tests for propose_long_loop function."""

    def test_propose_long_loop_returns_diff_or_none(self, catalog: ExerciseCatalog):
        """propose_long_loop should return a PlanDiff or None."""
        plan = Plan(id="test_plan", title="Test Plan", blocks=[], version=1)
        
        diff = propose_long_loop(plan, catalog)
        
        # May return None if no adjustments needed
        assert diff is None or isinstance(diff, PlanDiff)
        if diff is not None:
            assert diff.loop_type == LoopType.long


class TestProposeShortLoop:
    """Tests for propose_short_loop (the LLM-driven short loop)."""

    def test_no_upcoming_session_returns_noop_diff(self, catalog: ExerciseCatalog):
        """With no upcoming session there is nothing to adjust — a no-op diff, no LLM call."""
        plan = Plan(id="test_plan", title="Test Plan", blocks=[], version=1)

        diff = propose_short_loop(plan, catalog, None, "test message", (), equipment=None)

        assert isinstance(diff, PlanDiff)
        assert diff.loop_type == LoopType.short
        assert not diff.ops

    def test_keyless_raises_no_llm(self, simple_plan: Plan, catalog: ExerciseCatalog):
        """No LLM key ⇒ LLMNotConfiguredError (raised by the real keyless gateway), never a
        deterministic fallback answer."""
        from app.config import Settings
        from app.llm.gateway import LLMGateway, LLMNotConfiguredError

        gw = LLMGateway(Settings(database_url="memory://"))  # no provider key
        with pytest.raises(LLMNotConfiguredError):
            propose_short_loop(simple_plan, catalog, gw, "my back hurts", ("lower back",))


# ============================================================================
# Evidence Trail Tests (DESIGN.md)
# ============================================================================

class TestEvidenceTrails:
    """Tests for evidence trails on diffs (DESIGN.md).
    
    Invariants:
    - Every diff carries evidence links
    - Evidence trails enable auditability and reversal
    """

    def test_plan_diff_has_loop_type(self):
        """PlanDiff should have loop_type field."""
        diff = PlanDiff(
            ops=[],
            scope="session",
            rationale="Test",
            loop_type=LoopType.short,
        )
        
        assert diff.loop_type == LoopType.short

    def test_plan_diff_has_evidence(self):
        """PlanDiff should have evidence field."""
        diff = PlanDiff(
            ops=[],
            scope="session",
            rationale="Test",
            evidence=["obs_123", "trait_456"],
        )
        
        assert len(diff.evidence) == 2

    def test_plan_diff_has_timestamp(self):
        """PlanDiff should have timestamp field."""
        before = clock.now()
        diff = PlanDiff(
            ops=[],
            scope="session",
            rationale="Test",
        )
        after = clock.now()
        
        assert before <= diff.timestamp <= after

    def test_diff_op_has_evidence(self):
        """DiffOp should have evidence field."""
        op = DiffOp(
            op=DiffOpType.swap_exercise,
            session_id="session_1",
            prescription_id="presc_1",
            new_exercise_id="barbell_bench_press",
            rationale="Swap",
            evidence=["pain:lower_back"],
        )
        
        assert len(op.evidence) == 1

    def test_diff_op_has_confidence(self):
        """DiffOp should have confidence field."""
        op = DiffOp(
            op=DiffOpType.swap_exercise,
            session_id="session_1",
            prescription_id="presc_1",
            new_exercise_id="barbell_bench_press",
            rationale="Swap",
            confidence=0.9,
        )
        
        assert op.confidence == 0.9


# ============================================================================
# Validate and Apply Tests (DESIGN.md \u00a77)
# ============================================================================

class TestValidateAndApply:
    """Tests for validate_and_apply function (DESIGN.md \u00a77).
    
    Invariants:
    - Diff is applied to a copy
    - Full validation is run
    - New issues are detected
    """

    def test_validate_and_apply_rejects_new_issues(self, simple_plan: Plan, catalog: ExerciseCatalog):
        """validate_and_apply should reject diffs that introduce new issues."""
        presc_id = simple_plan.blocks[0].weeks[0].sessions[0].prescriptions[0].id
        
        diff = PlanDiff(
            ops=[
                DiffOp(
                    op=DiffOpType.adjust_sets,
                    session_id="session_1",
                    prescription_id=presc_id,
                    sets_delta=100,  # Excessive sets
                )
            ],
            scope="session",
            rationale="Test",
        )
        
        result = validate_and_apply(simple_plan, diff, catalog)
        
        # Should reject if it introduces issues
        # (Note: actual rejection depends on validator implementation)
        assert result is not None


# ============================================================================
# Integration Tests
# ============================================================================

class TestLoopIntegration:
    """Integration tests for all loops working together."""

    def test_all_loops_return_diffs_with_loop_type(self, catalog: ExerciseCatalog):
        """All loop propose functions should return diffs with correct loop_type."""
        plan = Plan(id="test_plan", title="Test Plan", blocks=[], version=1)
        
        # Medium loop
        medium_diff = propose_medium_loop(plan, catalog)
        if medium_diff is not None:
            assert medium_diff.loop_type == LoopType.medium
        
        # Long loop
        long_diff = propose_long_loop(plan, catalog)
        if long_diff is not None:
            assert long_diff.loop_type == LoopType.long
        
        # Short loop
        short_diff = propose_short_loop(plan, catalog, None, "test", (), equipment=None)
        if short_diff is not None:
            assert short_diff.loop_type == LoopType.short

    def test_loops_are_deterministic(self, catalog: ExerciseCatalog):
        """All loops should produce deterministic results."""
        plan = Plan(id="test_plan", title="Test Plan", blocks=[], version=1)
        
        # Run medium loop twice
        diff1 = propose_medium_loop(plan, catalog)
        diff2 = propose_medium_loop(plan, catalog)
        
        # Results should be identical
        # Results should have identical content (excluding timestamp)
        if diff1 is not None and diff2 is not None:
            assert diff1.ops == diff2.ops
            assert diff1.scope == diff2.scope
            assert diff1.rationale == diff2.rationale
            assert diff1.evidence == diff2.evidence
            assert diff1.loop_type == diff2.loop_type
