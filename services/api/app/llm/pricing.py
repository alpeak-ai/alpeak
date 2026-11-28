"""Model pricing (USD per 1M tokens) and cost computation.

Verified 2026-10 (see DESIGN.md §11 / §18). Keep this table as the single source of
truth for the in-app cost dashboard. `cached_input` is the price for prompt-cache reads.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelPricing:
    input: float  # $ / 1M input tokens
    output: float  # $ / 1M output tokens
    cached_input: float  # $ / 1M cached-input tokens (prompt cache read)


# Values are LIST prices; promotional discounts (e.g. Gemini Flash -50% to 2026-12-31)
# are intentionally not baked in so the dashboard never under-reports.
PRICING: dict[str, ModelPricing] = {
    # Anthropic
    "claude-opus-5-5": ModelPricing(4.0, 20.0, 0.40),
    "claude-sonnet-5-5": ModelPricing(2.0, 10.0, 0.10),
    "claude-haiku-5-5": ModelPricing(0.10, 0.50, 0.01),
    # Google
    "gemini-3.1-pro": ModelPricing(2.0, 12.0, 0.20),
    "gemini-3.8-flash": ModelPricing(0.75, 3.75, 0.075),
    "gemini-3.1-flash-lite": ModelPricing(0.25, 1.50, 0.025),
    # Mistral AI
    # Re-checked 2026-11-27 (docs.mistral.ai/inference/pricing; Medium 3.5 from price
    # trackers, it is no longer on Mistral's table). Small 4 lists no cached price.
    "mistral-large-latest": ModelPricing(0.70, 2.10, 0.07),
    "mistral-medium-latest": ModelPricing(1.50, 7.50, 0.15),
    "mistral-small-latest": ModelPricing(0.15, 0.60, 0.15),
}


class UnpricedModelError(KeyError):
    """A model with no row in PRICING. Metering it as free would let every call through
    the allowance and the members ceiling (security review 2026-11-27), so it's an error:
    add the model's price to PRICING."""


def price_of(model: str) -> ModelPricing:
    p = PRICING.get(model)
    if p is None:
        raise UnpricedModelError(f"no price for model {model!r}: add it to app/llm/pricing.py")
    return p


def cost_usd(model: str, tokens_in: int, tokens_out: int, cached_tokens_in: int = 0) -> float:
    p = price_of(model)
    billed_in = max(tokens_in - cached_tokens_in, 0)
    return (
        billed_in * p.input + cached_tokens_in * p.cached_input + tokens_out * p.output
    ) / 1_000_000


def cost_usd_if_priced(model: str, tokens_in: int, tokens_out: int) -> float:
    """`cost_usd`, but 0 for a model with no price. Only for the evidence engine's
    PaperQA token counts, which also list embedding models; its chat models are checked
    against PRICING before a run starts (app.evidence.refresh / audit)."""
    if model not in PRICING:
        return 0.0
    return cost_usd(model, tokens_in, tokens_out)
