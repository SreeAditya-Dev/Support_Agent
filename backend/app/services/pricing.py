"""USD price table for the models this app calls (plan §8.7).

Prices are per **one million tokens** from each provider's public price list.
Unknown models price at zero in the code table; a binding may carry a
per-binding override (``model_bindings.input_price_per_mtok`` /
``output_price_per_mtok``) for BYO models. ``estimate_cost`` prefers the
override, then :data:`PRICES`, and otherwise returns ``0.0``.

The ledger (`app/repositories/model_calls.py`) stores whatever cost the
provider reports, so every provider must price its own result here or through
the binding override.
"""

from __future__ import annotations

from collections.abc import Mapping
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
    # Gemini Decision 2 (Decisions API): $0.10 per 1M input tokens, zero output tokens.
    "gemini-decision-2": ModelPrice(input_per_mtok=0.10, output_per_mtok=0.0),
    # Gemini 3.5 Flash-Lite is deliberately absent: its list price is unverified, and a guess
    # would make the budget guard lie. It shows as "Unpriced" until the binding sets a price.
    # NVIDIA NIM dev tier / self-hosted: tokens are recorded, spend is zero.
    "nvidia/nemotron-3.5-embed-8b": ModelPrice(input_per_mtok=0.0, output_per_mtok=0.0),
    # Mistral Embed: $0.10 per 1M input tokens on the public list (verify before relying on it;
    # a binding can carry its own price override).
    "mistral-embed": ModelPrice(input_per_mtok=0.10, output_per_mtok=0.0),
    # Fake providers never bill.
    "fake-decision": ModelPrice(input_per_mtok=0.0, output_per_mtok=0.0),
    "fake-generation": ModelPrice(input_per_mtok=0.0, output_per_mtok=0.0),
    "fake-embedding": ModelPrice(input_per_mtok=0.0, output_per_mtok=0.0),
}


def binding_price(
    model: str,
    *,
    input_price_per_mtok: object | None = None,
    output_price_per_mtok: object | None = None,
) -> ModelPrice | None:
    """Resolve the effective price for a model + optional binding override.

    Returns ``None`` when neither an override nor a code-table row exists
    ("no price configured"). A zero-valued override is still a configured
    price and is returned as such.
    """
    if input_price_per_mtok is not None or output_price_per_mtok is not None:
        return ModelPrice(
            input_per_mtok=float(input_price_per_mtok or 0),
            output_per_mtok=float(output_price_per_mtok or 0),
        )
    return PRICES.get(model)


def is_priced(model: str, price: ModelPrice | None) -> bool:
    """True when the model has an override or a code-table row."""
    return price is not None or model in PRICES


def estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    *,
    price: ModelPrice | None = None,
    price_override: ModelPrice | None = None,
) -> float:
    """Return the USD cost of one call, or 0.0 for an unconfigured model.

    Args:
        model: Model identifier.
        input_tokens: Input token count.
        output_tokens: Output token count.
        price: Optional per-binding price; preferred over the code table.
        price_override: Backwards-compatible alias for ``price``.
    """
    chosen = price if price is not None else price_override
    if chosen is None:
        chosen = PRICES.get(model)
    if chosen is None:
        return 0.0
    billed_in = max(input_tokens, 0)
    billed_out = max(output_tokens, 0)
    return (
        billed_in * chosen.input_per_mtok + billed_out * chosen.output_per_mtok
    ) / 1_000_000


def price_from_mapping(mapping: Mapping[str, object] | None) -> ModelPrice | None:
    """Parse a ``{"input_per_mtok": ..., "output_per_mtok": ...}`` mapping."""
    if not mapping:
        return None
    if "input_per_mtok" not in mapping and "output_per_mtok" not in mapping:
        return None
    return ModelPrice(
        input_per_mtok=float(mapping.get("input_per_mtok") or 0),
        output_per_mtok=float(mapping.get("output_per_mtok") or 0),
    )
