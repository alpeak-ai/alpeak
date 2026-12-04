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
    # These are the global list prices plus 10%: the app calls Mistral's EU endpoint by
    # default (MISTRAL_SERVER_URL), which Mistral lists about 10% higher. Metering a
    # little high on the global endpoint is the safe side of an allowance.
    "mistral-large-latest": ModelPricing(0.77, 2.31, 0.077),
    "mistral-medium-latest": ModelPricing(1.65, 8.25, 0.165),
    "mistral-small-latest": ModelPricing(0.165, 0.66, 0.165),
    # DeepSeek V4.1 Flash on Mistral's API: $0.30/$1.20, cache reads $0.007, +10% EU.
    "deepseek-v4-1-flash-1017": ModelPricing(0.33, 1.32, 0.0077),
}


class UnpricedModelError(KeyError):
    """A model with no row in PRICING. Metering it as free would let every call through
    the allowance and the members ceiling, so it's an error:
    add the model's price to PRICING."""


def parse_prices(spec: str) -> dict[str, ModelPricing]:
    """OPENAI_COMPATIBLE_PRICES: "model=in/out" or "model=in/out/cached" (USD per 1M
    tokens), comma-separated. Without a cached price, cached reads cost the input price."""
    out: dict[str, ModelPricing] = {}
    for part in spec.split(","):
        model, _, prices = part.strip().rpartition("=")
        if not model.strip():
            continue
        try:
            nums = [float(x) for x in prices.split("/")]
        except ValueError:
            nums = []
        if len(nums) not in (2, 3) or any(n < 0 for n in nums):
            raise ValueError(f"OPENAI_COMPATIBLE_PRICES: {part.strip()!r} should read "
                             "model=in/out or model=in/out/cached (USD per 1M tokens)")
        out[model.strip()] = ModelPricing(nums[0], nums[1], nums[2] if len(nums) == 3 else nums[0])
    return out


def price_of(model: str) -> ModelPricing:
    p = PRICING.get(model)
    if p is None:
        from app.config import get_settings

        p = parse_prices(get_settings().openai_compatible_prices).get(model)
    if p is None:
        raise UnpricedModelError(
            f"no price for model {model!r}: add it to app/llm/pricing.py, or to "
            "OPENAI_COMPATIBLE_PRICES for a model behind LLM_PROVIDER=openai_compatible")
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
