"""Knowledge retriever for RAG (DESIGN.md §16 step 7).

The retriever provides vector search and chunking capabilities for the knowledge
base. It enables semantic search and retrieval of relevant knowledge chunks for
RAG operations.

All pure functions are deterministic - no I/O, no randomness, no clock dependence.
Storage access is injected via parameters.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from app.models.knowledge import KnowledgeEntry

from .models import ChunkConfig, ChunkingStrategy, RetrievedChunkData, SearchFilter

if TYPE_CHECKING:
    from .repository import KnowledgePackRepository

logger = logging.getLogger(__name__)


class KnowledgeRetriever:
    """Retrieves relevant knowledge chunks for RAG operations.

    The retriever uses a combination of:
    1. Simple text matching (for in-memory implementation)
    2. TF-IDF or BM25 ranking (for better relevance)
    3. Optional vector embeddings (for semantic search)

    For production deployments, a dedicated vector store (e.g., pgvector,
    Weaviate, Chroma) should be used for better performance and accuracy.
    """

    def __init__(
        self,
        repository: KnowledgePackRepository,
        chunk_config: ChunkConfig | None = None,
        embedding_fn: Callable[[str], list[float]] | None = None,
    ) -> None:
        """Initialize the retriever.

        Args:
            repository: Knowledge pack repository to search
            chunk_config: Configuration for chunking entries
            embedding_fn: Optional function to generate embeddings for semantic search
                          Signature: (text: str) -> list[float]
        """
        self.repository = repository
        self.chunk_config = chunk_config or ChunkConfig()
        self.embedding_fn = embedding_fn
        self._chunk_cache: dict[str, list[RetrievedChunkData]] = {}

    def search(
        self,
        query: str,
        limit: int = 5,
        filters: SearchFilter | None = None,
    ) -> list[RetrievedChunkData]:
        """Search knowledge packs and return relevant chunks.

        Args:
            query: Search query string
            limit: Maximum number of chunks to return
            filters: Optional search filters

        Returns:
            List of retrieved chunks sorted by relevance
        """
        # First, search the repository
        search_result = self.repository.search(query, limit=limit * 3, filters=filters)

        # If we have an embedding function, use semantic search
        if self.embedding_fn:
            chunks = self._semantic_search(query, search_result.chunks, limit)
        else:
            # Fall back to text-based ranking
            chunks = self._rank_by_text_similarity(query, search_result.chunks)

        # Limit and return
        return chunks[:limit]

    def _semantic_search(
        self,
        query: str,
        candidate_chunks: list[RetrievedChunkData],
        limit: int,
    ) -> list[RetrievedChunkData]:
        """Perform semantic search using embeddings."""
        query_embedding = self.embedding_fn(query)

        # Calculate similarity scores
        scored_chunks = []
        for chunk in candidate_chunks:
            chunk_embedding = self._get_embedding(chunk.content)
            if chunk_embedding:
                similarity = self._cosine_similarity(query_embedding, chunk_embedding)
                scored_chunks.append((similarity, chunk))

        # Sort by similarity
        scored_chunks.sort(key=lambda x: x[0], reverse=True)
        return [chunk for _, chunk in scored_chunks[:limit]]

    def _rank_by_text_similarity(
        self,
        query: str,
        chunks: list[RetrievedChunkData],
    ) -> list[RetrievedChunkData]:
        """Rank chunks by text similarity to query."""
        query_lower = query.lower()

        def score_chunk(chunk: RetrievedChunkData) -> float:
            content_lower = chunk.content.lower()
            # Count exact matches
            matches = len(re.findall(re.escape(query_lower), content_lower))
            # Add partial matches
            words = re.findall(r"\b\w+\b", query_lower)
            word_matches = sum(
                1 for word in words if word in content_lower
            )
            # Normalize by length
            length_norm = 1.0 / (1.0 + len(content_lower) / 100)
            return (matches * 2 + word_matches) * length_norm

        scored_chunks = [(score_chunk(chunk), chunk) for chunk in chunks]
        scored_chunks.sort(key=lambda x: x[0], reverse=True)
        return [chunk for _, chunk in scored_chunks]

    def get_context(
        self,
        query: str,
        max_tokens: int = 2048,
        limit: int = 5,
        filters: SearchFilter | None = None,
    ) -> str:
        """Get formatted context for LLM prompt.

        Args:
            query: Search query
            max_tokens: Maximum tokens for the context
            limit: Maximum number of chunks to include
            filters: Optional search filters

        Returns:
            Formatted context string with citations
        """
        chunks = self.search(query, limit=limit, filters=filters)
        return self._format_context(chunks, max_tokens)

    def _format_context(
        self,
        chunks: list[RetrievedChunkData],
        max_tokens: int,
    ) -> str:
        """Format chunks into a context string."""
        if not chunks:
            return "No relevant knowledge found."

        parts = []
        total_tokens = 0
        token_limit = max_tokens - 100  # Reserve space for instructions

        for i, chunk in enumerate(chunks, 1):
            # Estimate tokens
            chunk_tokens = len(chunk.content.split())
            if total_tokens + chunk_tokens > token_limit:
                break

            # Get pack for citation
            pack = self.repository.get(chunk.pack_id)
            if pack:
                source_info = f"[Source: {pack.id}]"
            else:
                source_info = f"[Source: {chunk.pack_id}]"

            parts.append(f"--- Knowledge Chunk {i} {source_info} ---")
            parts.append(chunk.content)
            total_tokens += chunk_tokens

        return "\n\n".join(parts)

    def chunk_entry(
        self,
        entry: KnowledgeEntry,
        pack_id: str,
    ) -> list[RetrievedChunkData]:
        """Chunk a knowledge entry into smaller pieces.

        Args:
            entry: Knowledge entry to chunk
            pack_id: ID of the pack containing the entry

        Returns:
            List of chunks
        """
        cache_key = f"{pack_id}:{entry.id}"
        if cache_key in self._chunk_cache:
            return self._chunk_cache[cache_key]

        chunks = []
        content = entry.content

        if self.chunk_config.strategy == ChunkingStrategy.fixed_size:
            chunks = self._chunk_fixed_size(content, pack_id, entry.id)
        elif self.chunk_config.strategy == ChunkingStrategy.paragraph:
            chunks = self._chunk_by_paragraph(content, pack_id, entry.id)
        else:
            chunks = self._chunk_semantic(content, pack_id, entry.id)

        self._chunk_cache[cache_key] = chunks
        return chunks

    def _chunk_fixed_size(
        self,
        content: str,
        pack_id: str,
        entry_id: str,
    ) -> list[RetrievedChunkData]:
        """Chunk content by fixed token size."""
        words = content.split()
        chunks = []
        chunk_words: list[str] = []
        chunk_word_count = 0
        start_pos = 0

        for i, word in enumerate(words):
            if chunk_word_count >= self.chunk_config.max_tokens:
                # Save current chunk
                if chunk_words:
                    chunk_text = " ".join(chunk_words)
                    chunks.append(
                        RetrievedChunkData(
                            pack_id=pack_id,
                            entry_id=entry_id,
                            content=chunk_text,
                            score=0.0,
                            start_pos=start_pos,
                            end_pos=start_pos + len(chunk_text),
                            metadata={"chunk_index": len(chunks)},
                        )
                    )
                # Start new chunk with overlap
                overlap_words = max(0, self.chunk_config.overlap_tokens // 4)
                chunk_words = chunk_words[-overlap_words:] + [word]
                chunk_word_count = len(chunk_words)
                start_pos = i - overlap_words
            else:
                chunk_words.append(word)
                chunk_word_count += 1

        # Add final chunk
        if chunk_words:
            chunk_text = " ".join(chunk_words)
            chunks.append(
                RetrievedChunkData(
                    pack_id=pack_id,
                    entry_id=entry_id,
                    content=chunk_text,
                    score=0.0,
                    start_pos=start_pos,
                    end_pos=start_pos + len(chunk_text),
                    metadata={"chunk_index": len(chunks)},
                )
            )

        return chunks

    def _chunk_by_paragraph(
        self,
        content: str,
        pack_id: str,
        entry_id: str,
    ) -> list[RetrievedChunkData]:
        """Chunk content by paragraphs."""
        paragraphs = re.split(r"\n\n+", content)
        chunks = []
        start_pos = 0

        for i, para in enumerate(paragraphs):
            para = para.strip()
            if not para:
                continue

            # Skip if too small
            if len(para.split()) < self.chunk_config.min_chunk_size // 4:
                continue

            chunks.append(
                RetrievedChunkData(
                    pack_id=pack_id,
                    entry_id=entry_id,
                    content=para,
                    score=0.0,
                    start_pos=start_pos,
                    end_pos=start_pos + len(para),
                    metadata={"chunk_index": i, "type": "paragraph"},
                )
            )
            start_pos += len(para) + 2

        return chunks

    def _chunk_semantic(
        self,
        content: str,
        pack_id: str,
        entry_id: str,
    ) -> list[RetrievedChunkData]:
        """Chunk content by semantic boundaries (sentences)."""
        # Split by sentences
        sentences = re.split(r"(?<=[.!?])\s+", content)
        chunks = []
        current_chunk: list[str] = []
        current_length = 0
        start_pos = 0

        for i, sentence in enumerate(sentences):
            sentence = sentence.strip()
            if not sentence:
                continue

            sentence_length = len(sentence.split())

            if current_length + sentence_length > self.chunk_config.max_tokens:
                # Save current chunk
                if current_chunk:
                    chunk_text = " ".join(current_chunk)
                    chunks.append(
                        RetrievedChunkData(
                            pack_id=pack_id,
                            entry_id=entry_id,
                            content=chunk_text,
                            score=0.0,
                            start_pos=start_pos,
                            end_pos=start_pos + len(chunk_text),
                            metadata={"chunk_index": len(chunks), "type": "sentences"},
                        )
                    )
                # Start new chunk with overlap
                overlap_count = max(0, self.chunk_config.overlap_tokens // 4)
                current_chunk = current_chunk[-overlap_count:] + [sentence]
                current_length = sum(len(s.split()) for s in current_chunk)
                start_pos = i - overlap_count
            else:
                current_chunk.append(sentence)
                current_length += sentence_length

        # Add final chunk
        if current_chunk:
            chunk_text = " ".join(current_chunk)
            chunks.append(
                RetrievedChunkData(
                    pack_id=pack_id,
                    entry_id=entry_id,
                    content=chunk_text,
                    score=0.0,
                    start_pos=start_pos,
                    end_pos=start_pos + len(chunk_text),
                    metadata={"chunk_index": len(chunks), "type": "sentences"},
                )
            )

        return chunks

    def _get_embedding(self, text: str) -> list[float] | None:
        """Get embedding for text using the configured embedding function."""
        if not self.embedding_fn:
            return None
        try:
            return self.embedding_fn(text)
        except Exception as e:  # noqa: BLE001 - catch all embedding failures
            logger.warning("Failed to generate embedding: %s", e)
            return None

    @staticmethod
    def _cosine_similarity(a: list[float], b: list[float]) -> float:
        """Calculate cosine similarity between two vectors."""
        if not a or not b or len(a) != len(b):
            return 0.0

        dot_product = sum(x * y for x, y in zip(a, b))
        norm_a = sum(x * x for x in a) ** 0.5
        norm_b = sum(x * x for x in b) ** 0.5

        if norm_a == 0 or norm_b == 0:
            return 0.0

        return dot_product / (norm_a * norm_b)

    def clear_cache(self) -> None:
        """Clear the chunk cache."""
        self._chunk_cache.clear()

    def get_citations_for_text(
        self,
        text: str,
        chunks: list[RetrievedChunkData],
    ) -> list[dict[str, Any]]:
        """Extract citations from generated text based on retrieved chunks.

        This is a simple implementation that identifies which chunks were
        likely used based on text similarity. For production, a more sophisticated
        approach using the LLM itself would be better.

        Args:
            text: The generated text
            chunks: The chunks that were retrieved

        Returns:
            List of citation dictionaries
        """
        citations = []
        text_lower = text.lower()

        for chunk in chunks:
            chunk_lower = chunk.content.lower()
            # Check for significant overlap
            words = set(re.findall(r"\b\w{4,}\b", text_lower))
            chunk_words = set(re.findall(r"\b\w{4,}\b", chunk_lower))
            overlap = words & chunk_words

            if len(overlap) >= 3:  # At least 3 overlapping words
                pack = self.repository.get(chunk.pack_id)
                if pack:
                    citations.append(
                        {
                            "pack_id": chunk.pack_id,
                            "entry_id": chunk.entry_id,
                            "pack_name": pack.name,
                            "relevance": len(overlap) / len(chunk_words) if chunk_words else 0.0,
                        }
                    )

        return citations
