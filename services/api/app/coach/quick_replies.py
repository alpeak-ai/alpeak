"""Suggested quick replies for the Coach chat (DESIGN.md §8 chat spine).

The chips above the composer answer the coach's *last* message, so they must follow the
conversation: when the coach proposes a plan change, "Tired" / "Sore" make no sense, while
"Another day instead" does. The card's own Apply and Dismiss buttons are never repeated as
chips, and chips about a card go once it is applied or dismissed.

Two sources, no extra model call (cheap and fast):

* **Deterministic, from turn state** — a proposal card (by op type, and whether the
  validator let it through), the intake proposal awaiting a go-ahead, a freshly built
  plan. These carry client actions: `apply` presses the card's Apply button, `dismiss`
  its Dismiss; neither sends a chat message.
* **The model's own suggestions** — the chat turn's prompt asks it to end the reply with
  one `Quick replies: a | b | c` line (intake asks for a `quick_replies` JSON field). That
  line is parsed and stripped from the reply before it is stored or shown, so the
  transcript never contains it.

Nothing usable from either ⇒ an empty list, and the client falls back to its static
check-in chips (Feeling good, Sore, …).
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from app import i18n
from app.models.diff import DiffOpType

MAX_REPLIES = 4
MAX_LABEL_CHARS = 40

# The instruction appended to the chat tool loop's system prompt.
TRAILER_INSTRUCTION = (
    "End every reply with one last line `Quick replies: <a> | <b> | <c>`: the 2-3 short "
    "answers (at most 5 words each, in the athlete's own words) they are most likely to "
    "send next, given what you just said or asked. Example: after 'Thursday or Saturday?' "
    "write `Quick replies: Thursday | Saturday | Neither works`. Never suggest applying or "
    "confirming a change: a change is saved as you make it, and its card has Undo."
)

# On its own line, or tacked onto the end of the last sentence ("... to lock it in. Quick
# replies: Apply | No change"), which Mistral does now and then.
_TRAILER = re.compile(
    r"(?:^|(?<=[.!?])[ \t]+)[ \t>*_`]*quick[ \t]+replies[ \t*_`]*:[ \t]*(?P<items>.*)$",
    re.IGNORECASE | re.MULTILINE,
)
_STRIP_CHARS = " \t\"'`*_[]()<>-•"


class QuickReply(BaseModel):
    """One chip. `send` posts `label` as the user's message; `apply` / `dismiss` (no longer
    offered: the card has those buttons) act on the proposal card of the same reply, `sync` runs the app's Sync (pull and
    push with the connected apps), `open_today` opens Today (the first workout on top),
    `open_day` opens the sheet of `day` on Today (a workout the coach just logged), and
    `starter` puts `label` and a colon in the message box for the athlete to finish — no
    chat turn, no model call."""

    label: str
    action: Literal["send", "apply", "dismiss", "sync", "open_today", "open_day", "starter"] = "send"
    #: open_day: the day (YYYY-MM-DD); left out of every other chip.
    day: str | None = Field(default=None, exclude_if=lambda v: v is None)
    #: About the proposal card of the same reply: shown only while that card is open.
    card: bool = False


#: Chips that would repeat the card's own buttons (Apply / Dismiss): never offered.
_CARD_BUTTON = re.compile(r"\bapply|\bappliquer|^keep (?:the |my )?plan|^dismiss|^garder (?:le |mon )?(?:plan|programme|entraînement)")


def split_trailer(reply: str) -> tuple[str, list[str]]:
    """Strip every `Quick replies:` line from `reply`; return the cleaned reply and the
    labels from the last such line (cleaned, de-duplicated, capped)."""
    matches = list(_TRAILER.finditer(reply))
    if not matches:
        return reply, []
    cleaned = _TRAILER.sub("", reply)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, clean_labels(matches[-1].group("items").split("|"))


def clean_labels(raw: list[str], limit: int = 3) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        label = " ".join(str(item).split()).strip(_STRIP_CHARS).rstrip(".")
        key = label.lower()
        if not label or len(label) > MAX_LABEL_CHARS or key in seen:
            continue
        seen.add(key)
        out.append(label)
    return out[:limit]


def drop_reply(diff) -> QuickReply | None:
    """A proposal that runs past the athlete's workout length: the chip that asks for the
    exercise to drop instead (app/coach/session_length.py)."""
    over = getattr(diff, "over_time", None) or []
    drops = over[0].get("drop_options") or [] if over else []
    if not drops:
        return None
    label = i18n._("Drop {exercise}", exercise=drops[0]["exercise"])
    return QuickReply(label=label if len(label) <= MAX_LABEL_CHARS else i18n._("Drop an exercise"))


def logged_reply(day: date, today: date) -> QuickReply:
    """The way to the workout the coach just logged from the athlete's words or photo."""
    if day == today:
        label = i18n._("See today's workout")
    elif day == today - timedelta(days=1):
        label = i18n._("See yesterday's workout")
    else:
        label = i18n._("See {day}'s workout", day=i18n.day_name(day))
    return QuickReply(label=label, action="open_day", day=day.isoformat())


