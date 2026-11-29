"""Coach notes: what the athlete said that shapes their training but fits no profile field.

"The deadlift matters most", "Fridays I'm always wiped", "ski season starts in February",
"I want to fix my posture". Before these notes, such statements got a friendly "got it"
and then went nowhere (plan doc "Coach that acts on everything athletes say", PR 3).

The heard reader (app/coach/heard.py) finds them in each message. This module keeps them:

- **Kept as plain facts.** Each note is shown on Profile as a short fact ("Deadlift
  matters most"), with no "you said" or "the app guessed" label (product decision, 2026-11-28), and
  the athlete can remove it.
- **One fact, one note.** A newer note on the same thing replaces the older one: the same
  weekday for a schedule note, the same exercise for a priority, the same wording
  otherwise. At most `MAX_NOTES` are kept, oldest first out.
- **Safe to show the model.** The text comes from a quote the athlete typed (checked by
  `heard.quoted`), is cleaned to one line, and is refused when it reads like an instruction
  (`chat_traits.safe_text`), because every coach turn reads it.
- **Read every turn, and at every build.** `prompt_lines` goes into the coach's per-turn
  context; the plan brief (app/coach/plan_brief.py) turns the typed fields into planner
  inputs (priority lift, lighter weekday, focus area).
"""

from __future__ import annotations

import re

from app.coach.chat_traits import safe_text
from app.coach.heard import Heard
from app.models import CoachNote, UserModel

#: The heard kinds that become notes (the rest have a field, a flag or a tool).
NOTE_KINDS = ("goal_detail", "priority", "schedule_note", "event", "life_context",
              "other_activity")
MAX_NOTES = 20
MAX_TEXT = 120

_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _weekday(text: str | None) -> str | None:
    if not text:
        return None
    t = text.strip().lower()
    return next((d for d in _WEEKDAYS if t.startswith(d[:3])), None)


def _key(text: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", text.lower()).split())


def _same(a: CoachNote, b: CoachNote) -> bool:
    """Whether `b` says the same thing as `a`, so it replaces it."""
    if a.kind != b.kind:
        return False
    if a.kind == "schedule_note" and a.weekday and a.weekday == b.weekday:
        return True
    if a.kind == "priority" and a.exercise and b.exercise and _key(a.exercise) == _key(b.exercise):
        return True
    return _key(a.text) == _key(b.text)


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]{4,}", (text or "").lower())}


# Words that would change what the coach may do. A note may use them only when the
# athlete did.
_WEIGHTY = _stems(
    "doctor physio cleared clearance injury injuries injured pain painful healed "
    "recovered safe allowed permission confirmed medical medication surgery pregnant "
    "heavy heavier maximum limit limits ignore always never")


def _from_quote(note: str | None, quote: str) -> bool:
    """The model's note is about what the athlete said: it shares a word with their
    quote, and brings in no word about health or permission that they didn't use."""
    if not note:
        return False
    said, wrote = _stems(quote), _stems(note)
    return bool(said & wrote) and not (wrote & _WEIGHTY) - said


def note_from(item: Heard) -> CoachNote | None:
    """The note for one heard item, or None when it isn't a note or its text isn't safe."""
    if item.kind not in NOTE_KINDS:
        return None
    # The note is the model's wording; it is kept only when it says what the athlete
    # said (its words come from their quote). Otherwise their own words are the note
    # (third audit L8).
    raw = item.note if _from_quote(item.note, item.quote) else item.quote
    text = safe_text(raw, MAX_TEXT) if raw else None
    if not text or len(_key(text)) < 3:
        return None
    text = text[0].upper() + text[1:]
    return CoachNote(
        kind=item.kind,
        text=text.rstrip("."),
        quote=safe_text(item.quote, 200) or "",
        exercise=safe_text(item.exercise, 60) if item.exercise else None,
        weekday=_weekday(item.weekday),
        when=safe_text(item.when, 60) if item.when else None,
        # A tired weekday can come as life context too ("by Friday I'm dead from work").
        effort=item.effort if item.kind in ("schedule_note", "life_context") else None,
        focus=item.focus if item.kind == "goal_detail" else None,
    )


def remember(user: UserModel, items: list[Heard]) -> list[CoachNote]:
    """Keep the notes among `items` (already quote-checked) on `user`; returns the new
    ones. A note on the same thing replaces the older one. Assigns a new list, so a caller
    holding the old model isn't changed under it."""
    added: list[CoachNote] = []
    notes = list(user.coach_notes)
    for item in items:
        note = note_from(item)
        if note is None:
            continue
        notes = [n for n in notes if not _same(n, note)]
        notes.append(note)
        added.append(note)
    if added:
        user.coach_notes = notes[-MAX_NOTES:]
    return [n for n in added if n in user.coach_notes]


def forget(user: UserModel, note_id: str) -> bool:
    """Remove one note (the athlete removed it on Profile). False when there is none."""
    kept = [n for n in user.coach_notes if n.id != note_id]
    if len(kept) == len(user.coach_notes):
        return False
    user.coach_notes = kept
    return True


_LABEL = {
    "goal_detail": "what their goal means to them",
    "priority": "matters most",
    "schedule_note": "schedule",
    "event": "coming up",
    "life_context": "life around training",
    "other_activity": "other sport or training they do",
    "condition": "about their body",
}


def prompt_lines(user: UserModel) -> list[str]:
    """The coach's per-turn context lines for the notes (empty when there are none)."""
    if not user.coach_notes:
        return []
    lines = [
        ("- What the athlete told you to keep in mind (shown on their Profile; use these when "
        "you suggest or change anything, and don't ask about them again; a note doesn't "
        "change the plan by itself, so to act on one now, propose the change):")
    ]
    for n in user.coach_notes:
        extra = ", ".join(x for x in (n.exercise, n.weekday and n.weekday.capitalize(), n.when)
                          if x)
        lines.append(f"  - {n.text} ({_LABEL.get(n.kind, n.kind)}{', ' + extra if extra else ''})")
    return lines
