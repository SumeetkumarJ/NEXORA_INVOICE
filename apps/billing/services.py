"""Sales document services (invoice, credit note, quotation).

``finalize_invoice`` is the heart of the system. Inside one ``transaction.atomic``:

1. lock the document and the items it touches (ascending id order),
2. validate period lock, plan quota, totals and stock availability,
3. allocate the next gap-free document number,
4. write the stock ledger and capture cost of goods,
5. post the balanced double-entry journal,
6. optionally record the payment received at the counter.

Any failure rolls the whole thing back, including the number allocation.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date as date_cls
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.core.doc_pricing import LineData, price_document
from apps.core.documents import CONVERTED, DRAFT, POSTED, VOID
from apps.core.exceptions import (
    InvalidStateTransition,
    NexoraError,
    TotalsMismatch,
    ValidationFailed,
)
from apps.core.money import ZERO, money
from apps.core.pricing import totals_match
from apps.inventory.models import ADJUSTMENT, SALE, SALE_RETURN, Item
from apps.inventory.services import (
    check_availability,
    get_default_warehouse,
    lock_items,
    record_movement,
    reverse_source_movements,
)
from apps.ledger.services import Line, ensure_period_open, get_account, post_journal, reverse_entry
from apps.parties.models import Party
from apps.tenants.plans import check_limit
from apps.tenants.services import next_document_number

from .models import CREDIT_NOTE, INVOICE, QUOTATION, Invoice, InvoiceItem


def log_event(invoice, user, action):
    AuditLog.objects.create(business=invoice.business, user=user, action=action, object_type=invoice.doc_type,
                            object_id=str(invoice.pk), object_repr=invoice.number or f"Draft #{invoice.pk}")


logger = logging.getLogger(__name__)

DOC_NUMBER_KEY = {INVOICE: "invoice", CREDIT_NOTE: "credit_note", QUOTATION: "quotation"}


# ------------------------------------------------------------------ drafts
def _validate_items(business, lines: list[LineData]) -> None:
    ids = {ln.item_id for ln in lines if ln.item_id}
    if ids:
        found = set(Item.all_objects.filter(business=business, pk__in=ids).values_list("pk", flat=True))
        if found != ids:
            raise ValidationFailed("One or more selected items do not exist in this business.")


def _validate_unique_number(business, number: str, exclude_id: int | None = None) -> None:
    if not number:
        return
    qs = Invoice.all_objects.filter(business=business, number=number)
    if exclude_id is not None:
        qs = qs.exclude(pk=exclude_id)
    if qs.exists():
        raise ValidationFailed(f"Invoice number '{number}' is already in use.")


def _prepare_document_payload(
    *,
    business,
    party: Party,
    lines: list[LineData],
    doc_type: str,
    place_of_supply: str,
    tax_inclusive: bool | None,
    additional_charges,
    original_invoice: Invoice | None,
):
    if doc_type not in DOC_NUMBER_KEY:
        raise ValidationFailed("Unknown document type.")
    if party.business_id != business.pk:
        raise ValidationFailed("Party belongs to another business.")
    _validate_items(business, lines)
    if tax_inclusive is None:
        tax_inclusive = business.prices_tax_inclusive
    place = place_of_supply or party.state or business.state
    rows, header = price_document(
        lines,
        business_state=business.state,
        place_of_supply=place,
        tax_inclusive=tax_inclusive,
        additional_charges=additional_charges,
        round_total=business.round_off_enabled,
    )
    if doc_type == CREDIT_NOTE and original_invoice is not None:
        if original_invoice.business_id != business.pk or original_invoice.doc_type != INVOICE:
            raise ValidationFailed("Credit notes can only be raised against an invoice of this business.")
        if original_invoice.party_id != party.pk:
            raise ValidationFailed("The credit note party must match the original invoice party.")
    return rows, header, place, tax_inclusive


@transaction.atomic
def save_draft(
    *,
    business,
    user,
    party: Party,
    date: date_cls,
    lines: list[LineData],
    doc_type: str = INVOICE,
    invoice: Invoice | None = None,
    number: str | None = None,
    due_date: date_cls | None = None,
    place_of_supply: str = "",
    tax_inclusive: bool | None = None,
    additional_charges=ZERO,
    notes: str = "",
    terms: str | None = None,
    warehouse=None,
    original_invoice: Invoice | None = None,
) -> Invoice:
    """Create or update a draft and (re)compute every total with the pricing engine."""
    creating = invoice is None
    rows, header, place, tax_inclusive = _prepare_document_payload(
        business=business,
        party=party,
        lines=lines,
        doc_type=doc_type,
        place_of_supply=place_of_supply,
        tax_inclusive=tax_inclusive,
        additional_charges=additional_charges,
        original_invoice=original_invoice,
    )

    if invoice is not None:
        invoice = Invoice.all_objects.select_for_update().get(business=business, pk=invoice.pk)
        if invoice.status != DRAFT:
            raise InvalidStateTransition("Only draft documents can be edited.")
        if invoice.doc_type != doc_type:
            raise ValidationFailed("Cannot change the document type of an existing draft.")
    else:
        invoice = Invoice(business=business, doc_type=doc_type, created_by=user, status=DRAFT)

    if number is not None:
        clean_number = number.strip()
        _validate_unique_number(business, clean_number, exclude_id=invoice.pk)
        invoice.number = clean_number

    invoice.party = party
    invoice.date = date
    invoice.due_date = due_date or (date + timedelta(days=party.credit_days) if party.credit_days else None)
    invoice.place_of_supply = place
    invoice.tax_inclusive = tax_inclusive
    invoice.notes = notes
    invoice.terms = business.invoice_terms if terms is None else terms
    invoice.warehouse = warehouse
    invoice.original_invoice = original_invoice
    for key, value in header.items():
        setattr(invoice, key, value)
    invoice.amount_paid = ZERO
    invoice.save()

    InvoiceItem.all_objects.filter(invoice=invoice).delete()
    InvoiceItem.all_objects.bulk_create(
        [InvoiceItem(business=business, invoice=invoice, created_by=user, **row) for row in rows]
    )
    log_event(invoice, user, "create" if creating else "update")
    return invoice


@transaction.atomic
def delete_draft(*, business, invoice_id: int, user=None) -> None:
    invoice = Invoice.all_objects.select_for_update().get(business=business, pk=invoice_id)
    if invoice.status != DRAFT:
        raise InvalidStateTransition("Only drafts can be deleted. Void posted documents instead.")
    InvoiceItem.all_objects.filter(invoice=invoice).delete()
    log_event(invoice, user, "delete")
    invoice.delete()


# ---------------------------------------------------------------- helpers
def _lines_from_items(items: list[InvoiceItem]) -> list[LineData]:
    return [
        LineData(
            item_id=i.item_id,
            description=i.description,
            quantity=i.quantity,
            rate=i.rate,
            unit=i.unit,
            hsn_sac=i.hsn_sac,
            discount_percent=i.discount_percent,
            discount_amount=i.discount_amount,
            tax_rate=i.tax_rate,
            cess_rate=i.cess_rate,
        )
        for i in items
    ]


def _verify_totals(business, invoice: Invoice, items: list[InvoiceItem]) -> None:
    _, header = price_document(
        _lines_from_items(items),
        business_state=business.state,
        place_of_supply=invoice.place_of_supply,
        tax_inclusive=invoice.tax_inclusive,
        additional_charges=invoice.additional_charges,
        round_total=business.round_off_enabled,
    )
    for key in ("subtotal", "total_tax", "round_off", "grand_total"):
        if not totals_match(header[key], getattr(invoice, key)):
            raise TotalsMismatch(
                f"Stored {key} ({getattr(invoice, key)}) does not match recomputed value ({header[key]}). "
                "Re-save the draft before posting."
            )


def _validate_return_quantities(
    business, invoice: Invoice, items: list[InvoiceItem], *, exclude_invoice_id: int | None = None
) -> None:
    original = invoice.original_invoice
    if original is None:
        return
    if original.status != POSTED:
        raise InvalidStateTransition("The original invoice is not posted.")
    sold = defaultdict(lambda: ZERO)
    for it in InvoiceItem.all_objects.filter(invoice=original):
        if it.item_id:
            sold[it.item_id] += it.quantity
    returned = defaultdict(lambda: ZERO)
    prior_qs = InvoiceItem.all_objects.filter(
        business=business, invoice__original_invoice=original, invoice__doc_type=CREDIT_NOTE, invoice__status=POSTED
    )
    if exclude_invoice_id is not None:
        prior_qs = prior_qs.exclude(invoice_id=exclude_invoice_id)
    for row in prior_qs.values("item_id").annotate(q=Sum("quantity")):
        returned[row["item_id"]] = row["q"] or ZERO
    now = defaultdict(lambda: ZERO)
    for it in items:
        if it.item_id:
            now[it.item_id] += it.quantity
    for item_id, quantity in now.items():
        if returned[item_id] + quantity > sold.get(item_id, ZERO):
            name = Item.all_objects.get(pk=item_id).name
            raise ValidationFailed(
                f"Cannot return {quantity} of '{name}': sold {sold.get(item_id, ZERO)}, already returned {returned[item_id]}."
            )


def _original_unit_costs(original: Invoice | None) -> dict[int, Decimal]:
    if original is None:
        return {}
    costs: dict[int, Decimal] = {}
    for it in InvoiceItem.all_objects.filter(invoice=original):
        if it.item_id and it.quantity:
            costs[it.item_id] = it.cost_amount / it.quantity
    return costs


def build_sales_lines(business, invoice: Invoice, cost_total: Decimal) -> list[Line]:
    """The posting map for invoices and credit notes (credit notes mirror invoices)."""
    credit_note = invoice.doc_type == CREDIT_NOTE
    lines: list[Line] = []

    def add(system_code: str, amount, *, debit_when_invoice: bool, party=None):
        amount = money(amount)
        if amount == ZERO:
            return
        debit = debit_when_invoice != credit_note  # flip sides for credit notes
        account = get_account(business, system_code)
        lines.append(Line(account, debit=amount if debit else ZERO, credit=ZERO if debit else amount, party=party))

    add("AR", invoice.grand_total, debit_when_invoice=True, party=invoice.party)
    add("SALES_RETURNS" if credit_note else "SALES", invoice.subtotal, debit_when_invoice=False)
    add("OTHER_INCOME", invoice.additional_charges, debit_when_invoice=False)
    add("OUTPUT_CGST", invoice.cgst, debit_when_invoice=False)
    add("OUTPUT_SGST", invoice.sgst, debit_when_invoice=False)
    add("OUTPUT_IGST", invoice.igst, debit_when_invoice=False)
    add("OUTPUT_CESS", invoice.cess, debit_when_invoice=False)
    if invoice.round_off > 0:
        add("ROUND_OFF", invoice.round_off, debit_when_invoice=False)
    elif invoice.round_off < 0:
        add("ROUND_OFF", -invoice.round_off, debit_when_invoice=True)
    # Perpetual inventory: Dr COGS / Cr Inventory on sale, reversed on return.
    add("COGS", cost_total, debit_when_invoice=True)
    add("INVENTORY", cost_total, debit_when_invoice=False)
    return lines


def _enqueue_notification(business_id: int, invoice_id: int) -> None:
    """Fire-and-forget: a broker outage must never fail an already committed invoice."""
    try:
        from .tasks import notify_document_posted

        notify_document_posted.delay(business_id, invoice_id)
    except Exception:
        logger.exception("Could not queue notification for invoice %s", invoice_id)


def _post_stock_and_journal(business, invoice: Invoice, items: list[InvoiceItem], *, user=None):
    """Record stock movements and post the double-entry journal for a sales invoice/credit note."""
    is_return = invoice.doc_type == CREDIT_NOTE
    warehouse = invoice.warehouse or get_default_warehouse(business)
    tracked_ids = [i.item_id for i in items if i.item_id and i.item and i.item.track_inventory]
    if tracked_ids:
        lock_items(business, tracked_ids)  # consistent ascending lock order for every path
    if not is_return and tracked_ids:
        needed: dict[int, Decimal] = defaultdict(lambda: ZERO)
        for it in items:
            if it.item_id in tracked_ids:
                needed[it.item_id] += it.quantity
        check_availability(business, dict(needed), warehouse)

    original_costs = _original_unit_costs(invoice.original_invoice) if is_return else {}
    cost_total = ZERO
    for it in items:
        if not (it.item_id and it.item and it.item.track_inventory):
            continue
        row = record_movement(
            business=business,
            item_id=it.item_id,
            warehouse=warehouse,
            quantity=it.quantity if is_return else -it.quantity,
            movement_type=SALE_RETURN if is_return else SALE,
            date=invoice.date,
            unit_cost=original_costs.get(it.item_id) if is_return else None,
            source_type=invoice.doc_type,
            source_id=invoice.pk,
            note=invoice.number,
            user=user,
        )
        it.cost_amount = abs(row.value)
        cost_total += it.cost_amount
    InvoiceItem.all_objects.bulk_update(items, ["cost_amount"])

    entry = post_journal(
        business=business,
        date=invoice.date,
        lines=build_sales_lines(business, invoice, cost_total),
        narration=f"{invoice.label} {invoice.number} - {invoice.party.name}",
        reference=invoice.number,
        source_type=invoice.doc_type,
        source_id=invoice.pk,
        user=user,
    )
    return warehouse, entry, cost_total


def _apply_return_settlement(invoice: Invoice) -> None:
    if invoice.doc_type != CREDIT_NOTE or not invoice.original_invoice_id:
        return
    original = Invoice.all_objects.select_for_update().get(pk=invoice.original_invoice_id)
    settle = min(invoice.grand_total, original.grand_total - original.amount_paid)
    if settle > ZERO:
        Invoice.all_objects.filter(pk=original.pk).update(amount_paid=F("amount_paid") + settle)
        Invoice.all_objects.filter(pk=invoice.pk).update(amount_paid=settle)
        invoice.amount_paid = settle


def _record_counter_payment(
    *, business, invoice: Invoice, received_amount, payment_mode: str, payment_account, payment_reference: str, user
) -> None:
    received = money(received_amount)
    if received <= ZERO or invoice.doc_type != INVOICE:
        return
    if invoice.amount_paid + received > invoice.grand_total:
        raise ValidationFailed("Amount received cannot exceed the invoice total.")
    from apps.payments.services import record_payment  # local import: payments depends on billing

    record_payment(
        business=business, party=invoice.party, direction="in", amount=received, date=invoice.date,
        mode=payment_mode, account=payment_account, allocations=[(invoice, received)],
        reference=payment_reference, notes=f"Received against {invoice.number}", user=user,
    )
    invoice.refresh_from_db(fields=["amount_paid"])


# --------------------------------------------------------------- finalize
@transaction.atomic
def finalize_invoice(
    *,
    business,
    invoice_id: int,
    user=None,
    received_amount=ZERO,
    payment_mode: str = "cash",
    payment_account=None,
    payment_reference: str = "",
) -> Invoice:
    # No select_related here: Postgres rejects FOR UPDATE across nullable outer joins.
    invoice = Invoice.all_objects.select_for_update().get(business=business, pk=invoice_id)
    if invoice.status != DRAFT:
        raise InvalidStateTransition("Only draft documents can be finalized.")
    ensure_period_open(business, invoice.date)

    items = list(
        InvoiceItem.all_objects.filter(invoice=invoice).select_related("item").order_by("position", "id")
    )
    if not items:
        raise ValidationFailed("Add at least one line item before finalizing.")
    _verify_totals(business, invoice, items)

    posted_this_month = Invoice.all_objects.filter(
        business=business, status=POSTED, date__year=invoice.date.year, date__month=invoice.date.month
    ).count()
    check_limit(business.plan, "max_documents_per_month", posted_this_month, "documents per month")

    if invoice.number:
        _validate_unique_number(business, invoice.number, exclude_id=invoice.pk)
    else:
        invoice.number = next_document_number(business, DOC_NUMBER_KEY[invoice.doc_type], invoice.date)

    if invoice.doc_type == QUOTATION:
        invoice.status = POSTED
        invoice.posted_at = timezone.now()
        invoice.save(update_fields=["number", "status", "posted_at", "updated_at"])
        log_event(invoice, user, "finalize")
        return invoice

    if invoice.doc_type == CREDIT_NOTE:
        _validate_return_quantities(business, invoice, items)

    warehouse, entry, cost_total = _post_stock_and_journal(business, invoice, items, user=user)

    invoice.journal_entry = entry
    invoice.cost_of_goods = cost_total
    invoice.status = POSTED
    invoice.posted_at = timezone.now()
    invoice.warehouse = warehouse
    invoice.save(
        update_fields=["number", "journal_entry", "cost_of_goods", "status", "posted_at", "warehouse", "updated_at"]
    )

    _apply_return_settlement(invoice)
    _record_counter_payment(
        business=business, invoice=invoice, received_amount=received_amount,
        payment_mode=payment_mode, payment_account=payment_account,
        payment_reference=payment_reference, user=user,
    )

    log_event(invoice, user, "finalize")
    transaction.on_commit(lambda: _enqueue_notification(business.pk, invoice.pk))
    return invoice


@transaction.atomic
def update_posted_invoice(
    *,
    business,
    user,
    invoice: Invoice,
    party: Party,
    date: date_cls,
    lines: list[LineData],
    number: str | None = None,
    due_date: date_cls | None = None,
    place_of_supply: str = "",
    tax_inclusive: bool | None = None,
    additional_charges=ZERO,
    notes: str = "",
    terms: str | None = None,
    warehouse=None,
    original_invoice: Invoice | None = None,
    received_amount=ZERO,
    payment_mode: str = "cash",
    payment_account=None,
    payment_reference: str = "",
) -> Invoice:
    """Update an already-posted sales document, reversing prior postings and re-posting."""
    invoice = Invoice.all_objects.select_for_update().get(business=business, pk=invoice.pk)
    if invoice.status != POSTED:
        raise InvalidStateTransition("Only posted documents can be updated here.")

    doc_type = invoice.doc_type
    rows, header, place, tax_inclusive = _prepare_document_payload(
        business=business,
        party=party,
        lines=lines,
        doc_type=doc_type,
        place_of_supply=place_of_supply,
        tax_inclusive=tax_inclusive,
        additional_charges=additional_charges,
        original_invoice=original_invoice if original_invoice is not None else invoice.original_invoice,
    )

    if number is not None:
        clean_number = number.strip()
        if not clean_number:
            raise ValidationFailed("Invoice no. cannot be blank on a saved document.")
        _validate_unique_number(business, clean_number, exclude_id=invoice.pk)
        invoice.number = clean_number
    elif not invoice.number:
        invoice.number = next_document_number(business, DOC_NUMBER_KEY[doc_type], date)

    if doc_type != QUOTATION:
        ensure_period_open(business, invoice.date)
        ensure_period_open(business, date)

    if doc_type == INVOICE:
        has_credit_notes = Invoice.all_objects.filter(
            original_invoice=invoice, doc_type=CREDIT_NOTE, status=POSTED
        ).exists()
        if (invoice.amount_paid > ZERO or has_credit_notes) and party.pk != invoice.party_id:
            raise ValidationFailed("Cannot change the customer on an invoice with payments or credit notes.")
        if header["grand_total"] < invoice.amount_paid:
            raise ValidationFailed(
                f"Invoice total ({header['grand_total']}) cannot be less than the amount already paid ({invoice.amount_paid})."
            )

    if doc_type == QUOTATION:
        invoice.party = party
        invoice.date = date
        invoice.due_date = due_date or (date + timedelta(days=party.credit_days) if party.credit_days else None)
        invoice.place_of_supply = place
        invoice.tax_inclusive = tax_inclusive
        invoice.notes = notes
        invoice.terms = business.invoice_terms if terms is None else terms
        invoice.warehouse = warehouse
        for key, value in header.items():
            setattr(invoice, key, value)
        invoice.save()
        InvoiceItem.all_objects.filter(invoice=invoice).delete()
        InvoiceItem.all_objects.bulk_create(
            [InvoiceItem(business=business, invoice=invoice, created_by=user, **row) for row in rows]
        )
        log_event(invoice, user, "update")
        return invoice

    old_items = list(InvoiceItem.all_objects.filter(invoice=invoice).select_related("item"))
    tracked_ids = sorted({
        *(i.item_id for i in old_items if i.item_id and i.item and i.item.track_inventory),
        *(ln.item_id for ln in lines if ln.item_id),
    })
    if tracked_ids:
        lock_items(business, tracked_ids)

    if doc_type == CREDIT_NOTE and invoice.amount_paid > ZERO and invoice.original_invoice_id:
        Invoice.all_objects.filter(pk=invoice.original_invoice_id).update(
            amount_paid=F("amount_paid") - invoice.amount_paid
        )
        invoice.amount_paid = ZERO

    if invoice.journal_entry_id:
        reverse_entry(
            invoice.journal_entry,
            user=user,
            on_date=invoice.date,
            narration=f"Edit {invoice.number}: reverse prior posting",
        )
    reverse_source_movements(
        business=business,
        source_type=invoice.doc_type,
        source_id=invoice.pk,
        date=invoice.date,
        user=user,
        note=f"Edit {invoice.number}",
        movement_type=ADJUSTMENT,
    )

    invoice.party = party
    invoice.date = date
    invoice.due_date = due_date or (date + timedelta(days=party.credit_days) if party.credit_days else None)
    invoice.place_of_supply = place
    invoice.tax_inclusive = tax_inclusive
    invoice.notes = notes
    invoice.terms = business.invoice_terms if terms is None else terms
    invoice.warehouse = warehouse or invoice.warehouse
    if original_invoice is not None:
        invoice.original_invoice = original_invoice
    for key, value in header.items():
        setattr(invoice, key, value)
    invoice.save()

    InvoiceItem.all_objects.filter(invoice=invoice).delete()
    new_items = InvoiceItem.all_objects.bulk_create(
        [InvoiceItem(business=business, invoice=invoice, created_by=user, **row) for row in rows]
    )
    new_items = list(
        InvoiceItem.all_objects.filter(invoice=invoice).select_related("item").order_by("position", "id")
    )

    if doc_type == CREDIT_NOTE:
        _validate_return_quantities(business, invoice, new_items, exclude_invoice_id=invoice.pk)

    resolved_warehouse, entry, cost_total = _post_stock_and_journal(business, invoice, new_items, user=user)
    invoice.journal_entry = entry
    invoice.cost_of_goods = cost_total
    invoice.warehouse = resolved_warehouse
    invoice.save(update_fields=["journal_entry", "cost_of_goods", "warehouse", "amount_paid", "updated_at"])

    _apply_return_settlement(invoice)
    _record_counter_payment(
        business=business, invoice=invoice, received_amount=received_amount,
        payment_mode=payment_mode, payment_account=payment_account,
        payment_reference=payment_reference, user=user,
    )

    log_event(invoice, user, "update")
    transaction.on_commit(lambda: _enqueue_notification(business.pk, invoice.pk))
    return invoice


# ------------------------------------------------------------------- void
@transaction.atomic
def void_document(*, business, invoice_id: int, user=None, reason: str = "") -> Invoice:
    invoice = Invoice.all_objects.select_for_update().get(business=business, pk=invoice_id)
    if invoice.status != POSTED:
        raise InvalidStateTransition("Only posted documents can be voided.")

    if invoice.doc_type == INVOICE:
        if invoice.amount_paid > ZERO:
            raise NexoraError("Void or remove the payments received against this invoice first.")
        if Invoice.all_objects.filter(original_invoice=invoice, doc_type=CREDIT_NOTE, status=POSTED).exists():
            raise NexoraError("Void the credit notes raised against this invoice first.")
    if invoice.doc_type == CREDIT_NOTE and invoice.amount_paid > ZERO and invoice.original_invoice_id:
        Invoice.all_objects.filter(pk=invoice.original_invoice_id).update(
            amount_paid=F("amount_paid") - invoice.amount_paid
        )
        invoice.amount_paid = ZERO

    if invoice.journal_entry_id:
        reverse_entry(invoice.journal_entry, user=user, narration=f"Void {invoice.number}: {reason}".strip())
        reverse_source_movements(
            business=business, source_type=invoice.doc_type, source_id=invoice.pk,
            date=invoice.journal_entry.date, user=user, note=f"Void {invoice.number}",
        )
    invoice.status = VOID
    invoice.voided_at = timezone.now()
    log_event(invoice, user, "cancel")
    invoice.void_reason = reason[:255]
    invoice.save(update_fields=["status", "voided_at", "void_reason", "amount_paid", "updated_at"])
    return invoice


# ------------------------------------------------------- quotation -> invoice
@transaction.atomic
def convert_quotation(*, business, quotation_id: int, user=None) -> Invoice:
    quotation = Invoice.all_objects.select_for_update().get(
        business=business, pk=quotation_id, doc_type=QUOTATION
    )
    if quotation.status != POSTED:
        raise InvalidStateTransition("Only issued quotations can be converted.")
    items = list(InvoiceItem.all_objects.filter(invoice=quotation).order_by("position", "id"))
    invoice = save_draft(
        business=business,
        user=user,
        party=quotation.party,
        date=timezone.localdate(),
        lines=_lines_from_items(items),
        doc_type=INVOICE,
        place_of_supply=quotation.place_of_supply,
        tax_inclusive=quotation.tax_inclusive,
        additional_charges=quotation.additional_charges,
        notes=quotation.notes,
        terms=quotation.terms,
        warehouse=quotation.warehouse,
    )
    Invoice.all_objects.filter(pk=invoice.pk).update(converted_from=quotation)
    Invoice.all_objects.filter(pk=quotation.pk).update(status=CONVERTED)
    invoice.refresh_from_db()
    return invoice


__all__ = [
    "save_draft", "delete_draft", "finalize_invoice", "update_posted_invoice",
    "void_document", "convert_quotation", "build_sales_lines",
]
