from decimal import Decimal

from django import forms

from apps.core.documents import POSTED
from apps.core.forms import DateInput, TenantForm
from apps.core.gst import STATE_CHOICES
from apps.inventory.models import Warehouse
from apps.ledger.models import Account
from apps.parties.models import Party
from apps.payments.models import MODES

from .models import Invoice


class DocumentHeaderForm(TenantForm):
    party = forms.ModelChoiceField(queryset=Party.objects.none())
    number = forms.CharField(
        max_length=40,
        required=False,
        label="Invoice no.",
        widget=forms.TextInput(attrs={"placeholder": "Auto-generated if blank"}),
    )
    date = forms.DateField(widget=DateInput())
    due_date = forms.DateField(widget=DateInput(), required=False)
    place_of_supply = forms.ChoiceField(choices=[("", "Same as party / business state")] + STATE_CHOICES, required=False)
    tax_inclusive = forms.BooleanField(required=False, label="Prices include tax")
    additional_charges = forms.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False, label="Additional charges"
    )
    notes = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), required=False)
    terms = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), required=False)
    warehouse = forms.ModelChoiceField(queryset=Warehouse.objects.none(), required=False)
    original_invoice = forms.ModelChoiceField(queryset=Invoice.objects.none(), required=False, widget=forms.HiddenInput())

    # Counter payment captured when saving
    received_amount = forms.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False, label="Amount received now"
    )
    payment_mode = forms.ChoiceField(choices=MODES, required=False, initial="cash")
    payment_account = forms.ModelChoiceField(queryset=Account.objects.none(), required=False, label="Deposit to")
    payment_reference = forms.CharField(max_length=60, required=False, label="Reference / cheque no.")

    def __init__(self, *args, business=None, invoice=None, **kwargs):
        super().__init__(*args, business=business, **kwargs)
        self.invoice = invoice
        if business is not None:
            self.fields["payment_account"].queryset = Account.all_objects.filter(
                business=business, is_active=True
            ).exclude(cash_bank_kind="")
            self.fields["original_invoice"].queryset = Invoice.all_objects.filter(business=business, doc_type="invoice")

    def clean_number(self):
        number = (self.cleaned_data.get("number") or "").strip()
        if self.invoice is not None and self.invoice.status == POSTED and not number:
            raise forms.ValidationError("Invoice no. cannot be blank on a saved document.")
        if number and self.business is not None:
            qs = Invoice.all_objects.filter(business=self.business, number=number)
            if self.invoice is not None:
                qs = qs.exclude(pk=self.invoice.pk)
            if qs.exists():
                raise forms.ValidationError("This invoice no. is already in use.")
        return number

    def clean_additional_charges(self):
        return self.cleaned_data.get("additional_charges") or Decimal("0")

    def clean(self):
        cleaned = super().clean()
        date, due = cleaned.get("date"), cleaned.get("due_date")
        if date and due and due < date:
            self.add_error("due_date", "Due date cannot be before the document date.")
        return cleaned


class PaymentCaptureForm(TenantForm):
    """Record a payment against a posted document."""

    amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    date = forms.DateField(widget=DateInput())
    mode = forms.ChoiceField(choices=MODES)
    account = forms.ModelChoiceField(queryset=Account.objects.none(), required=False, label="Deposit to / Pay from")
    reference = forms.CharField(max_length=60, required=False)

    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, business=business, **kwargs)
        if business is not None:
            self.fields["account"].queryset = Account.all_objects.filter(
                business=business, is_active=True
            ).exclude(cash_bank_kind="")


class VoidForm(forms.Form):
    reason = forms.CharField(max_length=255, required=False)
