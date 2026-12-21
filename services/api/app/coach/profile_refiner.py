"""Profile Refiner - Continuous profile refinement from conversation analysis.

This module handles the continuous refinement of the AthleteProfile from
conversation analysis results. It:
- Maps conversation analysis to profile traits
- Validates and merges conversation-derived traits
- Handles corroboration and conflict resolution
- Applies appropriate confidence scoring

Phase 3 of BUILD_PLAN.md: Profile Refinement from Conversation.

The LLM proposes (via conversation_analyzer); this module disposes (validates and applies).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from app.coach import chat_traits
from app.models import (
    ProfileTrait,
    TraitSource,
    TraitStatus,
    canonical_trait,
    concrete_steerable_value,
    is_confirmable_key,
    is_inferred_unconfirmed,
    needs_confirmation,
    preferred_equipment_kinds,
    utcnow,
)
from app.models.common import SINGLE_USER_ID
from app.models.structured_profile import NEVER_EQUIPMENT_KEY, NEVER_EXERCISES_KEY

if TYPE_CHECKING:
    from app.coach.conversation_analyzer import MessageAnalysis, PotentialTrait
    from app.coach.profile import ProfileService


# ---------------------------------------------------------------------------
# Trait Mapping
# ---------------------------------------------------------------------------

class ConversationTraitMapper:
    """Maps conversation analysis results to profile traits.
    
    Handles the conversion of PotentialTrait objects from conversation analysis
    into proper ProfileTrait objects that can be stored in the profile.
    """

    # Mapping from conversation trait keys to profile trait keys
    TRAIT_KEY_MAPPING: ClassVar[dict[str, str]] = {
        # Goals
        "goal": "primary_goal",
        "goals": "goals",
        "declare_goal": "primary_goal",
        
        # Experience
        "experience": "experience_level",
        "experience_level": "experience_level",
        "declare_experience": "experience_level",
        
        # Preferences
        "preference": "preferences",
        "preferences": "preferences",
        "declare_preference": "preferences",
        "preferred_exercises": "preferred_exercises",
        "equipment_access": "equipment_access",
        
        # Constraints
        "constraint": "constraints",
        "constraints": "constraints",
        "declare_constraint": "constraints",
        "injury": "injuries",
        "injuries": "injuries",
        
        # History
        "history": "lifetime_history",
        "declare_history": "lifetime_history",
        
        # Workout data
        "reported_performance": "recent_performance",
        "workout_frequency": "avg_sessions_per_week",
        "workout_duration": "session_minutes",
    }

    @staticmethod
    def map_potential_trait(
        potential: PotentialTrait,
        user_id: str = SINGLE_USER_ID,
        message_id: str | None = None,
    ) -> ProfileTrait | None:
        """Map a PotentialTrait from conversation analysis to a ProfileTrait, or None when
        it may not be stored (app/coach/chat_traits.py): only
        allowlisted keys, values checked per key, always `inferred_chat` and a candidate
        whatever source, confirmation flag or confidence the model claimed.

        Args:
            potential: The PotentialTrait from conversation analysis
            user_id: The user ID
            message_id: The message ID for evidence tracking

        Returns:
            A ProfileTrait ready to be added to the profile, or None
        """
        mapped_key = ConversationTraitMapper.TRAIT_KEY_MAPPING.get(
            potential.key.strip().lower(), potential.key.strip().lower()
        )
        canon = canonical_trait(mapped_key, potential.value)
        if canon is None or canon[0] not in chat_traits.CHAT_TRAIT_KEYS:
            return None
        value = chat_traits.safe_value(canon[0], canon[1])
        if value is None:
            return None

        evidence = chat_traits.clip_evidence(list(potential.evidence)[:3])
        if message_id:
            evidence.append(message_id)

        return ProfileTrait(
            user_id=user_id,
            key=canon[0],
            value=value,
            source=TraitSource.inferred_chat,
            confidence=min(potential.confidence, 0.8),
            evidence=evidence,
            first_seen=utcnow(),
            last_seen=utcnow(),
            half_life=None,  # Let the governor determine
            status=TraitStatus.candidate,
            metadata={
                "context": chat_traits.clean_text(potential.context, 120),
                "from_conversation": True,
                "requires_confirmation": True,
            },
        )


def _canonical_key(key: str) -> str:
    canon = canonical_trait(key, None)
    return canon[0] if canon is not None else key


def liked_equipment(said) -> list[str]:
    """The equipment kinds the athlete says they prefer, as the model read it (`heard` like
    items with equipment): "I prefer dumbbells or machines over barbells" ->
    ["dumbbell", "machine"]."""
    out: list[str] = []
    for h in said:
        if h.kind == "like" and h.equipment:
            out += [k for k in preferred_equipment_kinds(h.equipment) if k not in out]
    return out


def states_equipment_preference(analysis: MessageAnalysis, said=()) -> bool:
    """Whether this turn ranks equipment ("I prefer dumbbells over barbells"), as the
    reading heard it: such a turn says nothing about what the athlete has."""
    if liked_equipment(said):
        return True
    return any(
        _canonical_key(t.key) == "preferred_equipment" and t.value
        for t in analysis.potential_traits
    )


# ---------------------------------------------------------------------------
# Profile Refiner
# ---------------------------------------------------------------------------

class ProfileRefiner:
    """Refines the AthleteProfile from conversation analysis.
    
    This is the main entry point for profile refinement from conversation.
    It coordinates:
    1. Trait mapping from conversation analysis
    2. Validation of mapped traits
    3. Merging with existing profile
    4. Conflict resolution
    5. Persistence
    """

    def __init__(self, profile_service: ProfileService) -> None:
        """Initialize with a ProfileService.
        
        Args:
            profile_service: The ProfileService for profile operations
        """
        self.profile_service = profile_service
        self.mapper = ConversationTraitMapper()

    def refine_from_analysis(
        self,
        analysis: MessageAnalysis,
        user_id: str = SINGLE_USER_ID,
        message: str = "",
        said=(),
    ) -> list[ProfileTrait]:
        """Refine the profile from a conversation analysis.
        
        Args:
            analysis: The MessageAnalysis from conversation_analyzer
            user_id: The user ID
        
        Returns:
            List of traits that were added or updated
        """
        updated_traits = []
        states_preference = states_equipment_preference(analysis, said)

        # Map potential traits from analysis
        for potential in analysis.potential_traits:
            if potential.value is None:  # an unstated value is not a trait (§5)
                continue
            if states_preference and _canonical_key(potential.key) == "equipment_access":
                # "I prefer dumbbells over barbells" ranks gear; it doesn't list the kit.
                continue
            trait = self.mapper.map_potential_trait(
                potential, user_id, analysis.message_id
            )
            if trait is None:
                continue
            result = self._apply_trait(trait, user_id)
            if result:
                updated_traits.append(result)
        
        # Update profile timestamp
        self.profile_service.get_profile(user_id)
        
        return updated_traits

    def refine_from_turn(
        self, analysis: MessageAnalysis, message: str, user_id: str = SINGLE_USER_ID,
        said=(),
    ) -> list[ProfileTrait]:
        """Everything one chat turn teaches the profile: the analyzer's traits, then what
        the athlete stated about themselves as it heard them (declared, wins)."""
        return [
            *self.refine_from_analysis(analysis, user_id, message=message, said=said),
            *self.record_heard(said, message, user_id),
        ]

    def record_heard(self, said, message: str,
                     user_id: str = SINGLE_USER_ID) -> list[ProfileTrait]:
        """Durable preferences the athlete stated, as the model heard them (quote-checked
        `said`), saved as declared traits: the equipment they prefer ("I prefer dumbbells
        or machines over barbells", which the planner and the exercise search pick first)
        and what they can do ("I can do 10 pull-ups")."""
        saved = self._record_capabilities(said, message, user_id)
        kinds = liked_equipment(said)
        if not kinds:
            return saved
        trait = ProfileTrait(
            user_id=user_id,
            key="preferred_equipment",
            value=kinds,
            source=TraitSource.declared,
            confidence=1.0,
            evidence=[message[:200]],
            first_seen=utcnow(),
            last_seen=utcnow(),
            status=TraitStatus.active,
            metadata={"from_conversation": True},
        )
        applied = self._apply_trait(trait, user_id)
        return [*saved, applied] if applied else saved

    def _record_capabilities(self, said, message: str, user_id: str) -> list[ProfileTrait]:
        """"I can do 10 pull-ups" / "I can't do a pull-up yet": the athlete's rung in that
        capability family, declared, merged per family with what they said before
        (DESIGN.md §5 capability model). It wins over the measured rung."""
        from app.coach import capability

        stated = capability.stated_capabilities(said)
        if not stated:
            return []
        existing = self.profile_service.get_trait(capability.DECLARED_KEY, user_id)
        before = (
            dict(existing.value)
            if existing is not None and existing.source == TraitSource.declared
            and existing.status not in (TraitStatus.rejected, TraitStatus.superseded)
            and isinstance(existing.value, dict) else {}
        )
        merged = {**before, **stated}
        if merged == before:
            return []
        trait = ProfileTrait(
            user_id=user_id,
            key=capability.DECLARED_KEY,
            value=merged,
            source=TraitSource.declared,
            confidence=1.0,
            evidence=[*(existing.evidence[-4:] if existing else []), message[:200]],
            first_seen=existing.first_seen if existing else utcnow(),
            last_seen=utcnow(),
            status=TraitStatus.active,
            metadata={"from_conversation": True},
        )
        return [self.profile_service.repo.save_trait(trait)]

    def record_never_items(self, kinds: list[str], exercises: list[str], message: str,
                           user_id: str = SINGLE_USER_ID) -> list[ProfileTrait]:
        """Add equipment kinds and exercise phrases to the never-lists (declared, merged
        with what is already there). Only the profile screen takes items off. Called with
        the model's reading of the message (app/coach/heard.py)."""
        out: list[ProfileTrait] = []
        for key, values in ((NEVER_EQUIPMENT_KEY, kinds), (NEVER_EXERCISES_KEY, exercises)):
            if not values:
                continue
            existing = self.profile_service.get_trait(key, user_id)
            before = (
                [str(v) for v in existing.value]
                if existing is not None and existing.source == TraitSource.declared
                and existing.status not in (TraitStatus.rejected, TraitStatus.superseded)
                and isinstance(existing.value, list) else []
            )
            merged = list(dict.fromkeys([*before, *values]))
            if merged == before:
                continue
            trait = ProfileTrait(
                user_id=user_id,
                key=key,
                value=merged,
                source=TraitSource.declared,
                confidence=1.0,
                evidence=[*(existing.evidence[-4:] if existing else []), message[:200]],
                first_seen=existing.first_seen if existing else utcnow(),
                last_seen=utcnow(),
                status=TraitStatus.active,
                metadata={"from_conversation": True},
            )
            out.append(self.profile_service.repo.save_trait(trait))
        return out

    def _apply_trait(
        self,
        trait: ProfileTrait,
        user_id: str = SINGLE_USER_ID,
    ) -> ProfileTrait | None:
        """Apply a trait to the profile with validation and conflict resolution.
        
        Args:
            trait: The trait to apply
            user_id: The user ID
        
        Returns:
            The applied trait (may be modified), or None if rejected
        """
        # One fact, one key: aliases land on the canonical key, raw per-exercise keys are
        # never stored (app.models.canonical_trait).
        canon = canonical_trait(trait.key, trait.value)
        if canon is None:
            return None
        if canon != (trait.key, trait.value):
            trait = trait.model_copy(update={"key": canon[0], "value": canon[1]})

        # A steerable inference must be concrete ("3" sessions/week, not "multiple times
        # per week"): vague values are dropped, parseable ones normalized.
        if is_inferred_unconfirmed(trait) and is_confirmable_key(trait.key):
            value = concrete_steerable_value(trait.key, trait.value)
            if value is None:
                return None
            if value != trait.value:
                trait = trait.model_copy(update={"value": value})

        # Get existing trait with same key
        existing = self.profile_service.get_trait(trait.key, user_id)
        
        # Handle conflict resolution
        if existing:
            # Manual entries win over inferred
            if existing.source == TraitSource.declared and trait.source != TraitSource.declared:
                # Don't override declared traits with inferred ones
                # But we can add the new evidence to the existing trait
                if trait.source == TraitSource.inferred_chat:
                    # Update evidence but keep existing value
                    existing.evidence = chat_traits.clip_evidence(
                        [*existing.evidence, *trait.evidence])
                    existing.last_seen = utcnow()
                    self.profile_service.update_trait(existing)
                return None
            
            # Same source: corroborate
            if existing.source == trait.source:
                # Update with new evidence
                all_evidence = chat_traits.clip_evidence(existing.evidence + trait.evidence)
                new_confidence = min(0.99, existing.confidence + (1 - existing.confidence) * 0.3)
                
                updated = existing.model_copy(update={
                    "value": trait.value,
                    "confidence": new_confidence,
                    "evidence": all_evidence,
                    "last_seen": utcnow(),
                })
                
                # Promote to active if enough evidence
                if len(all_evidence) >= 2 and updated.status == TraitStatus.candidate:
                    updated = updated.model_copy(update={"status": TraitStatus.active})
                
                self.profile_service.update_trait(updated)
                return updated
            
            # Different sources: declared wins, then higher confidence wins
            if trait.source == TraitSource.declared:
                # New declared trait supersedes existing
                self.profile_service.update_trait(trait)
                return trait
            
            if existing.source == TraitSource.declared:
                # Existing declared trait wins
                return None
            
            # Both inferred: higher confidence wins
            if trait.confidence > existing.confidence + 0.15:
                self.profile_service.update_trait(trait)
                return trait
            
            return None
        
        # No existing trait: add new one
        self.profile_service.update_trait(trait)
        return trait

    def get_pending_confirmations(
        self,
        user_id: str = SINGLE_USER_ID,
    ) -> list[ProfileTrait]:
        """Get all traits that require user confirmation.
        
        Args:
            user_id: The user ID
        
        Returns:
            Unconfirmed candidate traits with a user-steerable key (CONFIRMABLE_TRAIT_KEYS);
            hard facts and data inferences are never queued for confirmation.
        """
        all_traits = self.profile_service.get_all_traits(user_id)
        return [t for t in all_traits if needs_confirmation(t)]

    def confirm_trait(
        self,
        key: str,
        user_id: str = SINGLE_USER_ID,
    ) -> ProfileTrait | None:
        """Confirm a trait (promote from candidate to active).
        
        Args:
            key: The trait key
            user_id: The user ID
        
        Returns:
            The updated trait, or None if not found
        """
        trait = self.profile_service.get_trait(key, user_id)
        if trait:
            updated = trait.model_copy(update={
                "status": TraitStatus.active,
                "confidence": min(0.99, trait.confidence + 0.2),
                "metadata": {**trait.metadata, "requires_confirmation": False},
            })
            self.profile_service.update_trait(updated)
            return updated
        return None

    def reject_trait(
        self,
        key: str,
        reason: str,
        user_id: str = SINGLE_USER_ID,
    ) -> ProfileTrait | None:
        """Reject a trait (user correction).
        
        Args:
            key: The trait key
            reason: Reason for rejection
            user_id: The user ID
        
        Returns:
            The rejected trait, or None if not found
        """
        return self.profile_service.reject_trait(key, reason, user_id)


# ---------------------------------------------------------------------------
# Module exports
# ---------------------------------------------------------------------------

_refiner: ProfileRefiner | None = None


def get_refiner(profile_service: ProfileService | None = None) -> ProfileRefiner:
    """Get the singleton ProfileRefiner instance.
    
    Args:
        profile_service: ProfileService instance. If not provided, must be set via set_refiner()
    
    Returns:
        ProfileRefiner instance
    
    Raises:
        RuntimeError: If profile_service is not provided and refiner not initialized
    """
    global _refiner
    if _refiner is None:
        if profile_service is None:
            from app.container import get_container
            profile_service = get_container().orchestrator.profile_service
        _refiner = ProfileRefiner(profile_service)
    return _refiner


def set_refiner(refiner: ProfileRefiner) -> None:
    """Set the singleton ProfileRefiner instance.
    
    Args:
        refiner: The ProfileRefiner instance to use
    """
    global _refiner
    _refiner = refiner
