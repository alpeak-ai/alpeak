"""Suggested quick replies for the Coach chat (DESIGN.md §8 chat spine).

The chips above the composer answer the coach's *last* message, so they must follow the
conversation: when the coach proposes a plan change, "Tired" / "Sore" make no sense, while
"Apply it" / "Pick another day" / "Keep the plan" do.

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
from typing import Literal

from pydantic import BaseModel

from app import i18n
from app.models.diff import DiffOpType

MAX_REPLIES = 4
MAX_LABEL_CHARS = 40

# The instruction appended to the chat tool loop's system prompt.
TRAILER_INSTRUCTION = (
    "End every reply with one last line `Quick replies: <a> | <b> | <c>`: the 2-3 short "
    "answers (at most 5 words each, in the athlete's own words) they are most likely to "
    "send next, given what you just said or asked. Example: after 'Thursday or Saturday?' "
    "write `Quick replies: Thursday | Saturday | Neither works`. Never suggest applying a "
    "proposal; the card has its own Apply button."
)

# On its own line, or tacked onto the end of the last sentence ("... to lock it in. Quick
# replies: Apply | No change"), which Mistral does now and then.
_TRAILER = re.compile(
    r"(?:^|(?<=[.!?])[ \t]+)[ \t>*_`]*quick[ \t]+replies[ \t*_`]*:[ \t]*(?P<items>.*)$",
    re.IGNORECASE | re.MULTILINE,
)
_STRIP_CHARS = " \t\"'`*_[]()<>-•"


class QuickReply(BaseModel):
    """One chip. `send` posts `label` as the user's message; `apply` / `dismiss` act on
    the proposal card of the same reply instead, `sync` runs the app's Sync (pull and
    push with the connected apps), and `open_today` opens Today (the first workout on top)
    — no chat turn, no model call."""

    label: str
    action: Literal["send", "apply", "dismiss", "sync", "open_today"] = "send"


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


def _diff_replies(diff) -> list[QuickReply]:
    """Chips for a proposal card. `diff` is an `AdaptPreviewOut` (duck-typed: `applicable`
    and `ops`, a list of op dicts)."""
    if not diff.applicable:
        return [QuickReply(label=i18n._("Why not?")), QuickReply(label=i18n._("Try something else"))]
    ops = {str(op.get("op", "")) for op in diff.ops if isinstance(op, dict)}
    if ops & {DiffOpType.add_session.value, DiffOpType.move_session.value}:
        middle = i18n._("Pick another day")
    elif DiffOpType.swap_exercise.value in ops:
        middle = i18n._("Show other options")
    else:
        middle = i18n._("Why this change?")
    drop = drop_reply(diff)
    if drop is not None:
        return [QuickReply(label=i18n._("Apply it"), action="apply"), drop,
                QuickReply(label=i18n._("Keep the plan"), action="dismiss")]
    return [
        QuickReply(label=i18n._("Apply it"), action="apply"),
        QuickReply(label=middle),
        QuickReply(label=i18n._("Keep the plan"), action="dismiss"),
    ]


def build(
    *,
    model_labels: list[str] | None = None,
    plan_diff=None,
    awaiting_build: bool = False,
    created_plan: bool = False,
    can_sync: bool = False,
) -> list[QuickReply]:
    """The chips for one reply: deterministic state chips first, then the model's own
    suggestions, de-duplicated and capped at MAX_REPLIES."""
    base: list[QuickReply] = []
    if plan_diff is not None and plan_diff.ops:
        base = _diff_replies(plan_diff)
    elif created_plan:
        # Sync only when an app is connected to sync with; nothing else names a provider.
        base = [QuickReply(label=i18n._("See my first workout"), action="open_today")] + (
            [QuickReply(label=i18n._("Sync"), action="sync")] if can_sync else []) + [
            QuickReply(label=i18n._("Explain the plan")),
        ]
    elif awaiting_build:
        # The recap card carries "Build my plan"; typed "build it" still builds
        # (orchestrator._CONFIRM).
        base = []

    seen = {r.label.lower() for r in base}
    has_card_actions = any(r.action != "send" for r in base)
    extra: list[QuickReply] = []
    for label in clean_labels(model_labels or [], limit=MAX_REPLIES * 2):
        key = label.lower()
        # The card's buttons already cover applying/keeping, and the coach can't apply
        # for the athlete, so a typed "apply it" is never offered.
        if key in seen or "apply" in key or (has_card_actions and key.startswith("keep")):
            continue
        seen.add(key)
        extra.append(QuickReply(label=label))
    if has_card_actions and extra:
        # Card actions bracket the model's context-specific labels, which replace the
        # generic middle chip: Apply it | <model labels> | Keep the plan.
        apply, keep = base[0], base[-1]
        drop = drop_reply(plan_diff)
        if drop is not None:
            extra = [r for r in extra if r.label.lower() != drop.label.lower()]
            return [apply, drop, *extra[: MAX_REPLIES - 3], keep]
        return [apply, *extra[: MAX_REPLIES - 2], keep]
    return [*base, *extra][:MAX_REPLIES]
