"""What a paid request to the cloud model costs (plan 2026-12-18-cost-deepseek-l8-l9.md, C2).

Pure rules, no database and no network: the prices of the provider's pricing page, whether a
moment is in the provider's peak hours, and the cost of one request's token usage. The prices are
constants: when the provider changes them, change them here; the rows already stored keep their sums.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from backend.core.errors import ApplicationError

_MILLION = Decimal(1_000_000)
_SIX_PLACES = Decimal("0.000001")
# Monday-Friday, UTC hours of the provider's peak: 01:00-04:00 and 06:00-10:00. Chinese public
# holidays are ignored on purpose (the user's decision D3): on those days the total may come out
# slightly over, never under.
_PEAK_HOURS = frozenset({1, 2, 3, 6, 7, 8, 9})
_OFF_PEAK_FACTOR = Decimal("0.5")


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens at peak; outside the peak every figure is half."""

    cached_input: Decimal
    input: Decimal
    output: Decimal


# Read from the provider's pricing page on 2026-12-18, by the name the API takes.
PRICES: Mapping[str, Price] = {
    "deepseek-flash": Price(Decimal("0.006"), Decimal("0.30"), Decimal("1.20")),
}


@dataclass(frozen=True)
class Usage:
    """The token usage of one answer, as the Responses API reports it."""

    input_tokens: int
    cached_tokens: int
    output_tokens: int

    # None when the answer has no usable usage (a body that is not the API's, a missing count).
    @classmethod
    def from_response(cls, usage: Mapping[str, Any]) -> Usage | None:
        input_tokens = _count(usage.get("input_tokens"))
        output_tokens = _count(usage.get("output_tokens"))
        if input_tokens is None or output_tokens is None:
            return None
        details = usage.get("input_tokens_details")
        cached = _count(details.get("cached_tokens")) if isinstance(details, dict) else None
        # The cache is part of the input: more than the input would be a malformed answer.
        return cls(input_tokens, min(cached or 0, input_tokens), output_tokens)


def _count(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def is_peak(moment: datetime) -> bool:
    utc = moment.astimezone(UTC)
    return utc.weekday() < 5 and utc.hour in _PEAK_HOURS


# The model has a price, or the level stops at its start with a clear error.
def require_price(model: str) -> None:
    if model not in PRICES:
        raise ApplicationError(
            "KNOWLEDGE_MODEL_PRICE_MISSING",
            f"{model} has no price in backend.ai.cloud_cost.PRICES, so the cost of its requests "
            "cannot be counted",
        )


def cost_usd(model: str, usage: Usage, moment: datetime) -> Decimal:
    price = PRICES[model]
    total = (
        usage.cached_tokens * price.cached_input
        + (usage.input_tokens - usage.cached_tokens) * price.input
        + usage.output_tokens * price.output
    ) / _MILLION
    if not is_peak(moment):
        total *= _OFF_PEAK_FACTOR
    return total.quantize(_SIX_PLACES, rounding=ROUND_HALF_UP)


# The cost in euro at a rate of US dollars for one euro.
def to_eur(usd: Decimal, usd_per_eur: Decimal) -> Decimal:
    return (usd / usd_per_eur).quantize(_SIX_PLACES, rounding=ROUND_HALF_UP)
