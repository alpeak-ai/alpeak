"""Knowledge in the chat spine (DESIGN.md §8 "Knowledge (RAG)", §16 step 7).

The chat orchestrator uses this module to ground coach answers in the curated Knowledge
Packs and to cite them:

1. **Retrieve** — `ChatKnowledge.retrieve(message)` scores the entries of *approved* packs
   against the user's message (term overlap weighted by IDF, title/tags weigh more than
   body text). Only packs that passed the curation gate (`PackStatus.approved`) are ever
   shown to the model; drafts, pending-review, deprecated and archived packs are not.
   Retrieval is "when relevant": a message that only brushes the packs (one incidental
   body-text word) retrieves nothing, so plan edits like "swap the RDLs" pay no tokens.
2. **Inject** — `context_message(hits)` formats the hits as a working-set system message
   with a stable citation tag per entry (`[source:<pack_id>:<entry_id>]`). It goes in the
   working messages, never in the prompt-cached stable prefix, so caching keeps hitting.
   The model can also pull more on demand through the `search_knowledge` chat tool.
3. **Cite** — `resolve_citations(reply)` turns the tags the model wrote into numbered
   markers (`[1]`, `[2]`) and returns the matching `ChatCitation` list (entry title + the
   underlying source: title, author, year, DOI/URL). A tag that does not name a real entry
   of an approved pack is dropped from the text: the user never sees a fabricated citation.

Everything here is deterministic and pure over the injected repository — no LLM call, no
I/O beyond the one-off pack load in `load_bundled_knowledge`.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, field_validator

from app.models.knowledge import KnowledgeEntry, KnowledgePack, PackStatus
from app.web_links import web_url_or_none

from .repository import InMemoryKnowledgeRepository, KnowledgePackRepository

logger = logging.getLogger(__name__)

# The curated packs shipped with the app (periodization, recovery, volume_landmarks).
BUNDLED_PACKS_DIR = Path(__file__).resolve().parent / "packs"

# How many entries one chat turn may inject, and how much of each entry's body.
MAX_HITS = 3
MAX_ENTRY_CHARS = 900
# Where a matched term sits changes how much it says about the entry.
TITLE_WEIGHT = 6.0  # divided by sqrt(#title terms): "Deload Principles" beats a long title
TAG_WEIGHT = 2.0

# Function words plus words that appear in nearly every coaching message and so carry no
# retrieval signal on their own.
_STOPWORDS = frozenset(
    """
    a about above after again against all also am an and any are as at be because been
    before being below between both but by can could did do does doing done down during
    each few for from further get got had has have having he her here hers him his how i
    if in into is it its itself just like me more most my myself no nor not now of off on
    once only or other our ours out over own same she should so some such than that the
    their theirs them then there these they this those through to too under until up very
    was we were what when where which while who whom why will with would you your yours
    yourself im ive dont doesnt cant want wanted need know think thing things really much
    many lot lots ok okay yes please thanks thank hey hi hello coach make give tell let
    good bad better best right way well still today week weeks day days time
    """.split()  # noqa: SIM905 — a word list reads better than a 150-item literal
)

_WORD = re.compile(r"[a-z][a-z0-9]+")
# A bracket group holding one or more citation tags, e.g. "[source:recovery-v1:hrv-basics]"
# or "[source:a:b; source:c:d]". Ids are slug-like (letters, digits, '-', '_', '.').
_CITE_GROUP = re.compile(r"\[\s*source\s*:[^\]]*\]", re.IGNORECASE)
# Pack ids never contain ':'; entry ids may (synthesized entries are "entry:insight:…").
#: Numbered markers and footnote lines the model wrote itself. In a reply, "[n]" means a
#: cited approved source, and only `resolve_citations` may number them: coach eval
#: `never_squats` (2026-11-26) got "[1]..[3]" plus a made-up footnote list of titles.
_MODEL_FOOTNOTE = re.compile(r"^[ \t]*\[\d+\]:?[ \t]+.*(?:\n|$)", re.MULTILINE)
_MODEL_MARKER = re.compile(r"[ \t]*\[\d+\]")
_CITE_TAG = re.compile(r"source\s*:\s*([\w.-]+)\s*:\s*([\w.:-]+)", re.IGNORECASE)


def _stem(word: str) -> str:
    """Tiny, predictable suffix folding so 'deloads'/'deload', 'sets'/'set' match."""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def terms(text: str) -> set[str]:
    """Content terms of a text: lowercased, stopwords dropped, lightly stemmed."""
    out: set[str] = set()
    for w in _WORD.findall(text.lower()):
        if len(w) < 3 or w in _STOPWORDS:
            continue
        out.add(_stem(w))
    return out


class ChatCitation(BaseModel):
    """One source cited in a coach reply, numbered as it appears in the text."""

    n: int
    pack_id: str
    entry_id: str
    title: str  # the knowledge entry's title
    source_id: str | None = None
    source_title: str | None = None
    source_author: str | None = None
    source_year: int | None = None
    url: str | None = None
    doi: str | None = None

    # Rendered as a link in the chat: only plain web addresses (app/web_links.py).
    _web_url = field_validator("url", mode="before")(web_url_or_none)


@dataclass(frozen=True)
class KnowledgeHit:
    """A retrieved knowledge entry plus its retrieval score."""

    pack: KnowledgePack
    entry: KnowledgeEntry
    score: float

    @property
    def tag(self) -> str:
        return f"[source:{self.pack.id}:{self.entry.id}]"


def pack_owner(pack: KnowledgePack) -> str | None:
    """The athlete a synthesized pack was made from, or None for a shared pack (security
    review M10). Synthesized packs from before per-athlete packs came from the owner's
    data (single-user self-host)."""
    if pack.curator != "synthesizer":
        return None
    from app.tenancy import OWNER_USER_ID

    return str(pack.metadata.get("athlete_id") or OWNER_USER_ID)


def visible_to(pack: KnowledgePack, user_id: str | None) -> bool:
    """Shared packs are for everyone; a synthesized pack only for its own athlete."""
    owner = pack_owner(pack)
    return owner is None or owner == user_id


@dataclass(frozen=True)
class _Indexed:
    pack: KnowledgePack
    entry: KnowledgeEntry
    title: frozenset[str]
    tags: frozenset[str]
    body: frozenset[str]  # content terms


class ChatKnowledge:
    """Deterministic retrieval + citation resolution over approved Knowledge Packs."""

    def __init__(self, repository: KnowledgePackRepository) -> None:
        self.repository = repository
        self._index: list[_Indexed] = []
        self._idf: dict[str, float] = {}
        self.reindex()

    # ------------------------------------------------------------------ index
    def reindex(self) -> None:
        """(Re)build the term index from the repository's approved packs. Call after a
        pack is promoted or retired through the curation gate."""
        indexed: list[_Indexed] = []
        for pack in self.repository.list(status=PackStatus.approved):
            for entry in pack.entries:
                indexed.append(
                    _Indexed(
                        pack,
                        entry,
                        title=frozenset(terms(entry.title)),
                        tags=frozenset(terms(" ".join(entry.tags))),
                        body=frozenset(terms(entry.content)),
                    )
                )
        df: dict[str, int] = {}
        for item in indexed:
            for t in item.title | item.tags | item.body:
                df[t] = df.get(t, 0) + 1
        n = max(len(indexed), 1)
        self._index = indexed
        self._idf = {t: math.log(1 + n / c) for t, c in df.items()}

    @property
    def entry_count(self) -> int:
        return len(self._index)

    # -------------------------------------------------------------- retrieval
    def retrieve(
        self, query: str, limit: int = MAX_HITS, user_id: str | None = None,
    ) -> list[KnowledgeHit]:
        """The approved entries relevant to `query`, best first (ties broken by id so the
        order is stable). Each matched query term scores its IDF times where it matched:
        title (weighted up, more for short, specific titles) > tags > body. An entry is
        relevant when a query term hits its title, or two distinct query terms hit it with
        at least one in its title or tags, or three hit its body; incidental body words
        retrieve nothing. (The first rule-book audit, 2026-11-27, reworded the detraining
        entry to "...lowers performance... the first week back", and "my lower back is
        cranky" started pulling it into a pain conversation on two body words.)"""
        q = terms(query)
        if not q:
            return []
        scored: list[KnowledgeHit] = []
        for item in self._index:
            if not visible_to(item.pack, user_id):
                continue
            title_hits = q & item.title
            matched = q & (item.title | item.tags | item.body)
            tag_hits = q & item.tags
            if not title_hits and not (len(matched) >= 2 and tag_hits) and len(matched) < 3:
                continue
            title_weight = TITLE_WEIGHT / math.sqrt(max(len(item.title), 1))
            score = 0.0
            for t in matched:
                if t in item.title:
                    w = title_weight
                elif t in item.tags:
                    w = TAG_WEIGHT
                else:
                    w = 1.0
                score += w * self._idf.get(t, 0.0)
            scored.append(KnowledgeHit(item.pack, item.entry, round(score, 6)))
        scored.sort(key=lambda h: (-h.score, h.pack.id, h.entry.id))
        return scored[: max(limit, 0)]

    def context_message(self, hits: list[KnowledgeHit]) -> str | None:
        """The working-set system message carrying retrieved knowledge, or None when
        nothing relevant was retrieved."""
        if not hits:
            return None
        lines = [
            "Curated knowledge relevant to the user's message (reviewed, cited sources). "
            "When your answer relies on an entry, cite it inline with its tag exactly as "
            "written, e.g. " + hits[0].tag + ". Cite only these tags or ones returned by "
            "search_knowledge; never invent a tag. If the knowledge does not cover the "
            "question, say so rather than guessing.",
        ]
        for h in hits:
            lines.append("")
            lines.append(f"{h.tag} {h.entry.title}")
            lines.append(_clip(h.entry.content))
            sources = self._source_labels(h.pack, h.entry)
            if sources:
                lines.append(f"Sources: {sources}")
        return "\n".join(lines)

    def search_payload(
        self, query: str, limit: int = MAX_HITS, user_id: str | None = None,
    ) -> dict:
        """The `search_knowledge` tool result: tagged entries the model may cite."""
        hits = self.retrieve(query, limit=limit, user_id=user_id)
        return {
            "ok": True,
            "query": query,
            "results": [
                {
                    "cite_as": h.tag,
                    "title": h.entry.title,
                    "content": _clip(h.entry.content),
                    "sources": self._source_labels(h.pack, h.entry),
                }
                for h in hits
            ],
            "note": (
                "Cite an entry inline with its cite_as tag when you rely on it."
                if hits
                else "No curated knowledge matches; answer from coaching principles and "
                "say it is general guidance, without citing."
            ),
        }

    # -------------------------------------------------------------- citations
    def resolve_citations(
        self, text: str, user_id: str | None = None,
    ) -> tuple[str, list[ChatCitation]]:
        """Replace the citation tags in a model reply with numbered markers and return the
        cited sources. Tags that don't name an entry of an approved pack are removed, and so
        are numbered markers and footnote lists the model wrote itself (sources it made up)."""
        own = _MODEL_MARKER.sub("", _MODEL_FOOTNOTE.sub("", text))
        stripped = own != text
        if stripped:
            logger.info("dropping citation markers the model numbered itself")
            text = re.sub(r"\n{3,}", "\n\n", own)
        numbering: dict[tuple[str, str], int] = {}
        citations: list[ChatCitation] = []
        dropped = False

        def _replace(group: re.Match[str]) -> str:
            nonlocal dropped
            markers: list[str] = []
            for pack_id, entry_id in _CITE_TAG.findall(group.group(0)):
                key = (pack_id, entry_id)
                if key not in numbering:
                    citation = self._citation(pack_id, entry_id, len(citations) + 1, user_id)
                    if citation is None:
                        logger.info("dropping unknown citation %s:%s", pack_id, entry_id)
                        dropped = True
                        continue
                    numbering[key] = citation.n
                    citations.append(citation)
                marker = f"[{numbering[key]}]"
                if marker not in markers:
                    markers.append(marker)
            if not markers:
                dropped = True
            return "".join(markers)

        out = _CITE_GROUP.sub(_replace, text)
        if dropped or stripped:
            # Tidy whitespace left where a dropped tag sat ("word [x]." → "word.").
            out = re.sub(r"[ \t]+([.,;:!?)])", r"\1", out)
            out = re.sub(r"(\S)[ \t]{2,}(\S)", r"\1 \2", out)
        return out.strip(), citations

    def _citation(
        self, pack_id: str, entry_id: str, n: int, user_id: str | None = None,
    ) -> ChatCitation | None:
        pack = self.repository.get(pack_id)
        if pack is None or pack.status != PackStatus.approved or not visible_to(pack, user_id):
            return None
        entry = next((e for e in pack.entries if e.id == entry_id), None)
        if entry is None:
            return None
        source = None
        for sid in entry.citations:
            source = next((s for s in pack.sources if s.id == sid), None)
            if source is not None:
                break
        return ChatCitation(
            n=n,
            pack_id=pack.id,
            entry_id=entry.id,
            title=entry.title,
            source_id=source.id if source else None,
            source_title=source.title if source else None,
            source_author=source.author if source else None,
            source_year=source.publication_date.year
            if source and source.publication_date
            else None,
            url=source.url if source else None,
            doi=source.doi if source else None,
        )

    @staticmethod
    def _source_labels(pack: KnowledgePack, entry: KnowledgeEntry) -> str:
        labels = []
        for sid in entry.citations:
            s = next((x for x in pack.sources if x.id == sid), None)
            if s is None:
                continue
            year = f" ({s.publication_date.year})" if s.publication_date else ""
            labels.append(f"{s.author or s.title}{year}")
        return "; ".join(labels)


def _clip(text: str, limit: int = MAX_ENTRY_CHARS) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut + "…"


def load_bundled_knowledge(directory: Path | None = None) -> ChatKnowledge:
    """A ChatKnowledge over the packs shipped in `app/knowledge/packs/` (or `directory`)."""
    repo = InMemoryKnowledgeRepository()
    count = repo.load_packs_from_directory(directory or BUNDLED_PACKS_DIR)
    logger.info("chat knowledge: loaded %d pack(s)", count)
    return ChatKnowledge(repo)
