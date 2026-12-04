from __future__ import annotations

from datetime import date as date_cls

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import InvalidStateTransition, ValidationFailed
from apps.core.money import ZERO, money
from apps.ledger.models import EXPENSE, Account
from apps.ledger.services import Line, post_journal, reverse_entry
from apps.tenants.services import next_document_number

from .models import POSTED, VOID, Expense


@transaction.atomic
def record_expense(
    *, business, category: Account, paid_from: Account, amount, date: date_cls, payee: str = "",
    reference: str = "", notes: str = "", attachment=None, user=None,
) -> Expense:
    amount = money(amount)
    if amount <= ZERO:
        raise ValidationFailed("Expense amount must be greater than zero.")
    if category.business_id != business.pk or category.account_type != EXPENSE or category.is_group:
        raise ValidationFailed("Choose a valid expense category.")
    if paid_from.business_id != business.pk or not paid_from.cash_bank_kind:
        raise ValidationFailed("Choose a cash or bank account to pay from.")
    number = next_document_number(business, "expense", date)
    expense = Expense.all_objects.create(
        business=business, number=number, date=date, category=category, paid_from=paid_from, amount=amount,
        payee=payee, reference=reference, notes=notes, created_by=user, **({"attachment": attachment} if attachment else {}),
    )
    entry = post_journal(
        business=business, date=date,
        lines=[Line(category, debit=amount, narration=notes), Line(paid_from, credit=amount)],
        narration=f"Expense {number}: {category.name}" + (f" - {payee}" if payee else ""),
        reference=number, source_type="expense", source_id=expense.pk, user=user,
    )
    Expense.all_objects.filter(pk=expense.pk).update(journal_entry=entry)
    expense.journal_entry = entry
    return expense


@transaction.atomic
def void_expense(*, business, expense: Expense, user=None) -> Expense:
    expense = Expense.all_objects.select_for_update().get(business=business, pk=expense.pk)
    if expense.status == VOID:
        raise InvalidStateTransition("Expense is already void.")
    if expense.journal_entry_id:
        reverse_entry(expense.journal_entry, user=user, narration=f"Void {expense.number}")
    expense.status = VOID
    expense.voided_at = timezone.now()
    expense.save(update_fields=["status", "voided_at", "updated_at"])
    return expense


__all__ = ["record_expense", "void_expense", "POSTED"]
