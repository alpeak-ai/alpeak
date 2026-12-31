"""Deterministic feature extractors (DESIGN.md §5, §10).

All numeric feature extraction is owned by deterministic code. The LLM proposes;
the extractor disposes. These are pure functions with no I/O, no LLM, no clock,
no randomness.

Extractors consume normalized observations and produce ProfileTrait instances with
proper source, confidence, and evidence tracking.

Observation structure:
- Activity observations: payload contains ActivitySummary data
- For sets: payload["type"] == "set" with exercise_name, reps, weight_kg, rpe, rir
- Health observations: payload contains metric, value, unit
- Body observations: payload contains metric, value, unit
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, ClassVar

from app.models import (
    TRAIT_HALF_LIVES,
    Observation,
    ObservationKind,
    ProfileTrait,
    TraitSource,
    TraitStatus,
    utcnow,
)
from app.models.profile import WEEKDAYS, is_confirmable_key

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Epley formula: 1RM = w * (1 + r/30)
# Brzycki formula: 1RM = w / (1.0278 - 0.0278 * r)
# We use the mean of both for robustness

# sRPE load constants
SRPE_LOAD_FACTOR = 1.0  # Arbitrary units per RPE point per set

# ACWR constants
ACWR_ACUTE_WINDOW = 7  # days
ACWR_CHRONIC_WINDOW = 28  # days
ACWR_UPPER_THRESHOLD = 1.5  # ACWR > 1.5 may indicate injury risk
ACWR_LOWER_THRESHOLD = 0.8  # ACWR < 0.8 may indicate detraining

# Detraining bands (days since last session)
DETRAINING_BAND_1 = 7  # 1 week - start conservative ramp
DETRAINING_BAND_2 = 14  # 2 weeks - more conservative
DETRAINING_BAND_3 = 21  # 3+ weeks - significant detraining

# Volume tolerance: p90 of sets/session while RPE is stable
VOLUME_TOLERANCE_RPE_THRESHOLD = 7.0  # RPE at or below this is "stable"

# Minimum qualifying sets for e1RM estimation
MIN_QUALIFYING_SETS = 2
# e1RM reflects current capacity: only sets this recent (relative to the exercise's latest
# set) count toward the estimate.
E1RM_RECENT_DAYS = 28


# ---------------------------------------------------------------------------
# Helper types
# ---------------------------------------------------------------------------

@dataclass
class ExtractedSet:
    """A performed set extracted from an observation payload."""
    user_id: str
    exercise_name: str | None
    sets: int | None
    reps: int | None
    weight_kg: float | None
    rpe: float | None
    rir: int | None
    timestamp: datetime
    day: date
    source: str
    external_id: str
    seconds: int | None = None  # how long a timed set lasted


@dataclass
class ExtractionContext:
    """Context passed to all extractors.

    Contains all observations needed for extraction. Injected to keep
    extractors pure (no I/O, no global state).
    """

    user_id: str
    observations: list[Observation]
    as_of: datetime = field(default_factory=utcnow)
    
    # Cached extracted sets
    _extracted_sets: list[ExtractedSet] | None = field(default=None, repr=False)
    
    @property
    def extracted_sets(self) -> list[ExtractedSet]:
        if self._extracted_sets is None:
            self._extracted_sets = self._extract_sets()
        return self._extracted_sets
    
    def _extract_sets(self) -> list[ExtractedSet]:
        """Extract performed sets from activity observations.
        
        Looks for observations where payload["type"] == "set".
        """
        from app.data.exercise_db import current_name
        from app.data.observation import superseded_set_ids

        sets = []
        replaced = superseded_set_ids(self.observations)
        for obs in self.observations:
            if obs.kind == ObservationKind.activity and obs.external_id not in replaced:
                payload = obs.payload
                if payload.get("type") == "set":
                    name = payload.get("exercise_name")
                    set_data = ExtractedSet(
                        user_id=obs.user_id,
                        exercise_name=current_name(name) if name else name,
                        sets=1,  # Each observation represents one set
                        reps=payload.get("reps"),
                        weight_kg=payload.get("weight_kg"),
                        rpe=payload.get("rpe"),
                        rir=payload.get("rir"),
                        timestamp=obs.timestamp,
                        day=obs.day,
                        source=obs.source,
                        external_id=obs.external_id,
                        seconds=payload.get("duration_seconds"),
                    )
                    sets.append(set_data)
        return sets


@dataclass
class ExtractedTraits:
    """Collection of traits extracted from observations."""

    traits: list[ProfileTrait] = field(default_factory=list)
    planning_inputs: dict[str, Any] = field(default_factory=dict)
    # Extractors that raised (and were skipped) — surfaced as sync warnings.
    failed: list[str] = field(default_factory=list)
    
    def add_trait(self, trait: ProfileTrait) -> None:
        self.traits.append(trait)
    
    def get_trait(self, key: str) -> ProfileTrait | None:
        for trait in self.traits:
            if trait.key == key:
                return trait
        return None
    
    def get_numeric_trait(self, key: str) -> float | None:
        trait = self.get_trait(key)
        if trait and trait.is_numeric():
            return trait.numeric_value()
        return None


# ---------------------------------------------------------------------------
# e1RM Extractor
# ---------------------------------------------------------------------------

class E1RMExtractor:
    """Extract e1RM estimates from performed sets (DESIGN.md §5).

    Uses Epley and Brzycki formulas and takes the mean. Only considers
    qualifying sets (reps ≤ 10, RIR known or RPE known).
    """

    @staticmethod
    def epley(reps: int, weight_kg: float) -> float:
        """Epley formula: 1RM = w * (1 + r/30)."""
        if reps <= 0 or weight_kg <= 0:
            return 0.0
        return weight_kg * (1 + reps / 30)

    @staticmethod
    def brzycki(reps: int, weight_kg: float) -> float:
        """Brzycki formula: 1RM = w / (1.0278 - 0.0278 * r)."""
        if reps <= 0 or weight_kg <= 0:
            return 0.0
        denominator = 1.0278 - 0.0278 * reps
        if denominator <= 0:
            return 0.0
        return weight_kg / denominator

    @staticmethod
    def estimate_1rm(reps: int, weight_kg: float) -> float:
        """Estimate 1RM using mean of Epley and Brzycki formulas."""
        epley = E1RMExtractor.epley(reps, weight_kg)
        brzycki = E1RMExtractor.brzycki(reps, weight_kg)
        return (epley + brzycki) / 2

    @staticmethod
    def is_qualifying_set(extracted_set: ExtractedSet) -> bool:
        """Check if a set qualifies for e1RM estimation.

        Qualifying criteria (DESIGN.md §5):
        - reps ≤ 10
        - RIR known OR RPE known
        - weight_kg > 0
        """
        return (
            extracted_set.reps is not None
            and extracted_set.reps > 0
            and extracted_set.reps <= 10
            and extracted_set.weight_kg is not None
            and extracted_set.weight_kg > 0
            and (extracted_set.rir is not None or extracted_set.rpe is not None)
        )

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        """Extract e1RM estimates from performed sets.

        Groups sets by exercise and computes the mean e1RM across qualifying sets.
        """
        results = ExtractedTraits()
        
        # Group qualifying sets by exercise
        exercise_sets: dict[str, list[ExtractedSet]] = defaultdict(list)
        for s in ctx.extracted_sets:
            if E1RMExtractor.is_qualifying_set(s):
                exercise_name = s.exercise_name or "unknown"
                exercise_sets[exercise_name].append(s)
        
        # For each exercise, the mean e1RM over its *recent* qualifying sets: the last
        # E1RM_RECENT_DAYS before that exercise's latest set. Averaging the whole 12-month
        # window would read a progressing lifter ~10 % below their current capacity.
        for exercise_name, all_sets in exercise_sets.items():
            if len(all_sets) < MIN_QUALIFYING_SETS:
                continue
            latest = max(s.day for s in all_sets)
            sets = [s for s in all_sets if (latest - s.day).days < E1RM_RECENT_DAYS]
            if len(sets) < MIN_QUALIFYING_SETS:
                sets = sorted(all_sets, key=lambda s: s.day)[-MIN_QUALIFYING_SETS:]

            e1rms = [E1RMExtractor.estimate_1rm(s.reps or 0, s.weight_kg or 0.0) for s in sets]
            mean_e1rm = sum(e1rms) / len(e1rms)
            
            # Create trait
            # Use exercise name as key
            key = f"e1rm:{exercise_name.lower().replace(' ', '_')}"
            
            trait = ProfileTrait(
                user_id=ctx.user_id,
                key=key,
                value=round(mean_e1rm, 2),
                source=TraitSource.derived,
                confidence=min(0.9, 0.4 + len(sets) * 0.1),  # More sets = higher confidence
                evidence=[s.external_id for s in sets],
                first_seen=min(s.timestamp for s in sets),
                last_seen=max(s.timestamp for s in sets),
                half_life=TRAIT_HALF_LIVES.get("e1rm", 7),
                status=TraitStatus.active if len(sets) >= 3 else TraitStatus.candidate,
                metadata={"exercise": exercise_name, "n_sets": len(sets)},
            )
            results.add_trait(trait)
            
            # Also add to planning inputs
            results.planning_inputs[key] = mean_e1rm
        
        return results


# ---------------------------------------------------------------------------
# Load Metrics Extractor
# ---------------------------------------------------------------------------

class LoadMetricsExtractor:
    """Extract session load, weekly load, monotony, strain (DESIGN.md §5).

    Uses sRPE models (Foster): load = sets * RPE.
    """

    @staticmethod
    def set_load(extracted_set: ExtractedSet) -> float:
        """Calculate load for a single set: sets * RPE.

        If RPE is not available but RIR is, estimate RPE from RIR.
        """
        rpe = extracted_set.rpe
        if rpe is None and extracted_set.rir is not None:
            # Estimate RPE from RIR: RPE ≈ 11 - RIR
            rpe = 11 - extracted_set.rir
        
        if rpe is None or rpe <= 0:
            return 0.0
        
        # Each observation represents one set, so sets = 1
        return 1 * rpe

    @staticmethod
    def session_load(session_sets: list[ExtractedSet]) -> float:
        """Calculate total load for a session."""
        return sum(LoadMetricsExtractor.set_load(s) for s in session_sets)

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        """Extract load metrics from performed sets."""
        results = ExtractedTraits()
        
        # Group sets by day (session)
        sessions: dict[date, list[ExtractedSet]] = defaultdict(list)
        for s in ctx.extracted_sets:
            sessions[s.day].append(s)
        
        # Calculate per-session load
        session_loads: dict[date, float] = {}
        for day, sets in sessions.items():
            session_loads[day] = LoadMetricsExtractor.session_load(sets)
        
        # Calculate weekly load (sum of session loads in each week)
        weekly_loads: dict[int, float] = defaultdict(float)  # year-week -> load
        for day, load in session_loads.items():
            year, week, _ = day.isocalendar()
            weekly_loads[(year, week)] += load
        
        # Calculate monotony and strain
        # Monotony = mean weekly load / SD of weekly load
        # Strain = sum of (weekly load - mean weekly load)^2 / mean weekly load
        if weekly_loads:
            loads = list(weekly_loads.values())
            mean_load = sum(loads) / len(loads)
            
            if len(loads) > 1:
                variance = sum((l - mean_load) ** 2 for l in loads) / len(loads)
                std_load = math.sqrt(variance)
                monotony = mean_load / std_load if std_load > 0 else 0.0
                strain = sum((l - mean_load) ** 2 for l in loads) / mean_load if mean_load > 0 else 0.0
            else:
                monotony = 0.0
                strain = 0.0
            
            results.add_trait(ProfileTrait(
                user_id=ctx.user_id,
                key="monotony",
                value=round(monotony, 2),
                source=TraitSource.derived,
                confidence=0.8 if len(loads) >= 4 else 0.5,
                evidence=[f"week_{y}_{w}" for y, w in weekly_loads],
                half_life=14,
                status=TraitStatus.active if len(loads) >= 4 else TraitStatus.candidate,
            ))
            
            results.add_trait(ProfileTrait(
                user_id=ctx.user_id,
                key="strain",
                value=round(strain, 2),
                source=TraitSource.derived,
                confidence=0.8 if len(loads) >= 4 else 0.5,
                evidence=[f"week_{y}_{w}" for y, w in weekly_loads],
                half_life=14,
                status=TraitStatus.active if len(loads) >= 4 else TraitStatus.candidate,
            ))
        
        return results


# ---------------------------------------------------------------------------
# ACWR Extractor
# ---------------------------------------------------------------------------

class ACWRExtractor:
    """Extract Acute:Chronic Workload Ratio (DESIGN.md §5).

    ACWR = EWMA(7) / EWMA(28) of session load.
    """

    @staticmethod
    def ewma(values: list[float], window: int, alpha: float | None = None) -> float:
        """Calculate Exponentially Weighted Moving Average.

        If alpha is not provided, it's calculated as 2 / (window + 1).
        """
        if not values:
            return 0.0
        
        if alpha is None:
            alpha = 2 / (window + 1)
        
        # Simple EWMA: start with first value, then iteratively apply
        ewma_value = values[0]
        for v in values[1:]:
            ewma_value = alpha * v + (1 - alpha) * ewma_value
        
        return ewma_value

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        """Extract ACWR from session loads."""
        results = ExtractedTraits()
        
        # Get session loads sorted by date
        sessions: dict[date, list[ExtractedSet]] = defaultdict(list)
        for s in ctx.extracted_sets:
            sessions[s.day].append(s)
        
        session_loads = []
        for day in sorted(sessions.keys()):
            load = LoadMetricsExtractor.session_load(sessions[day])
            session_loads.append(load)
        
        if len(session_loads) < 7:
            # Not enough data for ACWR
            return results
        
        # Use last 28 days of data
        recent_loads = session_loads[-28:]
        
        if len(recent_loads) < 7:
            return results
        
        # Calculate EWMA(7) and EWMA(28)
        acute_ewma = ACWRExtractor.ewma(recent_loads[-7:], 7)
        chronic_ewma = ACWRExtractor.ewma(recent_loads, 28)
        
        if chronic_ewma > 0:
            acwr = acute_ewma / chronic_ewma
        else:
            acwr = 0.0
        
        # Determine status based on ACWR value
        if acwr > ACWR_UPPER_THRESHOLD or acwr < ACWR_LOWER_THRESHOLD:
            status = TraitStatus.active
            confidence = 0.9
        else:
            status = TraitStatus.active
            confidence = 0.7
        
        results.add_trait(ProfileTrait(
            user_id=ctx.user_id,
            key="acwr",
            value=round(acwr, 2),
            source=TraitSource.derived,
            confidence=confidence,
            evidence=[f"load_{i}" for i in range(len(recent_loads))],
            half_life=7,
            status=status,
            metadata={"acute_ewma": acute_ewma, "chronic_ewma": chronic_ewma},
        ))
        
        # Add to planning inputs
        results.planning_inputs["acwr"] = acwr
        
        return results


# ---------------------------------------------------------------------------
# HRV/RHR Readiness Extractor
# ---------------------------------------------------------------------------

class HRVReadinessExtractor:
    """Extract HRV/RHR readiness metrics (DESIGN.md §5).

    Readiness = lnRMSSD 7-day mean vs 28-day baseline, in baseline-SD units.
    """

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        """Extract HRV/RHR readiness from health observations."""
        results = ExtractedTraits()
        
        # Filter HRV samples from health observations
        hrv_values: list[tuple[date, float]] = []
        rhr_values: list[tuple[date, float]] = []
        
        for obs in ctx.observations:
            if obs.kind == ObservationKind.health:
                payload = obs.payload
                metric = payload.get("metric")
                value = payload.get("value")
                
                if metric == "hrv" and value is not None:
                    hrv_values.append((obs.day, float(value)))
                elif metric == "resting_heart_rate" and value is not None:
                    rhr_values.append((obs.day, float(value)))
        
        # Sort by date
        hrv_values.sort(key=lambda x: x[0])
        rhr_values.sort(key=lambda x: x[0])
        
        # Extract HRV baseline and readiness
        if len(hrv_values) >= 7:
            recent_hrv = hrv_values[-28:]
            
            if len(recent_hrv) >= 7:
                # Calculate 7-day and 28-day means
                hrv_7day = [v for _, v in recent_hrv[-7:]]
                hrv_28day = [v for _, v in recent_hrv]
                
                mean_7 = sum(hrv_7day) / len(hrv_7day)
                mean_28 = sum(hrv_28day) / len(hrv_28day)
                
                # Calculate standard deviation of 28-day baseline
                if len(hrv_28day) > 1:
                    variance = sum((v - mean_28) ** 2 for v in hrv_28day) / len(hrv_28day)
                    std_28 = math.sqrt(variance)
                else:
                    std_28 = 0.0
                
                # Readiness in baseline-SD units
                if std_28 > 0:
                    hrv_readiness = (mean_7 - mean_28) / std_28
                else:
                    hrv_readiness = 0.0
                
                results.add_trait(ProfileTrait(
                    user_id=ctx.user_id,
                    key="hrv_baseline_ms",
                    value=round(mean_28, 2),
                    source=TraitSource.inferred_health,
                    confidence=0.8 if len(hrv_28day) >= 14 else 0.6,
                    evidence=[f"hrv_{d}" for d, _ in recent_hrv],
                    half_life=TRAIT_HALF_LIVES.get("hrv_baseline_ms", 7),
                    status=TraitStatus.active if len(hrv_28day) >= 14 else TraitStatus.candidate,
                ))
                
                results.add_trait(ProfileTrait(
                    user_id=ctx.user_id,
                    key="hrv_readiness",
                    value=round(hrv_readiness, 2),
                    source=TraitSource.derived,
                    confidence=0.8 if len(hrv_28day) >= 14 else 0.6,
                    evidence=[f"hrv_{d}" for d, _ in recent_hrv],
                    half_life=1,
                    status=TraitStatus.active if len(hrv_28day) >= 14 else TraitStatus.candidate,
                ))
        
        # Extract RHR baseline
        if len(rhr_values) >= 7:
            recent_rhr = rhr_values[-28:]
            rhr_values_28 = [v for _, v in recent_rhr]
            mean_rhr = sum(rhr_values_28) / len(rhr_values_28)
            
            results.add_trait(ProfileTrait(
                user_id=ctx.user_id,
                key="rhr_baseline_bpm",
                value=round(mean_rhr, 2),
                source=TraitSource.inferred_health,
                confidence=0.8 if len(rhr_values_28) >= 14 else 0.6,
                evidence=[f"rhr_{d}" for d, _ in recent_rhr],
                half_life=TRAIT_HALF_LIVES.get("rhr_baseline_bpm", 7),
                status=TraitStatus.active if len(rhr_values_28) >= 14 else TraitStatus.candidate,
            ))
        
        return results


# ---------------------------------------------------------------------------
# Detraining Extractor
# ---------------------------------------------------------------------------

class DetrainingExtractor:
    """Extract detraining flag and days since last training (DESIGN.md §5)."""

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        """Extract detraining-related traits."""
        results = ExtractedTraits()
        
        # Training days: days with performed sets, plus strength activities recorded without
        # per-set data (the watch knows the athlete trained even when no sets were logged).
        training_days = sorted(
            {s.day for s in ctx.extracted_sets}
            | {
                obs.day
                for obs in ctx.observations
                if obs.kind == ObservationKind.activity
                and obs.payload.get("type") != "set"
                and str(getattr(obs.payload.get("kind"), "value", obs.payload.get("kind")))
                == "strength"
            }
        )

        if not training_days:
            # No strength training on record: nothing to measure. An unknown is the absence
            # of a trait, never a trait holding None — ProfileTrait rejects a null value, and
            # the profile only states what the data shows (§5).
            return results
        
        # Calculate days since last training
        last_training = max(training_days)
        days_since = (ctx.as_of.date() - last_training).days
        
        results.add_trait(ProfileTrait(
            user_id=ctx.user_id,
            key="days_since_training",
            value=days_since,
            source=TraitSource.derived,
            confidence=1.0,
            evidence=[f"training_{d.isoformat()}" for d in training_days[-5:]],
            half_life=1,
            status=TraitStatus.active,
        ))
        
        # Determine detraining flag
        detraining_flag = False
        ramp = 1.0
        
        if days_since >= DETRAINING_BAND_3:
            detraining_flag = True
            ramp = 0.5  # Significant detraining
        elif days_since >= DETRAINING_BAND_2:
            detraining_flag = True
            ramp = 0.7
        elif days_since >= DETRAINING_BAND_1:
            detraining_flag = True
            ramp = 0.85
        
        results.add_trait(ProfileTrait(
            user_id=ctx.user_id,
            key="detraining_flag",
            value=detraining_flag,
            source=TraitSource.derived,
            confidence=1.0,
            evidence=[f"training_{d.isoformat()}" for d in training_days[-5:]],
            half_life=7,
            status=TraitStatus.active,
        ))
        
        # Add ramp to planning inputs
        results.planning_inputs["ramp"] = ramp
        results.planning_inputs["detraining_flag"] = detraining_flag
        
        return results


# ---------------------------------------------------------------------------
# Adherence Extractor
# ---------------------------------------------------------------------------

class AdherenceExtractor:
    """Extract adherence and consistency metrics (DESIGN.md §5)."""

    @staticmethod
    def extract(ctx: ExtractionContext, planned_dates: list[date] | None = None) -> ExtractedTraits:
        """Extract adherence-related traits."""
        results = ExtractedTraits()
        
        # Get all performed session dates
        performed_dates = {s.day for s in ctx.extracted_sets}
        
        # If we have planned dates, calculate adherence
        if planned_dates:
            planned_set = set(planned_dates)
            completed = planned_set & performed_dates
            adherence = len(completed) / len(planned_set) if planned_set else 0.0
            
            results.add_trait(ProfileTrait(
                user_id=ctx.user_id,
                key="adherence",
                value=round(adherence, 2),
                source=TraitSource.derived,
                confidence=0.9 if len(planned_set) >= 4 else 0.5,
                evidence=list(planned_set | performed_dates),
                half_life=14,
                status=TraitStatus.active if len(planned_set) >= 4 else TraitStatus.candidate,
            ))
            
            # Add to planning inputs
            results.planning_inputs["adherence"] = adherence
        
        return results


# ---------------------------------------------------------------------------
# Volume Tolerance Extractor
# ---------------------------------------------------------------------------

class VolumeToleranceExtractor:
    """Extract volume tolerance (DESIGN.md §5).

    p90 sets/session and weekly sets/muscle while RPE stable.
    """

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        """Extract volume tolerance traits."""
        results = ExtractedTraits()
        
        # Group sets by session (day)
        sessions: dict[date, list[ExtractedSet]] = defaultdict(list)
        for s in ctx.extracted_sets:
            sessions[s.day].append(s)
        
        # Calculate sets per session
        session_set_counts = [len(sets) for sets in sessions.values()]
        
        if session_set_counts:
            # Calculate p90
            session_set_counts_sorted = sorted(session_set_counts)
            p90_idx = int(len(session_set_counts_sorted) * 0.9)
            p90_sets = session_set_counts_sorted[min(p90_idx, len(session_set_counts_sorted) - 1)]
            
            # Filter to sessions with stable RPE (≤ 7)
            stable_session_sets = []
            for sets in sessions.values():
                avg_rpe = sum(s.rpe or 0 for s in sets) / len(sets) if sets else 0
                if avg_rpe <= VOLUME_TOLERANCE_RPE_THRESHOLD:
                    stable_session_sets.append(len(sets))
            
            if stable_session_sets:
                stable_p90_idx = int(len(stable_session_sets) * 0.9)
                stable_p90 = sorted(stable_session_sets)[
                    min(stable_p90_idx, len(stable_session_sets) - 1)
                ]
                
                results.add_trait(ProfileTrait(
                    user_id=ctx.user_id,
                    key="volume_tolerance",
                    value=stable_p90,
                    source=TraitSource.derived,
                    confidence=0.8 if len(stable_session_sets) >= 5 else 0.5,
                    evidence=[f"session_{d}" for d in sessions],
                    half_life=TRAIT_HALF_LIVES.get("volume_tolerance", 14),
                    status=TraitStatus.active if len(stable_session_sets) >= 5 else TraitStatus.candidate,
                    metadata={"p90_all_sessions": p90_sets},
                ))
                
                # Add to planning inputs
                results.planning_inputs["volume_tolerance"] = stable_p90
        
        return results


# ---------------------------------------------------------------------------
# Deep Garmin Analysis Extractors (Phase 2)
# ---------------------------------------------------------------------------
#
# These describe the athlete's training in the terms the planner and coach plan with:
# how often (sessions/week, consistency, weekdays), how much (sets/session, weekly sets per
# movement pattern, patterns left untrained) and which lifts they know. Per-exercise
# counts are raw data, not traits: the coach reads them on demand through the
# `get_training_history` tool (app/coach/training_history.py), never from the profile.

# Recent window the habit traits describe: what the athlete does now, not a year ago.
RECENT_WEEKS = 12

# Movement patterns the profile reports volume for, in display order. A coarse version of
# the catalog's MovementPattern (push/pull not split horizontal/vertical): enough for the
# coach to see what is trained and what is missing.
PATTERNS: tuple[str, ...] = ("squat", "hinge", "lunge", "push", "pull", "core", "carry", "isolation")
# The big patterns a balanced strength plan covers every week.
MAIN_PATTERNS: tuple[str, ...] = ("squat", "hinge", "push", "pull")
# A main pattern under this many sets a week, while the athlete lifts regularly, is untrained.
UNDERTRAINED_WEEKLY_SETS = 1.0
REGULAR_LIFTER_WEEKLY_SETS = 6.0

# Order matters: the first rule whose words appear in the name wins ("split squat" is a
# lunge, "romanian deadlift" a hinge, "lateral raise" isolation, "leg raise" core).
_PATTERN_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("lunge", ("lunge", "split squat", "step up", "step-up", "bulgarian")),
    ("core", ("plank", "crunch", "sit up", "sit-up", "situp", "ab wheel", "rollout", "leg raise",
              "knee raise", "dead bug", "hollow", "russian twist", "woodchop", "pallof", "v-up",
              "mountain climber", "abs", "core")),
    ("hinge", ("deadlift", "rdl", "hip thrust", "good morning", "glute bridge", "swing",
               "back extension", "hyperextension", "pull through", "clean", "snatch")),
    ("squat", ("squat", "leg press", "hack")),
    ("carry", ("carry", "farmer", "suitcase")),
    ("isolation", ("curl", "tricep", "triceps", "pushdown", "skull", "kickback", "lateral raise",
                   "front raise", "rear delt", "reverse fly", "fly", "flye", "pec deck",
                   "leg extension", "calf", "shrug", "wrist", "adductor", "abductor")),
    ("pull", ("row", "pull up", "pull-up", "pullup", "chin up", "chin-up", "chinup",
              "pulldown", "pull down", "face pull", "pullover")),
    ("push", ("bench", "press", "push up", "push-up", "pushup", "dip")),
)


def movement_pattern(exercise_name: str | None) -> str | None:
    """Coarse movement pattern of an exercise name (see PATTERNS), or None if unknown."""
    if not exercise_name:
        return None
    name = exercise_name.lower().replace("_", " ")
    for pattern, words in _PATTERN_RULES:
        if any(w in name for w in words):
            return pattern
    return None


def recent_window(days: list[date], weeks: int = RECENT_WEEKS) -> tuple[date, date, int]:
    """(start, end, n_weeks) of the recent window over training days: the `weeks` weeks up
    to the last training day, or since the first one when the history is shorter. A break
    after the last session is the detraining extractor's business, not a frequency change."""
    end = max(days)
    start = max(min(days), date.fromordinal(end.toordinal() - weeks * 7 + 1))
    n_weeks = max(1, math.ceil(((end - start).days + 1) / 7))
    return start, end, n_weeks


