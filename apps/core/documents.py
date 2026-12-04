"""Abstract header / line models shared by sales and purchase documents."""
from __future__ import annotations

from django.db import models
from django.db.models import F, Q

from apps.core.gst import STATE_CHOICES

from .models import MoneyField, QuantityField, RateField, TenantOwnedModel

DRAFT, POSTED, VOID, CONVERTED = "draft", "posted", "void", "converted"
STATUS_CHOICES = [(DRAFT, "Draft"), (POSTED, "Posted"), (VOID, "Void"), (CONVERTED, "Converted")]


class DocumentBase(TenantOwnedModel):
    party = models.ForeignKey("parties.Party", on_delete=models.PROTECT, related_name="+")
    number = models.CharField(max_length=40, blank=True, db_index=True)
    date = models.DateField()
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=DRAFT)
    place_of_supply = models.CharField(max_length=2, choices=[("", "-")] + STATE_CHOICES, blank=True)
    tax_inclusive = models.BooleanField(default=False)

    additional_charges = MoneyField()
    subtotal = MoneyField(help_text="Taxable value after discounts")
    total_discount = MoneyField()
    cgst = MoneyField()
    sgst = MoneyField()
    igst = MoneyField()
    cess = MoneyField()
    total_tax = MoneyField()
    round_off = MoneyField()
    grand_total = MoneyField()
    amount_paid = MoneyField()

    notes = models.TextField(blank=True)
    terms = models.TextField(blank=True)
    journal_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    void_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        abstract = True
        ordering = ["-date", "-id"]
        indexes = [
            models.Index(fields=["business", "date"]),
            models.Index(fields=["business", "party"]),
            models.Index(fields=["business", "status"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["business", "number"],
                condition=~Q(number=""),
                name="%(app_label)s_%(class)s_uniq_number",
            ),
            models.CheckConstraint(
                condition=Q(grand_total__gte=0, amount_paid__gte=0, subtotal__gte=0),
                name="%(app_label)s_%(class)s_amounts_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(amount_paid__lte=F("grand_total")),
                name="%(app_label)s_%(class)s_paid_not_above_total",
            ),
        ]

    def __str__(self):
        return self.number or f"Draft #{self.pk}"

    @property
    def balance_due(self):
        return self.grand_total - self.amount_paid

    @property
    def payment_status(self) -> str:
        if self.status != POSTED:
            return ""
        if self.amount_paid <= 0:
            return "unpaid"
        return "paid" if self.amount_paid >= self.grand_total else "partial"

    @property
    def is_editable(self) -> bool:
        return self.status == DRAFT


class DocumentItemBase(TenantOwnedModel):
    item = models.ForeignKey("inventory.Item", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    description = models.CharField(max_length=255)
    hsn_sac = models.CharField(max_length=10, blank=True)
    quantity = QuantityField()
    unit = models.CharField(max_length=10, blank=True)
    rate = MoneyField()
    discount_percent = RateField()
    discount_amount = MoneyField()
    tax_rate = RateField()
    cess_rate = RateField()
    taxable_value = MoneyField()
    cgst = MoneyField()
    sgst = MoneyField()
    igst = MoneyField()
    cess = MoneyField()
    line_total = MoneyField()
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        abstract = True
        ordering = ["position", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0, rate__gte=0), name="%(app_label)s_%(class)s_qty_rate_valid"
            ),
            models.CheckConstraint(
                condition=Q(discount_percent__gte=0, discount_percent__lte=100),
                name="%(app_label)s_%(class)s_discount_range",
            ),
        ]

    def __str__(self):
        return f"{self.description} x {self.quantity}"
