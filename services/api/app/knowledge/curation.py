"""Curation gate for synthesized knowledge (DESIGN.md §16 step 7).

The curation gate provides a manual review mechanism for insights generated
by the LLM synthesizer. It ensures that only high-quality, validated knowledge
is added to the knowledge base.

Key principles:
- Manual review required before approval
- Versioned changes with audit trail
- Rejection with feedback for improvement
- Integration with synthesis pipeline
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.models.knowledge import (
    CurationItem,
    CurationStatus,
    InsightType,
    KnowledgeEntry,
    KnowledgePack,
    PackStatus,
    ReviewAction,
    SynthesisInsight,
    SynthesisResult,
)

if TYPE_CHECKING:
    from .repository import KnowledgePackRepository

logger = logging.getLogger(__name__)


@dataclass
class CurationConfig:
    """Configuration for the curation gate."""

    auto_approve_confidence: float = 0.95  # Auto-approve insights with high confidence
    require_review_below: float = 0.8  # Require review for insights below this confidence
    max_pending: int = 100  # Maximum items in pending queue
    review_timeout_days: int = 30  # Timeout for review (items auto-rejected if not reviewed)


class CurationGate:
    """Manual review mechanism for synthesized knowledge.

    The curation gate:
    1. Receives synthesis results from the synthesizer
    2. Routes insights to the appropriate review queue
    3. Provides interface for reviewers to approve/reject
    4. Applies approved insights to knowledge packs
    5. Tracks audit trail of all decisions

    Deterministic constraints:
    - All decisions are recorded with timestamps
    - No randomness in routing or decisions
    - Clock injected via datetime.now() (but can be overridden for tests)
    """

    def __init__(
        self,
        repository: KnowledgePackRepository,
        config: CurationConfig | None = None,
        get_now: Callable[[], datetime] | None = None,
    ) -> None:
        """Initialize the curation gate.

        Args:
            repository: Knowledge pack repository
            config: Optional curation configuration
            get_now: Function to get current time (for testing)
        """
        self.repository = repository
        self.config = config or CurationConfig()
        self._get_now = get_now or datetime.now
        self._pending: dict[str, CurationItem] = {}
        self._reviewed: dict[str, CurationItem] = {}
        self._audit_log: list[dict[str, Any]] = []

    def submit_for_review(
        self,
        synthesis_result: SynthesisResult,
    ) -> list[CurationItem]:
        """Submit synthesis results for curation review.

        Args:
            synthesis_result: The synthesis result to review

        Returns:
            List of curation items created
        """
        items = []
        now = self._get_now()

        for insight in synthesis_result.insights:
            # Check if auto-approve based on confidence
            if insight.confidence >= self.config.auto_approve_confidence:
                # Auto-approve high-confidence insights
                item = self._auto_approve(insight, synthesis_result, now)
                if item:
                    items.append(item)
                    self._log_audit(
                        "auto_approve",
                        item.id,
                        synthesis_result.athlete_id,
                        now,
                        {"confidence": insight.confidence},
                    )
                continue

            # Check if below threshold for review
            if insight.confidence < self.config.require_review_below:
                # Low confidence - auto-reject or flag for revision
                item = self._create_item(insight, synthesis_result, now)
                item.status = CurationStatus.needs_revision
                self._pending[item.id] = item
                items.append(item)
                self._log_audit(
                    "needs_revision",
                    item.id,
                    synthesis_result.athlete_id,
                    now,
                    {"confidence": insight.confidence, "reason": "low_confidence"},
                )
                continue

            # Normal review queue
            item = self._create_item(insight, synthesis_result, now)
            self._pending[item.id] = item
            items.append(item)
            self._log_audit(
                "pending",
                item.id,
                synthesis_result.athlete_id,
                now,
                {},
            )

        return items

    def _auto_approve(
        self,
        insight: SynthesisInsight,
        synthesis_result: SynthesisResult,
        now: datetime,
    ) -> CurationItem | None:
        """Auto-approve a high-confidence insight."""
        item = self._create_item(insight, synthesis_result, now)
        item.status = CurationStatus.approved
        item.reviewer = "auto"
        item.reviewed_at = now

        # Apply to knowledge pack
        try:
            self._apply_insight(insight, synthesis_result.athlete_id)
            self._reviewed[item.id] = item
            return item
        except Exception as e:  # noqa: BLE001 - catch all to prevent curation failure
            logger.error("Failed to auto-apply insight: %s", e)
            return None

    def _create_item(
        self,
        insight: SynthesisInsight,
        synthesis_result: SynthesisResult,
        now: datetime,
    ) -> CurationItem:
        """Create a curation item from an insight."""
        return CurationItem(
            id=f"curation:{synthesis_result.synthesis_id}:{insight.id}",
            synthesis_id=synthesis_result.synthesis_id,
            athlete_id=synthesis_result.athlete_id,
            insight=insight,
            status=CurationStatus.pending,
            created_at=now,
            updated_at=now,
        )

    def review(
        self,
        item_id: str,
        action: ReviewAction,
        reviewer: str,
        notes: str | None = None,
        changes: dict[str, Any] | None = None,
    ) -> CurationItem | None:
        """Review a curation item.

        Args:
            item_id: ID of the item to review
            action: Review action (approve, reject, request_changes)
            reviewer: Name of the reviewer
            notes: Review notes
            changes: Requested changes

        Returns:
            Updated curation item, or None if not found
        """
        now = self._get_now()
        item = self._pending.get(item_id)

        if not item:
            logger.warning("Curation item not found: %s", item_id)
            return None

        # Update item
        item.reviewer = reviewer
        item.reviewed_at = now
        item.updated_at = now
        item.notes = notes

        if action == ReviewAction.approve:
            item.status = CurationStatus.approved
            # Apply the insight to knowledge pack
            try:
                self._apply_insight(item.insight, item.athlete_id)
                self._log_audit(
                    "approve",
                    item_id,
                    item.athlete_id,
                    now,
                    {"reviewer": reviewer, "notes": notes},
                )
            except Exception as e:  # noqa: BLE001 - catch all to prevent curation failure
                logger.error("Failed to apply insight: %s", e)
                item.status = CurationStatus.needs_revision
                item.notes = f"Failed to apply: {e}"

        elif action == ReviewAction.reject:
            item.status = CurationStatus.rejected
            self._log_audit(
                "reject",
                item_id,
                item.athlete_id,
                now,
                {"reviewer": reviewer, "notes": notes, "changes": changes},
            )

        elif action == ReviewAction.request_changes:
            item.status = CurationStatus.needs_revision
            item.changes = changes
            self._log_audit(
                "request_changes",
                item_id,
                item.athlete_id,
                now,
                {"reviewer": reviewer, "notes": notes, "changes": changes},
            )
            # Put back in pending for revision
            self._pending[item_id] = item
            return item

        # Move from pending to reviewed
        del self._pending[item_id]
        self._reviewed[item_id] = item

        return item

    def _apply_insight(
        self, insight: SynthesisInsight, athlete_id: str | None = None,
    ) -> KnowledgePack | None:
        """Apply an approved insight to a knowledge pack.

        This creates or updates a knowledge pack with the insight.
        For athlete-specific insights, creates an athlete-specific pack.
        For general insights, adds to an appropriate existing pack or creates a new one.

        Args:
            insight: The insight to apply

        Returns:
            The updated knowledge pack, or None if failed
        """
        # Made from one athlete's data: their own pack, seen only in their chat, whatever
        # scope the model chose (security review M10).
        if athlete_id:
            pack_id = f"athlete-{athlete_id}"
        elif insight.scope == "athlete" or (insight.scope_value and ":" in insight.scope_value):
            pack_id = f"athlete-{insight.scope_value or 'general'}"
        else:
            # Find or create a pack for this domain
            pack_id = self._get_pack_id_for_insight(insight)

        # Get or create pack
        pack = self.repository.get(pack_id)
        if not pack:
            pack = KnowledgePack(
                id=pack_id,
                name=f"Synthesized Knowledge: {insight.title[:50]}",
                description=f"Knowledge synthesized from athlete data: {insight.title}",
                version="1.0.0",
                domain=self._get_domain_for_insight(insight),
                status=PackStatus.draft,
                curator="synthesizer",
                created_at=self._get_now(),
                updated_at=self._get_now(),
                metadata={"athlete_id": athlete_id} if athlete_id else {},
            )

        # Create entry from insight
        entry = KnowledgeEntry(
            id=f"entry:{insight.id}",
            title=insight.title,
            content=insight.content,
            tags=[insight.insight_type.value, insight.scope.value],
            citations=insight.citations,
            confidence=insight.confidence,
            scope=insight.scope,
            scope_value=insight.scope_value,
            metadata={
                **insight.metadata,
                "synthesized": True,
                "synthesis_timestamp": self._get_now().isoformat(),
                "evidence": insight.evidence,
            },
        )

        # Add entry to pack
        pack.entries.append(entry)
        pack.updated_at = self._get_now()

        # Update pack status
        if pack.status == PackStatus.draft:
            pack.status = PackStatus.pending_review

        # Save pack
        self.repository.update(pack)

        return pack

    def _get_pack_id_for_insight(self, insight: SynthesisInsight) -> str:
        """Get the appropriate pack ID for an insight."""
        # Map insight scope to pack
        scope_to_pack = {
            "general": "synthesized-general",
            "exercise": "synthesized-exercise",
            "muscle": "synthesized-muscle",
            "population": "synthesized-population",
        }
        return scope_to_pack.get(insight.scope.value, "synthesized-general")

    def _get_domain_for_insight(self, insight: SynthesisInsight) -> Any:
        """Get the appropriate domain for an insight."""
        # Map insight type to domain
        type_to_domain = {
            InsightType.pattern: "exercise_science",
            InsightType.trend: "exercise_science",
            InsightType.anomaly: "recovery",
            InsightType.recommendation: "periodization",
            InsightType.prediction: "exercise_science",
            InsightType.explanation: "exercise_science",
        }
        return type_to_domain.get(insight.insight_type, "exercise_science")

    def list_pending(self) -> list[CurationItem]:
        """List all items awaiting review."""
        return list(self._pending.values())

    def list_reviewed(
        self,
        status: CurationStatus | None = None,
    ) -> list[CurationItem]:
        """List reviewed items, optionally filtered by status."""
        items = list(self._reviewed.values())
        if status:
            items = [item for item in items if item.status == status]
        return items

    def get_item(self, item_id: str) -> CurationItem | None:
        """Get a curation item by ID."""
        return self._pending.get(item_id) or self._reviewed.get(item_id)

    def get_stats(self) -> dict[str, Any]:
        """Get statistics about the curation queue."""
        pending = len(self._pending)
        reviewed = len(self._reviewed)
        approved = sum(1 for item in self._reviewed.values() if item.status == CurationStatus.approved)
        rejected = sum(1 for item in self._reviewed.values() if item.status == CurationStatus.rejected)
        needs_revision = sum(
            1 for item in self._reviewed.values() if item.status == CurationStatus.needs_revision
        )
        pending_needs_revision = sum(
            1 for item in self._pending.values() if item.status == CurationStatus.needs_revision
        )

        return {
            "pending": pending,
            "reviewed": reviewed,
            "approved": approved,
            "rejected": rejected,
            "needs_revision": needs_revision + pending_needs_revision,
            "total": pending + reviewed,
        }

    def cleanup_expired(self) -> int:
        """Clean up expired pending items.

        Returns:
            Number of items cleaned up
        """
        now = self._get_now()
        timeout = timedelta(days=self.config.review_timeout_days)
        cleaned = 0

        expired_items = [
            item_id
            for item_id, item in self._pending.items()
            if (now - item.created_at) > timeout
        ]

        for item_id in expired_items:
            item = self._pending[item_id]
            item.status = CurationStatus.rejected
            item.notes = f"Auto-rejected due to review timeout ({self.config.review_timeout_days} days)"
            item.reviewer = "system"
            item.reviewed_at = now
            self._reviewed[item_id] = item
            del self._pending[item_id]
            self._log_audit(
                "auto_reject",
                item_id,
                item.athlete_id,
                now,
                {"reason": "timeout"},
            )
            cleaned += 1

        return cleaned

    def _log_audit(
        self,
        action: str,
        item_id: str,
        athlete_id: str | None,
        timestamp: datetime,
        details: dict[str, Any],
    ) -> None:
        """Log an audit event."""
        self._audit_log.append(
            {
                "action": action,
                "item_id": item_id,
                "athlete_id": athlete_id,
                "timestamp": timestamp.isoformat(),
                "details": details,
            }
        )

    def get_audit_log(self, limit: int = 100) -> list[dict[str, Any]]:
        """Get the audit log."""
        return self._audit_log[-limit:]

    def clear(self) -> None:
        """Clear all curation data (for testing)."""
        self._pending.clear()
        self._reviewed.clear()
        self._audit_log.clear()


class InMemoryCurationGate(CurationGate):
    """In-memory implementation of the curation gate.

    This is the primary implementation for tests and development.
    It stores all curation data in memory.
    """

    # Inherits everything from CurationGate


# Factory function
def create_curation_gate(
    repository: KnowledgePackRepository,
    config: CurationConfig | None = None,
    get_now: Callable[[], datetime] | None = None,
) -> CurationGate:
    """Factory function for creating curation gates.

    Args:
        repository: Knowledge pack repository
        config: Optional curation configuration
        get_now: Function to get current time (for testing)

    Returns:
        A curation gate instance
    """
    return CurationGate(repository, config=config, get_now=get_now)
