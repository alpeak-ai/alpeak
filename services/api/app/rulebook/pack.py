"""The coach's chat knowledge packs, built from the rule book's claims (DESIGN.md §8, §10).

One pack per claim topic; each claim is an entry citing its sources. The bundled files in
`app/knowledge/packs/` are this module's output, so chat cites exactly what the planner
runs on. Regenerate after editing the rule book:

    cd services/api && uv run python -m app.rulebook.pack

A test fails when the bundled files drift from the rule book.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.rulebook import Claim, RuleBook, Source, get

PACKS_DIR = Path(__file__).resolve().parent.parent / "knowledge" / "packs"

PACKS = {
    "volume": ("evidence-training-v1", "training.json", "Training dose: volume, load, effort, rest, warm-ups",
               ("How sets, reps, effort, frequency, order, rest and warm-ups drive strength and "
               "muscle growth, from the rule book's checked reviews and meta-analyses.")),
    "periodization": ("evidence-periodization-v1", "periodization.json",
                      "Progression, deloads, breaks and concurrent training",
                      ("How to progress, deload, come back from a break and combine lifting "
                      "with endurance work, from the rule book's checked sources.")),
    "recovery": ("evidence-recovery-v1", "recovery.json", "Recovery: spacing, sleep, protein, HRV",
                 ("Recovery between sessions, sleep, protein and reading HRV, from the rule "
                 "book's checked sources.")),
}
_CONFIDENCE = {"high": 0.9, "moderate": 0.75, "low": 0.6}
_SOURCE_TYPE = {"meta-analysis": "paper", "systematic-review": "paper",
                "narrative-review": "paper", "position-stand": "standard",
                "guideline": "standard", "consensus": "standard"}
_STAMP = "2026-11-26T00:00:00Z"


def _entry_id(claim_id: str) -> str:
    return claim_id.replace("_", "-")


def _source(s: Source) -> dict:
    return {
        "id": s.id,
        "title": s.title,
        "author": s.authors,
        "url": s.url,
        "publication_date": f"{s.year}-01-01",
        "source_type": _SOURCE_TYPE[s.kind],
        "confidence": 0.9 if s.checked.read == "full_text" else 0.8,
        "doi": s.doi,
        "metadata": {"kind": s.kind, "journal": s.journal, "pmid": s.pmid,
                     "finding": s.finding, "checked": s.checked.model_dump()},
    }


def _entry(c: Claim, book: RuleBook) -> dict:
    findings = " ".join(f"{book.source(sid).finding}" for sid in c.sources)
    rules = [r.id for r in book.rules if c.id in r.claims]
    return {
        "id": _entry_id(c.id),
        "title": c.title,
        "content": f"{c.statement} Evidence ({c.evidence_level}, {c.certainty} certainty, "
                   f"{c.population}): {findings}",
        "tags": c.tags,
        "citations": list(c.sources),
        "confidence": _CONFIDENCE[c.certainty],
        "scope": "general",
        "metadata": {"claim": c.id, "variable": c.variable, "effect": c.effect,
                     "rules": rules},
    }


def build(book: RuleBook | None = None) -> dict[str, dict]:
    """{file name: pack JSON} for every topic."""
    book = book or get()
    out: dict[str, dict] = {}
    for topic, (pack_id, filename, name, description) in PACKS.items():
        claims = [c for c in book.claims if c.topic == topic]
        cited = list(dict.fromkeys(sid for c in claims for sid in c.sources))
        out[filename] = {
            "id": pack_id,
            "name": name,
            "description": description,
            "version": book.version,
            "domain": topic,
            "status": "approved",
            "curator": "rulebook",
            "sources": [_source(book.source(sid)) for sid in cited],
            "entries": [_entry(c, book) for c in claims],
            "created_at": _STAMP,
            "updated_at": _STAMP,
            "metadata": {"generated_from": f"rulebook {book.version}",
                         "regenerate": "uv run python -m app.rulebook.pack"},
        }
    return out


def render(pack: dict) -> str:
    return json.dumps(pack, indent=2, ensure_ascii=False) + "\n"


def write(directory: Path = PACKS_DIR) -> list[Path]:
    paths = []
    for filename, pack in build().items():
        path = directory / filename
        path.write_text(render(pack), encoding="utf-8")
        paths.append(path)
    return paths


if __name__ == "__main__":
    for p in write():
        print(p)
