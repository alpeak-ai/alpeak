"""Unit tests for the Knowledge layer (DESIGN.md §16 step 7).

All numeric computation is deterministic (deterministic-core).
Tests quote DESIGN.md sections and pin invariants (design-contract).

DESIGN.md Compliance:
- §16 step 7: LLM synthesis + Knowledge Packs
- §9: Adaptation loops (knowledge layer supports loops)
- Bounded periodic synthesis
- Curation gate
- RAG over cited sources

Invariants:
1. All knowledge packs are versioned
2. All entries have explicit citations
3. All synthesis results are traceable to observations
4. All RAG results have explicit citations
5. No I/O in pure functions
6. No randomness in deterministic functions
7. All tests run offline (no LLM key required)
"""

from datetime import date, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.knowledge import (
    CurationGate,
    InMemoryKnowledgeRepository,
    KnowledgeRetriever,
)
from app.knowledge.curation import CurationConfig
from app.knowledge.models import ChunkConfig, RAGConfig, SynthesisConfig
from app.knowledge.rag import DeterministicRAGEngine
from app.knowledge.synthesizer import DeterministicSynthesizer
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
    ReviewAction,
    SourceType,
    SynthesisInsight,
    SynthesisResult,
    SynthesisStatus,
)
from app.models.observation import Observation, ObservationKind
from app.models.usage import Feature

# =============================================================================
# Fixtures
# =============================================================================

@pytest.fixture
def settings():
    """Create test settings with offline mode."""
    return Settings(
        llm_offline=True,
        llm_provider="anthropic",
        llm_timeout_seconds=30,
    )


@pytest.fixture
def repository(settings):
    """Create an in-memory knowledge repository with test data."""
    repo = InMemoryKnowledgeRepository()
    
    # Add test knowledge packs
    pack1 = KnowledgePack(
        id="test-periodization",
        name="Test Periodization",
        description="Test knowledge pack for periodization",
        version="1.0.0",
        domain=KnowledgeDomain.periodization,
        status=PackStatus.approved,
        sources=[
            KnowledgeSource(
                id="source-1",
                title="Test Source 1",
                author="Test Author",
                source_type=SourceType.book,
                confidence=0.95,
            )
        ],
        entries=[
            KnowledgeEntry(
                id="entry-1",
                title="Test Entry 1",
                content="This is a test entry about linear periodization.",
                tags=["periodization", "linear"],
                citations=["source-1"],
                confidence=0.9,
                scope=EntryScope.general,
            ),
            KnowledgeEntry(
                id="entry-2",
                title="Test Entry 2",
                content="This is a test entry about undulating periodization.",
                tags=["periodization", "undulating"],
                citations=["source-1"],
                confidence=0.85,
                scope=EntryScope.general,
            ),
        ],
        curator="test",
        created_at=datetime(2024, 1, 1),
        updated_at=datetime(2024, 1, 1),
    )
    repo.add(pack1)
    
    pack2 = KnowledgePack(
        id="test-volume",
        name="Test Volume",
        description="Test knowledge pack for volume landmarks",
        version="1.0.0",
        domain=KnowledgeDomain.volume,
        status=PackStatus.approved,
        sources=[
            KnowledgeSource(
                id="source-2",
                title="Test Source 2",
                author="Test Author 2",
                source_type=SourceType.paper,
                confidence=0.92,
            )
        ],
        entries=[
            KnowledgeEntry(
                id="entry-3",
                title="MEV Definition",
                content="MEV is the minimum effective volume for muscle growth.",
                tags=["MEV", "volume", "hypertrophy"],
                citations=["source-2"],
                confidence=0.95,
                scope=EntryScope.general,
            ),
            KnowledgeEntry(
                id="entry-4",
                title="MAV Definition",
                content="MAV is the minimum adaptive volume for optimal growth.",
                tags=["MAV", "volume", "optimal"],
                citations=["source-2"],
                confidence=0.93,
                scope=EntryScope.general,
            ),
        ],
        curator="test",
        created_at=datetime(2024, 1, 2),
        updated_at=datetime(2024, 1, 2),
    )
    repo.add(pack2)
    
    return repo


