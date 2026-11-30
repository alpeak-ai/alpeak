"""Task → model routing.

Cheap model for conversation/intake, mid model for plan-gen/adaptation, premium only
when explicitly asked to "think hard". Routing is per-provider so switching providers
(e.g. to spend Google credits) is a one-line config change.
"""

from __future__ import annotations

from enum import Enum

from app.models import Feature


class ModelTier(str, Enum):
    cheap = "cheap"
    mid = "mid"
    premium = "premium"


FEATURE_TIER: dict[Feature, ModelTier] = {
    Feature.chat: ModelTier.cheap,
    # Reading the athlete's words: LLM_READING_TIER decides (default cheap, see config).
    Feature.intake: ModelTier.mid,
    Feature.conversation_analysis: ModelTier.mid,
    Feature.synthesis: ModelTier.mid,
    Feature.profile_suggestion: ModelTier.mid,  # structured trait proposals from ingested data
    Feature.crystallization: ModelTier.cheap,
    Feature.summarization: ModelTier.cheap,  # rolling conversation summary (§8 compaction)
    Feature.plan_generation: ModelTier.mid,
    Feature.adaptation: ModelTier.mid,
    Feature.embedding: ModelTier.cheap,
    Feature.other: ModelTier.cheap,
}

TIER_MODEL: dict[str, dict[ModelTier, str]] = {
    "anthropic": {
        ModelTier.cheap: "claude-haiku-5-5",
        ModelTier.mid: "claude-sonnet-5-5",
        ModelTier.premium: "claude-opus-5-5",
    },
    "google": {
        ModelTier.cheap: "gemini-3.1-flash-lite",
        ModelTier.mid: "gemini-3.1-pro",
        ModelTier.premium: "gemini-3.1-pro",
    },
    # Mid is Large, not Medium (2026-11-27): Mistral deprecated Medium 3.5 on 2026-10-31
    # and suggests Large 4, which also lists lower ($0.70/$2.10 vs about $1.50/$7.50 per
    # 1M tokens). Large 4 is a hybrid reasoning model: the gateway turns reasoning off.
    "mistral": {
        ModelTier.cheap: "mistral-small-latest",
        ModelTier.mid: "mistral-large-latest",
        ModelTier.premium: "mistral-large-latest",
    },
}


#: The calls the reply waits on to read the athlete's words (LLM_READING_TIER).
READING_FEATURES = frozenset({Feature.intake, Feature.conversation_analysis})


def model_for(feature: Feature, provider: str, tier: ModelTier | None = None) -> str:
    if tier is None and (feature == Feature.chat or feature in READING_FEATURES):
        from app.config import get_settings

        s = get_settings()
        configured = s.llm_chat_tier if feature == Feature.chat else s.llm_reading_tier
        tier = ModelTier(configured) if configured else None
    tier = tier or FEATURE_TIER.get(feature, ModelTier.cheap)
    return TIER_MODEL[provider][tier]
