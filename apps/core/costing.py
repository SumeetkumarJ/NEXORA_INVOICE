"""Inventory costing maths (pure Python, no Django)."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from .money import ZERO, to_decimal

COST_PLACES = Decimal("0.0001")


def cost4(value) -> Decimal:
    return to_decimal(value).quantize(COST_PLACES, rounding=ROUND_HALF_UP)


def weighted_average_after_removal(old_qty, old_avg, out_qty, out_cost) -> Decimal:
    """Unit cost after removing ``out_qty`` that had been valued at ``out_cost``.

    Used when an earlier receipt is undone (purchase return / void). If nothing
    would remain, the previous average is kept.
    """
    old_qty, old_avg = to_decimal(old_qty), to_decimal(old_avg)
    out_qty, out_cost = to_decimal(out_qty), to_decimal(out_cost)
    remaining = old_qty - out_qty
    if remaining <= ZERO or old_qty <= ZERO:
        return cost4(old_avg)
    value = old_qty * old_avg - out_qty * out_cost
    return cost4(max(value, ZERO) / remaining)


def weighted_average(old_qty, old_avg, in_qty, in_cost) -> Decimal:
    """New weighted-average unit cost after receiving ``in_qty`` at ``in_cost``.

    If there is no positive stock on hand (or stock is negative), the cost simply
    resets to the incoming cost.
    """
    old_qty, old_avg = to_decimal(old_qty), to_decimal(old_avg)
    in_qty, in_cost = to_decimal(in_qty), to_decimal(in_cost)
    if in_qty <= ZERO:
        return cost4(old_avg)
    if old_qty <= ZERO:
        return cost4(in_cost)
    total_qty = old_qty + in_qty
    return cost4((old_qty * old_avg + in_qty * in_cost) / total_qty)