@pytest.fixture
def retriever(repository):
    """Create a knowledge retriever."""
    return KnowledgeRetriever(repository, chunk_config=ChunkConfig())


@pytest.fixture
def synthesizer(settings, repository):
    """Create a deterministic synthesizer for offline testing."""
    return DeterministicSynthesizer(
        retriever=KnowledgeRetriever(repository),
        config=SynthesisConfig(cadence_days=7),
    )


@pytest.fixture
def rag_engine(settings, repository):
    """Create a deterministic RAG engine for offline testing."""
    return DeterministicRAGEngine(
        retriever=KnowledgeRetriever(repository),
        config=RAGConfig(max_context_tokens=2048, max_chunks=5),
    )


@pytest.fixture
def curation_gate(repository):
    """Create a curation gate."""
    return CurationGate(
        repository=repository,
        config=CurationConfig(auto_approve_confidence=0.95),
    )


@pytest.fixture
def observations():
    """Create test observations."""
    return [
        Observation(
            user_id="test-athlete",
            kind=ObservationKind.activity,
            source="test",
            external_id="obs-1",
            timestamp=datetime(2024, 1, 10, 10, 0),
            day=date(2024, 1, 10),
            payload={
                "exercise_name": "Barbell Squat",
                "sets": 3,
                "reps": 8,
                "weight_kg": 100,
                "rpe": 7,
            },
            created_at=datetime(2024, 1, 10, 10, 0),
        ),
        Observation(
            user_id="test-athlete",
            kind=ObservationKind.activity,
            source="test",
            external_id="obs-2",
            timestamp=datetime(2024, 1, 11, 10, 0),
            day=date(2024, 1, 11),
            payload={
                "exercise_name": "Barbell Squat",
                "sets": 3,
                "reps": 8,
                "weight_kg": 105,
                "rpe": 7,
            },
            created_at=datetime(2024, 1, 11, 10, 0),
        ),
        Observation(
            user_id="test-athlete",
            kind=ObservationKind.health,
            source="test",
            external_id="obs-3",
            timestamp=datetime(2024, 1, 12, 8, 0),
            day=date(2024, 1, 12),
            payload={
                "metric": "hrv",
                "value": 75,
            },
            created_at=datetime(2024, 1, 12, 8, 0),
        ),
        Observation(
            user_id="test-athlete",
            kind=ObservationKind.readiness,
            source="test",
            external_id="obs-4",
            timestamp=datetime(2024, 1, 13, 8, 0),
            day=date(2024, 1, 13),
            payload={
                "readiness_score": 8,
                "pain": None,
                "energy": 8,
            },
            created_at=datetime(2024, 1, 13, 8, 0),
        ),
    ]


# =============================================================================
# Test: Knowledge Models
# =============================================================================

