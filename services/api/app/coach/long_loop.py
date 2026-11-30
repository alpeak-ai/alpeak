"""Long Loop Engine (DESIGN.md \u00a79, \u00a716 step 6).

The long loop runs on a monthly/quarterly cadence and performs:
- Profile re-estimation (keeps the model honest)
- Long-term capacity trend analysis
- Detraining detection
- Knowledge curation gate
- Feeds future macrocycle/season planner as PlanningInputs

All numeric computation is deterministic and owned by this module (design-contract).
The LLM proposes; the long loop disposes (deterministic-core).
Unit tests cover the deterministic paths (no LLM key, no mocks); LLM behavior is covered by the live integration tests in tests/integration/.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from app import i18n
from app.models import (
    DiffOp,
    LoopType,
    Plan,
    PlanDiff,
    PlanningInputs,
    ProfileTrait,
    utcnow,
)

if TYPE_CHECKING:
    from app.coach.profile import AthleteProfile
    from app.data.repository import Repository


# Long loop configuration (DESIGN.md \u00a79)
LONG_LOOP_CADENCE_DAYS = 30  # Monthly by default
DETRAINING_THRESHOLD_DAYS = 14  # 2 weeks without training triggers detraining flag
MIN_SESSIONS_FOR_TREND = 4  # Minimum sessions to establish a trend
TREND_WINDOW_DAYS = 90  # 3 months for trend analysis


@dataclass
class LongLoopResult:
    """Result of a long loop analysis."""
    diff: PlanDiff | None  # Diff to apply, if any
    planning_inputs: PlanningInputs | None  # Updated planning inputs
    profile_changes: list[ProfileTrait]  # Profile traits that changed
    detraining_detected: bool
    trends_summary: dict
    version: int  # Version of this analysis for reversibility


class LongLoopEngine:
    """Engine for long-term adaptation (DESIGN.md \u00a79, \u00a716 step 6).
    
    The long loop keeps the profile honest by:
    1. Re-estimating profile traits from scratch periodically
    2. Detecting detraining periods
    3. Analyzing long-term capacity trends
    4. Feeding updated PlanningInputs to the planner
    
    All methods are pure functions (deterministic-core).
    """

    def __init__(self, repo: Repository | None = None) -> None:
        self.repo = repo

    def analyze(
        self,
        profile: AthleteProfile | None,
        plan: Plan,
        historical_plans: list[Plan] | None = None,
        as_of: date | None = None,
    ) -> LongLoopResult:
        """Run the full long loop analysis (DESIGN.md \u00a79).
        
        Args:
            profile: Current athlete profile
            plan: Current plan
            historical_plans: Historical plans for trend analysis
            as_of: Date to analyze as of (defaults to today)
            
        Returns:
            LongLoopResult with diff, updated planning inputs, and analysis summary
        """
        
        # Re-estimate profile traits
        reestimated_traits = self._reestimate_profile(profile, as_of=as_of) if profile else []
        
        # Detect detraining
        detraining = self._detect_detraining(profile, plan, as_of=as_of) if profile else False
        
        # Analyze long-term trends
        trends = self._analyze_trends(profile, plan, historical_plans, as_of=as_of) if profile else {}
        
        # Generate diff if needed
        diff = self._generate_diff(profile, plan, reestimated_traits, detraining, trends) if profile else None
        
        # Update planning inputs
        planning_inputs = self._update_planning_inputs(profile, reestimated_traits, trends) if profile else None
        
        return LongLoopResult(
            diff=diff,
            planning_inputs=planning_inputs,
            profile_changes=reestimated_traits,
            detraining_detected=detraining,
            trends_summary=trends,
            version=1,
        )

    def _reestimate_profile(
        self,
        profile: AthleteProfile,
        as_of: date | None = None,
    ) -> list[ProfileTrait]:
        """Re-estimate profile traits from scratch (DESIGN.md \u00a79).
        
        This keeps the model honest by periodically re-calculating traits
        from the accumulated evidence, rather than relying on incremental updates.
        
        Returns:
            List of reestimated traits with updated values and confidence
        """
        # Get all current traits
        current_traits = profile.traits if profile else []
        
        reestimated = []
        for trait in current_traits:
            # Re-calculate based on current evidence
            # This is a placeholder - actual implementation will use the extractors
            # to re-calculate each trait from the underlying observations
            reestimated_trait = self._recalculate_trait(trait)
            if reestimated_trait != trait:
                reestimated.append(reestimated_trait)
        
        return reestimated

    def _recalculate_trait(self, trait: ProfileTrait) -> ProfileTrait:
        """Re-calculate a single trait from its evidence.
        
        This is a deterministic re-calculation that ensures the trait value
        is consistent with the current evidence base.
        """
        # Placeholder implementation
        # Actual implementation will:
        # 1. Fetch all observations/traits that this trait depends on
        # 2. Re-calculate the value deterministically
        # 3. Update confidence based on evidence recency and quantity
        
        # For now, return the trait unchanged
        # This will be implemented when we have the full extractor integration
        return trait

    def _detect_detraining(
        self,
        profile: AthleteProfile,
        plan: Plan,
        as_of: date | None = None,
    ) -> bool:
        """Detect detraining periods (DESIGN.md \u00a79).
        
        Detraining is flagged when there's a significant gap in training
        that would lead to loss of adaptations.
        
        Args:
            profile: Current athlete profile
            plan: Current plan
            as_of: Date to check as of
            
        Returns:
            True if detraining is detected
        """
        now = as_of if as_of is not None else utcnow().date()
        
        # Get the last session date
        last_session_date = self._get_last_session_date(plan)
        
        if last_session_date is None:
            # No sessions yet - can't detect detraining
            return False
        
        days_since_last = (now - last_session_date).days
        
        # Detraining threshold
        return days_since_last >= DETRAINING_THRESHOLD_DAYS

    def _get_last_session_date(self, plan: Plan) -> date | None:
        """Get the date of the last completed session."""
        completed_sessions = [
            s for s in plan.all_sessions() 
            if s.status == "done" and s.date is not None
        ]
        
        if not completed_sessions:
            return None
        
        return max(s.date for s in completed_sessions)

    def _analyze_trends(
        self,
        profile: AthleteProfile,
        plan: Plan,
        historical_plans: list[Plan] | None,
        as_of: date | None = None,
    ) -> dict:
        """Analyze long-term capacity trends (DESIGN.md \u00a79).
        
        Analyzes trends in:
        - e1RM progression
        - Volume tolerance
        - Consistency
        - Recovery patterns
        
        Args:
            profile: Current athlete profile
            plan: Current plan
            historical_plans: Historical plans for trend analysis
            as_of: Date to analyze as of
            
        Returns:
            Dictionary with trend analysis results
        """
        now = as_of if as_of is not None else utcnow().date()
        
        trends = {
            "e1rm_progression": self._analyze_e1rm_trend(profile, plan, historical_plans),
            "volume_tolerance": self._analyze_volume_trend(profile, plan, historical_plans),
            "consistency": self._analyze_consistency_trend(profile, plan, historical_plans),
            "recovery": self._analyze_recovery_trend(profile, plan, historical_plans),
            "analysis_date": now.isoformat(),
            "window_days": TREND_WINDOW_DAYS,
        }
        
        return trends

    def _analyze_e1rm_trend(
        self,
        profile: AthleteProfile,
        plan: Plan,
        historical_plans: list[Plan] | None,
    ) -> dict:
        """Analyze e1RM progression trend."""
        # Placeholder - actual implementation will track e1RM changes over time
        return {
            "current": {},  # Current e1RM by movement pattern
            "previous": {},  # Previous e1RM by movement pattern
            "delta": {},  # Change by movement pattern
            "trend": "stable",  # stable, improving, declining
        }

    def _analyze_volume_trend(
        self,
        profile: AthleteProfile,
        plan: Plan,
        historical_plans: list[Plan] | None,
    ) -> dict:
        """Analyze volume tolerance trend."""
        # Placeholder - actual implementation will track volume changes
        return {
            "current_weekly_volume": 0,
            "previous_weekly_volume": 0,
            "delta": 0,
            "trend": "stable",
        }

    def _analyze_consistency_trend(
        self,
        profile: AthleteProfile,
        plan: Plan,
        historical_plans: list[Plan] | None,
    ) -> dict:
        """Analyze training consistency trend."""
        # Placeholder - actual implementation will track session completion
        return {
            "completion_rate": 0.0,
            "missed_sessions": 0,
            "trend": "stable",
        }

    def _analyze_recovery_trend(
        self,
        profile: AthleteProfile,
        plan: Plan,
        historical_plans: list[Plan] | None,
    ) -> dict:
        """Analyze recovery pattern trend."""
        # Placeholder - actual implementation will track recovery metrics
        return {
            "avg_rpe": 0.0,
            "rpe_trend": "stable",
            "hrv_trend": "stable",
        }

    def _generate_diff(
        self,
        profile: AthleteProfile,
        plan: Plan,
        reestimated_traits: list[ProfileTrait],
        detraining: bool,
        trends: dict,
    ) -> PlanDiff | None:
        """Generate a PlanDiff for long loop adjustments (DESIGN.md \u00a79).
        
        The long loop typically doesn't generate direct plan diffs.
        Instead, it updates the profile and PlanningInputs, which then
        influence future plan generation.
        
        However, if detraining is detected, we may generate a diff to
        reduce intensity or volume.
        
        Args:
            profile: Current athlete profile
            plan: Current plan
            reestimated_traits: Reestimated profile traits
            detraining: Whether detraining was detected
            trends: Trend analysis results
            
        Returns:
            PlanDiff if adjustments are needed, None otherwise
        """
        ops: list[DiffOp] = []
        evidence: list[str] = []
        rationale_parts: list[str] = []
        
        # If detraining detected, consider reducing intensity
        if detraining:
            rationale_parts.append(i18n._("After a long break, we ease back in"))
            # Add evidence for detraining
            evidence.append(f"detraining:{DETRAINING_THRESHOLD_DAYS}+days")
            
            # For now, we don't generate automatic diffs for detraining
            # This will be handled by the profile updates and planner
            # In the future, we might add a "ramp back in" diff
        
        # Check for significant trend changes
        if trends.get("e1rm_progression", {}).get("trend") == "declining":
            rationale_parts.append(i18n._("Your lifts are going down: a lighter week or a new plan may help"))
            evidence.append("trend:e1rm_declining")
        
        if trends.get("volume_tolerance", {}).get("trend") == "declining":
            rationale_parts.append(i18n._("You handle less training than before: less weight for now"))
            evidence.append("trend:volume_declining")
        
        # If no adjustments needed, return None
        if not ops:
            return None
        
        rationale = ". ".join(rationale_parts)
        
        return PlanDiff(
            ops=ops,
            scope="plan",
            rationale=rationale,
            evidence=evidence,
            loop_type=LoopType.long,
        )

    def _update_planning_inputs(
        self,
        profile: AthleteProfile,
        reestimated_traits: list[ProfileTrait],
        trends: dict,
    ) -> PlanningInputs | None:
        """Update PlanningInputs based on long loop analysis (DESIGN.md \u00a79).
        
        The long loop feeds updated PlanningInputs to the planner to influence
        future plan generation.
        
        Args:
            profile: Current athlete profile
            reestimated_traits: Reestimated profile traits
            trends: Trend analysis results
            
        Returns:
            Updated PlanningInputs, or None if no updates needed
        """
        # Get current planning inputs from profile
        current_inputs = profile.planning_inputs if profile else None
        
        if current_inputs is None:
            # No existing inputs - create new ones
            current_inputs = PlanningInputs()
        
        # Create a copy to modify
        updated_inputs = current_inputs.model_copy(deep=True)
        
        # Adjust based on trends
        e1rm_trend = trends.get("e1rm_progression", {}).get("trend")
        volume_trend = trends.get("volume_tolerance", {}).get("trend")
        
        # If e1RM is improving, we can be more aggressive with progression
        if e1rm_trend == "improving":
            # Increase progression rate
            pass  # Placeholder
        
        # If volume tolerance is declining, reduce target volume
        if volume_trend == "declining":
            # Reduce target volume
            pass  # Placeholder
        
        # If no changes, return None
        if updated_inputs == current_inputs:
            return None
        
        return updated_inputs

    def should_run(self, last_run: date | None = None, as_of: date | None = None) -> bool:
        """Check if the long loop should run (DESIGN.md \u00a79).
        
        The long loop runs on a monthly/quarterly cadence.
        
        Args:
            last_run: Date of last long loop run
            as_of: Date to check as of
            
        Returns:
            True if the long loop should run
        """
        now = as_of if as_of is not None else utcnow().date()
        
        if last_run is None:
            # Never run - should run now
            return True
        
        days_since_last = (now - last_run).days
        
        return days_since_last >= LONG_LOOP_CADENCE_DAYS
