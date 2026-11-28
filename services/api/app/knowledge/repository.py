"""Knowledge pack repository (DESIGN.md §16 step 7).

The repository is the storage seam for knowledge packs. It provides a consistent
interface regardless of the underlying storage (in-memory, SQLite, Postgres).

All methods are deterministic given their inputs - no I/O in the pure functions,
storage access is injected via the repository parameter.
"""

from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.models.knowledge import (
    KnowledgeDomain,
    KnowledgeEntry,
    KnowledgePack,
    KnowledgeSource,
    PackStatus,
)

if TYPE_CHECKING:
    from .models import RetrievedChunkData, SearchFilter, SearchResult

logger = logging.getLogger(__name__)


class KnowledgePackRepository(ABC):
    """Abstract base class for knowledge pack repositories.

    Implementations must provide storage for knowledge packs and support
    the full CRUD interface plus search.
    """

    @abstractmethod
    def get(self, pack_id: str) -> KnowledgePack | None:
        """Get a knowledge pack by ID."""
        ...

    @abstractmethod
    def list(
        self,
        domain: KnowledgeDomain | None = None,
        status: PackStatus | None = None,
    ) -> list[KnowledgePack]:
        """List knowledge packs, optionally filtered by domain or status."""
        ...

    @abstractmethod
    def search(
        self,
        query: str,
        limit: int = 10,
        filters: SearchFilter | None = None,
    ) -> SearchResult:
        """Search knowledge packs and entries."""
        ...

    @abstractmethod
    def get_entry(self, pack_id: str, entry_id: str) -> KnowledgeEntry | None:
        """Get a specific entry from a pack."""
        ...

    @abstractmethod
    def search_entries(
        self,
        query: str,
        limit: int = 10,
        filters: SearchFilter | None = None,
    ) -> list[tuple[KnowledgePack, KnowledgeEntry]]:
        """Search across all entries in all packs."""
        ...

    @abstractmethod
    def add(self, pack: KnowledgePack) -> KnowledgePack:
        """Add a new knowledge pack."""
        ...

    @abstractmethod
    def update(self, pack: KnowledgePack) -> KnowledgePack:
        """Update an existing knowledge pack."""
        ...

    @abstractmethod
    def delete(self, pack_id: str) -> bool:
        """Delete a knowledge pack."""
        ...

    @abstractmethod
    def get_source(self, source_id: str) -> KnowledgeSource | None:
        """Get a knowledge source by ID."""
        ...

    @abstractmethod
    def stats(self) -> dict[str, Any]:
        """Get statistics about the knowledge base."""
        ...


