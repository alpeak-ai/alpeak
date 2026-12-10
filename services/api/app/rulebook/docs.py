"""`docs/rulebook.md`: the rule book as a readable page (DESIGN.md §10).

Generated from the rule book so reviewers read exactly what the planner runs on:

    cd services/api && uv run python -m app.rulebook.docs

A test fails when the page drifts from the rule book.
"""

from __future__ import annotations

from pathlib import Path

from app.rulebook import Rule, RuleBook, get


def doc_path() -> Path:
    """The repo's `docs/rulebook.md` (only in a checkout, not in the API image)."""
    return Path(__file__).resolve().parents[4] / "docs" / "rulebook.md"

_DOMAINS = [
    ("goal", "Goal"), ("dose", "Dose"), ("effort", "Effort"), ("volume", "Volume"),
    ("frequency", "Frequency"), ("split", "Split"), ("schedule", "Schedule"),
    ("events", "Planned events"),
    ("selection", "Exercise selection and order"), ("novelty", "New exercises"),
    ("time", "Session time"), ("warmup", "Warm-up"),
    ("rest", "Rest"), ("progression", "Progression"), ("block", "Block"),
    ("feedback", "What you told the coach"),
    ("deload", "Deload"), ("ramp", "Ramp after a break"), ("age", "Age"), ("sex", "Sex"),
    ("load", "Starting load"), ("cardio", "Moving more"),
    ("forecast", "Forecasts"), ("readiness", "How you feel today"),
    ("change", "Edits"), ("safety", "Safety (locked)"), ("concurrent", "Reference"),
    ("maintenance", "Reference"), ("population", "Who the plan is for"), ("recovery", "Reference"),
    ("mobility", "Mobility"),
]


def _value(r: Rule) -> str:
    parts = []
    for k, v in r.then.items():
        rng = r.range.get(k)
        shown = v if not isinstance(v, dict | list) else "…"
        parts.append(f"{k} {shown}" + (f" (range {rng[0]:g}-{rng[1]:g})" if rng else ""))
    return "; ".join(parts) or "—"


def _cell(text: str) -> str:
    return text.replace("|", "/").replace("\n", " ")


def render(book: RuleBook | None = None) -> str:
    book = book or get()
    claims = {c.id: c for c in book.claims}
    lines = [
        f"# Rule book v{book.version}",
        "",
        ("Generated from `services/api/app/rulebook/` by `uv run python -m app.rulebook.docs`; "
        "edit the JSON, not this page. DESIGN.md §10 explains the model."),
        "",
        (f"{len(book.rules)} rules, {len(book.claims)} mechanism claims, "
        f"{len(book.sources)} sources. Basis: **evidence** (meta-analyses, systematic or "
        "narrative reviews, position stands, guidelines), **consensus** (expert Delphi), "
        "**convention** (coaching practice, no study behind it), **preference** (the "
        "athlete's call), **safety** (validator invariants in code, locked). "
        "**reference** rules are seeded for the coach and later work; the planner doesn't "
        "read them yet."),
        "",
    ]
    seen: set[str] = set()
    for domain, title in _DOMAINS:
        rules = [r for r in book.rules if r.domain == domain]
        if not rules:
            continue
        if title not in seen:
            lines += [f"## {title}", "", "| Rule | What it does | Basis | Evidence |",
                      "|---|---|---|---|"]
            seen.add(title)
        for r in rules:
            evidence = "; ".join(
                f"{claims[c].title} ({claims[c].certainty})" for c in r.claims) or "—"
            basis = r.basis + (" · reference" if r.status == "reference" else "")
            what = f"**{r.title}.** {_value(r)}" + (f". {r.note}" if r.note else "")
            lines.append(f"| `{r.id}` | {_cell(what)} | {basis} | {_cell(evidence)} |")
        lines.append("")
    lines += ["## Claims", "", "| Claim | Statement | Level, certainty | Sources |",
              "|---|---|---|---|"]
    for c in book.claims:
        lines.append(f"| `{c.id}` | {_cell(c.statement)} | {c.evidence_level}, {c.certainty} | "
                     f"{', '.join(c.sources)} |")
    lines += ["", "## Sources", "",
              "Each source was opened on the date shown; *read* says how much of it.", ""]
    for s in book.sources:
        link = f"https://doi.org/{s.doi}" if s.doi else s.url
        note = f" {s.checked.note}." if s.checked.note else ""
        lines.append(
            f"- **`{s.id}`** {s.authors} ({s.year}). [{s.title}]({link}). *{s.journal}*. "
            f"{s.kind}; {s.population}. Finding: {s.finding} *Read: {s.checked.read}, "
            f"{s.checked.on}.{note}*"
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    doc_path().write_text(render(), encoding="utf-8")
    print(doc_path())