class ExercisePreferenceExtractor:
    """The lifts the athlete knows: their most-trained exercises over the recent window.

    One trait (`preferred_exercises`), ranked by how many sessions included the exercise.
    Per-exercise counts stay in its metadata and in the coach's `get_training_history` tool."""

    TOP_N: ClassVar[int] = 5
    MIN_SESSIONS: ClassVar[int] = 2

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        results = ExtractedTraits()
        sets = [s for s in ctx.extracted_sets if s.exercise_name]
        if not sets:
            return results
        start, _, _ = recent_window([s.day for s in sets])
        recent = [s for s in sets if s.day >= start]

        days_by_ex: dict[str, set[date]] = defaultdict(set)
        sets_by_ex: dict[str, int] = defaultdict(int)
        for s in recent:
            name = s.exercise_name or ""
            days_by_ex[name].add(s.day)
            sets_by_ex[name] += 1
        ranked = sorted(
            (ex for ex in days_by_ex if len(days_by_ex[ex]) >= ExercisePreferenceExtractor.MIN_SESSIONS),
            key=lambda ex: (len(days_by_ex[ex]), sets_by_ex[ex]), reverse=True,
        )[: ExercisePreferenceExtractor.TOP_N]
        if not ranked:
            return results

        results.add_trait(ProfileTrait(
            user_id=ctx.user_id,
            key="preferred_exercises",
            value=ranked,
            source=TraitSource.inferred_activity,
            confidence=min(0.9, 0.5 + len(ranked) * 0.08),
            evidence=[f"{ex}: {len(days_by_ex[ex])} sessions" for ex in ranked],
            first_seen=min(min(days_by_ex[ex]) for ex in ranked),
            last_seen=max(max(days_by_ex[ex]) for ex in ranked),
            half_life=TRAIT_HALF_LIVES.get("preferred_exercises", 30),
            status=TraitStatus.active if len(ranked) >= 3 else TraitStatus.candidate,
            metadata={"sessions": {ex: len(days_by_ex[ex]) for ex in ranked}},
        ))
        results.planning_inputs["preferred_exercises"] = ranked
        return results