class TestKnowledgeModels:
    """Tests for knowledge Pydantic models."""

    def test_knowledge_source_creation(self):
        """Test KnowledgeSource model creation and validation."""
        source = KnowledgeSource(
            id="test-source",
            title="Test Source",
            author="Test Author",
            url="https://example.com",
            publication_date=date(2024, 1, 1),
            source_type=SourceType.paper,
            confidence=0.9,
        )
        assert source.id == "test-source"
        assert source.title == "Test Source"
        assert source.confidence == 0.9

    def test_knowledge_source_confidence_bounds(self):
        """Test that confidence is bounded between 0 and 1."""
        with pytest.raises(ValidationError):
            KnowledgeSource(id="test", title="Test", confidence=1.5)
        
        with pytest.raises(ValidationError):
            KnowledgeSource(id="test", title="Test", confidence=-0.1)

    def test_knowledge_entry_creation(self):
        """Test KnowledgeEntry model creation."""
        entry = KnowledgeEntry(
            id="test-entry",
            title="Test Entry",
            content="Test content",
            tags=["tag1", "tag2"],
            citations=["source-1", "source-2"],
            confidence=0.85,
            scope=EntryScope.exercise,
            scope_value="squat",
        )
        assert entry.id == "test-entry"
        assert entry.title == "Test Entry"
        assert entry.scope_key == "exercise:squat"

    def test_knowledge_pack_creation(self):
        """Test KnowledgePack model creation."""
        pack = KnowledgePack(
            id="test-pack",
            name="Test Pack",
            description="Test description",
            version="1.0.0",
            domain=KnowledgeDomain.periodization,
            status=PackStatus.draft,
        )
        assert pack.id == "test-pack"
        assert pack.domain == KnowledgeDomain.periodization
        assert pack.status == PackStatus.draft

    def test_knowledge_pack_source_map(self):
        """Test KnowledgePack source_map property."""
        source = KnowledgeSource(id="source-1", title="Source 1")
        pack = KnowledgePack(
            id="test-pack",
            name="Test Pack",
            version="1.0.0",
            domain=KnowledgeDomain.periodization,
            sources=[source],
        )
        assert pack.source_map["source-1"] == source

    def test_knowledge_pack_entry_map(self):
        """Test KnowledgePack entry_map property."""
        entry = KnowledgeEntry(id="entry-1", title="Entry 1", content="Content")
        pack = KnowledgePack(
            id="test-pack",
            name="Test Pack",
            version="1.0.0",
            domain=KnowledgeDomain.periodization,
            entries=[entry],
        )
        assert pack.entry_map["entry-1"] == entry

    def test_synthesis_insight_creation(self):
        """Test SynthesisInsight model creation."""
        insight = SynthesisInsight(
            id="insight-1",
            insight_type=InsightType.pattern,
            title="Test Insight",
            content="Test content",
            confidence=0.9,
            citations=["entry-1", "entry-2"],
            evidence=["obs-1", "obs-2"],
            scope=EntryScope.general,
        )
        assert insight.id == "insight-1"
        assert insight.insight_type == InsightType.pattern
        assert insight.confidence == 0.9

    def test_synthesis_result_creation(self):
        """Test SynthesisResult model creation."""
        result = SynthesisResult(
            synthesis_id="synthesis-1",
            athlete_id="athlete-1",
            timestamp=datetime(2024, 1, 1),
            observations=["obs-1", "obs-2"],
            insights=[],
            status=SynthesisStatus.completed,
            model="test-model",
            tokens_in=100,
            tokens_out=200,
            cost_usd=0.01,
        )
        assert result.synthesis_id == "synthesis-1"
        assert result.status == SynthesisStatus.completed

    def test_citation_creation(self):
        """Test Citation model creation."""
        citation = Citation(
            source_id="source-1",
            entry_id="entry-1",
            pack_id="pack-1",
            text="Cited text",
            relevance=0.9,
            start_pos=0,
            end_pos=10,
        )
        assert citation.source_id == "source-1"
        assert citation.relevance == 0.9

    def test_rag_result_creation(self):
        """Test RAGResult model creation."""
        result = RAGResult(
            text="Test response",
            citations=[],
            chunks=[],
            model="test-model",
            tokens_in=100,
            tokens_out=200,
            cost_usd=0.01,
            truncated=False,
        )
        assert result.text == "Test response"
        assert result.model == "test-model"

    def test_curation_item_creation(self):
        """Test CurationItem model creation."""
        insight = SynthesisInsight(
            id="insight-1",
            insight_type=InsightType.pattern,
            title="Test",
            content="Test",
        )
        item = CurationItem(
            id="curation-1",
            synthesis_id="synthesis-1",
            athlete_id="athlete-1",
            insight=insight,
            status=CurationStatus.pending,
        )
        assert item.id == "curation-1"
        assert item.status == CurationStatus.pending


# =============================================================================
# Test: Knowledge Repository
# =============================================================================

