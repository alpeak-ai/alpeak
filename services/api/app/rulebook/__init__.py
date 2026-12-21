"""The programming rule book (DESIGN.md §10).

Three files, loaded and checked once:

- `sources.json`: reviews, meta-analyses, position stands, guidelines and consensus
  statements, each opened and checked (`checked.read` says how much of it was read).
- `claims.json`: mechanism claims (variable → effect → for whom → evidence level →
  certainty), each citing sources.
- `rules.json`: what the planner does (`then`, inside the evidence `range`), when (`when`),
  in plain coaching words (`why`, the decision trace text), and the claims behind it.

The planner, rests and safety read their numbers from here, and every choice they make
leaves a `Why` on the plan naming the rule. The athlete sees the plain text; the claims and
sources behind a rule are for the "Why?" menu (`GET /rulebook/rules/{id}`), never quoted by
the coach unprompted.

Safety rules are `locked`: they document the validator's invariants (code), which the
evidence engine (roadmap PR 10) never changes. A rule with `basis: convention` is coaching
practice with no study behind it, and says so.
"""

from __future__ import annotations

import json
import string
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.models.plan import Why
from app.web_links import is_web_url

HERE = Path(__file__).parent

SourceKind = Literal[
    "meta-analysis", "systematic-review", "position-stand", "guideline", "consensus",
    "narrative-review",
]
#: Evidence that may move a rule. A single study can only widen a range (PR 10), so it is
#: not a source kind at all.
Basis = Literal["evidence", "consensus", "convention", "preference", "safety"]
FactValue = str | int | float | bool


class Checked(BaseModel):
    on: str
    read: Literal["full_text", "abstract", "metadata"]
    note: str | None = None


class Source(BaseModel):
    id: str
    kind: SourceKind
    authors: str
    year: int
    title: str
    journal: str
    doi: str | None = None
    pmid: str | None = None
    url: str
    population: str
    finding: str
    checked: Checked

    @model_validator(mode="after")
    def _web_link(self) -> Source:
        # The "Why?" menu renders it as a link: a plain web address only (app/web_links.py).
        if not is_web_url(self.url):
            raise ValueError(f"source {self.id}: url must be an http(s) address, got {self.url!r}")
        return self

    @property
    def citation(self) -> str:
        return f"{self.authors} ({self.year}). {self.title}. {self.journal}."


class Claim(BaseModel):
    id: str
    title: str
    #: Which chat knowledge pack it is published in (`rulebook.pack`).
    topic: Literal["volume", "periodization", "recovery"]
    tags: list[str] = Field(default_factory=list)
    #: Europe PMC query terms (title/abstract) the evidence engine searches for newer
    #: reviews on this claim (`app.evidence.discover`).
    search: str = ""
    variable: str
    effect: str
    population: str
    evidence_level: SourceKind
    certainty: Literal["low", "moderate", "high"]
    statement: str
    sources: list[str] = Field(min_length=1)


class Rule(BaseModel):
    id: str
    domain: str
    title: str
    basis: Basis
    status: Literal["active", "reference"] = "active"
    when: dict[str, FactValue | list[FactValue]] = Field(default_factory=dict)
    then: dict[str, Any] = Field(default_factory=dict)
    range: dict[str, tuple[float, float]] = Field(default_factory=dict)
    why: str | dict[str, str] | None = None
    claims: list[str] = Field(default_factory=list)
    used_by: list[str] = Field(default_factory=list)
    locked: bool = False
    note: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> Rule:
        head, _, version = self.id.rpartition(".")
        if not head or not version.startswith("v") or not version[1:].isdigit():
            raise ValueError(f"rule id {self.id!r} must end in .v<N>")
        if not self.id.startswith(self.domain + "."):
            raise ValueError(f"rule {self.id!r} must start with its domain {self.domain!r}")
        if self.basis in ("evidence", "consensus") and not self.claims:
            raise ValueError(f"rule {self.id} has basis {self.basis} but cites no claim")
        if self.basis == "safety" and not self.locked:
            raise ValueError(f"safety rule {self.id} must be locked")
        for key, (low, high) in self.range.items():
            value = self.then.get(key)
            if isinstance(value, int | float) and not low <= value <= high:
                raise ValueError(f"rule {self.id}: {key}={value} outside its range {low}-{high}")
        return self

    def __getitem__(self, key: str) -> Any:
        return self.then[key]

    def text(self, variant: str | None = None, **facts: FactValue) -> str:
        """The rule's plain coaching text with the athlete's facts filled in."""
        template = self.why
        if isinstance(template, dict):
            template = template.get(variant or "default") or template.get("default")
        if not template:
            raise KeyError(f"rule {self.id} has no why text for variant {variant!r}")
        from app import i18n

        with i18n.use(i18n.SOURCE):  # the saved English text, whoever reads it
            return template.format(**shown(facts))

    def said(self, variant: str | None = None, **facts: FactValue) -> str:
        """`text`, in the reader's language (the template's translation, context
        "rulebook"): for words shown once and not kept, like the forecast check."""
        from app import i18n

        template = self.why
        if isinstance(template, dict):
            template = template.get(variant or "default") or template.get("default")
        if not template:
            raise KeyError(f"rule {self.id} has no why text for variant {variant!r}")
        return i18n.pgettext("rulebook", template).format(**shown(facts))

    def trace(self, variant: str | None = None, *, kind: str | None = None,
              text: str | None = None, **facts: FactValue) -> Why:
        """A decision-trace entry: this rule fired, with these facts."""
        return Why(rule=self.id, kind=kind or self.domain,
                   text=text if text is not None else self.text(variant, **facts),
                   facts={k: v for k, v in facts.items() if v is not None},
                   # The reader's language re-writes it from the template (app.i18n_content).
                   variant=variant if text is None and isinstance(self.why, dict) else None)

    def matches(self, facts: dict[str, FactValue]) -> bool:
        for key, want in self.when.items():
            have = facts.get(key)
            if isinstance(want, list):
                if have not in want:
                    return False
            elif have != want:
                return False
        return True