class ComfortZoneExtractor:
    """The exercises the athlete has done repeatedly in the last 6 months: their comfort
    zone (DESIGN.md §5 structured profile). Derived, never asked; it lets the coach know
    when a pick steps outside what they know."""

    WEEKS: ClassVar[int] = 26
    MIN_SESSIONS: ClassVar[int] = 3
    MAX: ClassVar[int] = 15

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        results = ExtractedTraits()
        sets = [s for s in ctx.extracted_sets if s.exercise_name]
        if not sets:
            return results
        start, _, _ = recent_window([s.day for s in sets], weeks=ComfortZoneExtractor.WEEKS)
        days_by_ex: dict[str, set[date]] = defaultdict(set)
        for s in sets:
            if s.day >= start:
                days_by_ex[s.exercise_name or ""].add(s.day)
        ranked = sorted(
            (ex for ex, days in days_by_ex.items() if len(days) >= ComfortZoneExtractor.MIN_SESSIONS),
            key=lambda ex: (len(days_by_ex[ex]), ex), reverse=True,
        )[: ComfortZoneExtractor.MAX]
        if not ranked:
            return results
        results.add_trait(ProfileTrait(
            user_id=ctx.user_id,
            key="comfort_zone_exercises",
            value=ranked,
            source=TraitSource.inferred_activity,
            confidence=min(0.9, 0.5 + len(ranked) * 0.04),
            evidence=[f"{ex}: {len(days_by_ex[ex])} sessions in 26 weeks" for ex in ranked[:5]],
            first_seen=min(min(days_by_ex[ex]) for ex in ranked),
            last_seen=max(max(days_by_ex[ex]) for ex in ranked),
            half_life=TRAIT_HALF_LIVES.get("preferred_exercises", 30),
            status=TraitStatus.active,
            metadata={"sessions": {ex: len(days_by_ex[ex]) for ex in ranked}},
        ))
        return results