class InMemoryKnowledgeRepository(KnowledgePackRepository):
    """In-memory implementation of the knowledge pack repository.

    This is the primary implementation for tests and development. It stores
    all knowledge packs in memory and provides fast access.

    Deterministic: Given the same initial state and same operations, produces
    the same final state.
    """

    def __init__(self) -> None:
        self._packs: dict[str, KnowledgePack] = {}
        self._sources: dict[str, KnowledgeSource] = {}
        self._entries: dict[str, dict[str, KnowledgeEntry]] = {}  # pack_id -> {entry_id -> entry}
        self._index: dict[str, set[str]] = {}  # term -> set of (pack_id, entry_id)

    def get(self, pack_id: str) -> KnowledgePack | None:
        """Get a knowledge pack by ID."""
        return self._packs.get(pack_id)

    def list(
        self,
        domain: KnowledgeDomain | None = None,
        status: PackStatus | None = None,
    ) -> list[KnowledgePack]:
        """List knowledge packs, optionally filtered."""
        packs = list(self._packs.values())
        if domain:
            packs = [p for p in packs if p.domain == domain]
        if status:
            packs = [p for p in packs if p.status == status]
        return sorted(packs, key=lambda p: p.id)

    def search(
        self,
        query: str,
        limit: int = 10,
        filters: SearchFilter | None = None,
    ) -> SearchResult:
        """Search knowledge packs and entries.

        Uses simple text matching for in-memory implementation.
        For production, a vector store would be used.
        """
        from .models import RetrievedChunkData, SearchResult

        query_lower = query.lower()
        results: list[RetrievedChunkData] = []

        for pack in self._packs.values():
            # Search in pack metadata
            if query_lower in pack.name.lower() or query_lower in pack.description.lower():
                results.append(
                    RetrievedChunkData(
                        pack_id=pack.id,
                        entry_id="",
                        content=pack.description,
                        score=0.9,
                        start_pos=0,
                        end_pos=len(pack.description),
                        metadata={"type": "pack", "pack_name": pack.name},
                    )
                )

            # Search in entries
            for entry in pack.entries:
                if query_lower in entry.content.lower() or query_lower in entry.title.lower():
                    # Find the position of the match
                    content_lower = entry.content.lower()
                    pos = content_lower.find(query_lower)
                    if pos != -1:
                        results.append(
                            RetrievedChunkData(
                                pack_id=pack.id,
                                entry_id=entry.id,
                                content=entry.content,
                                score=0.8,
                                start_pos=pos,
                                end_pos=pos + len(query),
                                metadata={"type": "entry", "entry_title": entry.title},
                            )
                        )
                    # Also check title
                    title_lower = entry.title.lower()
                    pos = title_lower.find(query_lower)
                    if pos != -1:
                        results.append(
                            RetrievedChunkData(
                                pack_id=pack.id,
                                entry_id=entry.id,
                                content=entry.title,
                                score=0.85,
                                start_pos=pos,
                                end_pos=pos + len(query),
                                metadata={"type": "entry_title", "entry_title": entry.title},
                            )
                        )

        # Apply filters
        if filters:
            results = self._apply_filters(results, filters)

        # Sort by score and limit
        results = sorted(results, key=lambda r: r.score, reverse=True)[:limit]

        return SearchResult(chunks=results, total=len(results), filtered=len(results))

    def _apply_filters(
        self,
        chunks: list[RetrievedChunkData],
        filters: SearchFilter,
    ) -> list[RetrievedChunkData]:
        """Apply search filters to a list of chunks."""
        result = []
        for chunk in chunks:
            pack = self._packs.get(chunk.pack_id)
            if not pack:
                continue

            # Filter by domain
            if filters.domain and pack.domain.value not in filters.domain:
                continue

            # Filter by pack_ids
            if filters.pack_ids and chunk.pack_id not in filters.pack_ids:
                continue

            # Filter by tags (check entry tags)
            if filters.tags:
                entry = self._entries.get(chunk.pack_id, {}).get(chunk.entry_id)
                if entry and not any(tag in entry.tags for tag in filters.tags):
                    continue

            result.append(chunk)
        return result

    def get_entry(self, pack_id: str, entry_id: str) -> KnowledgeEntry | None:
        """Get a specific entry from a pack."""
        if pack_id in self._entries and entry_id in self._entries[pack_id]:
            return self._entries[pack_id][entry_id]
        pack = self._packs.get(pack_id)
        if pack:
            for entry in pack.entries:
                if entry.id == entry_id:
                    return entry
        return None

    def search_entries(
        self,
        query: str,
        limit: int = 10,
        filters: SearchFilter | None = None,
    ) -> list[tuple[KnowledgePack, KnowledgeEntry]]:
        """Search across all entries in all packs."""
        results = []
        query_lower = query.lower()

        for pack in self._packs.values():
            for entry in pack.entries:
                if (
                    query_lower in entry.content.lower()
                    or query_lower in entry.title.lower()
                    or any(query_lower in tag.lower() for tag in entry.tags)
                ):
                    results.append((pack, entry))

        # Apply filters
        if filters:
            results = [
                (p, e)
                for p, e in results
                if self._entry_matches_filters(e, p, filters)
            ]

        return results[:limit]

    def _entry_matches_filters(
        self,
        entry: KnowledgeEntry,
        pack: KnowledgePack,
        filters: SearchFilter,
    ) -> bool:
        """Check if an entry matches the search filters."""
        if filters.domain and pack.domain.value not in filters.domain:
            return False
        if filters.tags and not any(tag in entry.tags for tag in filters.tags):
            return False
        if filters.scope and entry.scope.value not in filters.scope:
            return False
        if filters.pack_ids and pack.id not in filters.pack_ids:
            return False
        if filters.min_confidence and entry.confidence < filters.min_confidence:
            return False
        return not (filters.max_confidence and entry.confidence > filters.max_confidence)

    def add(self, pack: KnowledgePack) -> KnowledgePack:
        """Add a new knowledge pack."""
        # Update source index
        for source in pack.sources:
            self._sources[source.id] = source

        # Update entry index
        self._entries[pack.id] = {entry.id: entry for entry in pack.entries}

        # Update pack index
        self._packs[pack.id] = pack

        # Update search index
        self._index_pack(pack)

        return pack

    def update(self, pack: KnowledgePack) -> KnowledgePack:
        """Update an existing knowledge pack."""
        # Remove old entries from index
        if pack.id in self._entries:
            old_entries = self._entries[pack.id]
            for entry_id in old_entries:
                self._unindex_entry(pack.id, old_entries[entry_id])

        # Update source index
        for source in pack.sources:
            self._sources[source.id] = source

        # Update entry index
        self._entries[pack.id] = {entry.id: entry for entry in pack.entries}

        # Update pack
        self._packs[pack.id] = pack

        # Re-index
        self._index_pack(pack)

        return pack

    def delete(self, pack_id: str) -> bool:
        """Delete a knowledge pack."""
        if pack_id not in self._packs:
            return False

        pack = self._packs[pack_id]

        # Remove from indexes
        for source in pack.sources:
            self._sources.pop(source.id, None)

        if pack_id in self._entries:
            for entry in self._entries[pack_id].values():
                self._unindex_entry(pack_id, entry)
            del self._entries[pack_id]

        del self._packs[pack_id]
        return True

    def get_source(self, source_id: str) -> KnowledgeSource | None:
        """Get a knowledge source by ID."""
        return self._sources.get(source_id)

    def stats(self) -> dict[str, Any]:
        """Get statistics about the knowledge base."""
        total_entries = sum(len(p.entries) for p in self._packs.values())
        total_sources = sum(len(p.sources) for p in self._packs.values())
        approved_packs = sum(1 for p in self._packs.values() if p.status == PackStatus.approved)
        pending_review = sum(
            1 for p in self._packs.values() if p.status == PackStatus.pending_review
        )

        last_updated = None
        for pack in self._packs.values():
            if last_updated is None or pack.updated_at > last_updated:
                last_updated = pack.updated_at

        return {
            "total_packs": len(self._packs),
            "total_entries": total_entries,
            "total_sources": total_sources,
            "approved_packs": approved_packs,
            "pending_review": pending_review,
            "last_updated": last_updated,
        }

    def _index_pack(self, pack: KnowledgePack) -> None:
        """Index a pack for search."""
        # Index pack metadata
        terms = self._extract_terms(pack.name) | self._extract_terms(pack.description)
        for term in terms:
            if term not in self._index:
                self._index[term] = set()
            self._index[term].add((pack.id, ""))

        # Index entries
        for entry in pack.entries:
            self._index_entry(pack.id, entry)

    def _index_entry(self, pack_id: str, entry: KnowledgeEntry) -> None:
        """Index an entry for search."""
        terms = (
            self._extract_terms(entry.title)
            | self._extract_terms(entry.content)
            | self._extract_terms(" ".join(entry.tags))
        )
        for term in terms:
            if term not in self._index:
                self._index[term] = set()
            self._index[term].add((pack_id, entry.id))

    def _unindex_entry(self, pack_id: str, entry: KnowledgeEntry) -> None:
        """Remove an entry from the search index."""
        terms = (
            self._extract_terms(entry.title)
            | self._extract_terms(entry.content)
            | self._extract_terms(" ".join(entry.tags))
        )
        for term in terms:
            if term in self._index:
                self._index[term].discard((pack_id, entry.id))

    def _extract_terms(self, text: str) -> set[str]:
        """Extract search terms from text."""
        # Simple tokenization - split on whitespace and punctuation
        import re

        words = re.findall(r"\b[a-zA-Z]{3,}\b", text.lower())
        return set(words)

    def load_packs_from_directory(self, directory: str | Path) -> int:
        """Load knowledge packs from JSON files in a directory.

        This is a convenience method for loading default packs.
        Not part of the abstract interface.
        """
        path = Path(directory)
        if not path.exists():
            return 0

        count = 0
        for json_file in path.glob("*.json"):
            try:
                with open(json_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                pack = KnowledgePack(**data)
                self.add(pack)
                count += 1
                logger.info("Loaded knowledge pack: %s", pack.id)
            except Exception as e:  # noqa: BLE001 - catch all to prevent repository failure
                logger.error("Failed to load knowledge pack from %s: %s", json_file, e)

        return count

    def reset(self) -> None:
        """Reset the repository to empty state.

        Useful for testing.
        """
        self._packs.clear()
        self._sources.clear()
        self._entries.clear()
        self._index.clear()


class FileKnowledgeRepository(InMemoryKnowledgeRepository):
    """File-based knowledge pack repository.

    Stores knowledge packs as JSON files in a directory.
    Useful for development and simple deployments.
    """

    def __init__(self, directory: str | Path) -> None:
        super().__init__()
        self._directory = Path(directory)
        self._directory.mkdir(parents=True, exist_ok=True)
        self._load_all()

    def _load_all(self) -> None:
        """Load all packs from the directory."""
        self.load_packs_from_directory(self._directory)

    def add(self, pack: KnowledgePack) -> KnowledgePack:
        """Add a new knowledge pack and save to file."""
        result = super().add(pack)
        self._save_pack(pack)
        return result

    def update(self, pack: KnowledgePack) -> KnowledgePack:
        """Update an existing knowledge pack and save to file."""
        result = super().update(pack)
        self._save_pack(pack)
        return result

    def delete(self, pack_id: str) -> bool:
        """Delete a knowledge pack and remove its file."""
        pack = self._packs.get(pack_id)
        if pack:
            self._delete_pack_file(pack_id)
        return super().delete(pack_id)

    def _save_pack(self, pack: KnowledgePack) -> None:
        """Save a pack to a JSON file."""
        file_path = self._directory / f"{pack.id}.json"
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(pack.model_dump(), f, indent=2)

    def _delete_pack_file(self, pack_id: str) -> None:
        """Delete a pack's JSON file."""
        file_path = self._directory / f"{pack_id}.json"
        if file_path.exists():
            file_path.unlink()


# Factory function for creating repositories
def create_repository(
    uri: str | None = None,
    directory: str | Path | None = None,
) -> KnowledgePackRepository:
    """Factory function for creating knowledge pack repositories.

    Args:
        uri: Repository URI (e.g., "memory://", "sqlite:///path", "postgresql://...")
        directory: For file-based repository, the directory path

    Returns:
        A configured KnowledgePackRepository
    """
    if uri:
        if uri.startswith("memory://"):
            return InMemoryKnowledgeRepository()
        elif uri.startswith("file://"):
            path = uri.replace("file://", "")
            return FileKnowledgeRepository(path)
    elif directory:
        return FileKnowledgeRepository(directory)
    else:
        return InMemoryKnowledgeRepository()
