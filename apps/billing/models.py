from django.db import models

from apps.core.documents import DocumentBase, DocumentItemBase
from apps.core.models import MoneyField

INVOICE, CREDIT_NOTE, QUOTATION = "invoice", "credit_note", "quotation"
DOC_TYPE_CHOICES = [(INVOICE, "Tax Invoice"), (CREDIT_NOTE, "Credit Note"), (QUOTATION, "Quotation")]


class Invoice(DocumentBase):
    """Sales document: invoice, credit note (sales return) or quotation."""

    doc_type = models.CharField(max_length=12, choices=DOC_TYPE_CHOICES, default=INVOICE)
    warehouse = models.ForeignKey("inventory.Warehouse", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    original_invoice = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="credit_notes",
        help_text="For credit notes: the invoice being returned against",
    )
    converted_from = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="converted_to",
        help_text="For invoices created from a quotation",
    )
    cost_of_goods = MoneyField(help_text="COGS captured when posted (for margin reports)")

    class Meta(DocumentBase.Meta):
        indexes = DocumentBase.Meta.indexes + [models.Index(fields=["business", "doc_type", "date"])]

    @property
    def label(self) -> str:
        return dict(DOC_TYPE_CHOICES).get(self.doc_type, "Document")


class InvoiceItem(DocumentItemBase):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="items")
    cost_amount = MoneyField(help_text="Cost of goods for this line when posted")

    class Meta(DocumentItemBase.Meta):
        indexes = [models.Index(fields=["business", "item"])]