class CapabilityExtractor:
    """Per movement family, the athlete's current rung on the capability ladders
    (DESIGN.md §5 capability model, app/coach/capability.py): the highest rung done in the
    last 12 weeks, best reps / e1RM on it, the 12-month trend and whether they own it.
    Measured, never asked; what the athlete says ("I can do 10 pull-ups") is a separate
    declared trait that wins."""

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        from app.coach import capability

        results = ExtractedTraits()
        sets = [
            capability.PerformedSet(s.exercise_name, s.day, s.reps, s.weight_kg)
            for s in ctx.extracted_sets if s.exercise_name
        ]
        if not sets:
            return results
        levels = capability.measure(sets, ctx.as_of.date())
        if not levels:
            return results
        days = [date.fromisoformat(v["last"]) for v in levels.values()]
        sessions = sum(int(v["sessions"]) for v in levels.values())
        results.add_trait(ProfileTrait(
            user_id=ctx.user_id,
            key=capability.MEASURED_KEY,
            value=levels,
            source=TraitSource.inferred_activity,
            confidence=min(0.9, 0.5 + sessions * 0.02),
            evidence=[f"{k}: {capability.summary(k, v)}" for k, v in list(levels.items())[:6]],
            first_seen=datetime.combine(min(days), datetime.min.time(), tzinfo=UTC),
            last_seen=datetime.combine(max(days), datetime.min.time(), tzinfo=UTC),
            half_life=TRAIT_HALF_LIVES.get("preferred_exercises", 30),
            status=TraitStatus.active,
            metadata={"families": sorted(levels)},
        ))
        return results


