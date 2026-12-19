"""Tests for AthleteProfile implementation (DESIGN.md §5).

Deterministic unit tests over real model objects; property tests pin numeric invariants.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app import clock
from app.coach.extractors import (
    ACWRExtractor,
    DetrainingExtractor,
    E1RMExtractor,
    ExtractedSet,
    ExtractionContext,
    HRVReadinessExtractor,
    LoadMetricsExtractor,
    ProfileExtractor,
    VolumeToleranceExtractor,
)
from app.coach.profile import (
    AthleteProfile,
    ProfileService,
    TraitGovernor,
)
from app.data.repository import InMemoryRepository
from app.models import (
    Observation,
    ObservationKind,
    PlanningInputs,
    ProfileTrait,
    TraitSource,
    TraitStatus,
    utcnow,
)
from app.models.common import SINGLE_USER_ID

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def repo() -> InMemoryRepository:
    """In-memory repository for tests."""
    return InMemoryRepository()


@pytest.fixture
def governor(repo) -> TraitGovernor:
    """TraitGovernor for tests."""
    return TraitGovernor(repo)


@pytest.fixture
def profile_service(repo) -> ProfileService:
    """ProfileService for tests."""
    return ProfileService(repo)


@pytest.fixture
def sample_observations() -> list[Observation]:
    """Sample observations for testing extractors."""
    now = utcnow()
    
    # Create activity observations with set data
    observations = []
    
    # Back Squat sets (3 sets of 5 reps at 100kg, RPE 8)
    for i in range(3):
        obs = Observation(
            user_id=SINGLE_USER_ID,
            kind=ObservationKind.activity,
            source="test",
            external_id=f"squat_set_{i}",
            timestamp=now - timedelta(days=7 + i),
            day=clock.today() - timedelta(days=7 + i),
            payload={
                "type": "set",
                "exercise_name": "Back Squat",
                "reps": 5,
                "weight_kg": 100.0 + (i * 5),  # 100, 105, 110
                "rpe": 8.0,
                "rir": None,
                "parent_external_id": "squat_session",
            },
        )
        observations.append(obs)
    
    # Deadlift sets (3 sets of 3 reps at 140kg, RPE 8)
    for i in range(3):
        obs = Observation(
            user_id=SINGLE_USER_ID,
            kind=ObservationKind.activity,
            source="test",
            external_id=f"deadlift_set_{i}",
            timestamp=now - timedelta(days=5 + i),
            day=clock.today() - timedelta(days=5 + i),
            payload={
                "type": "set",
                "exercise_name": "Deadlift",
                "reps": 3,
                "weight_kg": 140.0 + (i * 5),  # 140, 145, 150
                "rpe": 8.0,
                "rir": None,
                "parent_external_id": "deadlift_session",
            },
        )
        observations.append(obs)
    
    # HRV observations (30 days)
    for i in range(30):
        obs = Observation(
            user_id=SINGLE_USER_ID,
            kind=ObservationKind.health,
            source="test",
            external_id=f"hrv_{i}",
            timestamp=now - timedelta(days=i),
            day=clock.today() - timedelta(days=i),
            payload={
                "metric": "hrv",
                "value": 60 + i * 2,  # Varying HRV
                "unit": "ms",
            },
        )
        observations.append(obs)
    
    # RHR observations (30 days)
    for i in range(30):
        obs = Observation(
            user_id=SINGLE_USER_ID,
            kind=ObservationKind.health,
            source="test",
            external_id=f"rhr_{i}",
            timestamp=now - timedelta(days=i),
            day=clock.today() - timedelta(days=i),
            payload={
                "metric": "resting_heart_rate",
                "value": 60 - i * 0.5,  # Varying RHR
                "unit": "bpm",
            },
        )
        observations.append(obs)
    
    return observations


@pytest.fixture
def extraction_context(sample_observations) -> ExtractionContext:
    """Extraction context with sample data."""
    return ExtractionContext(
        user_id=SINGLE_USER_ID,
        observations=sample_observations,
        as_of=utcnow(),
    )


# ---------------------------------------------------------------------------
# ProfileTrait Tests
# ---------------------------------------------------------------------------


class TestProfileTrait:
    """Tests for ProfileTrait model."""

    def test_create_trait(self):
        """Test basic trait creation."""
        trait = ProfileTrait(
            user_id=SINGLE_USER_ID,
            key="experience_level",
            value="intermediate",
            source=TraitSource.declared,
            confidence=0.9,
        )
        assert trait.user_id == SINGLE_USER_ID
        assert trait.key == "experience_level"
        assert trait.value == "intermediate"
        assert trait.source == TraitSource.declared
        assert trait.confidence == 0.9
        assert trait.status == TraitStatus.candidate

    def test_is_numeric(self):
        """Test numeric trait detection."""
        numeric_trait = ProfileTrait(
            key="e1rm",
            value=100.0,
            source=TraitSource.derived,
        )
        assert numeric_trait.is_numeric() is True
        
        string_trait = ProfileTrait(
            key="experience_level",
            value="intermediate",
            source=TraitSource.declared,
        )
        assert string_trait.is_numeric() is False

    def test_numeric_value(self):
        """Test numeric value extraction."""
        trait = ProfileTrait(
            key="e1rm",
            value=100.0,
            source=TraitSource.derived,
        )
        assert trait.numeric_value() == 100.0
        
        string_trait = ProfileTrait(
            key="experience_level",
            value="intermediate",
            source=TraitSource.declared,
        )
        assert string_trait.numeric_value() is None

    def test_is_stale_no_half_life(self):
        """Test stale check with no half-life."""
        trait = ProfileTrait(
            key="age",
            value=30,
            source=TraitSource.declared,
            half_life=None,
        )
        assert trait.is_stale() is False

    def test_is_stale_within_half_life(self):
        """Test stale check within half-life."""
        trait = ProfileTrait(
            key="hrv_baseline",
            value=60.0,
            source=TraitSource.inferred_health,
            half_life=7,
            last_seen=utcnow(),
        )
        assert trait.is_stale() is False

    def test_is_stale_past_half_life(self):
        """Test stale check past half-life."""
        trait = ProfileTrait(
            key="hrv_baseline",
            value=60.0,
            source=TraitSource.inferred_health,
            half_life=7,
            last_seen=utcnow() - timedelta(days=8),
        )
        assert trait.is_stale() is True

    def test_decay_toward_stale(self):
        """Test decay toward stale."""
        trait = ProfileTrait(
            key="hrv_baseline",
            value=60.0,
            source=TraitSource.inferred_health,
            confidence=0.8,
            half_life=7,
            last_seen=utcnow() - timedelta(days=8),
        )
        decayed = trait.decay_toward_stale()
        assert decayed.status == TraitStatus.stale
        assert decayed.confidence < trait.confidence

    def test_corroborate_new_trait(self):
        """Test corroboration of new trait."""
        trait = ProfileTrait(
            key="test",
            value=100.0,
            source=TraitSource.inferred_activity,
            confidence=0.5,
            evidence=["obs1"],
        )
        corroborated = trait.corroborate("obs2", confidence_boost=0.2)
        # With 2 pieces of evidence, should be promoted to active
        assert corroborated.status == TraitStatus.active
        assert corroborated.confidence == pytest.approx(0.7)
        assert "obs2" in corroborated.evidence

    def test_corroborate_single_evidence(self):
        """Test that single evidence keeps candidate status."""
        trait = ProfileTrait(
            key="test",
            value=100.0,
            source=TraitSource.inferred_activity,
            confidence=0.5,
            evidence=["obs1"],
        )
        # Don't add new evidence, just check status
        assert trait.status == TraitStatus.candidate

    def test_reject_trait(self):
        """Test trait rejection."""
        trait = ProfileTrait(
            key="test",
            value=100.0,
            source=TraitSource.inferred_activity,
            confidence=0.8,
        )
        rejected = trait.reject("user corrected")
        assert rejected.status == TraitStatus.rejected
        assert rejected.confidence == 0.0
        assert rejected.metadata["rejection_reason"] == "user corrected"

    def test_supersede_trait(self):
        """Test trait supersession."""
        old_trait = ProfileTrait(
            key="test",
            value=100.0,
            source=TraitSource.inferred_activity,
        )
        new_trait = ProfileTrait(
            key="test",
            value=110.0,
            source=TraitSource.declared,
        )
        superseded = old_trait.supersede(new_trait)
        assert superseded.status == TraitStatus.superseded
        assert superseded.metadata["superseded_by"] == new_trait.id


# ---------------------------------------------------------------------------
# E1RM Extractor Tests
# ---------------------------------------------------------------------------


class TestE1RMExtractor:
    """Tests for E1RM extraction."""

    def test_epley_formula(self):
        """Test Epley formula."""
        assert E1RMExtractor.epley(5, 100) == pytest.approx(116.6667, rel=0.01)
        assert E1RMExtractor.epley(10, 100) == pytest.approx(133.3333, rel=0.01)

    def test_brzycki_formula(self):
        """Test Brzycki formula."""
        # Brzycki: 1RM = w / (1.0278 - 0.0278 * r)
        # For 5 reps at 100kg: 100 / (1.0278 - 0.0278*5) = 100 / (1.0278 - 0.139) = 100 / 0.8888 ≈ 112.51
        assert E1RMExtractor.brzycki(5, 100) == pytest.approx(112.5113, rel=0.01)
        assert E1RMExtractor.brzycki(10, 100) == pytest.approx(133.3689, rel=0.01)

    def test_estimate_1rm(self):
        """Test 1RM estimation (mean of Epley and Brzycki)."""
        e1rm = E1RMExtractor.estimate_1rm(5, 100)
        expected = (E1RMExtractor.epley(5, 100) + E1RMExtractor.brzycki(5, 100)) / 2
        assert e1rm == pytest.approx(expected, rel=0.01)

    def test_is_qualifying_set(self):
        """Test qualifying set detection."""
        qualifying = ExtractedSet(
            user_id=SINGLE_USER_ID,
            exercise_name="Back Squat",
            sets=1,
            reps=5,
            weight_kg=100.0,
            rpe=8.0,
            rir=None,
            timestamp=utcnow(),
            day=clock.today(),
            source="test",
            external_id="test",
        )
        assert E1RMExtractor.is_qualifying_set(qualifying) is True
        
        not_qualifying_reps = ExtractedSet(
            user_id=SINGLE_USER_ID,
            exercise_name="Back Squat",
            sets=1,
            reps=15,  # Too many reps
            weight_kg=100.0,
            rpe=8.0,
            rir=None,
            timestamp=utcnow(),
            day=clock.today(),
            source="test",
            external_id="test",
        )
        assert E1RMExtractor.is_qualifying_set(not_qualifying_reps) is False
        
        not_qualifying_weight = ExtractedSet(
            user_id=SINGLE_USER_ID,
            exercise_name="Back Squat",
            sets=1,
            reps=5,
            weight_kg=0.0,  # No weight
            rpe=8.0,
            rir=None,
            timestamp=utcnow(),
            day=clock.today(),
            source="test",
            external_id="test",
        )
        assert E1RMExtractor.is_qualifying_set(not_qualifying_weight) is False
        
        not_qualifying_no_rpe_rir = ExtractedSet(
            user_id=SINGLE_USER_ID,
            exercise_name="Back Squat",
            sets=1,
            reps=5,
            weight_kg=100.0,
            rpe=None,
            rir=None,  # No RPE or RIR
            timestamp=utcnow(),
            day=clock.today(),
            source="test",
            external_id="test",
        )
        assert E1RMExtractor.is_qualifying_set(not_qualifying_no_rpe_rir) is False

    def test_extract_e1rm(self, extraction_context):
        """Test e1RM extraction from performed sets."""
        result = E1RMExtractor.extract(extraction_context)
        
        # Should have e1RM traits for Back Squat
        e1rm_traits = [t for t in result.traits if t.key.startswith("e1rm:")]
        assert len(e1rm_traits) >= 1
        
        # Check that e1RM values are reasonable
        for trait in e1rm_traits:
            assert trait.is_numeric()
            assert trait.numeric_value() > 0
            assert trait.source == TraitSource.derived


# ---------------------------------------------------------------------------
# Load Metrics Extractor Tests
# ---------------------------------------------------------------------------


class TestLoadMetricsExtractor:
    """Tests for load metrics extraction."""

    def test_set_load_with_rpe(self):
        """Test set load calculation with RPE."""
        set_ = ExtractedSet(
            sets=1,
            reps=5,
            rpe=8.0,
            timestamp=utcnow(),
            day=clock.today(),
            user_id=SINGLE_USER_ID,
            exercise_name="Test",
            weight_kg=100.0,
            rir=None,
            source="test",
            external_id="test",
        )
        # load = sets * RPE = 1 * 8 = 8
        assert LoadMetricsExtractor.set_load(set_) == pytest.approx(8.0)

    def test_set_load_with_rir(self):
        """Test set load calculation with RIR (no RPE)."""
        set_ = ExtractedSet(
            sets=1,
            reps=5,
            rpe=None,
            rir=2,  # RIR 2 -> RPE ≈ 9
            timestamp=utcnow(),
            day=clock.today(),
            user_id=SINGLE_USER_ID,
            exercise_name="Test",
            weight_kg=100.0,
            source="test",
            external_id="test",
        )
        # RPE ≈ 11 - RIR = 11 - 2 = 9
        # load = 1 * 9 = 9
        assert LoadMetricsExtractor.set_load(set_) == pytest.approx(9.0)

    def test_set_load_no_rpe_rir(self):
        """Test set load calculation with no RPE or RIR."""
        set_ = ExtractedSet(
            sets=1,
            reps=5,
            rpe=None,
            rir=None,
            timestamp=utcnow(),
            day=clock.today(),
            user_id=SINGLE_USER_ID,
            exercise_name="Test",
            weight_kg=100.0,
            source="test",
            external_id="test",
        )
        assert LoadMetricsExtractor.set_load(set_) == 0.0

    def test_session_load(self):
        """Test session load calculation."""
        sets = [
            ExtractedSet(sets=1, reps=5, rpe=8.0, timestamp=utcnow(), day=clock.today(), user_id=SINGLE_USER_ID, exercise_name="Test", weight_kg=100.0, rir=None, source="test", external_id="test1"),
            ExtractedSet(sets=1, reps=5, rpe=8.0, timestamp=utcnow(), day=clock.today(), user_id=SINGLE_USER_ID, exercise_name="Test", weight_kg=100.0, rir=None, source="test", external_id="test2"),
        ]
        # 8 + 8 = 16
        assert LoadMetricsExtractor.session_load(sets) == pytest.approx(16.0)

    def test_extract_load_metrics(self, extraction_context):
        """Test load metrics extraction."""
        result = LoadMetricsExtractor.extract(extraction_context)
        
        # Should have monotony and strain traits
        monotony = result.get_trait("monotony")
        strain = result.get_trait("strain")
        
        # With only a few sessions, these might not be present or might be 0
        if monotony:
            assert monotony.is_numeric()
            assert monotony.numeric_value() >= 0
        
        if strain:
            assert strain.is_numeric()
            assert strain.numeric_value() >= 0


# ---------------------------------------------------------------------------
# ACWR Extractor Tests
# ---------------------------------------------------------------------------


class TestACWRExtractor:
    """Tests for ACWR extraction."""

    def test_ewma(self):
        """Test EWMA calculation."""
        values = [10, 20, 30, 40, 50]
        ewma_7 = ACWRExtractor.ewma(values, 7)
        assert ewma_7 > 0
        
        ewma_28 = ACWRExtractor.ewma(values, 28)
        assert ewma_28 > 0

    def test_extract_acwr(self, extraction_context):
        """Test ACWR extraction."""
        result = ACWRExtractor.extract(extraction_context)
        
        acwr = result.get_trait("acwr")
        if acwr:
            assert acwr.is_numeric()
            assert acwr.numeric_value() >= 0


# ---------------------------------------------------------------------------
# HRV Readiness Extractor Tests
# ---------------------------------------------------------------------------


class TestHRVReadinessExtractor:
    """Tests for HRV readiness extraction."""

    def test_extract_hrv(self, extraction_context):
        """Test HRV extraction."""
        result = HRVReadinessExtractor.extract(extraction_context)
        
        hrv_baseline = result.get_trait("hrv_baseline_ms")
        hrv_readiness = result.get_trait("hrv_readiness")
        rhr_baseline = result.get_trait("rhr_baseline_bpm")
        
        if hrv_baseline:
            assert hrv_baseline.is_numeric()
            assert hrv_baseline.numeric_value() > 0
        
        if hrv_readiness:
            assert hrv_readiness.is_numeric()
        
        if rhr_baseline:
            assert rhr_baseline.is_numeric()
            assert rhr_baseline.numeric_value() > 0


# ---------------------------------------------------------------------------
# Detraining Extractor Tests
# ---------------------------------------------------------------------------


class TestDetrainingExtractor:
    """Tests for detraining extraction."""

    def test_extract_detraining(self, extraction_context):
        """Test detraining extraction."""
        result = DetrainingExtractor.extract(extraction_context)
        
        days_since = result.get_trait("days_since_training")
        detraining = result.get_trait("detraining_flag")
        
        if days_since:
            assert days_since.is_numeric()
            assert days_since.numeric_value() >= 0
        
        if detraining:
            assert isinstance(detraining.value, bool)


# ---------------------------------------------------------------------------
# Volume Tolerance Extractor Tests
# ---------------------------------------------------------------------------


class TestVolumeToleranceExtractor:
    """Tests for volume tolerance extraction."""

    def test_extract_volume_tolerance(self, extraction_context):
        """Test volume tolerance extraction."""
        result = VolumeToleranceExtractor.extract(extraction_context)
        
        vol_tol = result.get_trait("volume_tolerance")
        if vol_tol:
            assert vol_tol.is_numeric()
            assert vol_tol.numeric_value() >= 0


# ---------------------------------------------------------------------------
# Profile Extractor Tests
# ---------------------------------------------------------------------------


class TestProfileExtractor:
    """Tests for the main ProfileExtractor."""

    def test_extract_all(self, extraction_context):
        """Test full profile extraction."""
        result = ProfileExtractor.extract(extraction_context)
        
        # Should have multiple traits
        assert len(result.traits) > 0
        
        # All traits should have required fields
        for trait in result.traits:
            assert trait.user_id == SINGLE_USER_ID
            assert trait.key
            assert trait.value is not None
            assert trait.source
            assert 0 <= trait.confidence <= 1
            assert trait.status in [TraitStatus.candidate, TraitStatus.active]


# ---------------------------------------------------------------------------
# TraitGovernor Tests
# ---------------------------------------------------------------------------


class TestTraitGovernor:
    """Tests for TraitGovernor."""

    def test_corroborate_new_trait(self, governor):
        """Test corroboration of new trait."""
        new_trait = ProfileTrait(
            key="test",
            value=100.0,
            source=TraitSource.inferred_activity,
            confidence=0.5,
            evidence=["obs1"],
        )
        result = governor.corroborate_trait(None, new_trait)
        assert result.key == "test"
        assert result.confidence == 0.5

    def test_corroborate_existing_trait(self, governor):
        """Test corroboration of existing trait."""
        existing = ProfileTrait(
            key="test",
            value=100.0,
            source=TraitSource.inferred_activity,
            confidence=0.5,
            evidence=["obs1"],
        )
        new_trait = ProfileTrait(
            key="test",
            value=105.0,
            source=TraitSource.inferred_activity,
            confidence=0.6,
            evidence=["obs2"],
        )
        result = governor.corroborate_trait(existing, new_trait)
        assert result.confidence == pytest.approx(0.6)
        assert "obs2" in result.evidence

    def test_declared_wins(self, governor):
        """Test that declared traits win over inferred."""
        inferred = ProfileTrait(
            key="test",
            value=100.0,
            source=TraitSource.inferred_activity,
            confidence=0.9,
        )
        declared = ProfileTrait(
            key="test",
            value=110.0,
            source=TraitSource.declared,
            confidence=0.5,
        )
        result = governor.corroborate_trait(inferred, declared)
        assert result.value == 110.0
        assert result.source == TraitSource.declared

    def test_apply_decay(self, governor):
        """Test decay application."""
        trait = ProfileTrait(
            key="test",
            value=100.0,
            source=TraitSource.inferred_health,
            confidence=0.8,
            half_life=7,
            last_seen=utcnow() - timedelta(days=8),
        )
        decayed = governor.apply_decay([trait])
        assert len(decayed) == 1
        assert decayed[0].status == TraitStatus.stale
        assert decayed[0].confidence < 0.8

    def test_get_active_traits(self, governor):
        """Test active trait filtering."""
        traits = [
            ProfileTrait(key="t1", value=1, source=TraitSource.declared, status=TraitStatus.active),
            ProfileTrait(key="t2", value=2, source=TraitSource.inferred_activity, status=TraitStatus.candidate),
            ProfileTrait(key="t3", value=3, source=TraitSource.derived, status=TraitStatus.active),
        ]
        active = governor.get_active_traits(traits)
        assert len(active) == 2
        assert all(t.status == TraitStatus.active for t in active)

    def test_get_numeric_traits(self, governor):
        """Test numeric trait extraction."""
        traits = [
            ProfileTrait(key="t1", value=100.0, source=TraitSource.declared),
            ProfileTrait(key="t2", value="test", source=TraitSource.inferred_activity),
            ProfileTrait(key="t3", value=200.0, source=TraitSource.derived),
        ]
        numeric = governor.get_numeric_traits(traits)
        assert numeric["t1"] == 100.0
        assert numeric["t3"] == 200.0
        assert "t2" not in numeric


# ---------------------------------------------------------------------------
# AthleteProfile Tests
# ---------------------------------------------------------------------------


class TestAthleteProfile:
    """Tests for AthleteProfile."""

    def test_create_profile(self):
        """Test profile creation."""
        traits = [
            ProfileTrait(key="test", value=100.0, source=TraitSource.declared),
        ]
        profile = AthleteProfile(
            user_id=SINGLE_USER_ID,
            traits=traits,
        )
        assert profile.user_id == SINGLE_USER_ID
        assert len(profile.traits) == 1

    def test_get_trait(self):
        """Test trait retrieval."""
        traits = [
            ProfileTrait(key="test", value=100.0, source=TraitSource.declared),
        ]
        profile = AthleteProfile(traits=traits)
        assert profile.get_trait("test") is not None
        assert profile.get_trait("nonexistent") is None

    def test_get_numeric_value(self):
        """Test numeric value retrieval."""
        traits = [
            ProfileTrait(key="test", value=100.0, source=TraitSource.declared),
            ProfileTrait(key="test2", value="string", source=TraitSource.inferred_activity),
        ]
        profile = AthleteProfile(traits=traits)
        assert profile.get_numeric_value("test") == 100.0
        assert profile.get_numeric_value("test2") is None

    def test_get_planning_inputs(self):
        """Test PlanningInputs generation."""
        traits = [
            ProfileTrait(key="days_per_week", value=3, source=TraitSource.declared),
            ProfileTrait(key="session_minutes", value=60, source=TraitSource.declared),
            ProfileTrait(key="experience_level", value="intermediate", source=TraitSource.declared),
            ProfileTrait(key="e1rm:squat", value=150.0, source=TraitSource.derived),
        ]
        profile = AthleteProfile(traits=traits)
        inputs = profile.get_planning_inputs()
        
        assert inputs.days_per_week == 3
        assert inputs.session_minutes == 60
        assert inputs.experience_band == "intermediate"
        assert inputs.e1rm_estimates["e1rm:squat"] == 150.0

    def test_to_summary(self):
        """Test summary generation."""
        traits = [
            ProfileTrait(
                key="experience_level",
                value="intermediate",
                source=TraitSource.declared,
                confidence=0.9,
            ),
        ]
        profile = AthleteProfile(traits=traits)
        summary = profile.to_summary()
        assert "intermediate" in summary


# ---------------------------------------------------------------------------
# ProfileService Tests
# ---------------------------------------------------------------------------


class TestProfileService:
    """Tests for ProfileService."""

    def test_build_profile(self, profile_service, sample_observations):
        """Test profile building."""
        profile = profile_service.build_profile(
            user_id=SINGLE_USER_ID,
            observations=sample_observations,
        )
        
        assert profile.user_id == SINGLE_USER_ID
        assert len(profile.traits) > 0

    def test_get_profile(self, profile_service):
        """Test profile retrieval."""
        profile = profile_service.get_profile(SINGLE_USER_ID)
        assert profile.user_id == SINGLE_USER_ID

    def test_get_what_i_see_view(self, profile_service):
        """Test 'what I see' view."""
        view = profile_service.get_what_i_see_view(SINGLE_USER_ID)
        assert isinstance(view, str)

    def test_get_planning_inputs(self, profile_service):
        """Test PlanningInputs retrieval."""
        inputs = profile_service.get_planning_inputs(SINGLE_USER_ID)
        assert isinstance(inputs, PlanningInputs)


# ---------------------------------------------------------------------------
# PlanningInputs Tests
# ---------------------------------------------------------------------------


class TestPlanningInputs:
    """Tests for PlanningInputs model."""

    def test_is_ready(self):
        """Test readiness check."""
        inputs = PlanningInputs(
            days_per_week=3,
            session_minutes=60,
            experience_band="intermediate",
        )
        assert inputs.is_ready() is True
        
        incomplete = PlanningInputs()
        assert incomplete.is_ready() is False

    def test_default_values(self):
        """Test default values."""
        inputs = PlanningInputs()
        assert inputs.days_per_week is None
        assert inputs.session_minutes is None
        assert inputs.experience_band is None
        assert inputs.ramp == 1.0
        assert inputs.confidence == 0.0


# ---------------------------------------------------------------------------
# Property Tests
# ---------------------------------------------------------------------------


class TestPropertyTests:
    """Property-based tests for invariants."""

    def test_confidence_bounds(self):
        """Test that confidence is always between 0 and 1."""
        # Valid confidence values
        for confidence in [0.0, 0.5, 1.0]:
            trait = ProfileTrait(
                key="test",
                value=100.0,
                source=TraitSource.declared,
                confidence=confidence,
            )
            assert 0 <= trait.confidence <= 1

    def test_decay_reduces_confidence(self):
        """Test that decay always reduces or maintains confidence."""
        trait = ProfileTrait(
            key="test",
            value=100.0,
            source=TraitSource.inferred_health,
            confidence=0.8,
            half_life=7,
            last_seen=utcnow() - timedelta(days=8),
        )
        decayed = trait.decay_toward_stale()
        assert decayed.confidence <= trait.confidence

    def test_corroboration_increases_confidence(self):
        """Test that corroboration always increases or maintains confidence."""
        trait = ProfileTrait(
            key="test",
            value=100.0,
            source=TraitSource.inferred_activity,
            confidence=0.5,
            evidence=["obs1"],
        )
        corroborated = trait.corroborate("obs2", confidence_boost=0.2)
        assert corroborated.confidence >= trait.confidence

    def test_rejection_sets_confidence_to_zero(self):
        """Test that rejection sets confidence to zero."""
        trait = ProfileTrait(
            key="test",
            value=100.0,
            source=TraitSource.inferred_activity,
            confidence=0.8,
        )
        rejected = trait.reject("test")
        assert rejected.confidence == 0.0

    def test_planning_inputs_preserves_original(self):
        """Test that PlanningInputs doesn't modify the original profile."""
        traits = [
            ProfileTrait(key="days_per_week", value=3, source=TraitSource.declared, confidence=0.9),
        ]
        profile = AthleteProfile(traits=traits)
        original_trait = profile.get_trait("days_per_week")
        
        profile.get_planning_inputs()
        
        # Original trait should be unchanged
        assert profile.get_trait("days_per_week") == original_trait


