"""Turn user-entered lines into priced line rows + header totals (pure Python).

Shared by sales and purchase documents so both price identically.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .exceptions import ValidationFailed
from .gst import is_intra_state
from .money import HUNDRED, ZERO, qty, to_decimal
from .pricing import LineInput, compute_document


@dataclass
class LineData:
    item_id: int | None
    description: str
    quantity: Decimal
    rate: Decimal
    unit: str = ""
    hsn_sac: str = ""
    discount_percent: Decimal = ZERO
    discount_amount: Decimal = ZERO
    tax_rate: Decimal = ZERO
    cess_rate: Decimal = ZERO


def price_document(
    lines: list[LineData],
    *,
    business_state: str,
    place_of_supply: str,
    tax_inclusive: bool,
    additional_charges=ZERO,
    round_total: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Decimal]]:
    """Return ``(item_rows, header_totals)``.

    ``item_rows[i]`` holds model-ready values for line *i* (including ``position``).
    ``header_totals`` holds subtotal/discount/tax/round-off/grand total fields.
    """
    if not lines:
        raise ValidationFailed("Add at least one line item.")
    intra = is_intra_state(business_state, place_of_supply)
    inputs: list[LineInput] = []
    for ln in lines:
        quantity = qty(ln.quantity)
        if quantity <= ZERO:
            raise ValidationFailed(f"Quantity must be greater than zero for '{ln.description or 'item'}'.")
        if to_decimal(ln.rate) < ZERO:
            raise ValidationFailed("Rate cannot be negative.")
        pct = to_decimal(ln.discount_percent)
        if not (ZERO <= pct <= HUNDRED):
            raise ValidationFailed("Discount % must be between 0 and 100.")
        inputs.append(
            LineInput(
                quantity=quantity,
                rate=to_decimal(ln.rate),
                discount_percent=pct,
                discount_amount=to_decimal(ln.discount_amount),
                tax_rate=to_decimal(ln.tax_rate),
                cess_rate=to_decimal(ln.cess_rate),
                tax_inclusive=tax_inclusive,
            )
        )
    totals = compute_document(inputs, intra, additional_charges, round_total)
    rows: list[dict[str, Any]] = []
    for pos, (ln, res) in enumerate(zip(lines, totals.lines, strict=True)):
        rows.append(
            {
                "item_id": ln.item_id,
                "description": ln.description,
                "hsn_sac": ln.hsn_sac,
                "quantity": qty(ln.quantity),
                "unit": ln.unit,
                "rate": to_decimal(ln.rate),
                "discount_percent": to_decimal(ln.discount_percent),
                "discount_amount": res.discount - _pct_part(res, ln),
                "tax_rate": to_decimal(ln.tax_rate),
                "cess_rate": to_decimal(ln.cess_rate),
                "taxable_value": res.taxable_value,
                "cgst": res.cgst,
                "sgst": res.sgst,
                "igst": res.igst,
                "cess": res.cess,
                "line_total": res.line_total,
                "position": pos,
            }
        )
    header = {
        "subtotal": totals.subtotal,
        "total_discount": totals.total_discount,
        "cgst": totals.cgst,
        "sgst": totals.sgst,
        "igst": totals.igst,
        "cess": totals.cess,
        "total_tax": totals.total_tax,
        "additional_charges": totals.additional_charges,
        "round_off": totals.round_off,
        "grand_total": totals.grand_total,
    }
    return rows, header


def _pct_part(res, ln: LineData) -> Decimal:
    """Portion of the line discount produced by the percentage (so flat part can be stored)."""
    from .money import money

    gross = res.gross
    return min(money(gross * to_decimal(ln.discount_percent) / HUNDRED), res.discount)
