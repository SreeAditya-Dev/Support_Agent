"""USD price table for the models this app calls.

Prices are per **one million tokens** from each provider's public price list.
Unknown models price at zero so a newly wired adapter never invents spend;
add the row in the same change that flips that provider to `live`.

The ledger (`app/repositories/model_calls.py`) stores whatever cost the
provider reports, so every provider must price its own result here.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelPrice:
    input_per_mtok: float
    output_per_mtok: float


# USD per 1M tokens. Keep the model id exactly as the provider reports it.
PRICES: dict[str, ModelPrice] = {
    # Anthropic Haiku class: $1 / $5 per MTok.
    "claude-haiku-5-5": ModelPrice(input_per_mtok=1.00, output_per_mtok=5.00),
    # Gemini Flash class; the Decisions API returns no output tokens.
    "gemini-decision-1": ModelPrice(input_per_mtok=0.30, output_per_mtok=2.50),
    # NVIDIA NIM dev tier / self-hosted: tokens are recorded, spend is zero.
    "nvidia/nemotron-3.5-embed-8b": ModelPrice(input_per_mtok=0.0, output_per_mtok=0.0),
    # Fake providers never bill.
    "fake-decision": ModelPrice(input_per_mtok=0.0, output_per_mtok=0.0),
    "fake-generation": ModelPrice(input_per_mtok=0.0, output_per_mtok=0.0),
    "fake-embedding": ModelPrice(input_per_mtok=0.0, output_per_mtok=0.0),
}


def estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    *,
    price_override: ModelPrice | None = None,
) -> float:
    """Return the USD cost of one call, or 0.0 for an unpriced model.

    Args:
        model: Model identifier
        input_tokens: Input token count
        output_tokens: Output token count
        price_override: Optional per-binding price override (from model_bindings table)

    Returns:
        Cost in USD, or 0.0 if no price is configured
    """
    price = price_override or PRICES.get(model)
    if price is None:
        return 0.0
    billed_in = max(input_tokens, 0)
    billed_out = max(output_tokens, 0)
    return (
        billed_in * price.input_per_mtok + billed_out * price.output_per_mtok
    ) / 1_000_000
