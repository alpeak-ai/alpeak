"""Knowledge pack domain models (DESIGN.md §16 step 7).

Knowledge packs are versioned, curated collections of domain knowledge that power
the coach's reasoning. All synthesized insights must be grounded in knowledge packs
with explicit citations.

Key principles:
- Versioned: Each pack has a semantic version
- Cited: All entries reference their sources
- Curated: Manual review gate before approval
- Searchable: Full-text and vector search supported
"""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any

from pydantic import Field, field_validator

from ..web_links import web_url_or_none
from .common import Base, utcnow


class KnowledgeDomain(str, Enum):
    """Domain categories for knowledge packs."""

    periodization = "periodization"
    volume = "volume"
    recovery = "recovery"
    injury_prevention = "injury_prevention"
    exercise_science = "exercise_science"
    nutrition = "nutrition"
    psychology = "psychology"
    biomechanics = "biomechanics"


class SourceType(str, Enum):
    """Types of knowledge sources."""

    paper = "paper"
    book = "book"
    article = "article"
    website = "website"
    internal = "internal"
    standard = "standard"


class EntryScope(str, Enum):
    """Scope of a knowledge entry's applicability."""

    general = "general"
    exercise = "exercise"
    muscle = "muscle"
    population = "population"
    equipment = "equipment"


class PackStatus(str, Enum):
    """Status of a knowledge pack."""

    draft = "draft"
    pending_review = "pending_review"
    approved = "approved"
    deprecated = "deprecated"
    archived = "archived"


class InsightType(str, Enum):
    """Types of synthesized insights."""

    pattern = "pattern"
    trend = "trend"
    anomaly = "anomaly"
    recommendation = "recommendation"
    prediction = "prediction"
    explanation = "explanation"


class SynthesisStatus(str, Enum):
    """Status of a synthesis run."""

    pending = "pending"
    running = "running"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


class CurationStatus(str, Enum):
    """Status of a curation item."""

    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    needs_revision = "needs_revision"


class ReviewAction(str, Enum):
    """Actions that can be taken during curation review."""

    approve = "approve"
    reject = "reject"
    request_changes = "request_changes"


class KnowledgeSource(Base):
    """A cited source for knowledge entries.

    Every knowledge entry must reference at least one source. Sources are
    first-class entities that can be cited across multiple entries and packs.

    Attributes:
        id: Unique identifier for this source
        title: Human-readable title
        author: Author(s) or organization
        url: URL to the source (if available)
        publication_date: When the source was published
        source_type: Type of source (paper, book, etc.)
        confidence: Confidence in this source (0.0-1.0)
        doi: Digital Object Identifier (for papers)
        isbn: ISBN (for books)
        metadata: Additional source metadata
    """

    id: str
    title: str
    author: str | None = None
    url: str | None = None
    publication_date: date | None = None
    source_type: SourceType = SourceType.website
    confidence: float = Field(ge=0.0, le=1.0, default=1.0)
    doi: str | None = None
    isbn: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    # Shown as a link in the app: only plain web addresses (app/web_links.py).
    _web_url = field_validator("url", mode="before")(web_url_or_none)


class KnowledgeEntry(Base):
    """A single knowledge entry within a pack.

    Entries are the atomic units of knowledge. Each entry should be focused
    on a single concept or fact and should be self-contained.

    Attributes:
        id: Unique identifier within the pack
        title: Human-readable title
        content: The knowledge content (markdown supported)
        tags: Tags for categorization and search
        citations: List of source IDs that support this entry
        confidence: Confidence in this entry (0.0-1.0)
        scope: The scope of applicability
        metadata: Additional entry metadata
    """

    id: str
    title: str
    content: str
    tags: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)  # Source IDs
    confidence: float = Field(ge=0.0, le=1.0, default=1.0)
    scope: EntryScope = EntryScope.general
    scope_value: str | None = None  # e.g., "squat" for exercise scope
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def scope_key(self) -> str:
        """Return a composite scope key for filtering."""
        if self.scope_value:
            return f"{self.scope.value}:{self.scope_value}"
        return self.scope.value


class KnowledgePack(Base):
    """A versioned collection of knowledge entries.

    Knowledge packs are the primary unit of knowledge organization. They group
    related entries together and provide metadata about the collection.

    Attributes:
        id: Unique identifier (e.g., "periodization-v1")
        name: Human-readable name
        description: Description of what this pack contains
        version: Semantic version (e.g., "1.0.0")
        domain: Primary domain of this pack
        sources: List of sources cited by entries in this pack
        entries: List of knowledge entries
        status: Current status of the pack
        created_at: When the pack was created
        updated_at: When the pack was last updated
        curator: User who curated this pack
        metadata: Additional pack metadata
    """

    id: str
    name: str
    description: str = ""
    version: str
    domain: KnowledgeDomain
    sources: list[KnowledgeSource] = Field(default_factory=list)
    entries: list[KnowledgeEntry] = Field(default_factory=list)
    status: PackStatus = PackStatus.draft
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    curator: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def source_map(self) -> dict[str, KnowledgeSource]:
        """Return a map of source_id to source."""
        return {s.id: s for s in self.sources}

    @property
    def entry_map(self) -> dict[str, KnowledgeEntry]:
        """Return a map of entry_id to entry."""
        return {e.id: e for e in self.entries}

    def get_citations_for_entry(self, entry_id: str) -> list[KnowledgeSource]:
        """Get the sources cited by a specific entry."""
        entry = self.entry_map.get(entry_id)
        if not entry:
            return []
        return [self.source_map[sid] for sid in entry.citations if sid in self.source_map]


