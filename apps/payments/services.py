"""Payments in/out, allocation to documents, voiding and fund transfers."""
from __future__ import annotations

from datetime import date as date_cls
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from apps.billing.models import INVOICE, Invoice
from apps.core.documents import POSTED as DOC_POSTED
from apps.core.exceptions import InvalidStateTransition, ValidationFailed
from apps.core.money import ZERO, money
from apps.ledger.models import Account
from apps.ledger.services import Line, get_account, post_journal, reverse_entry
from apps.purchases.models import BILL, PurchaseBill
from apps.tenants.services import next_document_number

from .models import IN, OUT, POSTED, VOID, Payment, PaymentAllocation


def default_account_for_mode(business, mode: str) -> Account:
    return get_account(business, "CASH" if mode == "cash" else "BANK")


def _lock_document(business, direction: str, doc):
    model = Invoice if direction == IN else PurchaseBill
    locked = model.all_objects.select_for_update().get(business=business, pk=doc.pk)
    expected_type = INVOICE if direction == IN else BILL
    if locked.doc_type != expected_type:
        raise ValidationFailed("Payments can only be allocated to invoices / purchase bills.")
    if locked.status != DOC_POSTED:
        raise InvalidStateTransition(f"{locked.number or 'Draft'} is not posted.")
    return locked


def _apply_allocations(business, payment: Payment, allocations, user=None, check_party=True) -> Decimal:
    total = ZERO
    docs = sorted(allocations, key=lambda pair: pair[0].pk)  # stable lock order
    for doc, amount in docs:
        amount = money(amount)
        if amount <= ZERO:
            continue
        locked = _lock_document(business, payment.direction, doc)
        if check_party and locked.party_id != payment.party_id:
            raise ValidationFailed("Payment party does not match the document party.")
        if amount > locked.grand_total - locked.amount_paid:
            raise ValidationFailed(
                f"Allocation {amount} exceeds the balance due {locked.grand_total - locked.amount_paid} on {locked.number}."
            )
        model = type(locked)
        model.all_objects.filter(pk=locked.pk).update(amount_paid=F("amount_paid") + amount)
        kwargs = {"invoice": locked} if payment.direction == IN else {"bill": locked}
        PaymentAllocation.all_objects.create(
            business=business, payment=payment, amount=amount, created_by=user, **kwargs
        )
        total += amount
    return total


@transaction.atomic
def record_payment(
    *,
    business,
    party,
    direction: str,
    amount,
    date: date_cls | None = None,
    mode: str = "cash",
    account: Account | None = None,
    allocations=(),
    reference: str = "",
    notes: str = "",
    user=None,
) -> Payment:
    """Record money received (``in``) or paid (``out``).

    ``allocations`` is an iterable of ``(document, amount)``. Any part not allocated
    stays on the party's account as an advance (a credit/debit on AR/AP).
    """
    if direction not in (IN, OUT):
        raise ValidationFailed("Invalid payment direction.")
    amount = money(amount)
    if amount <= ZERO:
        raise ValidationFailed("Payment amount must be greater than zero.")
    date = date or timezone.localdate()
    account = account or default_account_for_mode(business, mode)
    if account.business_id != business.pk or not account.cash_bank_kind:
        raise ValidationFailed("Choose a cash or bank account.")
    if party.business_id != business.pk:
        raise ValidationFailed("Party belongs to another business.")
    allocations = [(d, money(a)) for d, a in allocations if money(a) > ZERO]
    if sum((a for _, a in allocations), ZERO) > amount:
        raise ValidationFailed("Allocated amount exceeds the payment amount.")

    number = next_document_number(business, "payment_in" if direction == IN else "payment_out", date)
    payment = Payment.all_objects.create(
        business=business, number=number, direction=direction, party=party, date=date, amount=amount,
        mode=mode, account=account, reference=reference, notes=notes, created_by=user,
    )
    control = get_account(business, "AR" if direction == IN else "AP")
    if direction == IN:
        lines = [Line(account, debit=amount), Line(control, credit=amount, party=party)]
    else:
        lines = [Line(control, debit=amount, party=party), Line(account, credit=amount)]
    entry = post_journal(
        business=business, date=date, lines=lines,
        narration=f"{'Receipt from' if direction == IN else 'Payment to'} {party.name}",
        reference=number, source_type="payment", source_id=payment.pk, user=user,
    )
    Payment.all_objects.filter(pk=payment.pk).update(journal_entry=entry)
    payment.journal_entry = entry
    _apply_allocations(business, payment, allocations, user)
    return payment