def _diff_replies(diff) -> list[QuickReply]:
    """Chips for an open proposal card. `diff` is an `AdaptPreviewOut` (duck-typed:
    `applicable` and `ops`, a list of op dicts). The card has its own Apply and Dismiss
    buttons, so no chip repeats them ("there's both a button on the
    message itself for apply, and a quick reply apply"). Every chip is about this card
    (`card`): the app hides them once the card is applied or dismissed."""
    if not diff.applicable:
        return []
    drop = drop_reply(diff)
    if drop is not None:
        return [drop.model_copy(update={"card": True})]
    ops = {str(op.get("op", "")) for op in diff.ops if isinstance(op, dict)}
    if ops & {DiffOpType.add_session.value, DiffOpType.move_session.value}:
        label = i18n._("Another day instead")
    elif DiffOpType.swap_exercise.value in ops:
        label = i18n._("Show other options")
    else:
        label = i18n._("Why this change?")
    return [QuickReply(label=label, card=True)]


def build(
    *,
    model_labels: list[str] | None = None,
    plan_diff=None,
    awaiting_build: bool = False,
    created_plan: bool = False,
    can_sync: bool = False,
    logged: QuickReply | None = None,
) -> list[QuickReply]:
    """The chips for one reply: deterministic state chips first, then the model's own
    suggestions, de-duplicated and capped at MAX_REPLIES."""
    base: list[QuickReply] = []
    if plan_diff is not None and plan_diff.ops:
        base = _diff_replies(plan_diff)
    elif created_plan:
        # Sync only when the plan waits for it (an app that receives workouts, switched to
        # manual); with "Sync automatically" on it is already on its way.
        # Then the ways to make it theirs (the message ends by inviting it): more variety
        # is one tap; what they like they say in their own words, so it starts a sentence.
        base = [QuickReply(label=i18n._("See my first workout"), action="open_today")] + (
            [QuickReply(label=i18n._("Sync"), action="sync")] if can_sync else []) + [
            QuickReply(label=i18n._("More variety")),
            QuickReply(label=i18n._("Exercises I like"), action="starter"),
        ]
    elif logged is not None:
        base = [logged]
    elif awaiting_build:
        # The recap card carries "Build my plan"; typed "build it" still builds
        # (orchestrator._CONFIRM).
        base = []

    seen = {r.label.lower() for r in base}
    on_card = plan_diff is not None and bool(plan_diff.ops) and bool(plan_diff.applicable)
    extra: list[QuickReply] = []
    for label in clean_labels(model_labels or [], limit=MAX_REPLIES * 2):
        key = label.lower()
        # The card's buttons cover applying and keeping the plan, and the coach can't apply
        # for the athlete, so neither is ever offered as a chip.
        if key in seen or _CARD_BUTTON.search(key):
            continue
        seen.add(key)
        # On a card turn the model's suggestions answer the card too: they go when it does.
        extra.append(QuickReply(label=label, card=on_card))
    if on_card and extra:
        # The model's context-specific labels replace the generic chip; a drop chip stays.
        drop = drop_reply(plan_diff)
        keep = base if drop is not None else []
        return [*keep, *[r for r in extra if drop is None or r.label != drop.label]][:MAX_REPLIES]
    return [*base, *extra][:MAX_REPLIES]
