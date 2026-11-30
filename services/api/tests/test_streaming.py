"""Streamed model calls that never wait on a stalled request (app/llm/streaming.py).

Pure unit tests of the race: each attempt is a plain generator of chunks with real
sleeps, standing for one request (no provider, nothing impersonated).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator

import pytest

from app.llm import streaming
from app.llm.streaming import Chunk, StreamTimeout, ToolCallDelta


def _attempts(*plans):
    """One plan per started copy, in order: a list of (delay seconds, chunk | Exception)."""
    lock = threading.Lock()
    started: list[int] = []

    def attempt() -> Iterator[Chunk]:
        with lock:
            n = len(started)
            started.append(n)
        for delay, item in plans[min(n, len(plans) - 1)]:
            time.sleep(delay)
            if isinstance(item, BaseException):
                raise item
            yield item

    return attempt, started


def test_a_quick_reply_uses_one_copy_and_streams_its_text():
    attempt, started = _attempts([(0.01, Chunk(text="Got ")), (0.01, Chunk(text="it.")),
                                  (0, Chunk(finish_reason="stop", tokens_in=50,
                                            tokens_out=3))])
    seen: list[str] = []
    out = streaming.race(attempt, hedge_after=1.0, stall_after=5, on_text=seen.append)
    assert out.text == "Got it." and seen == ["Got ", "Got it."]
    assert (out.attempts, out.dropped, out.tokens_in, out.tokens_out) == (1, 0, 50, 3)
    assert out.finish_reason == "stop" and len(started) == 1


def test_a_silent_copy_gets_a_second_one_and_the_first_to_speak_wins():
    stalled = [(3.0, Chunk(text="late"))]
    quick = [(0.02, Chunk(text="fast")), (0, Chunk(finish_reason="stop"))]
    attempt, _ = _attempts(stalled, quick)
    t0 = time.perf_counter()
    out = streaming.race(attempt, hedge_after=0.2, stall_after=5)
    took = time.perf_counter() - t0
    assert out.text == "fast" and out.attempts == 2 and out.dropped == 1
    assert took < 1.0  # not the stalled copy's 3 s
    assert 200 <= out.first_chunk_ms < 1000


def test_an_opening_event_with_no_words_is_not_speaking():
    """A stalled request may open its stream and then say nothing."""
    opens_then_stalls = [(0.01, Chunk()), (3.0, Chunk(text="late"))]
    quick = [(0.02, Chunk(text="ok"))]
    attempt, _ = _attempts(opens_then_stalls, quick)
    out = streaming.race(attempt, hedge_after=0.2, stall_after=5)
    assert out.text == "ok" and out.attempts == 2


def test_thinking_counts_as_speaking():
    attempt, started = _attempts([(0.3, Chunk(thinking=True)), (0.3, Chunk(text="Yes"))])
    out = streaming.race(attempt, hedge_after=0.4, stall_after=5)
    assert out.text == "Yes" and len(started) == 1


def test_a_copy_that_fails_before_speaking_is_replaced():
    attempt, started = _attempts([(0.01, ConnectionError("dropped"))],
                                 [(0.01, Chunk(text="here"))])
    out = streaming.race(attempt, hedge_after=0, stall_after=5)
    assert out.text == "here" and len(started) == 2


def test_every_copy_failing_raises_the_error():
    attempt, started = _attempts([(0.01, ConnectionError("dropped"))])
    with pytest.raises(ConnectionError):
        streaming.race(attempt, hedge_after=0, stall_after=5, max_attempts=2)
    assert len(started) == 2


def test_nothing_said_at_all_times_out_after_the_last_copy():
    attempt, started = _attempts([(2.0, Chunk(text="too late"))])
    t0 = time.perf_counter()
    with pytest.raises(StreamTimeout):
        streaming.race(attempt, hedge_after=0.1, stall_after=0.3, max_attempts=2)
    assert len(started) == 2 and time.perf_counter() - t0 < 1.5


def test_a_reply_that_goes_silent_midway_times_out():
    attempt, _ = _attempts([(0.01, Chunk(text="Start")), (2.0, Chunk(text=" end"))])
    with pytest.raises(StreamTimeout):
        streaming.race(attempt, hedge_after=0.1, stall_after=0.3)


def test_tool_calls_are_put_together_from_their_pieces():
    attempt, _ = _attempts([
        (0, Chunk(tool_calls=[ToolCallDelta(index=0, id="a1", name="get_plan",
                                            arguments='{"we')])),
        (0, Chunk(tool_calls=[ToolCallDelta(index=0, arguments='ek": 1}'),
                              ToolCallDelta(index=1, id="b2", name="explain",
                                            arguments="{}")])),
        (0, Chunk(finish_reason="tool_calls")),
    ])
    out = streaming.race(attempt, hedge_after=1, stall_after=5)
    assert out.tool_calls == [{"id": "a1", "name": "get_plan", "arguments": '{"week": 1}'},
                              {"id": "b2", "name": "explain", "arguments": "{}"}]
    assert out.text == ""


def test_the_draft_goes_where_drafting_says():
    seen: list[str] = []
    assert streaming.current_draft() is None
    with streaming.drafting(seen.append):
        sink = streaming.current_draft()
        attempt, _ = _attempts([(0, Chunk(text="Hi"))])
        streaming.race(attempt, hedge_after=1, stall_after=5, on_text=sink)
    assert seen == ["Hi"] and streaming.current_draft() is None
