"""Knowledge layer for the AI Gym Coach (DESIGN.md §16 step 7).

This module provides:
- Knowledge Packs: Versioned, curated collections of domain knowledge
- LLM Synthesis: Periodic, bounded synthesis of observations into insights
- Curation Gate: Manual review mechanism for synthesized knowledge
- RAG Engine: Retrieval Augmented Generation with citation tracking

All components are designed to be:
- Deterministic (no I/O, no randomness in pure functions)
- Deterministic offline engines, unit-tested without a key; LLM paths only via live integration tests (tests/integration/)
- Evidence-based (all claims traceable to sources)
"""

# Import models from app.models.knowledge to avoid circular imports
from app.models.knowledge import (
    Citation,
    CurationItem,
    CurationStatus,
    EntryScope,
    InsightType,
    KnowledgeDomain,
    KnowledgeEntry,
    KnowledgePack,
    KnowledgeSource,
    PackStatus,
    RAGResult,
    RetrievedChunk,
    ReviewAction,
    SourceType,
    SynthesisInsight,
    SynthesisResult,
    SynthesisStatus,
)

# Import local components
from .curation import CurationGate, create_curation_gate
from .rag import DeterministicRAGEngine, RAGEngine, create_rag_engine
from .repository import InMemoryKnowledgeRepository, KnowledgePackRepository, create_repository
from .retriever import KnowledgeRetriever
from .synthesizer import DeterministicSynthesizer, Synthesizer, create_synthesizer

__all__ = [
    # Models
    "Citation",
    "CurationGate",
    "CurationItem",
    "CurationStatus",
    "DeterministicRAGEngine",
    "DeterministicSynthesizer",
    "EntryScope",
    "InMemoryKnowledgeRepository",
    "InsightType",
    "KnowledgeDomain",
    "KnowledgeEntry",
    "KnowledgePack",
    "KnowledgePackRepository",
    "KnowledgeRetriever",
    "KnowledgeSource",
    "PackStatus",
    "RAGEngine",
    "RAGResult",
    "RetrievedChunk",
    "ReviewAction",
    "SourceType",
    "SynthesisInsight",
    "SynthesisResult",
    "SynthesisStatus",
    "Synthesizer",
    # Factory functions
    "create_curation_gate",
    "create_rag_engine",
    "create_repository",
    "create_synthesizer",
]
