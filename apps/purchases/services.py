"""Purchase document services (bill, debit note, purchase order).

Bill posting map
----------------
Dr Inventory            (tracked lines, at landed cost, from the stock ledger)
Dr Purchases            (non-stock lines, extra charges and rounding residue)
Dr Input CGST/SGST/IGST (only when the bill is ITC-eligible; otherwise the tax
                         is capitalised into cost)
Dr/Cr Round Off
    Cr Accounts Payable (party)

A debit note mirrors the entry. Landed cost: additional charges are allocated to
tracked lines pro-rata to taxable value and become part of the stock cost.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date as date_cls
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from apps.core.doc_pricing import LineData, price_document
from apps.core.documents import CONVERTED, DRAFT, POSTED, VOID
from apps.core.exceptions import InvalidStateTransition, NexoraError, TotalsMismatch, ValidationFailed
from apps.core.money import ZERO, money
from apps.core.pricing import totals_match
from apps.inventory.models import PURCHASE, PURCHASE_RETURN, Item
from apps.inventory.services import (
    get_default_warehouse,
    lock_items,
    record_movement,
    reverse_source_movements,
)
from apps.ledger.services import Line, ensure_period_open, get_account, post_journal, reverse_entry
from apps.parties.models import Party
from apps.tenants.services import next_document_number

from .models import BILL, DEBIT_NOTE, ORDER, PurchaseBill, PurchaseBillItem

DOC_NUMBER_KEY = {BILL: "purchase_bill", DEBIT_NOTE: "debit_note", ORDER: "purchase_order"}


def _lines_from_items(items) -> list[LineData]:
    return [
        LineData(
            item_id=i.item_id, description=i.description, quantity=i.quantity, rate=i.rate, unit=i.unit,
            hsn_sac=i.hsn_sac, discount_percent=i.discount_percent, discount_amount=i.discount_amount,
            tax_rate=i.tax_rate, cess_rate=i.cess_rate,
        )
        for i in items
    ]


@transaction.atomic
def save_draft(
    *,
    business,
    user,
    party: Party,
    date: date_cls,
    lines: list[LineData],
    doc_type: str = BILL,
    bill: PurchaseBill | None = None,
    due_date: date_cls | None = None,
    place_of_supply: str = "",
    tax_inclusive: bool | None = None,
    additional_charges=ZERO,
    supplier_invoice_no: str = "",
    supplier_invoice_date: date_cls | None = None,
    itc_eligible: bool = True,
    notes: str = "",
    warehouse=None,
    original_bill: PurchaseBill | None = None,
) -> PurchaseBill:
    if doc_type not in DOC_NUMBER_KEY:
        raise ValidationFailed("Unknown document type.")
    if party.business_id != business.pk:
        raise ValidationFailed("Party belongs to another business.")
    ids = {ln.item_id for ln in lines if ln.item_id}
    if ids and set(Item.all_objects.filter(business=business, pk__in=ids).values_list("pk", flat=True)) != ids:
        raise ValidationFailed("One or more selected items do not exist in this business.")
    if tax_inclusive is None:
        tax_inclusive = business.prices_tax_inclusive
    # For purchases the supplier's state is the place of supply.
    place = place_of_supply or party.state or business.state
    rows, header = price_document(
        lines, business_state=business.state, place_of_supply=place, tax_inclusive=tax_inclusive,
        additional_charges=additional_charges, round_total=business.round_off_enabled,
    )
    if doc_type == DEBIT_NOTE and original_bill is not None:
        if original_bill.business_id != business.pk or original_bill.doc_type != BILL:
            raise ValidationFailed("Debit notes can only be raised against a bill of this business.")
        if original_bill.party_id != party.pk:
            raise ValidationFailed("The debit note party must match the original bill supplier.")

    if bill is not None:
        bill = PurchaseBill.all_objects.select_for_update().get(business=business, pk=bill.pk)
        if bill.status != DRAFT:
            raise InvalidStateTransition("Only draft documents can be edited.")
        if bill.doc_type != doc_type:
            raise ValidationFailed("Cannot change the document type of an existing draft.")
    else:
        bill = PurchaseBill(business=business, doc_type=doc_type, created_by=user, status=DRAFT)

    bill.party = party
    bill.date = date
    bill.due_date = due_date or (date + timedelta(days=party.credit_days) if party.credit_days else None)
    bill.place_of_supply = place
    bill.tax_inclusive = tax_inclusive
    bill.supplier_invoice_no = supplier_invoice_no.strip()
    bill.supplier_invoice_date = supplier_invoice_date
    bill.itc_eligible = itc_eligible
    bill.notes = notes
    bill.warehouse = warehouse
    bill.original_bill = original_bill
    for key, value in header.items():
        setattr(bill, key, value)
    bill.amount_paid = ZERO
    bill.save()

    PurchaseBillItem.all_objects.filter(bill=bill).delete()
    PurchaseBillItem.all_objects.bulk_create(
        [PurchaseBillItem(business=business, bill=bill, created_by=user, **row) for row in rows]
    )
    return bill


@transaction.atomic
def delete_draft(*, business, bill_id: int) -> None:
    bill = PurchaseBill.all_objects.select_for_update().get(business=business, pk=bill_id)
    if bill.status != DRAFT:
        raise InvalidStateTransition("Only drafts can be deleted. Void posted documents instead.")
    PurchaseBillItem.all_objects.filter(bill=bill).delete()
    bill.delete()


def _verify_totals(business, bill: PurchaseBill, items) -> None:
    _, header = price_document(
        _lines_from_items(items), business_state=business.state, place_of_supply=bill.place_of_supply,
        tax_inclusive=bill.tax_inclusive, additional_charges=bill.additional_charges,
        round_total=business.round_off_enabled,
    )
    for key in ("subtotal", "total_tax", "round_off", "grand_total"):
        if not totals_match(header[key], getattr(bill, key)):
            raise TotalsMismatch(f"Stored {key} does not match the recomputed value. Re-save the draft before posting.")


def _validate_return_quantities(business, bill: PurchaseBill, items) -> None:
    original = bill.original_bill
    if original is None:
        return
    if original.status != POSTED:
        raise InvalidStateTransition("The original bill is not posted.")
    bought = defaultdict(lambda: ZERO)
    for it in PurchaseBillItem.all_objects.filter(bill=original):
        if it.item_id:
            bought[it.item_id] += it.quantity
    returned = defaultdict(lambda: ZERO)
    for row in (
        PurchaseBillItem.all_objects.filter(
            business=business, bill__original_bill=original, bill__doc_type=DEBIT_NOTE, bill__status=POSTED
        ).values("item_id").annotate(q=Sum("quantity"))
    ):
        returned[row["item_id"]] = row["q"] or ZERO
    now = defaultdict(lambda: ZERO)
    for it in items:
        if it.item_id:
            now[it.item_id] += it.quantity
    for item_id, quantity in now.items():
        if returned[item_id] + quantity > bought.get(item_id, ZERO):
            name = Item.all_objects.get(pk=item_id).name
            raise ValidationFailed(
                f"Cannot return {quantity} of '{name}': bought {bought.get(item_id, ZERO)}, already returned {returned[item_id]}."
            )


def _line_cost_basis(bill: PurchaseBill, items) -> dict[int, Decimal]:
    """Landed cost per line id: taxable (+ non-ITC tax) + pro-rata share of extra charges."""
    tracked = [i for i in items if i.item_id and i.item and i.item.track_inventory]
    base = {}
    for it in items:
        tax = it.cgst + it.sgst + it.igst + it.cess
        base[it.pk] = it.taxable_value + (ZERO if bill.itc_eligible else tax)
    charges = bill.additional_charges
    tracked_total = sum((it.taxable_value for it in tracked), ZERO)
    cost = dict(base)
    if charges and tracked and tracked_total:
        allocated = ZERO
        for idx, it in enumerate(tracked):
            share = (
                charges - allocated if idx == len(tracked) - 1 else money(charges * it.taxable_value / tracked_total)
            )
            allocated += share
            cost[it.pk] += share
    return cost


def build_purchase_lines(business, bill: PurchaseBill, inventory_value: Decimal) -> list[Line]:
    debit_note = bill.doc_type == DEBIT_NOTE
    lines: list[Line] = []

    def add(code: str, amount, *, debit_when_bill: bool, party=None):
        amount = money(amount)
        if amount == ZERO:
            return
        debit = debit_when_bill != debit_note
        if amount < ZERO:
            amount, debit = -amount, not debit
        account = get_account(business, code)
        lines.append(Line(account, debit=amount if debit else ZERO, credit=ZERO if debit else amount, party=party))

    add("AP", bill.grand_total, debit_when_bill=False, party=bill.party)
    cost_basis = bill.subtotal + bill.additional_charges
    if not bill.itc_eligible:
        cost_basis += bill.total_tax
    add("INVENTORY", inventory_value, debit_when_bill=True)
    add("PURCHASES", cost_basis - inventory_value, debit_when_bill=True)
    if bill.itc_eligible:
        add("INPUT_CGST", bill.cgst, debit_when_bill=True)
        add("INPUT_SGST", bill.sgst, debit_when_bill=True)
        add("INPUT_IGST", bill.igst, debit_when_bill=True)
        add("INPUT_CESS", bill.cess, debit_when_bill=True)
    # grand = cost_basis + tax + round_off; positive round-off is paid extra -> debit
    add("ROUND_OFF", bill.round_off, debit_when_bill=True)
    return lines


@transaction.atomic
def finalize_bill(*, business, bill_id: int, user=None, paid_amount=ZERO, payment_mode: str = "cash",
                  payment_account=None, payment_reference: str = "") -> PurchaseBill:
    bill = PurchaseBill.all_objects.select_for_update().get(business=business, pk=bill_id)
    if bill.status != DRAFT:
        raise InvalidStateTransition("Only draft documents can be finalized.")
    ensure_period_open(business, bill.date)
    items = list(PurchaseBillItem.all_objects.filter(bill=bill).select_related("item").order_by("position", "id"))
    if not items:
        raise ValidationFailed("Add at least one line item before finalizing.")
    _verify_totals(business, bill, items)

    if bill.doc_type == BILL and bill.supplier_invoice_no:
        duplicate = PurchaseBill.all_objects.filter(
            business=business, party=bill.party, doc_type=BILL, supplier_invoice_no__iexact=bill.supplier_invoice_no,
        ).exclude(status__in=[DRAFT, VOID]).exclude(pk=bill.pk)
        if duplicate.exists():
            raise ValidationFailed("A bill with this supplier invoice number already exists for this supplier.")

    if bill.doc_type == ORDER:
        bill.number = next_document_number(business, "purchase_order", bill.date)
        bill.status = POSTED
        bill.posted_at = timezone.now()
        bill.save(update_fields=["number", "status", "posted_at", "updated_at"])
        return bill

    is_return = bill.doc_type == DEBIT_NOTE
    if is_return:
        _validate_return_quantities(business, bill, items)
    warehouse = bill.warehouse or get_default_warehouse(business)
    tracked_ids = [i.item_id for i in items if i.item_id and i.item and i.item.track_inventory]
    if tracked_ids:
        lock_items(business, tracked_ids)

    bill.number = next_document_number(business, DOC_NUMBER_KEY[bill.doc_type], bill.date)
    costs = _line_cost_basis(bill, items)
    original_costs: dict[int, Decimal] = {}
    if is_return and bill.original_bill_id:
        for orig in PurchaseBillItem.all_objects.filter(bill_id=bill.original_bill_id):
            if orig.item_id and orig.quantity and orig.landed_cost:
                original_costs[orig.item_id] = orig.landed_cost / orig.quantity

    inventory_value = ZERO
    for it in items:
        if not (it.item_id and it.item and it.item.track_inventory):
            continue
        unit_cost = original_costs.get(it.item_id) or costs[it.pk] / it.quantity
        row = record_movement(
            business=business, item_id=it.item_id, warehouse=warehouse,
            quantity=-it.quantity if is_return else it.quantity,
            movement_type=PURCHASE_RETURN if is_return else PURCHASE,
            date=bill.date, unit_cost=unit_cost, source_type=bill.doc_type, source_id=bill.pk,
            note=bill.number, user=user,
        )
        it.landed_cost = costs[it.pk]
        inventory_value += abs(row.value)
    PurchaseBillItem.all_objects.bulk_update(items, ["landed_cost"])

    entry = post_journal(
        business=business, date=bill.date, lines=build_purchase_lines(business, bill, inventory_value),
        narration=f"{bill.label} {bill.number} - {bill.party.name}", reference=bill.number,
        source_type=bill.doc_type, source_id=bill.pk, user=user,
    )
    bill.journal_entry = entry
    bill.status = POSTED
    bill.posted_at = timezone.now()
    bill.warehouse = warehouse
    bill.save(update_fields=["number", "journal_entry", "status", "posted_at", "warehouse", "updated_at"])

    if is_return and bill.original_bill_id:
        original = PurchaseBill.all_objects.select_for_update().get(pk=bill.original_bill_id)
        settle = min(bill.grand_total, original.grand_total - original.amount_paid)
        if settle > ZERO:
            PurchaseBill.all_objects.filter(pk=original.pk).update(amount_paid=F("amount_paid") + settle)
            PurchaseBill.all_objects.filter(pk=bill.pk).update(amount_paid=settle)
            bill.amount_paid = settle

    paid = money(paid_amount)
    if paid > ZERO and bill.doc_type == BILL:
        if paid > bill.grand_total:
            raise ValidationFailed("Amount paid cannot exceed the bill total.")
        from apps.payments.services import record_payment

        record_payment(
            business=business, party=bill.party, direction="out", amount=paid, date=bill.date, mode=payment_mode,
            account=payment_account, allocations=[(bill, paid)], reference=payment_reference,
            notes=f"Paid against {bill.number}", user=user,
        )
        bill.refresh_from_db(fields=["amount_paid"])
    return bill


@transaction.atomic
def void_document(*, business, bill_id: int, user=None, reason: str = "") -> PurchaseBill:
    bill = PurchaseBill.all_objects.select_for_update().get(business=business, pk=bill_id)
    if bill.status != POSTED:
        raise InvalidStateTransition("Only posted documents can be voided.")
    if bill.doc_type == BILL:
        if bill.amount_paid > ZERO:
            raise NexoraError("Void or remove the payments made against this bill first.")
        if PurchaseBill.all_objects.filter(original_bill=bill, doc_type=DEBIT_NOTE, status=POSTED).exists():
            raise NexoraError("Void the debit notes raised against this bill first.")
    if bill.doc_type == DEBIT_NOTE and bill.amount_paid > ZERO and bill.original_bill_id:
        PurchaseBill.all_objects.filter(pk=bill.original_bill_id).update(amount_paid=F("amount_paid") - bill.amount_paid)
        bill.amount_paid = ZERO
    if bill.journal_entry_id:
        reverse_entry(bill.journal_entry, user=user, narration=f"Void {bill.number}: {reason}".strip())
        reverse_source_movements(
            business=business, source_type=bill.doc_type, source_id=bill.pk, date=bill.journal_entry.date,
            user=user, note=f"Void {bill.number}",
        )
    bill.status = VOID
    bill.voided_at = timezone.now()
    bill.void_reason = reason[:255]
    bill.save(update_fields=["status", "voided_at", "void_reason", "amount_paid", "updated_at"])
    return bill


@transaction.atomic
def convert_order(*, business, order_id: int, user=None) -> PurchaseBill:
    order = PurchaseBill.all_objects.select_for_update().get(business=business, pk=order_id, doc_type=ORDER)
    if order.status != POSTED:
        raise InvalidStateTransition("Only issued purchase orders can be converted.")
    items = list(PurchaseBillItem.all_objects.filter(bill=order).order_by("position", "id"))
    bill = save_draft(
        business=business, user=user, party=order.party, date=timezone.localdate(), lines=_lines_from_items(items),
        doc_type=BILL, place_of_supply=order.place_of_supply, tax_inclusive=order.tax_inclusive,
        additional_charges=order.additional_charges, notes=order.notes, warehouse=order.warehouse,
    )
    PurchaseBill.all_objects.filter(pk=bill.pk).update(converted_from=order)
    PurchaseBill.all_objects.filter(pk=order.pk).update(status=CONVERTED)
    bill.refresh_from_db()
    return bill
