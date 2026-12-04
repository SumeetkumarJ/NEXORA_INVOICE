from django.db import models
from django.db.models import Q

from apps.core.gst import STATE_CHOICES
from apps.core.models import MoneyField, TenantOwnedModel

CUSTOMER, SUPPLIER, BOTH = "customer", "supplier", "both"
PARTY_TYPES = [(CUSTOMER, "Customer"), (SUPPLIER, "Supplier"), (BOTH, "Customer & Supplier")]
DR, CR = "DR", "CR"
BALANCE_TYPES = [(DR, "To Receive (Dr)"), (CR, "To Pay (Cr)")]


class Party(TenantOwnedModel):
    name = models.CharField(max_length=200)
    party_type = models.CharField(max_length=10, choices=PARTY_TYPES, default=CUSTOMER)
    category = models.CharField(max_length=60, blank=True)
    contact_person = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    gstin = models.CharField("GSTIN", max_length=15, blank=True)
    pan = models.CharField(max_length=10, blank=True)
    billing_address = models.TextField(blank=True)
    shipping_address = models.TextField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=2, choices=[("", "-")] + STATE_CHOICES, blank=True)
    pincode = models.CharField(max_length=10, blank=True)

    credit_limit = MoneyField(help_text="0 = no limit")
    credit_days = models.PositiveSmallIntegerField(default=0)

    opening_balance = MoneyField()
    opening_balance_type = models.CharField(max_length=2, choices=BALANCE_TYPES, default=DR)
    opening_balance_date = models.DateField(null=True, blank=True)

    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "parties"
        indexes = [models.Index(fields=["business", "name"]), models.Index(fields=["business", "party_type"])]
        constraints = [
            models.CheckConstraint(condition=Q(opening_balance__gte=0), name="party_opening_non_negative"),
            models.CheckConstraint(condition=Q(credit_limit__gte=0), name="party_credit_limit_non_negative"),
        ]

    def __str__(self):
        return self.name

    @property
    def is_customer(self):
        return self.party_type in (CUSTOMER, BOTH)

    @property
    def is_supplier(self):
        return self.party_type in (SUPPLIER, BOTH)
