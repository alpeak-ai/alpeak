from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import Field

from .common import Base, new_id, utcnow


class ChatRole(str, Enum):
    user = "user"
    assistant = "assistant"
    system = "system"
    tool = "tool"


class ChatMessage(Base):
    """Episodic memory: the verbatim transcript. Messages past the retention window are
    deleted once the rolling summary covers them (DESIGN.md §8 retention)."""

    id: str = Field(default_factory=new_id)
    conversation_id: str
    role: ChatRole
    content: str
    created_at: datetime = Field(default_factory=utcnow)
    tokens_in: int | None = None
    tokens_out: int | None = None
    # Answers to tap under a message the coach posted on its own (a check-in): each
    # {"label": ..., "action": "send"} (and "card": true when it is about the message's card).
    # The client shows them while it is the last message.
    quick_replies: list[dict[str, Any]] | None = None
    # The change card of a coach reply (the saved plan change, AdaptPreviewOut as JSON),
    # so the card and its Undo are still under the reply after a reload. Never sent to
    # the model: the context is built from `content` only.
    card: dict[str, Any] | None = None


class ConversationSummary(Base):
    """Rolling summary of older turns produced by compaction."""

    conversation_id: str
    summary: str = ""
    covers_through_message_id: str | None = None
    updated_at: datetime = Field(default_factory=utcnow)
    # Retention: how many old messages were deleted from the transcript (their content
    # lives on in `summary` and in the athlete profile), and whether one of them was the
    # onboarding Garmin-history announcement (so it is never posted a second time).
    pruned_count: int = 0
    history_announced: bool = False