class SynthesisInsight(Base):
    """A single insight generated by the synthesis engine.

    Insights are the output of the LLM synthesis process. They represent
    patterns, trends, or recommendations derived from athlete observations
    and grounded in knowledge packs.

    Attributes:
        id: Unique identifier
        type: Type of insight
        title: Human-readable title
        content: The insight content
        confidence: Confidence in this insight (0.0-1.0)
        citations: List of knowledge entry IDs that support this insight
        evidence: List of observation IDs that support this insight
        scope: Scope of this insight
        scope_value: Specific value for the scope
        metadata: Additional insight metadata
    """

    id: str
    insight_type: InsightType
    title: str
    content: str
    confidence: float = Field(ge=0.0, le=1.0, default=0.8)
    citations: list[str] = Field(default_factory=list)  # Knowledge entry IDs
    evidence: list[str] = Field(default_factory=list)  # Observation IDs
    scope: EntryScope = EntryScope.general
    scope_value: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class SynthesisResult(Base):
    """Result of a synthesis run.

    Attributes:
        synthesis_id: Unique identifier for this synthesis run
        athlete_id: The athlete this synthesis was for
        timestamp: When the synthesis was run
        observations: List of observation IDs used as input
        insights: List of generated insights
        status: Current status of the synthesis
        model: Model used for synthesis
        tokens_in: Input tokens used
        tokens_out: Output tokens used
        cost_usd: Cost in USD
        error: Error message if failed
        metadata: Additional result metadata
    """

    synthesis_id: str
    athlete_id: str
    timestamp: datetime = Field(default_factory=utcnow)
    observations: list[str] = Field(default_factory=list)  # Observation IDs
    insights: list[SynthesisInsight] = Field(default_factory=list)
    status: SynthesisStatus = SynthesisStatus.pending
    model: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class Citation(Base):
    """A citation reference in generated text.

    Citations link generated content back to the knowledge entries that
    support it. They enable traceability and verification of all claims.

    Attributes:
        source_id: ID of the cited source
        entry_id: ID of the cited knowledge entry
        pack_id: ID of the pack containing the entry
        text: The text that was cited
        relevance: Relevance score (0.0-1.0)
        start_pos: Start position in the generated text
        end_pos: End position in the generated text
    """

    source_id: str
    entry_id: str
    pack_id: str
    text: str
    relevance: float = Field(ge=0.0, le=1.0, default=1.0)
    start_pos: int | None = None
    end_pos: int | None = None


class CurationItem(Base):
    """An item in the curation review queue.

    Curation items represent synthesized insights that are awaiting manual
    review before being added to the knowledge base.

    Attributes:
        id: Unique identifier
        synthesis_id: The synthesis run that generated this item
        athlete_id: The athlete this insight is for (if athlete-specific)
        insight: The insight being curated
        status: Current curation status
        reviewer: User who reviewed this item
        reviewed_at: When the item was reviewed
        notes: Review notes
        changes: Changes requested or made
        created_at: When the item was created
        updated_at: When the item was last updated
    """

    id: str
    synthesis_id: str
    athlete_id: str | None = None
    insight: SynthesisInsight
    status: CurationStatus = CurationStatus.pending
    reviewer: str | None = None
    reviewed_at: datetime | None = None
    notes: str | None = None
    changes: dict[str, Any] | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class RAGResult(Base):
    """Result of a RAG (Retrieval Augmented Generation) operation.

    Attributes:
        text: The generated text
        citations: List of citations for the generated text
        chunks: List of retrieved chunks used for generation
        model: Model used for generation
        tokens_in: Input tokens used
        tokens_out: Output tokens used
        cost_usd: Cost in USD
        truncated: Whether the generation was truncated
        metadata: Additional result metadata
    """

    text: str
    citations: list[Citation] = Field(default_factory=list)
    chunks: list[dict[str, Any]] = Field(default_factory=list)
    model: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    truncated: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class RetrievedChunk(Base):
    """A chunk of knowledge retrieved for RAG.

    Attributes:
        pack_id: ID of the pack this chunk came from
        entry_id: ID of the entry this chunk came from
        content: The chunk content
        score: Relevance score (0.0-1.0)
        start_pos: Start position in the original entry
        end_pos: End position in the original entry
        metadata: Additional chunk metadata
    """

    pack_id: str
    entry_id: str
    content: str
    score: float = Field(ge=0.0, le=1.0, default=0.0)
    start_pos: int = 0
    end_pos: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)
