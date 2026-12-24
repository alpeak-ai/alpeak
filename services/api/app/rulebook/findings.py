"""The rule book's reviewed research findings as plain text for the coach's prompt.

The coach reads every finding (claims.json: title, certainty, statement) in its stable,
cached prompt, so its training-science answers come from the reviewed research rather
than from the model's own training. The monthly research scan updates claims.json; this
text follows it.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

CLAIMS = Path(__file__).with_name("claims.json")


@cache
def text() -> str:
    claims = json.loads(CLAIMS.read_text())["claims"]
    lines = [("Research findings (reviewed studies, with how certain each is). Coach from "
             "these, adapted to this athlete; keep the research behind the scenes unless "
             "they ask about it.")]
    lines += [f"- {c['title']} ({c['certainty']} certainty): {c['statement']}" for c in claims]
    return "\n".join(lines)


@cache
def titles() -> frozenset[str]:
    """What each finding is called, to say which one something rests on."""
    return frozenset(c["title"] for c in json.loads(CLAIMS.read_text())["claims"])