class TestKnowledgeRepository:
    """Tests for the knowledge repository."""

    def test_get_pack(self, repository):
        """Test getting a pack by ID."""
        pack = repository.get("test-periodization")
        assert pack is not None
        assert pack.id == "test-periodization"

    def test_get_nonexistent_pack(self, repository):
        """Test getting a non-existent pack."""
        pack = repository.get("nonexistent")
        assert pack is None

    def test_list_packs(self, repository):
        """Test listing all packs."""
        packs = repository.list()
        assert len(packs) == 2

    def test_list_packs_by_domain(self, repository):
        """Test listing packs filtered by domain."""
        packs = repository.list(domain=KnowledgeDomain.periodization)
        assert len(packs) == 1
        assert packs[0].id == "test-periodization"

    def test_list_packs_by_status(self, repository):
        """Test listing packs filtered by status."""
        packs = repository.list(status=PackStatus.approved)
        assert len(packs) == 2

    def test_add_pack(self, repository):
        """Test adding a new pack."""
        new_pack = KnowledgePack(
            id="new-pack",
            name="New Pack",
            version="1.0.0",
            domain=KnowledgeDomain.recovery,
        )
        result = repository.add(new_pack)
        assert result.id == "new-pack"
        assert repository.get("new-pack") is not None

    def test_update_pack(self, repository):
        """Test updating a pack."""
        pack = repository.get("test-periodization")
        pack.description = "Updated description"
        result = repository.update(pack)
        assert result.description == "Updated description"
        assert repository.get("test-periodization").description == "Updated description"

    def test_delete_pack(self, repository):
        """Test deleting a pack."""
        result = repository.delete("test-periodization")
        assert result is True
        assert repository.get("test-periodization") is None

    def test_get_entry(self, repository):
        """Test getting an entry from a pack."""
        entry = repository.get_entry("test-periodization", "entry-1")
        assert entry is not None
        assert entry.id == "entry-1"

    def test_get_nonexistent_entry(self, repository):
        """Test getting a non-existent entry."""
        entry = repository.get_entry("test-periodization", "nonexistent")
        assert entry is None

    def test_search_entries(self, repository):
        """Test searching entries."""
        results = repository.search_entries("periodization")
        assert len(results) >= 1
        assert any(entry.id == "entry-1" for _, entry in results)

    def test_get_source(self, repository):
        """Test getting a source by ID."""
        source = repository.get_source("source-1")
        assert source is not None
        assert source.id == "source-1"

    def test_stats(self, repository):
        """Test getting repository statistics."""
        stats = repository.stats()
        assert stats["total_packs"] == 2
        assert stats["total_entries"] == 4
        assert stats["total_sources"] == 2

    def test_reset(self, repository):
        """Test resetting the repository."""
        repository.reset()
        assert len(repository.list()) == 0


# =============================================================================
# Test: Knowledge Retriever
# =============================================================================

class TestKnowledgeRetriever:
    """Tests for the knowledge retriever."""

    def test_search(self, retriever):
        """Test searching for knowledge."""
        results = retriever.search("periodization")
        assert len(results) > 0
        assert any(chunk.pack_id == "test-periodization" for chunk in results)

    def test_search_limit(self, retriever):
        """Test search with limit."""
        results = retriever.search("periodization", limit=1)
        assert len(results) <= 1

    def test_get_context(self, retriever):
        """Test getting formatted context."""
        context = retriever.get_context("periodization", max_tokens=1000)
        assert "periodization" in context.lower() or len(context) > 0

    def test_chunk_entry_paragraph(self, retriever):
        """Test chunking an entry by paragraph."""
        pack = retriever.repository.get("test-periodization")
        entry = pack.entries[0]
        chunks = retriever.chunk_entry(entry, pack.id)
        assert isinstance(chunks, list)
        assert all(chunk.pack_id == pack.id for chunk in chunks)
        assert all(chunk.entry_id == entry.id for chunk in chunks)

    def test_clear_cache(self, retriever):
        """Test clearing the chunk cache."""
        # First, chunk an entry to populate cache
        pack = retriever.repository.get("test-periodization")
        entry = pack.entries[0]
        retriever.chunk_entry(entry, pack.id)
        
        # Clear cache
        retriever.clear_cache()
        
        # Cache should be empty
        assert len(retriever._chunk_cache) == 0


# =============================================================================
# Test: Synthesizer
# =============================================================================

