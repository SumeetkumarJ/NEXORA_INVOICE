"""Pure pricing / tax calculation engine (no Django imports).

All documents (invoice, bill, credit note ...) are priced through this module.
The browser mirrors the same rounding rules in Alpine.js for live preview, but
the server result is the single source of truth.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from .money import HUNDRED, ZERO, money, round_to_unit, to_decimal


@dataclass(frozen=True)
class LineInput:
    quantity: Decimal
    rate: Decimal
    discount_percent: Decimal = ZERO
    discount_amount: Decimal = ZERO
    tax_rate: Decimal = ZERO  # GST rate in percent (CGST+SGST or IGST combined)
    cess_rate: Decimal = ZERO
    tax_inclusive: bool = False


@dataclass(frozen=True)
class LineResult:
    gross: Decimal
    discount: Decimal
    taxable_value: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    cess: Decimal
    tax_total: Decimal
    line_total: Decimal


@dataclass
class DocumentTotals:
    lines: list[LineResult] = field(default_factory=list)
    subtotal: Decimal = ZERO  # sum of taxable values (after discount, before tax)
    total_discount: Decimal = ZERO
    cgst: Decimal = ZERO
    sgst: Decimal = ZERO
    igst: Decimal = ZERO
    cess: Decimal = ZERO
    total_tax: Decimal = ZERO
    additional_charges: Decimal = ZERO
    total_before_round: Decimal = ZERO
    round_off: Decimal = ZERO
    grand_total: Decimal = ZERO
    tax_breakup: dict[Decimal, dict[str, Decimal]] = field(default_factory=dict)


def compute_line(line: LineInput, intra_state: bool) -> LineResult:
    """Price a single line.

    intra_state=True  -> GST split equally into CGST + SGST
    intra_state=False -> GST charged as IGST
    """
    quantity = to_decimal(line.quantity)
    rate = to_decimal(line.rate)
    tax_rate = to_decimal(line.tax_rate)
    cess_rate = to_decimal(line.cess_rate)
    if quantity < 0 or rate < 0:
        raise ValueError("quantity and rate must not be negative")
    if not (ZERO <= to_decimal(line.discount_percent) <= HUNDRED):
        raise ValueError("discount_percent must be between 0 and 100")
    if tax_rate < 0 or cess_rate < 0:
        raise ValueError("tax rates must not be negative")

    gross = money(quantity * rate)
    discount = money(gross * to_decimal(line.discount_percent) / HUNDRED) + money(line.discount_amount)
    discount = min(discount, gross)
    net = gross - discount

    if line.tax_inclusive:
        taxable = money(net * HUNDRED / (HUNDRED + tax_rate + cess_rate))
        tax_total = net - taxable
        cess = min(money(taxable * cess_rate / HUNDRED), tax_total)
        gst = tax_total - cess
        line_total = net
    else:
        taxable = net
        gst = money(taxable * tax_rate / HUNDRED)
        cess = money(taxable * cess_rate / HUNDRED)
        tax_total = gst + cess
        line_total = taxable + tax_total

    if intra_state:
        cgst = money(gst / 2)
        sgst = gst - cgst
        igst = ZERO
    else:
        cgst = sgst = ZERO
        igst = gst

    return LineResult(
        gross=gross,
        discount=discount,
        taxable_value=taxable,
        cgst=cgst,
        sgst=sgst,
        igst=igst,
        cess=cess,
        tax_total=tax_total,
        line_total=line_total,
    )


def compute_document(
    lines: list[LineInput],
    intra_state: bool,
    additional_charges=ZERO,
    round_total: bool = True,
) -> DocumentTotals:
    totals = DocumentTotals()
    totals.additional_charges = money(additional_charges)
    for line in lines:
        res = compute_line(line, intra_state)
        totals.lines.append(res)
        totals.subtotal += res.taxable_value
        totals.total_discount += res.discount
        totals.cgst += res.cgst
        totals.sgst += res.sgst
        totals.igst += res.igst
        totals.cess += res.cess
        bucket = totals.tax_breakup.setdefault(
            to_decimal(line.tax_rate),
            {"taxable": ZERO, "cgst": ZERO, "sgst": ZERO, "igst": ZERO, "cess": ZERO},
        )
        bucket["taxable"] += res.taxable_value
        bucket["cgst"] += res.cgst
        bucket["sgst"] += res.sgst
        bucket["igst"] += res.igst
        bucket["cess"] += res.cess
    totals.total_tax = totals.cgst + totals.sgst + totals.igst + totals.cess
    totals.total_before_round = totals.subtotal + totals.total_tax + totals.additional_charges
    if round_total:
        totals.grand_total = round_to_unit(totals.total_before_round)
    else:
        totals.grand_total = totals.total_before_round
    totals.round_off = totals.grand_total - totals.total_before_round
    return totals


def totals_match(a: Decimal, b: Decimal, tolerance=Decimal("0.01")) -> bool:
    return abs(to_decimal(a) - to_decimal(b)) <= tolerance