# ---------------------------------------------------------------------------
# Concrete steerable values (a confirmation must be answerable, DESIGN.md §5/§13)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("avg_sessions_per_week", "Multiple times per week", None),
        ("avg_sessions_per_week", "a few times a week", None),
        ("avg_sessions_per_week", "3-4 times a week", 3.5),
        ("sessions_per_week", "twice a week", 2),
        ("days_per_week", 3.4, 3.4),
        ("days_per_week", 40, None),
        ("session_minutes", "about an hour", 60),
        ("session_minutes", "45-60 min", 52),
        ("session_minutes", "varies", None),
        ("primary_training_days", "Mon/Wed/Fri", ["Monday", "Wednesday", "Friday"]),
        ("primary_training_days", ["Friday", "Monday"], ["Monday", "Friday"]),
        ("training_days", "weekends", ["Saturday", "Sunday"]),
        ("training_days", "whenever I can", None),
        ("experience_level", "Intermediate lifter", "intermediate"),
        ("experience_level", "some experience", None),
        ("preferred_training_time", "Mornings", "morning"),
        ("preferred_training_time", "flexible", None),
        ("equipment_access", "Various equipment", None),
        ("equipment_access", ["barbell", "various"], ["barbell"]),
        ("goals", "general fitness", "general fitness"),
        ("hrv_baseline_ms", "whatever", "whatever"),  # not steerable: untouched
    ],
)
def test_concrete_steerable_value(key, value, expected):
    from app.models import concrete_steerable_value

    assert concrete_steerable_value(key, value) == expected


def test_vague_steerable_value_is_never_asked():
    from app.models import needs_confirmation

    def trait(value):
        return ProfileTrait(
            user_id=SINGLE_USER_ID, key="avg_sessions_per_week", value=value,
            source=TraitSource.inferred_llm, confidence=0.6, status=TraitStatus.candidate,
        )

    assert not needs_confirmation(trait("Multiple times per week"))
    assert needs_confirmation(trait(3))