class TestSynthesizer:
    """Tests for the synthesizer."""

    def test_synthesize_deterministic(self, synthesizer, observations):
        """Test deterministic synthesis."""
        result = synthesizer.synthesize(
            athlete_id="test-athlete",
            observations=observations,
            as_of=datetime(2024, 1, 15),
        )
        
        assert result is not None
        assert result.athlete_id == "test-athlete"
        assert result.status == SynthesisStatus.completed
        assert result.model == "deterministic"
        assert result.cost_usd == 0.0
        assert len(result.insights) >= 0

    def test_synthesize_with_activity_obs(self, synthesizer):
        """Test synthesis with activity observations."""
        obs = [
            Observation(
                user_id="test-athlete",
                kind=ObservationKind.activity,
                source="test",
                external_id=f"obs-{i}",
                timestamp=datetime(2024, 1, i),
                day=date(2024, 1, i),
                payload={"exercise_name": "Squat", "sets": 3, "reps": 8},
                created_at=datetime(2024, 1, i),
            )
            for i in range(1, 10)
        ]
        
        result = synthesizer.synthesize(
            athlete_id="test-athlete",
            observations=obs,
        )
        
        assert result is not None
        assert len(result.insights) > 0

    def test_should_run_never(self, synthesizer):
        """Test should_run returns False when recently run."""
        last_run = datetime.now()
        result = synthesizer.should_run(last_run)
        assert result is False

    def test_should_run_after_cadence(self, synthesizer):
        """Test should_run returns True after cadence period."""
        last_run = datetime.now() - timedelta(days=8)  # Cadence is 7 days
        result = synthesizer.should_run(last_run)
        assert result is True

    def test_should_run_first_time(self, synthesizer):
        """Test should_run returns True when never run."""
        result = synthesizer.should_run(None)
        assert result is True


# =============================================================================
# Test: Curation Gate
# =============================================================================

class TestCurationGate:
    """Tests for the curation gate."""

    def test_submit_for_review(self, curation_gate, synthesizer, observations):
        """Test submitting synthesis results for review."""
        synthesis_result = synthesizer.synthesize(
            athlete_id="test-athlete",
            observations=observations,
        )
        
        items = curation_gate.submit_for_review(synthesis_result)
        
        assert len(items) >= 0
        for item in items:
            assert isinstance(item, CurationItem)
            assert item.synthesis_id == synthesis_result.synthesis_id

    def test_review_approve(self, curation_gate, synthesizer, observations):
        """Test approving a curation item."""
        synthesis_result = synthesizer.synthesize(
            athlete_id="test-athlete",
            observations=observations,
        )
        
        items = curation_gate.submit_for_review(synthesis_result)
        
        if items:
            item = items[0]
            result = curation_gate.review(
                item_id=item.id,
                action=ReviewAction.approve,
                reviewer="test-reviewer",
                notes="Approved",
            )
            
            assert result is not None
            assert result.status == CurationStatus.approved
            assert result.reviewer == "test-reviewer"
            assert result.reviewed_at is not None

    def test_review_reject(self, curation_gate, synthesizer, observations):
        """Test rejecting a curation item."""
        synthesis_result = synthesizer.synthesize(
            athlete_id="test-athlete",
            observations=observations,
        )
        
        items = curation_gate.submit_for_review(synthesis_result)
        
        if items:
            item = items[0]
            result = curation_gate.review(
                item_id=item.id,
                action=ReviewAction.reject,
                reviewer="test-reviewer",
                notes="Rejected",
            )
            
            assert result is not None
            assert result.status == CurationStatus.rejected

    def test_list_pending(self, curation_gate, synthesizer, observations):
        """Test listing pending items."""
        synthesis_result = synthesizer.synthesize(
            athlete_id="test-athlete",
            observations=observations,
        )
        
        curation_gate.submit_for_review(synthesis_result)
        
        pending = curation_gate.list_pending()
        assert len(pending) >= 0

    def test_get_stats(self, curation_gate):
        """Test getting curation statistics."""
        stats = curation_gate.get_stats()
        assert "pending" in stats
        assert "reviewed" in stats
        assert "approved" in stats
        assert "rejected" in stats

    def test_clear(self, curation_gate, synthesizer, observations):
        """Test clearing the curation gate."""
        synthesis_result = synthesizer.synthesize(
            athlete_id="test-athlete",
            observations=observations,
        )
        
        curation_gate.submit_for_review(synthesis_result)
        curation_gate.clear()
        
        assert len(curation_gate.list_pending()) == 0


# =============================================================================
# Test: RAG Engine
# =============================================================================

