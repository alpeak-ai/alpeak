"""RAG (Retrieval Augmented Generation) engine (DESIGN.md §16 step 7).

The RAG engine combines retrieval and generation to produce grounded,
cited responses. It ensures that all generated content is traceable to
knowledge sources.

Key principles:
- Retrieve relevant knowledge before generating
- Ground all claims in retrieved knowledge
- Cite sources explicitly
- Never hallucinate information
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from app.config import Settings
from app.llm.gateway import LLMGateway
from app.models.knowledge import Citation, RAGResult
from app.models.usage import Feature

from .models import RAGConfig, RetrievedChunkData
from .retriever import KnowledgeRetriever

if TYPE_CHECKING:
    from .repository import KnowledgePackRepository

logger = logging.getLogger(__name__)


@dataclass
class RAGContext:
    """Context for a RAG operation."""

    query: str
    retrieved_chunks: list[RetrievedChunkData]
    knowledge_context: str
    feature: Feature
    max_tokens: int


class RAGEngine:
    """RAG engine for grounded generation.

    The RAG engine:
    1. Retrieves relevant knowledge chunks based on the query
    2. Formats the chunks into a context for the LLM
    3. Generates a response using the LLM
    4. Extracts and validates citations
    5. Returns the response with citations

    Deterministic constraints:
    - LLM calls are injected via gateway (metered)
    - Retrieval is deterministic given the same inputs
    - No randomness in pure functions
    """

    def __init__(
        self,
        llm_gateway: LLMGateway,
        retriever: KnowledgeRetriever,
        settings: Settings,
        config: RAGConfig | None = None,
    ) -> None:
        """Initialize the RAG engine.

        Args:
            llm_gateway: LLM gateway for making model calls
            retriever: Knowledge retriever for fetching relevant knowledge
            settings: Application settings
            config: Optional RAG configuration
        """
        self.llm_gateway = llm_gateway
        self.retriever = retriever
        self.settings = settings
        self.config = config or RAGConfig()

    def generate(
        self,
        query: str,
        feature: Feature = Feature.chat,
        max_tokens: int = 2048,
        context: str | None = None,
    ) -> RAGResult:
        """Generate a response using RAG.

        Args:
            query: The user's query
            feature: The feature for metering
            max_tokens: Maximum tokens for the response
            context: Optional additional context

        Returns:
            RAGResult with generated text and citations
        """
        # Retrieve relevant knowledge
        chunks = self.retriever.search(
            query,
            limit=self.config.max_chunks,
        )

        # Get knowledge context
        knowledge_context = self.retriever.get_context(
            query,
            max_tokens=self.config.max_context_tokens,
        )

        # Add additional context if provided
        if context:
            knowledge_context = f"{context}\n\n{knowledge_context}"

        # Build RAG context
        rag_context = RAGContext(
            query=query,
            retrieved_chunks=chunks,
            knowledge_context=knowledge_context,
            feature=feature,
            max_tokens=max_tokens,
        )

        # Build prompt
        prompt = self._build_prompt(rag_context)

        # Call LLM
        result = self._call_llm(prompt, feature, max_tokens)

        # Extract citations
        citations = self._extract_citations(result.text, chunks)

        # Create RAG result
        return RAGResult(
            text=result.text,
            citations=citations,
            chunks=[chunk.to_dict() for chunk in chunks],
            model=result.model,
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            cost_usd=result.cost_usd,
            truncated=result.truncated,
            metadata={
                "feature": feature.value,
                "query": query,
                "chunk_count": len(chunks),
                "citation_count": len(citations),
            },
        )

    def _build_prompt(self, context: RAGContext) -> list[dict[str, Any]]:
        """Build the LLM prompt for RAG.

        Args:
            context: RAG context

        Returns:
            List of message dicts for the LLM
        """
        system_prompt = self._get_system_prompt()

        user_prompt = f"""KNOWLEDGE CONTEXT:
{context.knowledge_context}

INSTRUCTIONS:
Answer the user's question using ONLY the provided knowledge context.
Do not make up information that is not in the context.
Cite specific sources using the format [source:{{pack_id}}:{{entry_id}}].
If the context doesn't contain enough information, say so explicitly.
Be concise and direct.

