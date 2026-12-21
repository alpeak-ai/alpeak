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
    Feature.intake: ModelTier.mid,  # intake comprehension needs a mid-tier model
    # The reading of each chat message runs on the chat model: with DeepSeek V4.1 Flash it
    # read as well as Large at a tenth of the price (live evals 2026-12-03). On Mistral
    # Small it missed what athletes said, so the chat model must be DeepSeek-class.
    Feature.conversation_analysis: ModelTier.cheap,
    Feature.synthesis: ModelTier.mid,
    # Structured trait proposals from synced data: on Large it was 45% of eval spend, and
    # the reading of messages (the same kind of task) does as well on DeepSeek (2026-12-03).
    Feature.profile_suggestion: ModelTier.cheap,
    Feature.crystallization: ModelTier.cheap,
    Feature.summarization: ModelTier.cheap,  # rolling conversation summary (§8 compaction)
    Feature.plan_generation: ModelTier.mid,
    Feature.adaptation: ModelTier.mid,
    # The week writer reads every note about their days and places the workouts: Large.
    Feature.week_writing: ModelTier.mid,
    # A photo sent in chat (app/coach/photo_log.py): the chat model (DeepSeek) doesn't
    # see pictures, Large does.
    Feature.photo_reading: ModelTier.mid,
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
    # Cheap is DeepSeek V4.1 Flash as Mistral serves it on its own EU API (2026-12-03):
    # 28/30 everyday asks against Small's 20/30 at a lower price per message, every live
    # test green. Mistral runs it on its own servers (requests processed by Mistral).
    "mistral": {
        ModelTier.cheap: "deepseek-v4-1-flash-1017",
        ModelTier.mid: "mistral-large-latest",
        ModelTier.premium: "mistral-large-latest",
    },
}


#: The provider whose models come from settings (OPENAI_COMPATIBLE_MODELS), not this file.
OPENAI_COMPATIBLE = "openai_compatible"


def parse_tier_models(spec: str) -> dict[ModelTier, str]:
    """OPENAI_COMPATIBLE_MODELS: one model for every tier ("my-model"), or per tier
    ("cheap=a,mid=b,premium=c"; a tier left out takes the next cheaper one's model)."""
    spec = spec.strip()
    if not spec:
        return {}
    if "=" not in spec:
        return dict.fromkeys(ModelTier, spec)
    named: dict[ModelTier, str] = {}
    for part in spec.split(","):
        key, _, model = part.partition("=")
        if key.strip() and model.strip():
            try:
                named[ModelTier(key.strip().lower())] = model.strip()
            except ValueError as exc:
                raise ValueError(
                    f"OPENAI_COMPATIBLE_MODELS: unknown tier {key.strip()!r} "
                    "(use cheap, mid, premium)") from exc
    if ModelTier.cheap not in named:
        raise ValueError("OPENAI_COMPATIBLE_MODELS: name a model for cheap")
    named.setdefault(ModelTier.mid, named[ModelTier.cheap])
    named.setdefault(ModelTier.premium, named[ModelTier.mid])
    return named


def tier_models(provider: str) -> dict[ModelTier, str]:
    """The model behind each tier for `provider`."""
    if provider == OPENAI_COMPATIBLE:
        from app.config import get_settings

        return parse_tier_models(get_settings().openai_compatible_models)
    return TIER_MODEL[provider]


def model_for(feature: Feature, provider: str, tier: ModelTier | None = None) -> str:
    if tier is None and feature == Feature.chat:
        from app.config import get_settings

        configured = get_settings().llm_chat_tier
        tier = ModelTier(configured) if configured else None
    tier = tier or FEATURE_TIER.get(feature, ModelTier.cheap)
    return tier_models(provider)[tier]


#: How an admin reads a model id (Admin > Coach model). Unknown ids show as they are.
MODEL_NAMES: dict[str, str] = {
    "deepseek-v4-1-flash-1017": "DeepSeek V4.1 Flash",
    "mistral-large-latest": "Mistral Large",
    "mistral-small-latest": "Mistral Small",
    "mistral-medium-latest": "Mistral Medium",
    "claude-haiku-5-5": "Claude Haiku 5.5",
    "claude-sonnet-5-5": "Claude Sonnet 5.5",
    "claude-opus-5-5": "Claude Opus 5.5",
    "gemini-3.1-flash-lite": "Gemini 3.1 Flash Lite",
    "gemini-3.1-pro": "Gemini 3.1 Pro",
}


def model_name(model: str) -> str:
    return MODEL_NAMES.get(model, model)


#: What the coach does, and the feature whose routing decides its model.
_JOBS: tuple[tuple[str, Feature], ...] = (
    ("Chat", Feature.chat),
    ("Message reading", Feature.conversation_analysis),
    ("Setup and plans", Feature.plan_generation),
)


def current_models(provider: str) -> list[dict[str, str]]:
    """Which model does what on this server right now (settings included, e.g.
    LLM_CHAT_TIER), for the admin. Jobs on the same model share one row."""
    rows: list[dict[str, str]] = []
    for job, feature in _JOBS:
        try:
            model = model_for(feature, provider)
        except (KeyError, ValueError):
            model = ""
        if rows and rows[-1]["model"] == model:
            rows[-1]["job"] += " and " + job.lower()
            continue
        rows.append({"job": job, "model": model, "name": model_name(model) if model else "—"})
    # No models for this provider (e.g. a keyless server): nothing to say.
    return [] if all(not r["model"] for r in rows) else rows
