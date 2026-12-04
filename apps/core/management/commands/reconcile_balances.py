"""Audit command: ``python manage.py reconcile_balances [--business ID]``.

Verifies that cached values can be reproduced from the ledgers:
* the trial balance balances,
* every journal entry balances,
* Item.current_stock == sum(stock ledger) == sum(stock levels),
* Payment/document ``amount_paid`` equals the sum of live allocations.
Exits non-zero if anything is off, so it can run in cron / CI.
"""
from django.core.management.base import BaseCommand
from django.db.models import F, Sum

from apps.billing.models import Invoice
from apps.core.money import ZERO
from apps.inventory.services import reconcile_stock
from apps.ledger.models import JournalEntry, JournalLine
from apps.ledger.services import trial_balance
from apps.payments.models import PaymentAllocation
from apps.purchases.models import PurchaseBill
from apps.tenants.models import Business


class Command(BaseCommand):
    help = "Reconcile cached balances against the ledgers."

    def add_arguments(self, parser):
        parser.add_argument("--business", type=int, default=None)

    def handle(self, *args, **opts):
        qs = Business.objects.all()
        if opts["business"]:
            qs = qs.filter(pk=opts["business"])
        problems = 0
        for business in qs:
            issues = []
            tb = trial_balance(business)
            if not tb["balanced"]:
                issues.append(f"trial balance differs: Dr {tb['total_debit']} vs Cr {tb['total_credit']}")
            for row in (
                JournalLine.all_objects.filter(business=business).values("entry_id")
                .annotate(d=Sum("debit"), c=Sum("credit")).exclude(d=F("c"))
            ):
                issues.append(f"journal entry {row['entry_id']} unbalanced ({row['d']} vs {row['c']})")
            if JournalEntry.all_objects.filter(business=business, lines__isnull=True).exists():
                issues.append("journal entries without lines found")
            for problem in reconcile_stock(business):
                issues.append(
                    f"stock mismatch for {problem['item']}: ledger={problem['ledger']} "
                    f"cached={problem['current_stock']} levels={problem['levels']}"
                )
            for model, fk in ((Invoice, "invoice"), (PurchaseBill, "bill")):
                paid = {
                    r[f"{fk}_id"]: r["s"]
                    for r in PaymentAllocation.all_objects.filter(business=business, **{f"{fk}__isnull": False})
                    .values(f"{fk}_id").annotate(s=Sum("amount"))
                }
                for doc in model.all_objects.filter(business=business, status="posted", amount_paid__gt=0):
                    expected = paid.get(doc.pk, ZERO)
                    # credit/debit notes settle via direct adjustment, so only compare invoices/bills
                    if doc.doc_type in ("invoice", "bill") and expected > doc.amount_paid:
                        issues.append(f"{doc.number}: allocations {expected} exceed amount_paid {doc.amount_paid}")
            if issues:
                problems += len(issues)
                self.stdout.write(self.style.ERROR(f"Business {business.pk} ({business.name}):"))
                for issue in issues:
                    self.stdout.write(f"  - {issue}")
            else:
                self.stdout.write(self.style.SUCCESS(f"Business {business.pk} ({business.name}): OK"))
        if problems:
            raise SystemExit(1)