def outstanding_documents(business, party, direction: str):
    """Unpaid posted invoices (for receipts) or bills (for payments), oldest first."""
    if direction == IN:
        qs = Invoice.all_objects.filter(business=business, party=party, doc_type=INVOICE)
    else:
        qs = PurchaseBill.all_objects.filter(business=business, party=party, doc_type=BILL)
    return qs.filter(status=DOC_POSTED, amount_paid__lt=F("grand_total")).order_by("date", "id")


def auto_allocations(business, party, direction: str, amount) -> list[tuple]:
    """FIFO allocation of ``amount`` over the party's oldest outstanding documents."""
    remaining = money(amount)
    result = []
    for doc in outstanding_documents(business, party, direction):
        if remaining <= ZERO:
            break
        take = min(remaining, doc.grand_total - doc.amount_paid)
        if take > ZERO:
            result.append((doc, take))
            remaining -= take
    return result


@transaction.atomic
def allocate_payment(*, business, payment: Payment, allocations, user=None) -> Decimal:
    """Apply a payment's unallocated balance (an advance) to more documents."""
    payment = Payment.all_objects.select_for_update().get(business=business, pk=payment.pk)
    if payment.status != POSTED:
        raise InvalidStateTransition("Payment is void.")
    allocations = [(d, money(a)) for d, a in allocations if money(a) > ZERO]
    already = PaymentAllocation.all_objects.filter(payment=payment).aggregate(s=Sum("amount"))["s"] or ZERO
    if already + sum((a for _, a in allocations), ZERO) > payment.amount:
        raise ValidationFailed("Allocation exceeds the unallocated balance of this payment.")
    return _apply_allocations(business, payment, allocations, user)


@transaction.atomic
def void_payment(*, business, payment: Payment, user=None) -> Payment:
    payment = Payment.all_objects.select_for_update().get(business=business, pk=payment.pk)
    if payment.status == VOID:
        raise InvalidStateTransition("Payment is already void.")
    for alloc in PaymentAllocation.all_objects.filter(payment=payment).order_by("pk"):
        doc_model = Invoice if alloc.invoice_id else PurchaseBill
        doc_id = alloc.invoice_id or alloc.bill_id
        doc_model.all_objects.select_for_update().filter(pk=doc_id).update(amount_paid=F("amount_paid") - alloc.amount)
    PaymentAllocation.all_objects.filter(payment=payment).delete()
    if payment.journal_entry_id:
        reverse_entry(payment.journal_entry, user=user, narration=f"Void {payment.number}")
    payment.status = VOID
    payment.voided_at = timezone.now()
    payment.save(update_fields=["status", "voided_at", "updated_at"])
    return payment


@transaction.atomic
def transfer_funds(*, business, from_account: Account, to_account: Account, amount, date: date_cls, notes: str = "", user=None):
    """Move money between cash/bank accounts (contra entry)."""
    amount = money(amount)
    if amount <= ZERO:
        raise ValidationFailed("Transfer amount must be greater than zero.")
    if from_account.pk == to_account.pk:
        raise ValidationFailed("Choose two different accounts.")
    for acc in (from_account, to_account):
        if acc.business_id != business.pk or not acc.cash_bank_kind:
            raise ValidationFailed("Transfers are only allowed between cash/bank accounts.")
    number = next_document_number(business, "transfer", date)
    return post_journal(
        business=business, date=date,
        lines=[Line(to_account, debit=amount), Line(from_account, credit=amount)],
        narration=notes or f"Transfer {from_account.name} -> {to_account.name}",
        reference=number, source_type="transfer", user=user,
    )


__all__ = ["record_payment", "allocate_payment", "void_payment", "transfer_funds", "default_account_for_mode"]
