"""The reason line on a change card, as the athlete reads it (Thib's product rule: copy
speaks to the person and never shows how the app works inside).

The model writes the card's reason for itself as much as for the athlete, so it slips
into "to match the athlete's preference" or "Replace the unavailable 'Dumbbell Romanian
Deadlift'" (an exercise the app couldn't place, which the athlete never asked about).
The tool description asks for "you" and plain words; this is the code check after it:

* "the athlete" / "the user" become "you" ("the athlete's" → "your", "the athlete
  prefers" → "you prefer");
* a sentence about the app's own workings (the catalog, ids, tools, something
  "unavailable" or "not found") is dropped;
* quotes around exercise names go.

What's left can be empty: the card's rows say what changes on their own.
"""

from __future__ import annotations

import re

_WHO = r"(?:the\s+(?:athlete|user|client|lifter)|this\s+(?:athlete|user))"
# "the athlete prefers" → "you prefer": the verbs a reason line uses about a person.
_VERBS = {
    "has": "have", "is": "are", "was": "were", "does": "do", "doesn't": "don't",
    "isn't": "aren't", "wasn't": "weren't", "hasn't": "haven't",
}
_S_VERB = re.compile(
    _WHO + r"\s+(prefers|wants|likes|needs|trains|uses|owns|enjoys|dislikes|hates|"
    r"finds|feels|lacks|avoids|tolerates|reports|mentions|says|asks|gets)\b",
    re.IGNORECASE,
)
_IRREGULAR = re.compile(_WHO + r"\s+(" + "|".join(map(re.escape, _VERBS)) + r")\b",
                        re.IGNORECASE)
_POSSESSIVE = re.compile(_WHO + r"['’]s\b", re.IGNORECASE)
_SUBJECT = re.compile(_WHO + r"\b", re.IGNORECASE)
# Words that only make sense inside the app.
_INTERNAL = re.compile(
    r"\b(?:unavailable|not\s+available|not\s+found|catalog(?:ue)?|database|"
    r"prescription|session_id|prescription_id|ids?\b|tool|validator|"
    r"trait|profile\s+key|rung|not\s+in\s+the\s+(?:list|library))",
    re.IGNORECASE,
)
# Quotes, not apostrophes: "you're" and "it's" keep theirs.
_QUOTED = re.compile(r"(?<![\w])['‘\"“]([^'’\"”]{2,60})['’\"”](?![\w])")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def _to_you(s: str) -> str:
    s = _POSSESSIVE.sub("your", s)
    s = _IRREGULAR.sub(lambda m: "you " + _VERBS[m.group(1).lower()], s)
    s = _S_VERB.sub(lambda m: "you " + m.group(1)[:-1], s)
    s = _SUBJECT.sub("you", s)
    # "You" at the start of a sentence.
    return re.sub(r"(^|[.!?]\s+)(you|your)\b", lambda m: m.group(1) + m.group(2).capitalize(), s)


def reason(text: str) -> str:
    """The card's reason line in the athlete's terms ("" when nothing is left)."""
    text = " ".join((text or "").split())
    if not text:
        return ""
    kept = [s for s in _SENTENCE.split(text) if s and not _INTERNAL.search(s)]
    out = _QUOTED.sub(r"\1", _to_you(" ".join(kept))).strip()
    return out[:1].upper() + out[1:] if out else ""