def shown(facts: Mapping[str, object]) -> dict[str, str]:
    """Every fact as it reads in its sentence. `in_reserve` is a bare number ("2", slotted
    into "with {in_reserve} reps in reserve"); traces stored before
    2026-12-18 carry it as "2 reps", read the same way."""
    return {k: _show(v) for k, v in bare_reserve(facts).items()}  # type: ignore[arg-type]


def bare_reserve(facts: Mapping[str, object]) -> dict[str, object]:
    """`facts` with `in_reserve` as a bare number: "2 reps" (stored before 2026-12-18) -> "2"."""
    v = facts.get("in_reserve")
    if isinstance(v, str):
        return {**facts, "in_reserve": v.removesuffix(" reps").removesuffix(" rep")}
    return dict(facts)


def _show(value: FactValue) -> str:
    """Facts as they read in a sentence: 1.0 RIR is "1", 52.5 kg is "52,5" in French."""
    if isinstance(value, float):
        from app import i18n

        return i18n.number(value)
    return str(value)


def clock(seconds: float | None) -> str:
    """Seconds as the athlete reads a rest: "45 s", "1:30", "3:00"."""
    s = int(seconds or 0)
    if s < 60:
        return f"{s} s"
    return f"{s // 60}:{s % 60:02d}"


class RuleBook(BaseModel):
    version: str
    rules: list[Rule]
    claims: list[Claim]
    sources: list[Source]

    @model_validator(mode="after")
    def _links(self) -> RuleBook:
        for label, items in (("rule", self.rules), ("claim", self.claims),
                             ("source", self.sources)):
            ids = [i.id for i in items]
            dupes = {i for i in ids if ids.count(i) > 1}
            if dupes:
                raise ValueError(f"duplicate {label} ids: {sorted(dupes)}")
        sources = {s.id: s for s in self.sources}
        claims = {c.id for c in self.claims}
        for c in self.claims:
            for sid in c.sources:
                if sid not in sources:
                    raise ValueError(f"claim {c.id} cites unknown source {sid}")
                if sources[sid].checked.read == "metadata":
                    # A source whose findings nobody has read can't back a claim.
                    raise ValueError(f"claim {c.id} cites {sid}, which was only checked "
                                     "for its citation, not read")
        for r in self.rules:
            for cid in r.claims:
                if cid not in claims:
                    raise ValueError(f"rule {r.id} cites unknown claim {cid}")
            for field in _template_fields(r.why):
                if not field.isidentifier():
                    raise ValueError(f"rule {r.id}: bad why placeholder {field!r}")
        return self

    # -- lookups -------------------------------------------------------------------
    def rule(self, rule_id: str) -> Rule:
        for r in self.rules:
            if r.id == rule_id:
                return r
        raise KeyError(f"no rule {rule_id!r} in rule book {self.version}")

    def pick(self, domain: str, **facts: FactValue) -> Rule:
        """The most specific active rule of `domain` whose condition the facts meet. Rules
        with no condition are addressed by id only, never picked."""
        hits = [r for r in self.rules if r.domain == domain and r.status == "active"
                and r.when and r.matches(facts)]
        if not hits:
            raise KeyError(f"no {domain} rule matches {facts}")
        return max(hits, key=lambda r: len(r.when))

    def claim(self, claim_id: str) -> Claim:
        return next(c for c in self.claims if c.id == claim_id)

    def source(self, source_id: str) -> Source:
        return next(s for s in self.sources if s.id == source_id)

    def evidence(self, rule_id: str) -> dict:
        """A rule with its claims and their sources: the "Why?" menu's content."""
        r = self.rule(rule_id)
        claims = [self.claim(c) for c in r.claims]
        seen: dict[str, Source] = {}
        for c in claims:
            for sid in c.sources:
                seen.setdefault(sid, self.source(sid))
        return {
            "rule": r.model_dump(),
            "claims": [c.model_dump() for c in claims],
            "sources": [s.model_dump() | {"citation": s.citation} for s in seen.values()],
        }


def _template_fields(why: str | dict[str, str] | None) -> list[str]:
    texts = [why] if isinstance(why, str) else list((why or {}).values())
    return [f for t in texts for _, f, _, _ in string.Formatter().parse(t) if f]


def _read(name: str) -> Any:
    return json.loads((HERE / name).read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def get() -> RuleBook:
    """The bundled rule book, loaded and checked once per process."""
    rules = _read("rules.json")
    return RuleBook(
        version=rules["version"],
        rules=rules["rules"],
        claims=_read("claims.json")["claims"],
        sources=_read("sources.json")["sources"],
    )


__all__ = ["Claim", "Rule", "RuleBook", "Source", "clock", "get"]
