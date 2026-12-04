from django.db import models

from apps.core.documents import DocumentBase, DocumentItemBase
from apps.core.models import MoneyField

BILL, DEBIT_NOTE, ORDER = "bill", "debit_note", "order"
DOC_TYPE_CHOICES = [(BILL, "Purchase Bill"), (DEBIT_NOTE, "Debit Note"), (ORDER, "Purchase Order")]


class PurchaseBill(DocumentBase):
    """Purchase document: bill, debit note (purchase return) or purchase order."""

    doc_type = models.CharField(max_length=12, choices=DOC_TYPE_CHOICES, default=BILL)
    supplier_invoice_no = models.CharField("Supplier bill no.", max_length=60, blank=True)
    supplier_invoice_date = models.DateField(null=True, blank=True)
    warehouse = models.ForeignKey("inventory.Warehouse", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    original_bill = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="debit_notes"
    )
    converted_from = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="converted_to"
    )
    itc_eligible = models.BooleanField("Input tax credit eligible", default=True)

    class Meta(DocumentBase.Meta):
        indexes = DocumentBase.Meta.indexes + [models.Index(fields=["business", "doc_type", "date"])]

    @property
    def label(self) -> str:
        return dict(DOC_TYPE_CHOICES).get(self.doc_type, "Document")


class PurchaseBillItem(DocumentItemBase):
    bill = models.ForeignKey(PurchaseBill, on_delete=models.CASCADE, related_name="items")
    landed_cost = MoneyField(help_text="Per-line cost including allocated charges, set when posted")

    class Meta(DocumentItemBase.Meta):
        indexes = [models.Index(fields=["business", "item"])]
