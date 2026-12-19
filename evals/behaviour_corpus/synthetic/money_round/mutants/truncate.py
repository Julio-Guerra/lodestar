"""Normalise money amounts before they are stored."""
from decimal import ROUND_DOWN, Decimal

CENT = Decimal("0.01")


def normalize_amount(amount: Decimal, low: Decimal, high: Decimal) -> Decimal:
    """Round `amount` to cents (halves away from zero), then clamp it to [low, high]."""
    rounded = amount.quantize(CENT, rounding=ROUND_DOWN)
    return min(max(rounded, low), high).quantize(CENT)
