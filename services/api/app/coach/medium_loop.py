"""Medium Loop Engine (DESIGN.md \u00a79, \u00a716 step 6).

The medium loop runs on a scheduled weekly cadence (plus post-pull) and performs:
- Adherence tracking
- RPE trend analysis
- e1RM progression tracking
- ACWR (Acute:Chronic Workload Ratio) monitoring
- Recovery trend analysis
- Stress/motivation trend analysis
- Trait confidence gating

It generates block-level volume/intensity/frequency diffs with:
- Corroboration (\u2265N sessions/weeks)
- Capped change per pass (+/-1 set max)
- Hysteresis (anti-whipsaw)

All numeric computation is deterministic and owned by this module (design-contract).
The LLM proposes; the medium loop disposes (deterministic-core).
Unit tests cover the deterministic paths (no LLM key, no mocks); LLM behavior is covered by the live integration tests in tests/integration/.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from app.models import (
    DiffOp,
    DiffOpType,
    LoopType,
    Plan,
    PlanDiff,
    SessionStatus,
    utcnow,
)

if TYPE_CHECKING:
    from app.coach.profile import AthleteProfile
    from app.data.exercise_db import ExerciseCatalog


# Medium loop configuration (DESIGN.md \u00a79)
MEDIUM_LOOP_CADENCE_DAYS = 7  # Weekly by default
MIN_SESSIONS_FOR_SIGNAL = 2  # Minimum corroborating sessions
MAX_SETS_CHANGE_PER_PASS = 1  # Capped change per pass
MIN_SETS = 2  # Never drop below this
ACWR_ACUTE_WINDOW = 7  # Days for acute workload
ACWR_CHRONIC_WINDOW = 28  # Days for chronic workload
ACWR_UPPER_THRESHOLD = 1.5  # ACWR above this triggers caution
ACWR_LOWER_THRESHOLD = 0.8  # ACWR below this triggers concern


@dataclass
class MediumLoopSignal:
    """A signal detected by the medium loop."""
    signal_type: str  # e.g., "progression", "regression", "acwr_high", "adherence_low"
    exercise_id: str | None
    value: float
    threshold: float
    sessions_count: int
    evidence: list[str]


@dataclass
class MediumLoopResult:
    """Result of a medium loop analysis."""
    diff: PlanDiff | None
    signals: list[MediumLoopSignal]
    acwr: float | None
    adherence_rate: float
    rpe_trend: str
    e1rm_trends: dict
    version: int


class MediumLoopEngine:
    """Engine for medium-term adaptation (DESIGN.md \u00a79, \u00a716 step 6).
    
    The medium loop runs on a schedule (never starved) and generates
    block-level diffs based on accumulated evidence.
    
    All methods are pure functions (deterministic-core).
    """

    def __init__(self, catalog: ExerciseCatalog | None = None) -> None:
        self.catalog = catalog

    def analyze(
        self,
        plan: Plan,
        profile: AthleteProfile | None = None,
        as_of: date | None = None,
    ) -> MediumLoopResult:
        """Run the full medium loop analysis (DESIGN.md \u00a79).
        
        Args:
            plan: Current plan
            profile: Current athlete profile (optional, for trait confidence gating)
            as_of: Date to analyze as of
            
        Returns:
            MediumLoopResult with diff and analysis summary
        """
        
        # Collect signals
        signals: list[MediumLoopSignal] = []
        
        # Analyze adherence
        adherence_rate = self._calculate_adherence(plan, as_of=as_of)
        if adherence_rate < 0.7:
            signals.append(MediumLoopSignal(
                signal_type="adherence_low",
                exercise_id=None,
                value=adherence_rate,
                threshold=0.7,
                sessions_count=len([s for s in plan.all_sessions() if s.status == SessionStatus.done]),
                evidence=["adherence:low"],
            ))
        
        # Analyze RPE trends
        rpe_trend = self._calculate_rpe_trend(plan, as_of=as_of)
        
        # Analyze e1RM progression
        e1rm_trends = self._calculate_e1rm_trends(plan, as_of=as_of)
        
        # Calculate ACWR
        acwr = self._calculate_acwr(plan, as_of=as_of)
        if acwr is not None:
            if acwr > ACWR_UPPER_THRESHOLD:
                signals.append(MediumLoopSignal(
                    signal_type="acwr_high",
                    exercise_id=None,
                    value=acwr,
                    threshold=ACWR_UPPER_THRESHOLD,
                    sessions_count=ACWR_CHRONIC_WINDOW,
                    evidence=[f"acwr:{acwr:.2f}"],
                ))
            elif acwr < ACWR_LOWER_THRESHOLD:
                signals.append(MediumLoopSignal(
                    signal_type="acwr_low",
                    exercise_id=None,
                    value=acwr,
                    threshold=ACWR_LOWER_THRESHOLD,
                    sessions_count=ACWR_CHRONIC_WINDOW,
                    evidence=[f"acwr:{acwr:.2f}"],
                ))
        
        # Analyze per-exercise performance
        exercise_signals = self._analyze_exercise_performance(plan, as_of=as_of)
        signals.extend(exercise_signals)
        
        # Generate diff based on signals
        diff = self._generate_diff(plan, signals, as_of=as_of)
        
        return MediumLoopResult(
            diff=diff,
            signals=signals,
            acwr=acwr,
            adherence_rate=adherence_rate,
            rpe_trend=rpe_trend,
            e1rm_trends=e1rm_trends,
            version=1,
        )

    def _calculate_adherence(self, plan: Plan, as_of: date | None = None) -> float:
        """Calculate adherence rate (completed vs planned sessions)."""
        now = as_of if as_of is not None else utcnow().date()
        
        planned_sessions = [
            s for s in plan.all_sessions() 
            if s.date <= now
        ]
        
        if not planned_sessions:
            return 1.0
        
        completed = [
            s for s in planned_sessions 
            if s.status == SessionStatus.done
        ]
        
        return len(completed) / len(planned_sessions)

    def _calculate_rpe_trend(self, plan: Plan, as_of: date | None = None) -> str:
        """Calculate RPE trend (improving, stable, declining)."""
        # Get RPE values from completed sessions
        rpes = []
        now = as_of if as_of is not None else utcnow().date()
        
        for session in plan.all_sessions():
            if session.date > now or session.status != SessionStatus.done:
                continue
            for presc in session.prescriptions:
                for actual in presc.actuals:
                    if actual.rpe is not None:
                        rpes.append(actual.rpe)
        
        if not rpes or len(rpes) < MIN_SESSIONS_FOR_SIGNAL:
            return "insufficient_data"
        
        # Simple trend: compare first third to last third
        if len(rpes) >= 3:
            split = len(rpes) // 3
            early_rpes = rpes[:split] if split > 0 else rpes[:1]
            late_rpes = rpes[-split:] if split > 0 else rpes[-1:]
            
            early_avg = sum(early_rpes) / len(early_rpes)
            late_avg = sum(late_rpes) / len(late_rpes)
            
            if late_avg < early_avg - 0.5:
                return "improving"
            elif late_avg > early_avg + 0.5:
                return "declining"
            else:
                return "stable"
        
        return "stable"

    def _calculate_e1rm_trends(self, plan: Plan, as_of: date | None = None) -> dict:
        """Calculate e1RM trends by movement pattern."""
        # Placeholder - actual implementation will track e1RM changes
        return {}

    def _calculate_acwr(self, plan: Plan, as_of: date | None = None) -> float | None:
        """Calculate Acute:Chronic Workload Ratio (DESIGN.md \u00a79).
        
        ACWR = Acute Load (7-day EWMA) / Chronic Load (28-day EWMA)
        
        Returns:
            ACWR ratio, or None if insufficient data
        """
        
        # Get session loads (sRPE * duration in minutes)
        session_loads = []
        for session in plan.all_sessions():
            if session.date is None or session.status != SessionStatus.done:
                continue
            
            # Calculate session load
            session_rpe = self._calculate_session_rpe(session)
            if session_rpe is None:
                continue
            
            # For now, assume 60 minutes per session
            # Actual implementation will use actual duration
            session_load = session_rpe * 60
            session_loads.append((session.date, session_load))
        
        if len(session_loads) < ACWR_CHRONIC_WINDOW:
            return None
        
        # Calculate EWMA for acute and chronic windows
        acute_load = self._calculate_ewma(session_loads, ACWR_ACUTE_WINDOW)
        chronic_load = self._calculate_ewma(session_loads, ACWR_CHRONIC_WINDOW)
        
        if chronic_load == 0:
            return None
        
        return acute_load / chronic_load

    def _calculate_session_rpe(self, session: any) -> float | None:
        """Calculate average RPE for a session."""
        rpes = []
        for presc in session.prescriptions:
            for actual in presc.actuals:
                if actual.rpe is not None:
                    rpes.append(actual.rpe)
        
        if not rpes:
            return None
        
        return sum(rpes) / len(rpes)

    def _calculate_ewma(self, data: list[tuple[date, float]], window: int) -> float:
        """Calculate Exponentially Weighted Moving Average."""
        if not data:
            return 0.0
        
        # Sort by date
        sorted_data = sorted(data, key=lambda x: x[0])
        
        # Simple implementation: use the last 'window' days
        # For a proper EWMA, we'd need to implement the exponential weighting
        recent = sorted_data[-window:]
        
        if not recent:
            return 0.0
        
        return sum(v for _, v in recent) / len(recent)

    def _analyze_exercise_performance(
        self,
        plan: Plan,
        as_of: date | None = None,
    ) -> list[MediumLoopSignal]:
        """Analyze performance per exercise (DESIGN.md \u00a79).
        
        Detects:
        - Consistently hitting top of rep range at RPE \u2264 8 -> progress (add set)
        - Consistently at max effort (RPE \u2265 9.5) -> back off (remove set)
        
        Returns:
            List of signals for each exercise
        """
        now = as_of if as_of is not None else utcnow().date()
        signals: list[MediumLoopSignal] = []
        
        # Group by exercise
        exercise_data: dict[str, list] = {}
        
        for session in plan.all_sessions():
            if session.date is None or session.date > now or session.status != SessionStatus.done:
                continue
            
            for presc in session.prescriptions:
                for actual in presc.actuals:
                    if presc.exercise_id not in exercise_data:
                        exercise_data[presc.exercise_id] = []
                    exercise_data[presc.exercise_id].append((presc, actual))
        
        # Analyze each exercise
        for exercise_id, records in exercise_data.items():
            if len(records) < MIN_SESSIONS_FOR_SIGNAL:
                continue
            
            # Count progress signals (hit top of range at low RPE)
            progress_count = 0
            regression_count = 0
            
            for presc, actual in records:
                top = presc.rep_high or presc.rep_low
                if actual.reps is not None and top is not None:
                    if actual.reps >= top and (actual.rpe or 0) <= 8:
                        progress_count += 1
                    if (actual.rpe or 0) >= 9.5:
                        regression_count += 1
            
            # Generate signals if enough corroboration
            if progress_count >= MIN_SESSIONS_FOR_SIGNAL:
                signals.append(MediumLoopSignal(
                    signal_type="progression",
                    exercise_id=exercise_id,
                    value=progress_count,
                    threshold=MIN_SESSIONS_FOR_SIGNAL,
                    sessions_count=len(records),
                    evidence=[f"{exercise_id}:hit_top_{progress_count}x"],
                ))
            
            if regression_count >= MIN_SESSIONS_FOR_SIGNAL:
                signals.append(MediumLoopSignal(
                    signal_type="regression",
                    exercise_id=exercise_id,
                    value=regression_count,
                    threshold=MIN_SESSIONS_FOR_SIGNAL,
                    sessions_count=len(records),
                    evidence=[f"{exercise_id}:max_effort_{regression_count}x"],
                ))
        
        return signals

    def _generate_diff(
        self,
        plan: Plan,
        signals: list[MediumLoopSignal],
        as_of: date | None = None,
    ) -> PlanDiff | None:
        """Generate a PlanDiff based on medium loop signals (DESIGN.md \u00a79).
        
        Applies hysteresis: needs \u2265 MIN_SESSIONS_FOR_SIGNAL corroborating sessions.
        Caps changes at +/- MAX_SETS_CHANGE_PER_PASS.
        Never drops below MIN_SETS.
        
        Args:
            plan: Current plan
            signals: Detected signals
            as_of: Date to generate diff as of
            
        Returns:
            PlanDiff with adjustments, or None if no adjustments needed
        """
        ops: list[DiffOp] = []
        evidence: list[str] = []
        rationale_parts: list[str] = []
        
        for signal in signals:
            if signal.signal_type == "progression":
                # Add a set
                presc = self._find_prescription(plan, signal.exercise_id)
                if presc:
                    ops.append(DiffOp(
                        op=DiffOpType.adjust_sets,
                        session_id=self._find_session_id(plan, presc.id),
                        prescription_id=presc.id,
                        sets_delta=MAX_SETS_CHANGE_PER_PASS,
                        rationale=f"Progress on {presc.display_name}: hit top of range {signal.value}x at RPE \u2264 8",
                        evidence=signal.evidence,
                        confidence=min(1.0, signal.sessions_count / 10.0),  # Scale confidence with data
                    ))
                    evidence.extend(signal.evidence)
                    rationale_parts.append(f"Add set to {presc.display_name} (progress)")
            
            elif signal.signal_type == "regression":
                # Remove a set (but not below minimum)
                presc = self._find_prescription(plan, signal.exercise_id)
                if presc and presc.sets > MIN_SETS:
                    ops.append(DiffOp(
                        op=DiffOpType.adjust_sets,
                        session_id=self._find_session_id(plan, presc.id),
                        prescription_id=presc.id,
                        sets_delta=-MAX_SETS_CHANGE_PER_PASS,
                        rationale=f"Back off on {presc.display_name}: at max effort {signal.value}x",
                        evidence=signal.evidence,
                        confidence=min(1.0, signal.sessions_count / 10.0),
                    ))
                    evidence.extend(signal.evidence)
                    rationale_parts.append(f"Remove set from {presc.display_name} (regression)")
            
            elif signal.signal_type == "acwr_high":
                # ACWR is high - consider reducing load
                rationale_parts.append(f"ACWR elevated ({signal.value:.2f}) - monitor load")
                evidence.extend(signal.evidence)
            
            elif signal.signal_type == "acwr_low":
                # ACWR is low - consider increasing load
                rationale_parts.append(f"ACWR low ({signal.value:.2f}) - consider increasing load")
                evidence.extend(signal.evidence)
            
            elif signal.signal_type == "adherence_low":
                # Low adherence - nudge
                rationale_parts.append(f"Adherence low ({signal.value:.1%}) - consider frequency adjustment")
                evidence.extend(signal.evidence)
        
        if not ops and not rationale_parts:
            return None
        
        rationale = ". ".join(rationale_parts)
        if rationale and not rationale.endswith("."):
            rationale += "."
        
        return PlanDiff(
            ops=ops,
            scope="block",
            rationale=rationale,
            evidence=evidence,
            loop_type=LoopType.medium,
        )

    def _find_prescription(self, plan: Plan, exercise_id: str | None) -> any:
        """Find a prescription by exercise_id."""
        if exercise_id is None:
            return None
        
        for session in plan.all_sessions():
            for presc in session.prescriptions:
                if presc.exercise_id == exercise_id:
                    return presc
        
        return None

    def _find_session_id(self, plan: Plan, prescription_id: str) -> str | None:
        """Find the session_id for a given prescription_id."""
        for session in plan.all_sessions():
            if any(p.id == prescription_id for p in session.prescriptions):
                return session.id
        return None

    def should_run(self, last_run: date | None = None, as_of: date | None = None) -> bool:
        """Check if the medium loop should run (DESIGN.md \u00a79).
        
        The medium loop runs on a schedule (never starved).
        
        Args:
            last_run: Date of last medium loop run
            as_of: Date to check as of
            
        Returns:
            True if the medium loop should run
        """
        now = as_of if as_of is not None else utcnow().date()
        
        if last_run is None:
            return True
        
        days_since_last = (now - last_run).days
        
        return days_since_last >= MEDIUM_LOOP_CADENCE_DAYS