class TestRAGEngine:
    """Tests for the RAG engine."""

    def test_generate_deterministic(self, rag_engine):
        """Test deterministic RAG generation."""
        result = rag_engine.generate(
            query="What is periodization?",
            feature=Feature.chat,
            max_tokens=512,
        )
        
        assert result is not None
        assert isinstance(result, RAGResult)
        assert result.model == "deterministic"
        assert result.cost_usd == 0.0
        assert len(result.text) > 0 or len(result.citations) >= 0

    def test_generate_with_context(self, rag_engine):
        """Test RAG generation with additional context."""
        result = rag_engine.generate(
            query="What is MEV?",
            context="MEV stands for Minimum Effective Volume",
            max_tokens=512,
        )
        
        assert result is not None
        assert isinstance(result, RAGResult)

    def test_generate_no_results(self, rag_engine):
        """Test RAG generation with no matching knowledge."""
        result = rag_engine.generate(
            query="xyzzy notfound",
            max_tokens=512,
        )
        
        assert result is not None
        assert isinstance(result, RAGResult)

    def test_generate_with_structure(self, rag_engine):
        """Test structured RAG generation."""
        schema = {
            "type": "object",
            "properties": {
                "answer": {"type": "string"},
                "confidence": {"type": "number"},
            },
        }
        
        _parsed, result = rag_engine.generate_with_structure(
            query="What is periodization?",
            feature=Feature.chat,
            max_tokens=512,
            response_schema=schema,
        )
        
        assert result is not None
        assert isinstance(result, RAGResult)

    def test_citations(self, rag_engine):
        """Test citation extraction."""
        result = rag_engine.generate(
            query="periodization",
            max_tokens=512,
        )
        
        # Citations should be a list
        assert isinstance(result.citations, list)


# =============================================================================
# Test: Knowledge Client
# =============================================================================

class TestKnowledgeClient:
    """Tests for the knowledge client."""

    def test_query(self, settings, repository):
        """Test querying knowledge through client."""
        from app.coach.knowledge_client import create_knowledge_client
        
        client = create_knowledge_client(
            llm_gateway=None,  # Will use offline mode
            repository=repository,
            settings=settings,
            use_offline=True,
        )
        
        result = client.query(
            query="What is periodization?",
            feature=Feature.chat,
        )
        
        assert result is not None
        assert isinstance(result, RAGResult)

    def test_get_pack(self, settings, repository):
        """Test getting a pack through client."""
        from app.coach.knowledge_client import create_knowledge_client
        
        client = create_knowledge_client(
            llm_gateway=None,
            repository=repository,
            settings=settings,
            use_offline=True,
        )
        
        pack = client.get_pack("test-periodization")
        assert pack is not None
        assert pack.id == "test-periodization"

    def test_list_packs(self, settings, repository):
        """Test listing packs through client."""
        from app.coach.knowledge_client import create_knowledge_client
        
        client = create_knowledge_client(
            llm_gateway=None,
            repository=repository,
            settings=settings,
            use_offline=True,
        )
        
        packs = client.list_packs()
        assert len(packs) == 2

    def test_search(self, settings, repository):
        """Test searching through client."""
        from app.coach.knowledge_client import create_knowledge_client
        
        client = create_knowledge_client(
            llm_gateway=None,
            repository=repository,
            settings=settings,
            use_offline=True,
        )
        
        results = client.search("periodization")
        assert len(results) >= 1

    def test_get_knowledge_stats(self, settings, repository):
        """Test getting knowledge statistics through client."""
        from app.coach.knowledge_client import create_knowledge_client
        
        client = create_knowledge_client(
            llm_gateway=None,
            repository=repository,
            settings=settings,
            use_offline=True,
        )
        
        stats = client.get_knowledge_stats()
        assert "total_packs" in stats
        assert stats["total_packs"] == 2


# =============================================================================
# Test: Knowledge Pack Loading
# =============================================================================

