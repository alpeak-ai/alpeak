"""Where the time goes in one coach turn: each step and each model call, in milliseconds.

A typed message can wait on several model calls in a row (the reading of the message,
the tool rounds, a second look at the reply). To make it faster we first have to see
which part is slow, on a real provider. So `POST /chat` opens a `turn()`; the
orchestrator wraps its steps in `step("…")`, and the gateway reports every model call
(`model_call`). When the turn ends:

- one log line ("coach turn timing") lists the steps and calls with their times, the
  model, and its token counts (never the text);
- the response carries a `Server-Timing` header with the same numbers, which the
  latency probe (scripts/coach_latency.py) and the browser's network panel read.

Nothing is recorded outside a turn, so background work and tests that call the gateway
directly are untouched. Per request (a context variable), so two people's turns never mix.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

logger = logging.getLogger("ai-gym-coach.timing")


@dataclass
class Entry:
    name: str
    ms: int
    kind: str = "step"  # step | model
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    ok: bool = True
    first_ms: int = 0  # streamed: when its first words came
    attempts: int = 1  # streamed: copies started (2+ = a silent one was replaced)
    thinking_chars: int = 0  # a reasoning model's thinking before its answer


@dataclass
class Turn:
    kind: str = "chat"
    started: float = field(default_factory=time.perf_counter)
    entries: list[Entry] = field(default_factory=list)
    total_ms: int = 0

    def model_ms(self) -> int:
        return sum(e.ms for e in self.entries if e.kind == "model")


_TURN: ContextVar[Turn | None] = ContextVar("coach_turn_timing", default=None)
#: The steps open around the current code. A context variable, not a field of the turn,
#: so work running beside the reply (in a copy of the context) names its own steps.
_STEPS: ContextVar[tuple[str, ...]] = ContextVar("coach_turn_steps", default=())


def current() -> Turn | None:
    return _TURN.get()


@contextmanager
def turn(kind: str = "chat") -> Iterator[Turn]:
    """Time one coach turn; logs its breakdown when it ends (even on an error)."""
    t = Turn(kind=kind)
    token = _TURN.set(t)
    try:
        yield t
    finally:
        t.total_ms = _ms_since(t.started)
        _TURN.reset(token)
        if t.entries:
            logger.info(
                "coach turn timing: %dms (model %dms)", t.total_ms, t.model_ms(),
                extra={"turn_kind": t.kind, "total_ms": t.total_ms,
                       "model_ms": t.model_ms(), "steps": summary(t)},
            )


@contextmanager
def step(name: str) -> Iterator[None]:
    """Time one named step of the turn (a no-op outside a turn)."""
    t = _TURN.get()
    if t is None:
        yield
        return
    token = _STEPS.set((*_STEPS.get(), name))
    started = time.perf_counter()
    try:
        yield
    finally:
        _STEPS.reset(token)
        t.entries.append(Entry(name=name, ms=_ms_since(started)))


def model_call(feature: str, model: str, started: float, *, tokens_in: int = 0,
               tokens_out: int = 0, ok: bool = True, first_ms: int = 0,
               attempts: int = 1, thinking_chars: int = 0) -> None:
    """One model call, as the gateway saw it. Named after the step it ran in (when there
    is one) and its feature: "analysis/conversation_analysis", "tools/chat"."""
    t = _TURN.get()
    if t is None:
        return
    steps = _STEPS.get()
    where = steps[-1] if steps else ""
    t.entries.append(Entry(
        name=f"{where}/{feature}" if where else feature, ms=_ms_since(started),
        kind="model", model=model, tokens_in=tokens_in, tokens_out=tokens_out, ok=ok,
        first_ms=first_ms, attempts=attempts, thinking_chars=thinking_chars,
    ))


def summary(t: Turn) -> str:
    """"name=123ms" per entry in order; model calls add the model and tokens out."""
    parts = []
    for e in t.entries:
        if e.kind == "model":
            parts.append(f"llm:{e.name}={e.ms}ms[{_desc(e)} in={e.tokens_in}"
                         f"{'' if e.ok else ' failed'}]")
        else:
            parts.append(f"{e.name}={e.ms}ms")
    return " ".join(parts)


_TOKEN = re.compile(r"[^A-Za-z0-9_.-]+")


def server_timing(t: Turn) -> str:
    """The `Server-Timing` header: one metric per entry plus the total. Repeated names
    get a number (llm-tools-chat-2) so none is dropped by a reader keyed on names."""
    seen: dict[str, int] = {}
    metrics = []
    for e in t.entries:
        base = _TOKEN.sub("-", ("llm-" if e.kind == "model" else "") + e.name).strip("-")
        seen[base] = seen.get(base, 0) + 1
        name = base if seen[base] == 1 else f"{base}-{seen[base]}"
        desc = f';desc="{_desc(e)}"' if e.kind == "model" else ""
        metrics.append(f"{name};dur={e.ms}{desc}")
    total = t.total_ms or _ms_since(t.started)
    metrics.append(f"total;dur={total}")
    return ", ".join(metrics)


def _desc(e: Entry) -> str:
    out = f"{e.model} out={e.tokens_out}"
    if e.first_ms:
        out += f" first={e.first_ms}ms"
    if e.attempts > 1:
        out += f" tries={e.attempts}"
    if e.thinking_chars:
        out += f" thinking={e.thinking_chars}ch"
    return out


def _ms_since(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
