from decimal import Decimal

from django.db import models
from django.db.models import Q

from apps.core.models import MoneyField, TenantOwnedModel

IN, OUT = "in", "out"
DIRECTIONS = [(IN, "Received"), (OUT, "Paid")]
MODES = [
    ("cash", "Cash"), ("upi", "UPI"), ("card", "Card"), ("bank", "Bank Transfer"),
    ("cheque", "Cheque"), ("other", "Other"),
]
POSTED, VOID = "posted", "void"


class Payment(TenantOwnedModel):
    number = models.CharField(max_length=40)
    direction = models.CharField(max_length=3, choices=DIRECTIONS)
    party = models.ForeignKey("parties.Party", on_delete=models.PROTECT, related_name="payments")
    date = models.DateField()
    amount = MoneyField()
    mode = models.CharField(max_length=10, choices=MODES, default="cash")
    account = models.ForeignKey("ledger.Account", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField("Reference / cheque no.", max_length=60, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=8, default=POSTED, choices=[(POSTED, "Posted"), (VOID, "Void")])
    journal_entry = models.ForeignKey("ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    voided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["business", "date"]), models.Index(fields=["business", "party"])]
        constraints = [
            models.UniqueConstraint(fields=["business", "number"], name="uniq_payment_number"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="payment_amount_positive"),
        ]

    def __str__(self):
        return f"{self.number} {self.amount}"

    @property
    def allocated(self):
        # all_objects: must not depend on the request-scoped tenant context.
        total = PaymentAllocation.all_objects.filter(payment=self).aggregate(s=models.Sum("amount"))["s"]
        return total or Decimal("0")

    @property
    def unallocated(self):
        return self.amount - self.allocated


class PaymentAllocation(TenantOwnedModel):
    """Applies part of a payment to one sales invoice OR one purchase bill."""

    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="allocations")
    invoice = models.ForeignKey("billing.Invoice", null=True, blank=True, on_delete=models.PROTECT, related_name="allocations")
    bill = models.ForeignKey("purchases.PurchaseBill", null=True, blank=True, on_delete=models.PROTECT, related_name="allocations")
    amount = MoneyField()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="allocation_amount_positive"),
            models.CheckConstraint(
                condition=(Q(invoice__isnull=False, bill__isnull=True) | Q(invoice__isnull=True, bill__isnull=False)),
                name="allocation_exactly_one_document",
            ),
        ]