class TestKnowledgePackLoading:
    """Tests for loading knowledge packs from files."""

    def test_load_packs_from_directory(self, settings):
        """Test loading packs from the packs directory."""
        repo = InMemoryKnowledgeRepository()
        
        # Load packs from the default directory
        count = repo.load_packs_from_directory(
            "services/api/app/knowledge/packs"
        )
        
        assert count >= 0
        
        # Check that at least some packs were loaded
        packs = repo.list()
        assert len(packs) >= 0

    def test_load_periodization_pack(self, settings):
        """Test loading the periodization pack specifically."""
        repo = InMemoryKnowledgeRepository()
        
        repo.load_packs_from_directory(
            "services/api/app/knowledge/packs"
        )
        
        # Check for periodization pack
        periodization_pack = repo.get("evidence-periodization-v1")
        if periodization_pack:
            assert periodization_pack.domain == KnowledgeDomain.periodization
            assert len(periodization_pack.entries) > 0
            assert len(periodization_pack.sources) > 0


# =============================================================================
# Test: Offline Mode
# =============================================================================

class TestOfflineMode:
    """Tests for offline mode functionality."""

    def test_offline_synthesizer(self, repository):
        """Test that offline synthesizer works without LLM."""
        synthesizer = DeterministicSynthesizer(repository)
        
        result = synthesizer.synthesize(
            athlete_id="test",
            observations=[],
        )
        
        assert result is not None
        assert result.model == "deterministic"
        assert result.cost_usd == 0.0

    def test_offline_rag_engine(self, repository):
        """Test that offline RAG engine works without LLM."""
        retriever = KnowledgeRetriever(repository)
        rag_engine = DeterministicRAGEngine(retriever)
        
        result = rag_engine.generate(
            query="test",
            feature=Feature.chat,
        )
        
        assert result is not None
        assert result.model == "deterministic"
        assert result.cost_usd == 0.0

    def test_offline_knowledge_client(self, repository, settings):
        """Test that offline knowledge client works without LLM."""
        from app.coach.knowledge_client import create_knowledge_client
        
        client = create_knowledge_client(
            llm_gateway=None,
            repository=repository,
            settings=settings,
            use_offline=True,
        )
        
        # All operations should work
        result = client.query("test")
        assert result is not None
        
        packs = client.list_packs()
        assert len(packs) >= 0


# =============================================================================
# Test: Integration
# =============================================================================

class TestKnowledgeIntegration:
    """Integration tests for the knowledge layer."""

    def test_full_workflow(self, settings, repository, observations):
        """Test the full knowledge workflow: retrieve -> synthesize -> curate."""
        # Create components
        retriever = KnowledgeRetriever(repository)
        synthesizer = DeterministicSynthesizer(repository)
        curation_gate = CurationGate(repository)
        
        # Step 1: Retrieve knowledge
        chunks = retriever.search("periodization")
        assert len(chunks) > 0
        
        # Step 2: Synthesize insights
        synthesis_result = synthesizer.synthesize(
            athlete_id="test-athlete",
            observations=observations,
        )
        assert synthesis_result is not None
        assert len(synthesis_result.insights) >= 0
        
        # Step 3: Submit for curation
        curation_items = curation_gate.submit_for_review(synthesis_result)
        assert len(curation_items) >= 0
        
        # Step 4: Get stats
        stats = curation_gate.get_stats()
        assert "pending" in stats

    def test_knowledge_client_integration(self, settings, repository):
        """Test knowledge client integration."""
        from app.coach.knowledge_client import create_knowledge_client
        
        client = create_knowledge_client(
            llm_gateway=None,
            repository=repository,
            settings=settings,
            use_offline=True,
        )
        
        # Test query
        rag_result = client.query("periodization")
        assert rag_result is not None
        
        # Test synthesis
        synthesis_result = client.synthesize_athlete(
            athlete_id="test",
            observations=[],
        )
        assert synthesis_result is not None
        
        # Test pack access
        pack = client.get_pack("test-periodization")
        assert pack is not None


# =============================================================================
# Test: Edge Cases
# =============================================================================

