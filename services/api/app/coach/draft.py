"""The coach's reply as it is being written, for the chat screen to show while it waits.

The model's words arrive piece by piece (app/llm/streaming.py). Each time, `visible`
turns the text so far into what the athlete may see now, or None:

- the chip line ("Quick replies: …") and source tags are left out, also while half
  written (the final reply numbers its sources);
- anything the final reply would screen is never shown early: once the text so far trips
  the safety keywords, or touches food, medicine or carrying on through pain (which gets
  the model's second look, app/coach/output_guard.py), the draft stops for the rest of
  the turn and the athlete sees only the checked reply.

`json_reply` reads the `reply` field out of a structured answer still being written (the
setup call writes JSON), so that reply can show early too.

The final reply always replaces the draft when it lands; a draft is never stored.
"""

from __future__ import annotations

import re

from app.coach import output_guard, quick_replies

_SOURCE_GROUP = re.compile(r"[ \t]*\[[^\[\]]*source\s*:[^\[\]]*\]", re.IGNORECASE)
_MODEL_MARKER = re.compile(r"[ \t]*\[\d+\]")
#: Shorter than this, a draft isn't worth showing (a word or two flickers).
MIN_CHARS = 12


class Hidden(Exception):
    """The text so far must wait for the full safety check."""


def visible(text: str) -> str | None:
    """What of `text` (the reply so far) the athlete may see now; None when nothing yet.
    Raises `Hidden` when the reply must wait for its safety check."""
    t, _ = quick_replies.split_trailer(text)
    t = _without_partial_trailer(t)
    last = t.rfind("[")
    if last != -1 and "]" not in t[last:]:
        t = t[:last]  # a tag or marker still being written
    t = _MODEL_MARKER.sub("", _SOURCE_GROUP.sub("", t)).strip()
    if output_guard.sensitive(t) or output_guard.screen(t)[1] is not None:
        raise Hidden
    return t if len(t) >= MIN_CHARS else None


def _without_partial_trailer(t: str) -> str:
    """Drop a chip line still being written at the end ("Quick rep", "Quick replies: A |"):
    the last line, or the last sentence's tail, that is the start of "Quick replies"."""
    cut = max(t.rfind("\n"), *(t.rfind(p) for p in (". ", "! ", "? ")))
    tail = t[cut + 1:].strip(" \t>*_`").lower()
    if tail and ("quick replies".startswith(tail) or tail.startswith("quick replies")):
        return t[:cut + 1]
    return t


_REPLY_KEY = re.compile(r'"reply"\s*:\s*"')
_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r",
            "t": "\t"}


def json_reply(partial: str) -> str:
    """The `reply` string of a JSON object still being written, as far as it goes ("" when
    it hasn't started). Stops before an escape that isn't finished."""
    m = _REPLY_KEY.search(partial)
    if m is None:
        return ""
    out: list[str] = []
    i = m.end()
    while i < len(partial):
        c = partial[i]
        if c == '"':
            break
        if c == "\\":
            if i + 1 >= len(partial):
                break
            e = partial[i + 1]
            if e == "u":
                code = partial[i + 2:i + 6]
                if len(code) < 4:
                    break
                try:
                    out.append(chr(int(code, 16)))
                except ValueError:
                    break
                i += 6
                continue
            out.append(_ESCAPES.get(e, e))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)
