"""Optional PDF rendering through WeasyPrint.

WeasyPrint needs system libraries (Pango). When unavailable we return ``None`` and
the UI falls back to the print-optimised HTML page (browser "Save as PDF").
"""
from __future__ import annotations

import logging
from collections import defaultdict

from apps.core.money import ZERO, amount_in_words

logger = logging.getLogger(__name__)


def build_print_context(invoice, items, business, *, thermal: bool = False) -> dict:
    """Shared context for A4/thermal print, PDF export, and emailed invoice PDFs."""
    from apps.payments.models import POSTED as PAY_POSTED
    from apps.payments.models import PaymentAllocation

    hsn_groups: dict[tuple, dict] = {}
    total_qty = ZERO
    for it in items:
        total_qty += it.quantity
        key = (it.hsn_sac or "-", it.tax_rate)
        slot = hsn_groups.get(key)
        if slot is None:
            slot = {
                "hsn": key[0],
                "tax_rate": key[1],
                "taxable": ZERO,
                "cgst": ZERO,
                "sgst": ZERO,
                "igst": ZERO,
                "cess": ZERO,
                "total_tax": ZERO,
            }
            hsn_groups[key] = slot
        slot["taxable"] += it.taxable_value
        slot["cgst"] += it.cgst
        slot["sgst"] += it.sgst
        slot["igst"] += it.igst
        slot["cess"] += it.cess
        slot["total_tax"] += it.cgst + it.sgst + it.igst + it.cess

    hsn_summary = [hsn_groups[k] for k in sorted(hsn_groups, key=lambda x: (x[0], x[1]))]
    hsn_totals = defaultdict(lambda: ZERO)
    for row in hsn_summary:
        for field in ("taxable", "cgst", "sgst", "igst", "cess", "total_tax"):
            hsn_totals[field] += row[field]

    allocations = (
        PaymentAllocation.all_objects.filter(invoice=invoice, payment__status=PAY_POSTED)
        .select_related("payment")
        .order_by("id")
    )
    modes = []
    for alloc in allocations:
        label = alloc.payment.get_mode_display()
        if label not in modes:
            modes.append(label)

    meta_parts = [
        f"GSTIN: {business.gstin}" if business.gstin else "",
        f"PAN: {business.pan}" if business.pan else "",
        f"Mobile: {business.phone}" if business.phone else "",
        f"Email: {business.email}" if business.email else "",
    ]
    business_meta = " | ".join(p for p in meta_parts if p)

    party = invoice.party
    party_contact_parts = [
        f"Mobile: {party.phone}" if party.phone else "",
        f"Email: {party.email}" if party.email else "",
    ]
    party_contact = " | ".join(p for p in party_contact_parts if p)

    return {
        "invoice": invoice,
        "items": items,
        "business": business,
        "business_meta": business_meta,
        "party_contact": party_contact,
        "has_igst": invoice.igst > ZERO,
        "has_cess": invoice.cess > ZERO,
        "words": amount_in_words(invoice.grand_total, business.number_system),
        "total_qty": total_qty,
        "payment_modes": " / ".join(modes),
        "hsn_summary": hsn_summary,
        "hsn_totals": dict(hsn_totals),
        "thermal": thermal,
        "doc_title": invoice.label,
    }


def render_pdf(html: str, base_url: str | None = None) -> bytes | None:
    try:
        from weasyprint import HTML
    except Exception:  # ImportError or missing native libs (OSError)
        return None
    try:
        return HTML(string=html, base_url=base_url).write_pdf()
    except Exception:  # pragma: no cover
        logger.exception("PDF rendering failed")
        return None