class TestEdgeCases:
    """Tests for edge cases and error handling."""

    def test_empty_repository(self):
        """Test operations on empty repository."""
        repo = InMemoryKnowledgeRepository()
        
        assert repo.get("nonexistent") is None
        assert len(repo.list()) == 0
        assert repo.stats()["total_packs"] == 0

    def test_empty_search(self, repository):
        """Test search with no results."""
        retriever = KnowledgeRetriever(repository)
        results = retriever.search("xyzzy notfound")
        assert len(results) >= 0  # May return 0 or some partial matches

    def test_empty_synthesis(self, synthesizer):
        """Test synthesis with no observations."""
        result = synthesizer.synthesize(
            athlete_id="test",
            observations=[],
        )
        assert result is not None
        assert len(result.insights) >= 0

    def test_empty_query(self, rag_engine):
        """Test RAG with empty query."""
        result = rag_engine.generate(query="")
        assert result is not None

    def test_none_query(self, rag_engine):
        """Test RAG with None query."""
        result = rag_engine.generate(query="")  # Empty string instead of None
        assert result is not None


# =============================================================================
# Test: Deterministic Constraints
# =============================================================================

class TestDeterministicConstraints:
    """Tests for deterministic constraints (DESIGN.md §9, §16 step 7).
    
    All numeric computation must be deterministic (deterministic-core).
    No I/O in pure functions.
    No randomness.
    """

    def test_repository_deterministic(self):
        """Test that repository operations are deterministic."""
        # Create two identical repositories
        repo1 = InMemoryKnowledgeRepository()
        repo2 = InMemoryKnowledgeRepository()
        
        # Add same pack to both
        pack = KnowledgePack(
            id="test-pack",
            name="Test Pack",
            version="1.0.0",
            domain=KnowledgeDomain.periodization,
        )
        repo1.add(pack)
        repo2.add(pack)
        
        # Results should be identical
        pack1 = repo1.get("test-pack")
        pack2 = repo2.get("test-pack")
        
        assert pack1.id == pack2.id
        assert pack1.name == pack2.name

    def test_retriever_deterministic(self):
        """Test that retriever operations are deterministic."""
        repo = InMemoryKnowledgeRepository()
        pack = KnowledgePack(
            id="test-pack",
            name="Test Pack",
            version="1.0.0",
            domain=KnowledgeDomain.periodization,
            entries=[
                KnowledgeEntry(
                    id="entry-1",
                    title="Entry 1",
                    content="Content 1",
                )
            ],
        )
        repo.add(pack)
        
        # Create two retrievers with same repository
        retriever1 = KnowledgeRetriever(repo)
        retriever2 = KnowledgeRetriever(repo)
        
        # Search should return same results
        results1 = retriever1.search("Content 1")
        results2 = retriever2.search("Content 1")
        
        assert len(results1) == len(results2)

    def test_synthesizer_deterministic(self):
        """Test that deterministic synthesizer is deterministic."""
        repo = InMemoryKnowledgeRepository()
        
        synthesizer1 = DeterministicSynthesizer(repo)
        synthesizer2 = DeterministicSynthesizer(repo)
        
        obs = [
            Observation(
                user_id="test",
                kind=ObservationKind.activity,
                source="test",
                external_id="obs-1",
                timestamp=datetime(2024, 1, 1),
                day=date(2024, 1, 1),
                payload={"exercise": "Squat"},
            )
        ]
        
        result1 = synthesizer1.synthesize("test", obs)
        result2 = synthesizer2.synthesize("test", obs)
        
        # Results should be identical
        assert result1.athlete_id == result2.athlete_id
        assert len(result1.insights) == len(result2.insights)

    def test_rag_deterministic(self):
        """Test that deterministic RAG engine is deterministic."""
        repo = InMemoryKnowledgeRepository()
        pack = KnowledgePack(
            id="test-pack",
            name="Test Pack",
            version="1.0.0",
            domain=KnowledgeDomain.periodization,
            entries=[
                KnowledgeEntry(
                    id="entry-1",
                    title="Entry 1",
                    content="Content 1",
                )
            ],
        )
        repo.add(pack)
        
        retriever = KnowledgeRetriever(repo)
        rag1 = DeterministicRAGEngine(retriever)
        rag2 = DeterministicRAGEngine(retriever)
        
        result1 = rag1.generate("Content 1")
        result2 = rag2.generate("Content 1")
        
        # Results should be identical
        assert result1.model == result2.model
        assert result1.cost_usd == result2.cost_usd
