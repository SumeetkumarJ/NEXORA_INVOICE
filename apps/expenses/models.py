from django.db import models
from django.db.models import Q

from apps.core.models import MoneyField, TenantOwnedModel

POSTED, VOID = "posted", "void"


class Expense(TenantOwnedModel):
    """A paid expense. The category is an Expense-type ledger account."""

    number = models.CharField(max_length=40)
    date = models.DateField()
    category = models.ForeignKey("ledger.Account", on_delete=models.PROTECT, related_name="+")
    paid_from = models.ForeignKey("ledger.Account", on_delete=models.PROTECT, related_name="+")
    amount = MoneyField()
    payee = models.CharField(max_length=150, blank=True)
    reference = models.CharField(max_length=60, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    attachment = models.FileField(upload_to="expenses/", blank=True)
    status = models.CharField(max_length=8, default=POSTED, choices=[(POSTED, "Posted"), (VOID, "Void")])
    journal_entry = models.ForeignKey("ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    voided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["business", "date"])]
        constraints = [
            models.UniqueConstraint(fields=["business", "number"], name="uniq_expense_number"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="expense_amount_positive"),
        ]

    def __str__(self):
        return f"{self.number} {self.amount}"
