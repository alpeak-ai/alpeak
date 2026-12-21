from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import Field

from .common import SINGLE_USER_ID, Base, new_id, utcnow


class Feature(str, Enum):
    """What an LLM call was for — the dimension the cost dashboard groups by."""

    chat = "chat"
    intake = "intake"
    conversation_analysis = "conversation_analysis"
    synthesis = "synthesis"
    profile_suggestion = "profile_suggestion"
    plan_generation = "plan_generation"
    adaptation = "adaptation"
    week_writing = "week_writing"
    photo_reading = "photo_reading"
    crystallization = "crystallization"
    summarization = "summarization"
    embedding = "embedding"
    other = "other"


class UsageEvent(Base):
    """One metered LLM call. Logged by the gateway for the in-app cost dashboard."""

    id: str = Field(default_factory=new_id)
    user_id: str = SINGLE_USER_ID
    created_at: datetime = Field(default_factory=utcnow)
    feature: Feature = Feature.other
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cached_tokens_in: int = 0
    cost_usd: float = 0.0
    request_id: str | None = None
