"""Streamed model calls that never wait on a stalled request.

Measured on a preview: most Mistral calls start answering in
about a second, but now and then one sits silent for 20 to 50 seconds before the first
word. With a plain request we only learn that at the timeout, then try again, and the
athlete waits close to a minute.

Streaming shows the stall right away: no first chunk. So `race` starts the request, and
if no chunk has come after `hedge_after` seconds it starts a second copy; whichever
speaks first is used and the other is dropped. A request that fails before its first
chunk is replaced the same way. Once a copy is speaking we stay with it, and a gap of
`stall_after` seconds between chunks ends the call with a timeout.

Provider neutral: an attempt is a callable that opens the stream and yields `Chunk`s
(app/llm/gateway.py turns the provider's events into chunks). Each piece of text is
also handed to `on_text` as it arrives, for the reply shown while it is written.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

logger = logging.getLogger("ai-gym-coach.llm.streaming")


@dataclass
class ToolCallDelta:
    index: int
    id: str = ""
    name: str = ""
    arguments: str = ""


@dataclass
class Chunk:
    """One piece of a streamed reply, provider neutral."""

    text: str = ""
    tool_calls: list[ToolCallDelta] = field(default_factory=list)
    finish_reason: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cached_tokens_in: int = 0  # of tokens_in, read from the provider's prompt cache
    thinking: bool = False  # a reasoning model's thinking: not kept, but it is speaking

    def says_something(self) -> bool:
        """Content, not just the opening or closing event a stalled request may send."""
        return bool(self.text or self.tool_calls or self.thinking)


@dataclass
class Streamed:
    """The whole reply, put together from its chunks."""

    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)  # {"id", "name", "arguments"}
    finish_reason: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cached_tokens_in: int = 0
    first_chunk_ms: int = 0
    attempts: int = 1  # copies started (2+ = a stalled or failed one was replaced)
    #: Copies started and dropped before they spoke: the provider may bill their prompt.
    dropped: int = 0


class StreamTimeout(TimeoutError):
    """No copy said anything in time, or the one speaking went silent."""


Attempt = Callable[[], Iterator[Chunk]]

#: Where the text of the reply being written goes as it arrives (the whole text so far),
#: for the reply shown while it is written. None = nobody is watching.
_DRAFT: ContextVar[Callable[[str], None] | None] = ContextVar("llm_draft", default=None)


def current_draft() -> Callable[[str], None] | None:
    return _DRAFT.get()


@contextmanager
def drafting(sink: Callable[[str], None] | None) -> Iterator[None]:
    """Send the text of every streamed call made inside to `sink` (None: to nobody)."""
    token = _DRAFT.set(sink)
    try:
        yield
    finally:
        _DRAFT.reset(token)

_DONE = object()


class _Worker(threading.Thread):
    def __init__(self, n: int, attempt: Attempt, out: queue.Queue) -> None:
        super().__init__(daemon=True, name=f"llm-stream-{n}")
        self.n = n
        self.attempt = attempt
        self.out = out
        self.cancelled = threading.Event()
        self.stream: Iterator[Chunk] | None = None

    def run(self) -> None:
        try:
            self.stream = self.attempt()
            for chunk in self.stream:
                if self.cancelled.is_set():
                    break
                self.out.put((self.n, chunk))
            if not self.cancelled.is_set():
                self.out.put((self.n, _DONE))
        except BaseException as exc:  # noqa: BLE001 - handed to the caller's thread
            if not self.cancelled.is_set():
                self.out.put((self.n, exc))
        finally:
            close = getattr(self.stream, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    logger.debug("closing a dropped stream failed", exc_info=True)

    def cancel(self) -> None:
        self.cancelled.set()


def race(attempt: Attempt, *, hedge_after: float, stall_after: float,
         max_attempts: int = 3, on_text: Callable[[str], None] | None = None) -> Streamed:
    """Run `attempt`, starting another copy while none has spoken after `hedge_after`
    seconds (0 = never) or when one fails before speaking, up to `max_attempts` copies.
    The first copy to speak wins. Raises `StreamTimeout` when nothing spoke within
    `stall_after` of the last copy starting, or the winner went silent that long, and
    re-raises the last error when every copy failed."""
    out: queue.Queue = queue.Queue()
    workers: list[_Worker] = []
    started = time.perf_counter()

    def start() -> None:
        w = _Worker(len(workers), attempt, out)
        workers.append(w)
        w.start()

    start()
    last_start = time.perf_counter()
    winner: _Worker | None = None
    failed: set[int] = set()
    last_error: BaseException | None = None
    result = Streamed()
    calls: dict[int, ToolCallDelta] = {}
    text_parts: list[str] = []
    # Events from a copy that has not said anything yet (an opening event with no words):
    # kept, and used if that copy wins.
    held: dict[int, list[Chunk]] = {}
    try:
        # Before anyone speaks: wait for a first chunk, hedging on silence or failure.
        while winner is None:
            now = time.perf_counter()
            can_hedge = len(workers) < max_attempts
            hedge_at = last_start + hedge_after if hedge_after > 0 and can_hedge else None
            give_up_at = last_start + stall_after
            wait_until = min(t for t in (hedge_at, give_up_at) if t is not None)
            try:
                n, item = out.get(timeout=max(0.0, wait_until - now))
            except queue.Empty:
                if hedge_at is not None and time.perf_counter() >= hedge_at:
                    logger.warning("model call silent after %.1fs; starting another copy",
                                   time.perf_counter() - last_start)
                    start()
                    last_start = time.perf_counter()
                    continue
                raise StreamTimeout(
                    f"no reply within {stall_after:.0f}s of the last of {len(workers)} tries"
                ) from None
            if isinstance(item, BaseException) or item is _DONE:
                failed.add(n)
                if isinstance(item, BaseException):
                    last_error = item
                    logger.warning("model call try %d failed before replying: %s", n + 1,
                                   type(item).__name__)
                if len(failed) == len(workers):
                    if len(workers) < max_attempts and item is not _DONE:
                        start()
                        last_start = time.perf_counter()
                        continue
                    if item is _DONE:
                        winner = workers[n]  # an empty reply is still a reply
                        for c in held.get(n, []):
                            _take(c, result, calls, text_parts, on_text)
                        break
                    raise last_error if last_error else StreamTimeout("no reply")
                continue
            if not item.says_something():
                held.setdefault(n, []).append(item)
                continue
            winner = workers[n]
            result.first_chunk_ms = round((time.perf_counter() - started) * 1000)
            for c in [*held.get(n, []), item]:
                _take(c, result, calls, text_parts, on_text)
        assert winner is not None
        for w in workers:
            if w is not winner:
                w.cancel()
        result.attempts = len(workers)
        result.dropped = len(workers) - 1
        if winner.n in failed:
            return _finish(result, calls, text_parts)
        # The winner speaks: read it to the end, ending on a long silence.
        while True:
            try:
                n, item = out.get(timeout=stall_after)
            except queue.Empty:
                winner.cancel()
                raise StreamTimeout(f"the reply stopped for {stall_after:.0f}s") from None
            if n != winner.n:
                continue  # a dropped copy's last words
            if item is _DONE:
                break
            if isinstance(item, BaseException):
                raise item
            _take(item, result, calls, text_parts, on_text)
    finally:
        for w in workers:
            if w is not winner:
                w.cancel()
    return _finish(result, calls, text_parts)


def _take(chunk: Chunk, result: Streamed, calls: dict[int, ToolCallDelta],
          text_parts: list[str], on_text: Callable[[str], None] | None) -> None:
    if chunk.text:
        text_parts.append(chunk.text)
        if on_text is not None:
            try:
                on_text("".join(text_parts))
            except Exception:
                logger.warning("draft update failed", exc_info=True)
    for d in chunk.tool_calls:
        c = calls.setdefault(d.index, ToolCallDelta(index=d.index))
        c.id = c.id or d.id
        c.name = c.name or d.name
        c.arguments += d.arguments
    if chunk.finish_reason:
        result.finish_reason = chunk.finish_reason
    if chunk.tokens_in or chunk.tokens_out:
        result.tokens_in, result.tokens_out = chunk.tokens_in, chunk.tokens_out
        result.cached_tokens_in = chunk.cached_tokens_in


def _finish(result: Streamed, calls: dict[int, ToolCallDelta],
            text_parts: list[str]) -> Streamed:
    result.text = "".join(text_parts)
    result.tool_calls = [{"id": c.id, "name": c.name, "arguments": c.arguments}
                         for _, c in sorted(calls.items())]
    return result
