"""Knowledge client for coach components (DESIGN.md §16 step 7).

The knowledge client provides a simple interface for coach components
to access the knowledge layer. It abstracts away the complexity of
repositories, retrievers, synthesizers, and RAG engines.

Key features:
- Query knowledge with RAG
- Run synthesis for athletes
- Get citations for generated text
- Access knowledge packs directly
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.models.knowledge import (
    Citation,
    KnowledgeEntry,
    KnowledgePack,
    RAGResult,
    SynthesisResult,
)
from app.models.observation import Observation
from app.models.usage import Feature

if TYPE_CHECKING:
    from app.config import Settings
    from app.llm.gateway import LLMGateway

    from .knowledge import (
        CurationGate,
        KnowledgePackRepository,
        RAGEngine,
        Synthesizer,
    )

logger = logging.getLogger(__name__)


class KnowledgeClient:
    """Client for accessing the knowledge layer.

    This class provides a unified interface for coach components to:
    - Query knowledge using RAG
    - Run synthesis on athlete data
    - Access knowledge packs and entries
    - Get citations for generated content

    All methods are deterministic given their inputs.
    LLM calls are made through the injected gateway.
    """

    def __init__(
        self,
        rag_engine: RAGEngine,
        synthesizer: Synthesizer,
        curation_gate: CurationGate,
        repository: KnowledgePackRepository,
    ) -> None:
        """Initialize the knowledge client.

        Args:
            rag_engine: RAG engine for knowledge queries
            synthesizer: Synthesizer for generating insights
            curation_gate: Curation gate for review workflow
            repository: Knowledge pack repository
        """
        self.rag_engine = rag_engine
        self.synthesizer = synthesizer
        self.curation_gate = curation_gate
        self.repository = repository

    def query(
        self,
        query: str,
        athlete_id: str | None = None,
        feature: Feature = Feature.chat,
        max_tokens: int = 2048,
        context: str | None = None,
    ) -> RAGResult:
        """Query knowledge using RAG.

        Args:
            query: The query string
            athlete_id: Optional athlete ID for personalization
            feature: Feature for metering
            max_tokens: Maximum tokens for the response
            context: Optional additional context

        Returns:
            RAGResult with generated text and citations
        """
        return self.rag_engine.generate(
            query=query,
            feature=feature,
            max_tokens=max_tokens,
            context=context,
        )

    def synthesize_athlete(
        self,
        athlete_id: str,
        observations: list[Observation],
        as_of: datetime | None = None,
    ) -> SynthesisResult | None:
        """Run synthesis for an athlete.

        Args:
            athlete_id: The athlete to synthesize for
            observations: List of observations to analyze
            as_of: Timestamp for the synthesis (defaults to now)

        Returns:
            SynthesisResult with generated insights, or None if synthesis
            should not run (based on cadence)
        """
        # Check if synthesis should run
        # In a real implementation, we would track the last run time
        # For now, we always run
        return self.synthesizer.synthesize(
            athlete_id=athlete_id,
            observations=observations,
            as_of=as_of,
        )

    def should_synthesize(self, last_run: datetime | None) -> bool:
        """Check if synthesis should run for an athlete.

        Args:
            last_run: When synthesis was last run for this athlete

        Returns:
            True if synthesis should run
        """
        return self.synthesizer.should_run(last_run)

    def get_citations(self, text: str) -> list[Citation]:
        """Extract citations from generated text.

        This method uses the RAG engine to identify which knowledge
        entries were cited in the generated text.

        Args:
            text: The generated text to analyze

        Returns:
            List of Citation objects
        """
        # For now, we return an empty list
        # In a full implementation, we would parse the text for citations
        # and look up the corresponding knowledge entries
        return []

    def get_pack(self, pack_id: str) -> KnowledgePack | None:
        """Get a knowledge pack by ID.

        Args:
            pack_id: The pack ID

        Returns:
            KnowledgePack, or None if not found
        """
        return self.repository.get(pack_id)

    def list_packs(
        self,
        domain: str | None = None,
        status: str | None = None,
    ) -> list[KnowledgePack]:
        """List knowledge packs.

        Args:
            domain: Optional domain filter
            status: Optional status filter

        Returns:
            List of KnowledgePack objects
        """
        return self.repository.list(domain=domain, status=status)

    def get_entry(self, pack_id: str, entry_id: str) -> KnowledgeEntry | None:
        """Get a knowledge entry by pack and entry ID.

        Args:
            pack_id: The pack ID
            entry_id: The entry ID

        Returns:
            KnowledgeEntry, or None if not found
        """
        return self.repository.get_entry(pack_id, entry_id)

    def search(
        self,
        query: str,
        limit: int = 10,
    ) -> list[tuple[KnowledgePack, KnowledgeEntry]]:
        """Search knowledge entries.

        Args:
            query: Search query
            limit: Maximum number of results

        Returns:
            List of (pack, entry) tuples
        """
        return self.repository.search_entries(query, limit=limit)

    def submit_for_curation(self, synthesis_result: SynthesisResult) -> list[Any]:
        """Submit synthesis results for curation review.

        Args:
            synthesis_result: The synthesis result to review

        Returns:
            List of curation items created
        """
        return self.curation_gate.submit_for_review(synthesis_result)

    def get_curation_stats(self) -> dict[str, Any]:
        """Get curation queue statistics.

        Returns:
            Dictionary with curation statistics
        """
        return self.curation_gate.get_stats()

    def get_knowledge_stats(self) -> dict[str, Any]:
        """Get knowledge base statistics.

        Returns:
            Dictionary with knowledge base statistics
        """
        return self.repository.stats()


class OfflineKnowledgeClient(KnowledgeClient):
    """Offline knowledge client that uses deterministic engines.

    This client is used when the LLM is not available (offline mode).
    It uses deterministic implementations of the RAG engine and synthesizer.
    """

    # Inherits everything from KnowledgeClient


# Factory function
def create_knowledge_client(
    llm_gateway: LLMGateway,
    repository: KnowledgePackRepository,
    settings: Settings,
    use_offline: bool = False,
) -> KnowledgeClient:
    """Factory function for creating knowledge clients.

    Args:
        llm_gateway: LLM gateway
        repository: Knowledge pack repository
        settings: Application settings
        use_offline: If True, use offline client

    Returns:
        A knowledge client instance
    """
    from app.knowledge import (
        KnowledgeRetriever,
        create_curation_gate,
        create_rag_engine,
        create_synthesizer,
    )

    # Create components
    KnowledgeRetriever(repository)

    if use_offline or settings.llm_offline:
        rag_engine = create_rag_engine(
            llm_gateway,
            repository,
            settings,
            use_offline=True,
        )
        synthesizer = create_synthesizer(
            llm_gateway,
            repository,
            settings,
            use_offline=True,
        )
    else:
        rag_engine = create_rag_engine(llm_gateway, repository, settings)
        synthesizer = create_synthesizer(llm_gateway, repository, settings)

    curation_gate = create_curation_gate(repository)

    # Load default packs if repository is empty
    if len(repository.list()) == 0:
        logger.info("Loading default knowledge packs")
        if hasattr(repository, "load_packs_from_directory"):
            from app.knowledge.chat_context import BUNDLED_PACKS_DIR

            repository.load_packs_from_directory(BUNDLED_PACKS_DIR)

    return KnowledgeClient(
        rag_engine=rag_engine,
        synthesizer=synthesizer,
        curation_gate=curation_gate,
        repository=repository,
    )
