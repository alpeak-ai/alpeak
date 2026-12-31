"""AthleteProfile implementation (DESIGN.md §5).

The profile is the Model in the control loop: a living, versioned assembly of traits
that represent what the coach knows about the athlete. This module provides:

- TraitGovernor: manages trait lifecycle (corroboration, decay, promotion, rejection)
- AthleteProfile: the assembled view over versioned traits
- ProfileService: orchestrates extraction, governance, and query

All numeric computation is deterministic and owned by this module. The LLM proposes;
the governor disposes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.data.dedupe import effective_observations
from app.data.repository import Repository
from app.models import (
    Observation,
    Plan,
    PlanningInputs,
    ProfileTrait,
    TraitSource,
    TraitStatus,
    canonical_trait,
    concrete_steerable_value,
    is_confirmable_key,
    is_inferred_unconfirmed,
    is_named_gear_only,
    normalize_trait_value,
    preferred_equipment_kinds,
    utcnow,
)
from app.models.common import SINGLE_USER_ID
from app.models.structured_profile import (
    COACHING_PUSH_KEY,
    LIKED_EXERCISES_KEY,
    NOVELTY_KEY,
    style_level,
)

from . import capability, structured_profile
from .extractors import ExtractionContext, ProfileExtractor

# Sources whose values are measured from the athlete's data by the deterministic extractors.
MEASURED_SOURCES = frozenset({TraitSource.inferred_activity, TraitSource.inferred_health, TraitSource.derived})


def trait_authority(t: ProfileTrait) -> int:
    """How much a stored trait row is worth when two rows claim one key: the athlete's own
    word or disposition (declared, confirmed, rejected) > a measurement > an LLM/chat guess."""
    if (
        t.source == TraitSource.declared
        or t.metadata.get("confirmed_by_user")
        or t.status in (TraitStatus.rejected, TraitStatus.superseded)
    ):
        return 3
    if t.source in MEASURED_SOURCES:
        return 2
    return 1

# ---------------------------------------------------------------------------
# TraitGovernor
# ---------------------------------------------------------------------------


class TraitGovernor:
    """Manages trait lifecycle: corroboration, decay, promotion, rejection (DESIGN.md §5).

    The governor enforces the confidence ladder:
    - candidate: observed once / low signal; shown as "I think…", never drives planning
    - active: corroborated (≥N observations / ≥T days, consistent); may drive planning
    - stale: not corroborated within its half-life; decays toward candidate
    - superseded: replaced by a newer, better trait
    - rejected: user corrected it; suppressed but kept for audit

    Rules:
    - Manual entries win: declared traits always override inferred traits
    - Corroboration: a candidate trait becomes active once seen enough times
    - Decay: traits past their half-life decay toward stale status
    - Conflicts surface, never resolve silently
    """

    # Corroboration thresholds
    MIN_CORROBORATION_COUNT = 2  # Minimum observations to promote to active
    MIN_CORROBORATION_DAYS = 1  # Minimum days between observations

    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    def get_all_traits(self, user_id: str = SINGLE_USER_ID) -> list[ProfileTrait]:
        """Get all persisted traits for a user (one governed row per key)."""
        return self.repo.list_traits(user_id)

    def save_trait(self, trait: ProfileTrait) -> ProfileTrait:
        """Upsert a trait into the repository (keyed by user + key)."""
        return self.repo.save_trait(trait)

    def apply_decay(self, traits: list[ProfileTrait], as_of: datetime | None = None) -> list[ProfileTrait]:
        """Apply decay to all traits based on their half-life.

        Traits past their half-life have their confidence reduced and status
        potentially changed to stale.
        """
        now = as_of if as_of is not None else utcnow()
        decayed_traits = []
        
        for trait in traits:
            decayed = trait.decay_toward_stale(as_of=now)
            if decayed != trait:
                decayed_traits.append(decayed)
            else:
                decayed_traits.append(trait)
        
        return decayed_traits

    def corroborate_trait(
        self,
        existing: ProfileTrait | None,
        new_trait: ProfileTrait,
    ) -> ProfileTrait:
        """Corroborate a trait with new evidence.

        If the trait is new (no existing), add it as candidate.
        If the trait exists, update it with new evidence and potentially promote.
        
        Manual entries win: if new_trait is declared and existing is inferred,
        the declared trait supersedes the inferred one.
        """
        now = utcnow()
        
        # Manual entries win: declared always overrides inferred
        if new_trait.source == TraitSource.declared:
            if existing and existing.source != TraitSource.declared:
                # Supersede the inferred trait
                existing = existing.supersede(new_trait)
                self.save_trait(existing)
            return new_trait
        
        if existing is None:
            # New trait, start as candidate
            return new_trait
        
        # Same source: update with corroboration
        if existing.source == new_trait.source:
            # Check if we should promote
            all_evidence = list(set(existing.evidence + new_trait.evidence))
            
            if len(all_evidence) >= self.MIN_CORROBORATION_COUNT:
                # Promote to active if not already
                if existing.status == TraitStatus.candidate:
                    new_status = TraitStatus.active
                else:
                    new_status = existing.status
            else:
                new_status = existing.status
            
            # Higher confidence wins
            new_confidence = max(existing.confidence, new_trait.confidence)
            
            return existing.model_copy(
                update={
                    "value": new_trait.value,
                    "confidence": new_confidence,
                    "evidence": all_evidence,
                    "last_seen": now,
                    "status": new_status,
                }
            )
        
        # Different sources: declared wins over inferred
        if new_trait.source == TraitSource.declared:
            return new_trait
        if existing.source == TraitSource.declared:
            return existing
        
        # The data suggestion pass (LLM) reads the same data the extractors measure: on
        # one key, the measurement wins unless the athlete confirmed the LLM's value.
        if (
            new_trait.source in MEASURED_SOURCES
            and existing.source == TraitSource.inferred_llm
            and not existing.metadata.get("confirmed_by_user")
        ):
            return new_trait.model_copy(update={"id": existing.id})

        # Both inferred: prefer the one with higher confidence
        if new_trait.confidence > existing.confidence:
            return new_trait
        
        return existing

    def resolve_conflict(
        self,
        trait1: ProfileTrait,
        trait2: ProfileTrait,
    ) -> ProfileTrait | None:
        """Resolve a conflict between two traits with the same key.

        Conflicts surface, never resolve silently (DESIGN.md §2.5).
        
        Resolution rules:
        1. Declared always wins over inferred
        2. Higher confidence wins
        3. More recent wins
        4. If still tied, return None to indicate unresolved conflict
        """
        # Same key check
        if trait1.key != trait2.key:
            return trait1  # Not a conflict
        
        # Same trait check
        if trait1.id == trait2.id:
            return trait1
        
        # Declared wins
        if trait1.source == TraitSource.declared and trait2.source != TraitSource.declared:
            return trait1
        if trait2.source == TraitSource.declared and trait1.source != TraitSource.declared:
            return trait2
        
        # Higher confidence wins
        if trait1.confidence > trait2.confidence + 0.1:
            return trait1
        if trait2.confidence > trait1.confidence + 0.1:
            return trait2
        
        # More recent wins
        if trait1.last_seen > trait2.last_seen + timedelta(hours=1):
            return trait1
        if trait2.last_seen > trait1.last_seen + timedelta(hours=1):
            return trait2
        
        # Still tied: unresolved conflict
        return None

    def get_active_traits(self, traits: list[ProfileTrait]) -> list[ProfileTrait]:
        """Get all active traits (status == active)."""
        return [t for t in traits if t.status == TraitStatus.active]

    def get_traits_by_source(
        self,
        traits: list[ProfileTrait],
        source: TraitSource,
    ) -> list[ProfileTrait]:
        """Get all traits from a specific source."""
        return [t for t in traits if t.source == source]

    def get_numeric_traits(self, traits: list[ProfileTrait]) -> dict[str, float]:
        """Get all numeric traits as a key-value map."""
        result = {}
        for trait in traits:
            if trait.is_numeric():
                result[trait.key] = trait.numeric_value() or 0.0
        return result


# ---------------------------------------------------------------------------
# AthleteProfile
# ---------------------------------------------------------------------------


@dataclass
class AthleteProfile:
    """The assembled view over versioned traits (DESIGN.md §5).

    This is the Model in the control loop: the shared input to everything.
    It is an assembled view over versioned traits with governance.

    Attributes:
        user_id: The user this profile belongs to
        traits: All traits for this user
        planning_inputs: Cached PlanningInputs derived from traits
        version: Profile version (bumps when traits change)
        updated_at: When the profile was last updated
    """

    user_id: str = SINGLE_USER_ID
    traits: list[ProfileTrait] = field(default_factory=list)
    planning_inputs: PlanningInputs | None = None
    version: int = 0
    updated_at: datetime = field(default_factory=utcnow)

    def get_trait(self, key: str) -> ProfileTrait | None:
        """Get a trait by key."""
        for trait in self.traits:
            if trait.key == key:
                return trait
        return None

    def get_active_traits(self) -> list[ProfileTrait]:
        """Get all active traits."""
        return [t for t in self.traits if t.status == TraitStatus.active]

    def get_numeric_value(self, key: str) -> float | None:
        """Get the numeric value of a trait."""
        trait = self.get_trait(key)
        if trait and trait.is_numeric():
            return trait.numeric_value()
        return None

    def get_planning_inputs(self) -> PlanningInputs:
        """Get PlanningInputs, computing if not cached."""
        if self.planning_inputs:
            return self.planning_inputs
        
        # Build PlanningInputs from traits
        inputs = PlanningInputs(user_id=self.user_id)
        
        # Extract values from traits
        if self.get_numeric_value("days_per_week"):
            inputs.days_per_week = int(self.get_numeric_value("days_per_week"))
        if self.get_numeric_value("session_minutes"):
            inputs.session_minutes = int(self.get_numeric_value("session_minutes"))
        
        # Experience level
        exp_trait = self.get_trait("experience_level")
        if exp_trait:
            inputs.experience_band = str(exp_trait.value)
        
        # e1RM estimates
        for trait in self.traits:
            if trait.key.startswith("e1rm:"):
                inputs.e1rm_estimates[trait.key] = trait.numeric_value() or 0.0
        
        # Volume targets (from volume_tolerance)
        vol_tol = self.get_numeric_value("volume_tolerance")
        if vol_tol:
            # Simple volume targets based on tolerance
            inputs.volume_targets = {
                "squat": (int(vol_tol * 0.8), int(vol_tol * 1.2)),
                "hinge": (int(vol_tol * 0.8), int(vol_tol * 1.2)),
                "push": (int(vol_tol * 0.8), int(vol_tol * 1.2)),
                "pull": (int(vol_tol * 0.8), int(vol_tol * 1.2)),
            }
        
        # ACWR
        acwr = self.get_numeric_value("acwr")
        if acwr:
            inputs.acwr = acwr
        
        # Detraining
        detraining = self.get_trait("detraining_flag")
        if detraining and isinstance(detraining.value, bool):
            inputs.detraining_flag = detraining.value
        
        ramp = self.get_numeric_value("ramp")
        if ramp:
            inputs.ramp = ramp
        
        # Avoid list
        avoid_trait = self.get_trait("avoid")
        if avoid_trait and isinstance(avoid_trait.value, list):
            inputs.avoid = avoid_trait.value
        
        # Confidence (average of active traits)
        active_traits = self.get_active_traits()
        if active_traits:
            inputs.confidence = sum(t.confidence for t in active_traits) / len(active_traits)
        
        self.planning_inputs = inputs
        return inputs

    def to_summary(self) -> str:
        """Generate a human-readable summary of the profile."""
        lines = [f"Athlete Profile for {self.user_id} (v{self.version})"]
        lines.append("")
        
        # Active traits by category
        declared = [t for t in self.traits if t.source == TraitSource.declared]
        inferred = [t for t in self.traits if t.source in (
            TraitSource.inferred_activity,
            TraitSource.inferred_health,
            TraitSource.inferred_chat,
        )]
        derived = [t for t in self.traits if t.source == TraitSource.derived]
        
        if declared:
            lines.append("Declared:")
            for t in declared:
                lines.append(f"  - {t.key}: {t.value} (confidence: {t.confidence:.1f})")
            lines.append("")
        
        if inferred:
            lines.append("Inferred:")
            for t in inferred:
                lines.append(f"  - {t.key}: {t.value} (confidence: {t.confidence:.1f}, source: {t.source.value})")
            lines.append("")
        
        if derived:
            lines.append("Derived:")
            for t in derived:
                lines.append(f"  - {t.key}: {t.value} (confidence: {t.confidence:.1f})")
            lines.append("")
        
        # Planning inputs summary
        if self.planning_inputs:
            lines.append("Planning Inputs:")
            if self.planning_inputs.days_per_week:
                lines.append(f"  - Days/week: {self.planning_inputs.days_per_week}")
            if self.planning_inputs.session_minutes:
                lines.append(f"  - Session length: {self.planning_inputs.session_minutes} min")
            if self.planning_inputs.experience_band:
                lines.append(f"  - Experience: {self.planning_inputs.experience_band}")
            if self.planning_inputs.detraining_flag:
                lines.append(f"  - Detraining: Yes (ramp: {self.planning_inputs.ramp:.2f})")
            if self.planning_inputs.acwr:
                lines.append(f"  - ACWR: {self.planning_inputs.acwr:.2f}")
            lines.append("")
        
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# ProfileService
# ---------------------------------------------------------------------------


class ProfileService:
    """Orchestrates profile extraction, governance, and query (DESIGN.md §5).

    This is the main entry point for profile operations. It:
    1. Extracts traits from observations using deterministic extractors
    2. Applies governance (corroboration, decay, conflict resolution)
    3. Assembles the AthleteProfile
    4. Provides query and view functions

    The service is stateless: it reads from and writes to the Repository.
    """

    def __init__(self, repo: Repository) -> None:
        self.repo = repo
        self.governor = TraitGovernor(repo)
        # Names of the extractors that raised during the last build_profile (skipped,
        # logged); the sync job reports them as a warning instead of staying silent.
        self.last_failed_extractors: list[str] = []

    def build_profile(
        self,
        user_id: str = SINGLE_USER_ID,
        observations: list[Observation] | None = None,
        plan: Plan | None = None,
        as_of: datetime | None = None,
    ) -> AthleteProfile:
        """Build the AthleteProfile from observations and plan.

        Steps:
        1. Get existing traits from repository
        2. Extract new traits from observations
        3. Apply governance (corroboration, decay, conflict resolution)
        4. Assemble the profile
        """
        now = as_of if as_of is not None else utcnow()
        
        # Get observations if not provided
        if observations is None:
            from app.data.observation import ObservationQuery
            observations = effective_observations(self.repo, 
                ObservationQuery(user_id=user_id)
            )
        
        # Get existing traits (from repository or computed)
        existing_traits = self._concretize_steerable(
            self._canonicalize_stored(self.get_all_traits(user_id))
        )
        
        # Extract new traits from observations
        ctx = ExtractionContext(
            user_id=user_id,
            observations=observations,
            as_of=now,
        )
        extracted = ProfileExtractor.extract(ctx, planned_dates=None)
        self.last_failed_extractors = list(extracted.failed)
        
        # Merge existing and extracted traits
        all_traits = list(existing_traits)
        trait_map: dict[str, ProfileTrait] = {}
        
        # Add existing traits to map
        for trait in existing_traits:
            trait_map[trait.key] = trait
        
        # Merge extracted traits. Rejected/superseded rows are user dispositions —
        # re-derived evidence must never resurrect them, so they pass through untouched.
        for trait in extracted.traits:
            existing = trait_map.get(trait.key)
            if existing is not None and existing.status in (
                TraitStatus.rejected, TraitStatus.superseded,
            ):
                continue
            merged = self.governor.corroborate_trait(existing, trait)
            trait_map[trait.key] = merged
        
        # Apply decay
        all_traits = list(trait_map.values())
        all_traits = self.governor.apply_decay(all_traits, as_of=now)
        
        # Resolve conflicts
        final_traits = self._resolve_conflicts(all_traits)

        # Persist the governed traits: the profile is built incrementally — every call
        # (backfill, pull, chat message, logged session) accumulates into the stored set.
        for trait in final_traits:
            self.governor.save_trait(trait)

        # Build planning inputs
        planning_inputs_dict = extracted.planning_inputs
        planning_inputs = self._build_planning_inputs(final_traits, planning_inputs_dict)
        
        # Build and return profile
        profile = AthleteProfile(
            user_id=user_id,
            traits=final_traits,
            planning_inputs=planning_inputs,
            version=0,  # Will be incremented when persisted
            updated_at=now,
        )
        
        return profile

    def get_all_traits(self, user_id: str = SINGLE_USER_ID) -> list[ProfileTrait]:
        """Get all traits for a user."""
        return self.governor.get_all_traits(user_id)

    def get_profile(
        self,
        user_id: str = SINGLE_USER_ID,
        plan: Plan | None = None,
    ) -> AthleteProfile:
        """Get the current AthleteProfile for a user."""
        return self.build_profile(user_id, plan=plan)

    def update_trait(
        self,
        trait: ProfileTrait,
    ) -> ProfileTrait:
        """Update or add a trait."""
        return self.governor.save_trait(trait)

    def reject_trait(
        self,
        key: str,
        reason: str,
        user_id: str = SINGLE_USER_ID,
    ) -> ProfileTrait | None:
        """Reject a trait (user correction)."""
        existing = self.get_trait(key, user_id)
        if existing:
            rejected = existing.reject(reason)
            self.update_trait(rejected)
            return rejected
        return None

    def get_trait(self, key: str, user_id: str = SINGLE_USER_ID) -> ProfileTrait | None:
        """Get a specific trait by key."""
        traits = self.get_all_traits(user_id)
        for trait in traits:
            if trait.key == key:
                return trait
        return None

    def _canonicalize_stored(self, traits: list[ProfileTrait]) -> list[ProfileTrait]:
        """One fact, one key (app.models.canonical_trait): delete stored raw-data rows
        (per-exercise counts, exercise variety, muscle-group tallies) and move rows stored
        under an alias onto the canonical key. When both exist, the row with more authority
        keeps the key (`trait_authority`; the canonical row on a tie) and the other is
        deleted, so the profile shows one training-days trait, not two that disagree."""
        by_key = {t.key: t for t in traits}
        for t in list(traits):
            if by_key.get(t.key) is not t:
                continue
            canon = canonical_trait(t.key, t.value)
            if canon is None and t.source == TraitSource.declared:
                continue  # the athlete's own entry stays, whatever its key
            if canon is None:
                self.repo.delete_trait(t.user_id, t.key)
                by_key.pop(t.key, None)
                continue
            key, value = canon
            if key == t.key and value == t.value:
                continue
            moved = t.model_copy(update={"key": key, "value": value})
            if key != t.key:
                self.repo.delete_trait(t.user_id, t.key)
                by_key.pop(t.key, None)
                current = by_key.get(key)
                if current is not None and trait_authority(current) >= trait_authority(moved):
                    continue
                if current is not None:
                    moved = moved.model_copy(update={"id": current.id})
            by_key[key] = self.governor.save_trait(moved)
        return list(by_key.values())

    def _concretize_steerable(self, traits: list[ProfileTrait]) -> list[ProfileTrait]:
        """Clean stored steerable inferences: normalize parseable values ("3x a week" →
        3) and delete vague ones ("Multiple times per week") so a concrete inference can
        take the key and nobody is asked to confirm nothing (DESIGN.md §5, §13 You).
        Declared, user-confirmed, rejected and superseded rows are left as they are."""
        kept: list[ProfileTrait] = []
        for t in traits:
            if is_named_gear_only(t):  # gear named in chat isn't gear they have
                self.repo.delete_trait(t.user_id, t.key)
                continue
            if (
                not is_confirmable_key(t.key)
                or not is_inferred_unconfirmed(t)
                or t.status in (TraitStatus.rejected, TraitStatus.superseded)
            ):
                kept.append(t)
                continue
            value = concrete_steerable_value(t.key, t.value)
            if value is None:
                self.repo.delete_trait(t.user_id, t.key)
                continue
            if value != t.value:
                t = self.governor.save_trait(t.model_copy(update={"value": value}))
            kept.append(t)
        return kept

    def _resolve_conflicts(self, traits: list[ProfileTrait]) -> list[ProfileTrait]:
        """Resolve conflicts between traits with the same key."""
        trait_map: dict[str, ProfileTrait] = {}
        conflicts: list[tuple[ProfileTrait, ProfileTrait]] = []
        
        for trait in traits:
            if trait.key in trait_map:
                conflicts.append((trait_map[trait.key], trait))
            else:
                trait_map[trait.key] = trait
        
        # For each conflict, resolve it
        for t1, t2 in conflicts:
            resolved = self.governor.resolve_conflict(t1, t2)
            if resolved is not None:
                trait_map[t2.key] = resolved
            # If unresolved, keep both for now (conflict will surface in UI)
        
        return list(trait_map.values())

    def _build_planning_inputs(
        self,
        traits: list[ProfileTrait],
        extracted_inputs: dict[str, Any],
    ) -> PlanningInputs:
        """Build PlanningInputs from the governed traits (DESIGN.md §9 calibration bridge).

        Only traits that may drive planning count: rejected / superseded traits never do,
        and numbers that set loads (e1RM) must be `active` — a stale or candidate estimate
        never auto-loads (§5 ladder e1RM garbage in). Declared traits win over the
        inferred keys they overlap (manual wins, §2.6)."""
        inputs = PlanningInputs(user_id=SINGLE_USER_ID)

        # Scalar extractor outputs that have a PlanningInputs field (ramp, detraining, acwr…)
        for key, value in extracted_inputs.items():
            if hasattr(inputs, key) and key != "e1rm_estimates":
                setattr(inputs, key, value)

        usable = [
            t for t in traits
            if t.status not in (TraitStatus.rejected, TraitStatus.superseded)
        ]
        by_key = {t.key: t for t in usable}

        def num(key: str) -> float | None:
            t = by_key.get(key)
            if t is None:
                return None
            v = normalize_trait_value(t.key, t.value)
            return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

        days = num("days_per_week")
        if days is None:
            days = num("avg_sessions_per_week")
        if days:
            inputs.days_per_week = max(1, min(6, round(days)))
        minutes = num("session_minutes")
        if minutes:
            inputs.session_minutes = round(minutes)
        exp = by_key.get("experience_level")
        if exp is not None and exp.value:
            inputs.experience_band = str(getattr(exp.value, "value", exp.value))
        days_trait = by_key.get("primary_training_days")
        if days_trait is not None:
            weekdays = concrete_steerable_value("primary_training_days", days_trait.value)
            if isinstance(weekdays, list):
                inputs.training_days = [str(d) for d in weekdays]
        from app.coach import events

        inputs.recurring_events = events.recurring_from(usable)
        weekly = by_key.get("weekly_sets_by_pattern")
        if weekly is not None and isinstance(weekly.value, dict):
            inputs.weekly_sets_by_pattern = {
                str(k): float(v) for k, v in weekly.value.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            }
        missing = by_key.get("undertrained_patterns")
        if missing is not None and isinstance(missing.value, list):
            inputs.undertrained_patterns = [str(p) for p in missing.value]
        # The lifts the athlete actually does (revealed preference): the planner leads with
        # them within each movement pattern.
        # The lifts the athlete said they prefer (declared `liked_exercises`) come first.
        prior: list[str] = []
        declared = by_key.get(LIKED_EXERCISES_KEY)
        if (declared is not None and structured_profile._is_declared(declared)
                and isinstance(declared.value, list)):
            prior += [str(v) for v in declared.value if str(v).strip()]
        liked = by_key.get("preferred_exercises")
        if liked is not None and isinstance(liked.value, list):
            prior += [str(v) for v in liked.value if str(v).strip()]
        if prior:
            inputs.exercise_prior = list(dict.fromkeys(prior))[:12]

        # Never-lists: declared only (a preference is never a never, §5 structured profile).
        inputs.never_equipment = structured_profile.never_equipment(usable)
        inputs.never_exercises = structured_profile.never_exercises(usable)
        gear = by_key.get("preferred_equipment")
        if gear is not None:
            inputs.preferred_equipment = [
                k for k in preferred_equipment_kinds(gear.value)
                if k not in inputs.never_equipment
            ]

        # Newest last: an exercise renamed since has a measure under each name, read as one.
        for t in sorted(usable, key=lambda t: t.last_seen):
            if t.key.startswith("e1rm:") and t.status == TraitStatus.active and t.is_numeric():
                inputs.e1rm_estimates[t.key] = t.numeric_value() or 0.0
            elif t.key == "acwr" and t.is_numeric():
                inputs.acwr = t.numeric_value()
            elif t.key == "ramp" and t.is_numeric():
                inputs.ramp = t.numeric_value() or 1.0
            elif t.key == "detraining_flag" and isinstance(t.value, bool):
                inputs.detraining_flag = t.value
            elif t.key == "avoided_exercises" and isinstance(t.value, list):
                inputs.avoid = [str(v) for v in t.value]

        _merge_known_weights(inputs, usable)

        # Capability ladders: measured rungs, overridden per family by what the athlete
        # said ("I can do 10 pull-ups"); a family in neither stays unknown.
        inputs.capabilities = capability_levels(by_key)
        if inputs.experience_band is None:
            inputs.experience_band = capability.band(
                capability.levels_for(inputs.capabilities, None))
        push = by_key.get(COACHING_PUSH_KEY)
        if push is not None and structured_profile._is_declared(push):
            level = style_level(push.value)
            if level is not None:
                inputs.coaching_push = level.value
        novelty = by_key.get(NOVELTY_KEY)
        if novelty is not None and structured_profile._is_declared(novelty):
            level = style_level(novelty.value)
            if level is not None:
                inputs.novelty_appetite = level.value

        # Calculate confidence as average of active traits
        active_traits = [t for t in usable if t.status == TraitStatus.active]
        if active_traits:
            inputs.confidence = sum(t.confidence for t in active_traits) / len(active_traits)

        return inputs

    def get_what_i_see_view(
        self,
        user_id: str = SINGLE_USER_ID,
        plan: Plan | None = None,
    ) -> str:
        """Get the read-only 'what I see' view for the profile (DESIGN.md §5).

        This is the user-facing view that shows every trait with source, confidence,
        recency, and evidence. Everything is editable from the profile screen.
        """
        profile = self.get_profile(user_id, plan)
        return profile.to_summary()

    def get_planning_inputs(
        self,
        user_id: str = SINGLE_USER_ID,
        plan: Plan | None = None,
    ) -> PlanningInputs:
        """Get PlanningInputs for the planner (DESIGN.md §9 calibration bridge)."""
        profile = self.get_profile(user_id, plan)
        return profile.get_planning_inputs()


def _merge_known_weights(inputs: PlanningInputs, traits: list[ProfileTrait]) -> None:
    """Starting-weight evidence per lift (app/coach/start_loads.py): the measured e1RMs
    already in `inputs`, then the usual weight × reps the athlete gave ("I know my
    weights", declared `known_weight:<lift>`), which wins over the measured estimate unless
    that has sets logged after the declaration (manual wins, §2.6; a newer real set wins
    over an older word)."""
    from app.coach import start_loads

    measured = {t.key: t for t in traits
                if t.key.startswith("e1rm:") and t.status == TraitStatus.active}
    for key in inputs.e1rm_estimates:
        inputs.e1rm_sources[start_loads.norm(key.split(":", 1)[-1])] = "measured"
    for t in traits:
        if not t.key.startswith(start_loads.KNOWN_PREFIX) or t.source != TraitSource.declared:
            continue
        given = start_loads.known_value(t.value)
        if given is None:
            continue
        name = start_loads.norm(t.key[len(start_loads.KNOWN_PREFIX):])
        key = f"e1rm:{name}"
        newer = max((m for k, m in measured.items()
                     if start_loads.norm(k.split(":", 1)[-1]) == name),
                    key=lambda m: m.last_seen, default=None)
        if newer is not None and newer.last_seen > t.last_seen:
            continue
        inputs.e1rm_estimates = {k: v for k, v in inputs.e1rm_estimates.items()
                                 if start_loads.norm(k.split(":", 1)[-1]) != name}
        inputs.e1rm_estimates[key] = start_loads.estimate_1rm(given[0], given[1])
        inputs.e1rm_sources[name] = "declared"


def capability_levels(by_key: dict[str, ProfileTrait]) -> dict[str, dict[str, Any]]:
    """Family -> {"rung", "source", "ready"} from the measured and declared capability
    traits (declared wins per family: manual wins, §2.6)."""
    out: dict[str, dict[str, Any]] = {}
    for key, source in ((capability.MEASURED_KEY, "measured"),
                        (capability.DECLARED_KEY, "declared")):
        t = by_key.get(key)
        if t is None or not isinstance(t.value, dict):
            continue
        if source == "declared" and not structured_profile._is_declared(t):
            continue
        for fam, info in t.value.items():
            if capability.family(str(fam)) is None or not isinstance(info, dict):
                continue
            rung = capability._int(capability.upgrade(str(fam), info).get("rung"))
            if rung is None:
                continue
            out[str(fam)] = {"rung": rung, "source": source, "ready": bool(info.get("ready"))}
    return out
