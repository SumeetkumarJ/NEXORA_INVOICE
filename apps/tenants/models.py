from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.core.gst import STATE_CHOICES
from apps.core.models import TenantOwnedModel, TimeStampedModel
from apps.core.permissions import ROLE_CHOICES, VIEWER

# document type -> (label, default prefix)
DOC_TYPES = {
    "invoice": ("Sales Invoice", "INV"),
    "credit_note": ("Credit Note", "CN"),
    "quotation": ("Quotation", "QT"),
    "purchase_bill": ("Purchase Bill", "PB"),
    "debit_note": ("Debit Note", "DN"),
    "purchase_order": ("Purchase Order", "PO"),
    "payment_in": ("Payment Received", "RCT"),
    "payment_out": ("Payment Made", "PAY"),
    "expense": ("Expense", "EXP"),
    "journal": ("Journal Voucher", "JV"),
    "transfer": ("Fund Transfer", "TRF"),
    "adjustment": ("Stock Adjustment", "ADJ"),
    "stock_transfer": ("Stock Transfer", "STR"),
}

PLAN_CHOICES = [("free", "Free"), ("starter", "Starter"), ("pro", "Pro")]
NUMBER_SYSTEM_CHOICES = [("indian", "Indian (Lakh/Crore)"), ("international", "International (Million)")]


class Business(TimeStampedModel):
    """The tenant. Every tenant-owned row points here."""

    name = models.CharField(max_length=200)
    legal_name = models.CharField(max_length=200, blank=True)
    gstin = models.CharField("GSTIN / Tax ID", max_length=15, blank=True)
    pan = models.CharField(max_length=10, blank=True)
    address = models.TextField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=2, choices=STATE_CHOICES, default="27")
    pincode = models.CharField(max_length=10, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    logo = models.FileField(upload_to="logos/", blank=True)
    signature = models.FileField(upload_to="signatures/", blank=True)

    currency = models.CharField(max_length=3, default="INR")
    currency_symbol = models.CharField(max_length=4, default="₹")
    timezone = models.CharField(max_length=50, default="Asia/Kolkata")
    financial_year_start_month = models.PositiveSmallIntegerField(default=4)
    number_system = models.CharField(max_length=15, choices=NUMBER_SYSTEM_CHOICES, default="indian")

    # Behaviour switches
    allow_negative_stock = models.BooleanField(default=False)
    round_off_enabled = models.BooleanField(default=True)
    prices_tax_inclusive = models.BooleanField(default=False)
    books_locked_until = models.DateField(null=True, blank=True, help_text="No postings on or before this date.")

    # Document numbering
    number_format = models.CharField(max_length=60, default="{prefix}-{fy}-{seq:04d}")
    number_prefixes = models.JSONField(default=dict, blank=True)

    # Print / share
    invoice_terms = models.TextField(blank=True, default="Goods once sold will not be taken back.")
    bank_details = models.TextField(blank=True)
    upi_id = models.CharField(max_length=100, blank=True)

    plan = models.CharField(max_length=10, choices=PLAN_CHOICES, default="free")
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "businesses"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def prefix_for(self, doc_type: str) -> str:
        return (self.number_prefixes or {}).get(doc_type) or DOC_TYPES[doc_type][1]


class Membership(TimeStampedModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships")
    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=12, choices=ROLE_CHOICES, default=VIEWER)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "business"], name="uniq_membership_user_business")]

    def __str__(self):
        return f"{self.user} @ {self.business} ({self.role})"


class NumberSeries(TenantOwnedModel):
    """Gap-free counter per business / document type / financial year."""

    doc_type = models.CharField(max_length=20)
    fy_label = models.CharField(max_length=12)
    current_value = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["business", "doc_type", "fy_label"], name="uniq_number_series"),
            models.CheckConstraint(condition=Q(current_value__gte=0), name="number_series_non_negative"),
        ]

    def __str__(self):
        return f"{self.doc_type} {self.fy_label}: {self.current_value}"


class Branch(TenantOwnedModel):
    """Physical branch or location of a business."""

    name = models.CharField(_('branch name'), max_length=255)
    code = models.CharField(
        _('branch code'), max_length=20,
        help_text=_('Short code for the branch (e.g. HQ, WH-1).'),
    )

    # Address
    address_line1 = models.CharField(_('address line 1'), max_length=255, blank=True, default='')
    city = models.CharField(_('city'), max_length=100, blank=True, default='')
    state = models.CharField(_('state'), max_length=100, blank=True, default='')
    pincode = models.CharField(_('pincode'), max_length=10, blank=True, default='')

    # Contact
    phone = models.CharField(_('phone'), max_length=20, blank=True, default='')
    email = models.EmailField(_('email'), blank=True, default='')

    # Flags
    is_main = models.BooleanField(_('main branch'), default=False)
    is_active = models.BooleanField(_('active'), default=True)

    created_at = models.DateTimeField(_('created at'), auto_now_add=True)
    updated_at = models.DateTimeField(_('updated at'), auto_now=True)

    class Meta:
        db_table = 'tenancy_branch'
        ordering = ['-is_main', 'name']
        verbose_name = _('branch')
        verbose_name_plural = _('branches')
        unique_together = [('business', 'code')]
        indexes = [
            models.Index(fields=['business', 'is_active'], name='idx_branch_biz_active'),
        ]

    def __str__(self):
        return f'{self.name} ({self.code}) — {self.business}'