class TrainingPatternExtractor:
    """How often and how regularly the athlete lifts, over the recent window.

    - `avg_sessions_per_week`: training days / weeks in the window (empty weeks count).
    - `training_consistency`: share of those weeks with at least one session (0..1).
    - `primary_training_days`: the weekdays they usually train on.
    - `avg_sets_per_session`: typical session volume.
    """

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        results = ExtractedTraits()
        if not ctx.extracted_sets:
            return results

        start, end, n_weeks = recent_window([s.day for s in ctx.extracted_sets])
        sets_by_day: dict[date, int] = defaultdict(int)
        for s in ctx.extracted_sets:
            if s.day >= start:
                sets_by_day[s.day] += 1
        days = sorted(sets_by_day)

        # Weekdays: the (up to 3) most trained, ignoring one-offs (under half the top day's
        # count), listed in week order so the athlete reads a schedule ("Monday, Wednesday").
        dow_counts: dict[int, int] = defaultdict(int)
        for d in days:
            dow_counts[d.weekday()] += 1
        sorted_dow = sorted(dow_counts.items(), key=lambda x: x[1], reverse=True)
        top_count = sorted_dow[0][1]
        n_days = max(1, min(6, round(len(days) / n_weeks)))
        primary_dows = [dow for dow, n in sorted_dow[: max(3, n_days)] if n * 2 >= top_count]
        primary_days = [WEEKDAYS[dow] for dow in sorted(primary_dows)]
        enough_weeks = n_weeks >= 4
        results.add_trait(ProfileTrait(
            user_id=ctx.user_id,
            key="primary_training_days",
            value=primary_days,
            source=TraitSource.inferred_activity,
            confidence=0.8 if enough_weeks else 0.55,
            evidence=[f"{WEEKDAYS[dow]}: {n} sessions" for dow, n in sorted_dow],
            first_seen=start, last_seen=end,
            half_life=TRAIT_HALF_LIVES.get("primary_training_days", 30),
            status=TraitStatus.active if len(days) >= 4 else TraitStatus.candidate,
        ))

        per_week = round(len(days) / n_weeks, 1)
        results.add_trait(ProfileTrait(
            user_id=ctx.user_id,
            key="avg_sessions_per_week",
            value=per_week,
            source=TraitSource.derived,
            confidence=0.8 if enough_weeks else 0.6,
            evidence=[f"{len(days)} sessions in {n_weeks} weeks"],
            first_seen=start, last_seen=end,
            half_life=TRAIT_HALF_LIVES.get("avg_sessions_per_week", 14),
            status=TraitStatus.active if enough_weeks else TraitStatus.candidate,
        ))

        if n_weeks >= 2:
            trained_weeks = {(end - d).days // 7 for d in days}
            consistency = round(len(trained_weeks) / n_weeks, 2)
            results.add_trait(ProfileTrait(
                user_id=ctx.user_id,
                key="training_consistency",
                value=consistency,
                source=TraitSource.derived,
                confidence=0.75 if enough_weeks else 0.5,
                evidence=[f"trained in {len(trained_weeks)} of {n_weeks} weeks"],
                first_seen=start, last_seen=end,
                half_life=14,
                status=TraitStatus.active if enough_weeks else TraitStatus.candidate,
            ))

        avg_sets = round(sum(sets_by_day.values()) / len(days), 1)
        results.add_trait(ProfileTrait(
            user_id=ctx.user_id,
            key="avg_sets_per_session",
            value=avg_sets,
            source=TraitSource.derived,
            confidence=0.8 if len(days) >= 5 else 0.6,
            evidence=[f"{len(days)} sessions"],
            first_seen=start, last_seen=end,
            half_life=TRAIT_HALF_LIVES.get("avg_sets_per_session", 30),
            status=TraitStatus.active if len(days) >= 5 else TraitStatus.candidate,
        ))

        results.planning_inputs["primary_training_days"] = primary_days
        results.planning_inputs["avg_sessions_per_week"] = per_week
        results.planning_inputs["avg_sets_per_session"] = avg_sets
        return results


def weekly_sets_by_pattern(sets: list[ExtractedSet]) -> tuple[dict[str, float], int]:
    """Average hard sets per week per movement pattern over the recent window, every main
    pattern included (0 when untrained), plus the window length in weeks."""
    named = [s for s in sets if s.exercise_name]
    if not named:
        return {}, 0
    start, _, n_weeks = recent_window([s.day for s in named])
    counts: dict[str, int] = defaultdict(int)
    for s in named:
        if s.day >= start:
            counts[movement_pattern(s.exercise_name) or "other"] += 1
    out = {
        p: round(counts.get(p, 0) / n_weeks, 1)
        for p in (*PATTERNS, "other")
        if p in MAIN_PATTERNS or counts.get(p)
    }
    return out, n_weeks


class MovementVolumeExtractor:
    """Weekly volume per movement pattern and the main patterns left untrained.

    `weekly_sets_by_pattern` ({"squat": 0, "hinge": 0, "push": 8.5, "pull": 6, ...}) is what
    the athlete currently tolerates per pattern, the baseline a plan progresses from.
    `undertrained_patterns` names main patterns (squat, hinge, push, pull) a regular lifter
    barely trains, which a balanced plan should bring in gradually."""

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        results = ExtractedTraits()
        by_pattern, n_weeks = weekly_sets_by_pattern(ctx.extracted_sets)
        if not by_pattern:
            return results
        total = sum(by_pattern.values())
        enough = n_weeks >= 3
        common: dict[str, Any] = {
            "user_id": ctx.user_id, "source": TraitSource.derived,
            "confidence": 0.8 if enough else 0.6,
            "evidence": [f"{n_weeks} weeks of logged sets"],
            "half_life": 21,
            "status": TraitStatus.active if enough else TraitStatus.candidate,
            "metadata": {"window_weeks": n_weeks},
        }
        results.add_trait(ProfileTrait(key="weekly_sets_by_pattern", value=by_pattern, **common))

        if total >= REGULAR_LIFTER_WEEKLY_SETS:
            missing = [p for p in MAIN_PATTERNS if by_pattern.get(p, 0) < UNDERTRAINED_WEEKLY_SETS]
            results.add_trait(ProfileTrait(key="undertrained_patterns", value=missing, **common))
        return results


# ---------------------------------------------------------------------------
# Main Extractor Orchestrator
# ---------------------------------------------------------------------------


#: Weeks of strength training on record, and sessions a week across them, that read as an
#: advanced lifter (the backfill reaches about a year back).
ADVANCED_SPAN_WEEKS = 48
ADVANCED_PER_WEEK = 3.0


class SessionHabitsExtractor:
    """Session length, equipment access and experience band inferred from the athlete's own
    training record (DESIGN.md §5 inferred face, §7 Phase A, §9 experience_band).

    All three are user-steerable, so they are proposed for confirmation ("I'd call you
    intermediate — sound right?"), never assumed."""

    _EQUIPMENT_WORDS: tuple[tuple[str, str], ...] = (
        ("barbell", "barbell"), ("dumbbell", "dumbbell"), ("kettlebell", "kettlebells"),
        ("cable", "cable"), ("machine", "machine"), ("smith", "machine"),
        ("leg press", "machine"), ("pulldown", "cable"), ("band", "bands"), ("ez", "e-z curl bar"),
    )

    @staticmethod
    def _strength_sessions(ctx: ExtractionContext) -> list[Observation]:
        out = []
        for o in ctx.observations:
            if o.kind != ObservationKind.activity or o.payload.get("type") == "set":
                continue
            kind = o.payload.get("kind")
            if str(getattr(kind, "value", kind)) == "strength":
                out.append(o)
        return out

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        results = ExtractedTraits()
        sessions = SessionHabitsExtractor._strength_sessions(ctx)

        minutes = sorted(
            o.payload["duration_seconds"] / 60
            for o in sessions if (o.payload.get("duration_seconds") or 0) > 0
        )
        if len(minutes) >= 4:
            median = minutes[len(minutes) // 2]
            results.add_trait(ProfileTrait(
                user_id=ctx.user_id, key="session_minutes", value=int(round(median / 5) * 5),
                source=TraitSource.inferred_activity,
                confidence=0.8 if len(minutes) >= 12 else 0.6,
                evidence=[o.external_id for o in sessions[-10:]],
                half_life=TRAIT_HALF_LIVES.get("session_minutes", 30),
                status=TraitStatus.active if len(minutes) >= 12 else TraitStatus.candidate,
                metadata={"n_sessions": len(minutes)},
            ))
            results.planning_inputs["session_minutes"] = int(round(median / 5) * 5)

        sets = ctx.extracted_sets
        equipment: set[str] = set()
        for s_ in sets:
            name = (s_.exercise_name or "").lower()
            for word, eq in SessionHabitsExtractor._EQUIPMENT_WORDS:
                if word in name:
                    equipment.add(eq)
        if equipment and len({s_.day for s_ in sets}) >= 4:
            results.add_trait(ProfileTrait(
                user_id=ctx.user_id, key="equipment_access", value=sorted(equipment),
                source=TraitSource.inferred_activity, confidence=0.7,
                evidence=sorted({s_.exercise_name or "" for s_ in sets})[:10],
                half_life=TRAIT_HALF_LIVES.get("equipment_access", 60),
                status=TraitStatus.active,
            ))

        days = sorted({s_.day for s_ in sets})
        if len(days) >= 4:
            span_weeks = ((days[-1] - days[0]).days + 1) / 7
            per_week = len(days) / max(1.0, span_weeks)
            idle = (ctx.as_of.date() - days[-1]).days
            if idle >= DETRAINING_BAND_2:
                band = "returning"
            elif span_weeks >= ADVANCED_SPAN_WEEKS and per_week >= ADVANCED_PER_WEEK:
                # A year or more of steady training on record: more than "a few years"
                # can show from a watch, so it reads as advanced (2026-11-27).
                band = "advanced"
            elif span_weeks >= 16 and per_week >= 2:
                band = "intermediate"
            else:
                band = "beginner"
            results.add_trait(ProfileTrait(
                user_id=ctx.user_id, key="experience_level", value=band,
                source=TraitSource.inferred_activity, confidence=0.6,
                evidence=[f"{len(days)} sessions over {span_weeks:.0f} weeks",
                          f"{idle} days since last session"],
                half_life=TRAIT_HALF_LIVES.get("experience_level", 0) or 90,
                status=TraitStatus.candidate,
                metadata={"span_weeks": round(span_weeks, 1), "sessions_per_week": round(per_week, 2)},
            ))
            results.planning_inputs["experience_band"] = band

        return results


class EnduranceExtractor:
    """Endurance base from running activities (DESIGN.md §5).

    The app plans workouts, not runs, so there is no "preferred running duration" — a run's
    length depends on its purpose. Running still says a lot about the athlete's aerobic
    base, which the coach uses when planning toward an endurance goal. Over the last
    8 weeks: runs per week, weekly running minutes and the longest run. History traits
    (never queued for confirmation).
    """

    WINDOW_DAYS: ClassVar[int] = 56

    @staticmethod
    def _is_run(o: Observation) -> bool:
        p = o.payload
        if p.get("type") == "set":
            return False
        kind = p.get("kind")
        if str(getattr(kind, "value", kind)) != "cardio":
            return False
        sport = str(p.get("sport") or "").lower()
        if sport:
            return "run" in sport
        # Older observations carry no sport type: fall back to the activity name.
        return "run" in str(p.get("name") or "").lower()

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        results = ExtractedTraits()
        start = ctx.as_of.date().toordinal() - EnduranceExtractor.WINDOW_DAYS
        runs = [
            o for o in ctx.observations
            if o.kind == ObservationKind.activity
            and EnduranceExtractor._is_run(o)
            and o.day.toordinal() > start
        ]
        if len(runs) < 3:
            return results
        weeks = EnduranceExtractor.WINDOW_DAYS / 7
        minutes = [(o.payload.get("duration_seconds") or 0) / 60 for o in runs]
        evidence = [o.external_id for o in sorted(runs, key=lambda o: o.timestamp)[-10:]]
        confidence = 0.8 if len(runs) >= 8 else 0.6
        common = {
            "user_id": ctx.user_id, "source": TraitSource.inferred_activity,
            "confidence": confidence, "evidence": evidence, "half_life": 28,
            "status": TraitStatus.active, "metadata": {"window_days": EnduranceExtractor.WINDOW_DAYS},
        }
        results.add_trait(ProfileTrait(
            key="running_sessions_per_week", value=round(len(runs) / weeks, 1), **common,
        ))
        if any(minutes):
            results.add_trait(ProfileTrait(
                key="weekly_running_minutes", value=round(sum(minutes) / weeks), **common,
            ))
            results.add_trait(ProfileTrait(
                key="longest_recent_run_minutes", value=round(max(minutes)), **common,
            ))
        return results


class TrainingTimeExtractor:
    """When the athlete usually starts a workout, weekdays and weekends apart
    (app/coach/training_time.py): the `preferred_training_time` trait, proposed for
    confirmation like the training days."""

    @staticmethod
    def extract(ctx: ExtractionContext) -> ExtractedTraits:
        from app.coach import training_time

        results = ExtractedTraits()
        value, n = training_time.as_trait_value(ctx.observations, ctx.as_of)
        if not value:
            return results
        days = sum(n[p] for p in value)
        results.add_trait(ProfileTrait(
            user_id=ctx.user_id,
            key="preferred_training_time",
            value=value,
            source=TraitSource.inferred_activity,
            confidence=0.8 if days >= 8 else 0.6,
            evidence=[f"{p}: {n[p]} workouts" for p in value],
            half_life=TRAIT_HALF_LIVES.get("preferred_training_time", 30),
            status=TraitStatus.active if days >= 8 else TraitStatus.candidate,
            metadata={"days": {p: n[p] for p in value}},
        ))
        return results


class ProfileExtractor:
    """Main orchestrator for profile feature extraction (DESIGN.md §5).

    Runs all deterministic extractors and returns a unified set of traits.
    Pure function: no I/O, no LLM, no side effects.
    """

    @staticmethod
    def extract(ctx: ExtractionContext, planned_dates: list[date] | None = None) -> ExtractedTraits:
        """Run all extractors and merge results."""
        all_results = ExtractedTraits()
        
        # Run all extractors
        extractors = [
            E1RMExtractor.extract,
            LoadMetricsExtractor.extract,
            ACWRExtractor.extract,
            HRVReadinessExtractor.extract,
            DetrainingExtractor.extract,
            VolumeToleranceExtractor.extract,
            # Deep Garmin Analysis (Phase 2)
            ExercisePreferenceExtractor.extract,
            ComfortZoneExtractor.extract,
            CapabilityExtractor.extract,
            TrainingPatternExtractor.extract,
            MovementVolumeExtractor.extract,
            SessionHabitsExtractor.extract,
            EnduranceExtractor.extract,
            TrainingTimeExtractor.extract,
        ]
        
        for extractor in extractors:
            try:
                result = extractor(ctx)
                all_results.traits.extend(result.traits)
                all_results.planning_inputs.update(result.planning_inputs)
            except Exception:  # one extractor failure must not break the rest
                # Logged with its traceback so the failing extractor is named in production
                # logs, and so the keyless suites fail on it (tests/conftest.py).
                logger.exception("Extractor %s failed", extractor.__qualname__)
                all_results.failed.append(extractor.__qualname__.split(".")[0])
        
        # Add adherence extractor (needs planned dates)
        if planned_dates:
            adherence_result = AdherenceExtractor.extract(ctx, planned_dates)
            all_results.traits.extend(adherence_result.traits)
            all_results.planning_inputs.update(adherence_result.planning_inputs)
        
        # Deduplicate traits by key (keep the one with highest confidence)
        trait_map: dict[str, ProfileTrait] = {}
        for trait in all_results.traits:
            if trait.key not in trait_map:
                trait_map[trait.key] = trait
            else:
                existing = trait_map[trait.key]
                if trait.confidence > existing.confidence:
                    trait_map[trait.key] = trait
        
        all_results.traits = list(trait_map.values())

        # Inferred, user-steerable traits (schedule, session length, equipment, experience,
        # preferred exercises) are proposed for confirmation, never assumed (§2.4) — they
        # stay queued until the athlete confirms, corrects or deletes them.
        for trait in all_results.traits:
            if is_confirmable_key(trait.key) and trait.source != TraitSource.declared:
                trait.metadata = {**trait.metadata, "requires_confirmation": True}

        return all_results
