from decimal import Decimal

from django import forms

from apps.billing.forms import PaymentCaptureForm, VoidForm  # noqa: F401  (re-exported for views)
from apps.core.forms import DateInput, TenantForm
from apps.core.gst import STATE_CHOICES
from apps.inventory.models import Warehouse
from apps.ledger.models import Account
from apps.parties.models import Party
from apps.payments.models import MODES

from .models import PurchaseBill


class PurchaseHeaderForm(TenantForm):
    party = forms.ModelChoiceField(queryset=Party.objects.none(), label="Supplier")
    date = forms.DateField(widget=DateInput())
    due_date = forms.DateField(widget=DateInput(), required=False)
    supplier_invoice_no = forms.CharField(max_length=60, required=False, label="Supplier bill no.")
    supplier_invoice_date = forms.DateField(widget=DateInput(), required=False, label="Supplier bill date")
    place_of_supply = forms.ChoiceField(choices=[("", "Same as supplier / business state")] + STATE_CHOICES, required=False)
    tax_inclusive = forms.BooleanField(required=False, label="Prices include tax")
    itc_eligible = forms.BooleanField(required=False, initial=True, label="Input tax credit eligible")
    additional_charges = forms.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False, label="Freight / other charges"
    )
    notes = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), required=False)
    warehouse = forms.ModelChoiceField(queryset=Warehouse.objects.none(), required=False)
    original_bill = forms.ModelChoiceField(queryset=PurchaseBill.objects.none(), required=False, widget=forms.HiddenInput())

    paid_amount = forms.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False, label="Amount paid now"
    )
    payment_mode = forms.ChoiceField(choices=MODES, required=False, initial="cash")
    payment_account = forms.ModelChoiceField(queryset=Account.objects.none(), required=False, label="Pay from")
    payment_reference = forms.CharField(max_length=60, required=False)

    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, business=business, **kwargs)
        if business is not None:
            self.fields["payment_account"].queryset = Account.all_objects.filter(
                business=business, is_active=True
            ).exclude(cash_bank_kind="")
            self.fields["original_bill"].queryset = PurchaseBill.all_objects.filter(business=business, doc_type="bill")

    def clean_additional_charges(self):
        return self.cleaned_data.get("additional_charges") or Decimal("0")

    def clean(self):
        cleaned = super().clean()
        date, due = cleaned.get("date"), cleaned.get("due_date")
        if date and due and due < date:
            self.add_error("due_date", "Due date cannot be before the document date.")
        return cleaned
