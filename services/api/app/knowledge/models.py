"""Local knowledge models (non-Pydantic) for the knowledge layer.

These are internal dataclasses and types used by the knowledge layer components.
They are separate from the Pydantic models in app.models.knowledge to avoid
circular dependencies and to keep the API models clean.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class ChunkingStrategy(str, Enum):
    """Strategy for chunking knowledge entries."""

    fixed_size = "fixed_size"
    semantic = "semantic"
    paragraph = "paragraph"


@dataclass
class ChunkConfig:
    """Configuration for chunking knowledge entries."""

    strategy: ChunkingStrategy = ChunkingStrategy.paragraph
    max_tokens: int = 512
    overlap_tokens: int = 100
    min_chunk_size: int = 50


@dataclass
class VectorChunk:
    """A chunk with its vector embedding."""

    pack_id: str
    entry_id: str
    content: str
    chunk_index: int
    start_pos: int
    end_pos: int
    embedding: list[float] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class SearchFilter:
    """Filters for knowledge search."""

    domain: list[str] | None = None
    tags: list[str] | None = None
    scope: list[str] | None = None
    pack_ids: list[str] | None = None
    min_confidence: float | None = None
    max_confidence: float | None = None


@dataclass
class SearchResult:
    """Result of a knowledge search."""

    chunks: list[RetrievedChunkData] = field(default_factory=list)
    total: int = 0
    filtered: int = 0


@dataclass
class RetrievedChunkData:
    """Data class for a retrieved chunk (internal use)."""

    pack_id: str
    entry_id: str
    content: str
    score: float
    start_pos: int
    end_pos: int
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pack_id": self.pack_id,
            "entry_id": self.entry_id,
            "content": self.content,
            "score": self.score,
            "start_pos": self.start_pos,
            "end_pos": self.end_pos,
            "metadata": self.metadata,
        }


@dataclass
class SynthesisConfig:
    """Configuration for synthesis runs."""

    cadence_days: int = 7  # Run every 7 days
    max_observations: int = 100  # Max observations to process per run
    min_confidence: float = 0.7  # Minimum confidence for insights
    max_insights: int = 10  # Maximum insights per synthesis run
    model_tier: str | None = None  # Model tier for LLM calls
    max_context_tokens: int = 2048  # Knowledge-context budget for one synthesis prompt


@dataclass
class RAGConfig:
    """Configuration for RAG operations."""

    max_context_tokens: int = 2048
    max_chunks: int = 5
    min_relevance: float = 0.3
    include_metadata: bool = True
    citation_format: str = "[source:{pack_id}:{entry_id}]"


@dataclass
class KnowledgeStats:
    """Statistics about the knowledge base."""

    total_packs: int = 0
    total_entries: int = 0
    total_sources: int = 0
    approved_packs: int = 0
    pending_review: int = 0
    last_updated: datetime | None = None


# Re-export types from Pydantic models for convenience
RetrievedChunk = Any  # Will be imported from app.models.knowledge
Citation = Any
SynthesisInsight = Any
SynthesisResult = Any
CurationItem = Any