Question: {context.query}

Answer:"""

        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

    def _get_system_prompt(self) -> str:
        """Get the system prompt for RAG."""
        return """You are a helpful strength training coach assistant.
You answer questions using ONLY the provided knowledge context.
You never make up information.
You always cite your sources using [source:pack_id:entry_id] format.
If the context doesn't contain the answer, you say so explicitly.
Your answers are concise, accurate, and actionable."""

    def _call_llm(
        self,
        prompt: list[dict[str, Any]],
        feature: Feature,
        max_tokens: int,
    ) -> Any:
        """Call the LLM to generate a response.

        Args:
            prompt: List of message dicts
            feature: Feature for metering
            max_tokens: Maximum tokens for the response

        Returns:
            LLMResult from the gateway
        """
        return self.llm_gateway.complete(
            messages=prompt,
            feature=feature,
            system=None,  # System prompt is included in the messages
            max_tokens=max_tokens,
        )

    def _extract_citations(
        self,
        text: str,
        chunks: list[RetrievedChunkData],
    ) -> list[Citation]:
        """Extract citations from generated text.

        Args:
            text: The generated text
            chunks: The chunks that were retrieved

        Returns:
            List of Citation objects
        """
        citations = []

        # Pattern to match citations: [source:pack_id:entry_id]
        pattern = r"\[source:([^:\]]+):([^\]]+)\]"
        matches = re.findall(pattern, text)

        for pack_id, entry_id in matches:
            # Find the chunk that matches
            for chunk in chunks:
                if chunk.pack_id == pack_id and chunk.entry_id == entry_id:
                    # Get the pack for more info
                    pack = self.retriever.repository.get(pack_id)
                    if pack:
                        # Find the entry
                        entry = pack.entry_map.get(entry_id)
                        if entry:
                            citations.append(
                                Citation(
                                    source_id=entry.citations[0] if entry.citations else "",
                                    entry_id=entry_id,
                                    pack_id=pack_id,
                                    text=entry.title,
                                    relevance=1.0,
                                )
                            )
                    break

        return citations

    def generate_with_structure(
        self,
        query: str,
        feature: Feature = Feature.chat,
        max_tokens: int = 2048,
        response_schema: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, RAGResult]:
        """Generate a structured response using RAG.

        Args:
            query: The user's query
            feature: The feature for metering
            max_tokens: Maximum tokens for the response
            response_schema: Optional JSON schema for the response

        Returns:
            Tuple of (parsed_response, RAGResult)
        """
        # Retrieve knowledge
        chunks = self.retriever.search(query, limit=self.config.max_chunks)
        knowledge_context = self.retriever.get_context(query, max_tokens=self.config.max_context_tokens)

        # Build prompt
        system_prompt = self._get_system_prompt()

        if response_schema:
            schema_str = json.dumps(response_schema)
            instructions = (
                f"Respond with a SINGLE JSON object matching this schema:\n{schema_str}\n\n"
            )
        else:
            instructions = ""

        user_prompt = f"""KNOWLEDGE CONTEXT:
{knowledge_context}

{instructions}INSTRUCTIONS:
Answer the user's question using ONLY the provided knowledge context.
Cite sources using [source:pack_id:entry_id] format.

Question: {query}

