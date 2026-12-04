from django.db import models
from django.db.models import Q

from apps.core.models import AppendOnlyModel, MoneyField, TenantOwnedModel

ASSET, LIABILITY, EQUITY, INCOME, EXPENSE = "asset", "liability", "equity", "income", "expense"

ACCOUNT_TYPES = [
    (ASSET, "Asset"),
    (LIABILITY, "Liability"),
    (EQUITY, "Equity"),
    (INCOME, "Income"),
    (EXPENSE, "Expense"),
]
DEBIT_NORMAL = {ASSET, EXPENSE}


class Account(TenantOwnedModel):
    code = models.CharField(max_length=10)
    name = models.CharField(max_length=150)
    account_type = models.CharField(max_length=10, choices=ACCOUNT_TYPES)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children")
    is_group = models.BooleanField(default=False, help_text="Group accounts organise others and cannot be posted to.")
    system_code = models.CharField(max_length=30, blank=True, help_text="Stable key used by the posting engine.")
    is_system = models.BooleanField(default=False)
    cash_bank_kind = models.CharField(
        max_length=4, blank=True, choices=[("", "-"), ("cash", "Cash"), ("bank", "Bank")]
    )
    is_active = models.BooleanField(default=True)
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(fields=["business", "code"], name="uniq_account_code"),
            models.UniqueConstraint(
                fields=["business", "system_code"],
                condition=~Q(system_code=""),
                name="uniq_account_system_code",
            ),
        ]

    def __str__(self):
        return f"{self.code} · {self.name}"

    @property
    def is_debit_normal(self) -> bool:
        return self.account_type in DEBIT_NORMAL


class JournalEntry(AppendOnlyModel):
    """Immutable voucher header. Corrections are made by posting a reversal."""

    date = models.DateField(db_index=True)
    reference = models.CharField(max_length=60, blank=True, help_text="Source document number")
    narration = models.CharField(max_length=255, blank=True)
    source_type = models.CharField(max_length=30, blank=True)
    source_id = models.PositiveBigIntegerField(null=True, blank=True)
    reverses = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversal"
    )

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name_plural = "journal entries"
        indexes = [
            models.Index(fields=["business", "date"]),
            models.Index(fields=["business", "source_type", "source_id"]),
        ]

    def __str__(self):
        return f"JE#{self.pk} {self.date} {self.reference}"

    @property
    def is_reversal(self) -> bool:
        return self.reverses_id is not None


class JournalLine(AppendOnlyModel):
    entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="lines")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="lines")
    party = models.ForeignKey("parties.Party", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    date = models.DateField(help_text="Denormalised from the entry for fast reporting.")
    debit = MoneyField()
    credit = MoneyField()
    narration = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        indexes = [
            models.Index(fields=["business", "account", "date"]),
            models.Index(fields=["business", "party", "date"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(Q(debit__gt=0, credit=0) | Q(debit=0, credit__gt=0)),
                name="journal_line_one_sided_positive",
            ),
        ]

    def __str__(self):
        return f"{self.account} Dr {self.debit} Cr {self.credit}"