Answer:"""

        prompt = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        # Call LLM
        result = self.llm_gateway.complete(
            messages=prompt,
            feature=feature,
            system=None,
            max_tokens=max_tokens,
        )

        # Parse response
        parsed = None
        if response_schema and not result.offline:
            try:
                import json as json_module

                text = result.text.strip()
                if text.startswith("```json"):
                    text = text[7:].strip()
                if text.startswith("```"):
                    text = text[3:].strip()

                parsed = json_module.loads(text)
            except Exception as e:  # noqa: BLE001 - catch all JSON parsing failures
                logger.warning("Failed to parse structured response: %s", e)

        # Extract citations
        citations = self._extract_citations(result.text, chunks)

        # Create RAG result
        rag_result = RAGResult(
            text=result.text,
            citations=citations,
            chunks=[chunk.to_dict() for chunk in chunks],
            model=result.model,
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            cost_usd=result.cost_usd,
            truncated=result.truncated,
            metadata={"structured": response_schema is not None},
        )

        return parsed, rag_result


class DeterministicRAGEngine:
    """Deterministic fallback RAG engine for offline mode.

    This engine generates responses using deterministic rules and
    the knowledge retriever, without calling an LLM.
    """

    def __init__(
        self,
        retriever: KnowledgeRetriever,
        config: RAGConfig | None = None,
    ) -> None:
        self.retriever = retriever
        self.config = config or RAGConfig()

    def generate(
        self,
        query: str,
        feature: Feature = Feature.chat,
        max_tokens: int = 2048,
        context: str | None = None,
    ) -> RAGResult:
        """Generate a deterministic response."""
        # Retrieve knowledge
        chunks = self.retriever.search(query, limit=self.config.max_chunks)
        knowledge_context = self.retriever.get_context(query, max_tokens=self.config.max_context_tokens)

        # Generate deterministic response
        text = self._generate_deterministic_response(query, chunks, knowledge_context)

        # Extract citations (all chunks are cited)
        citations = []
        for chunk in chunks:
            pack = self.retriever.repository.get(chunk.pack_id)
            if pack:
                entry = pack.entry_map.get(chunk.entry_id)
                if entry:
                    citations.append(
                        Citation(
                            source_id=entry.citations[0] if entry.citations else "",
                            entry_id=chunk.entry_id,
                            pack_id=chunk.pack_id,
                            text=entry.title,
                            relevance=0.8,
                        )
                    )

        return RAGResult(
            text=text,
            citations=citations,
            chunks=[chunk.to_dict() for chunk in chunks],
            model="deterministic",
            tokens_in=0,
            tokens_out=0,
            cost_usd=0.0,
            truncated=False,
            metadata={"mode": "offline"},
        )

    def _generate_deterministic_response(
        self,
        query: str,
        chunks: list[RetrievedChunkData],
        knowledge_context: str,
    ) -> str:
        """Generate a response using deterministic rules."""
        if not chunks:
            return f"I don't have enough knowledge to answer your question about '{query}'."

        # Simple: concatenate relevant chunks
        parts = []
        for i, chunk in enumerate(chunks[:3], 1):  # Limit to 3 chunks
            pack = self.retriever.repository.get(chunk.pack_id)
            if pack:
                source = f"[source:{pack.id}:{chunk.entry_id}]"
                parts.append(f"{i}. {chunk.content[:200]}... {source}")

        if not parts:
            return f"I found knowledge about '{query}' but cannot provide a detailed answer without the LLM."

        return f"Based on my knowledge, here's what I found about '{query}':\n\n" + "\n\n".join(parts)

    def generate_with_structure(
        self,
        query: str,
        feature: Feature = Feature.chat,
        max_tokens: int = 2048,
        response_schema: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, RAGResult]:
        """Generate a structured deterministic response."""
        result = self.generate(query, feature, max_tokens, None)

        # Try to create a simple structured response
        if response_schema:
            response = {
                "query": query,
                "answer": result.text,
                "citations": [
                    {"pack_id": c.pack_id, "entry_id": c.entry_id, "text": c.text}
                    for c in result.citations
                ],
            }
            return response, result

        return None, result


# Factory function
def create_rag_engine(
    llm_gateway: LLMGateway,
    repository: KnowledgePackRepository,
    settings: Settings,
    config: RAGConfig | None = None,
    use_offline: bool = False,
) -> RAGEngine | DeterministicRAGEngine:
    """Factory function for creating RAG engines.

    Args:
        llm_gateway: LLM gateway
        repository: Knowledge pack repository
        settings: Application settings
        config: Optional RAG configuration
        use_offline: If True, use deterministic RAG engine

    Returns:
        A RAG engine instance
    """
    from .models import ChunkConfig
    
    chunk_config = ChunkConfig(
        max_tokens=config.max_context_tokens if config else 512,
        overlap_tokens=100,
    )
    retriever = KnowledgeRetriever(repository, chunk_config=chunk_config)

    if use_offline or settings.llm_offline:
        return DeterministicRAGEngine(retriever, config=config)

    return RAGEngine(llm_gateway, retriever, settings, config=config)
