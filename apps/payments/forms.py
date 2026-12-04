from decimal import Decimal

from django import forms

from apps.core.forms import DateInput, TenantForm
from apps.ledger.models import Account
from apps.parties.models import Party

from .models import MODES


class PaymentForm(TenantForm):
    party = forms.ModelChoiceField(queryset=Party.objects.none())
    date = forms.DateField(widget=DateInput())
    amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    mode = forms.ChoiceField(choices=MODES)
    account = forms.ModelChoiceField(queryset=Account.objects.none(), required=False, label="Cash / bank account")
    reference = forms.CharField(max_length=60, required=False, label="Reference / cheque no.")
    notes = forms.CharField(max_length=255, required=False)
    auto_allocate = forms.BooleanField(
        required=False, initial=True, label="Apply to oldest outstanding documents first"
    )

    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, business=business, **kwargs)
        if business is not None:
            self.fields["account"].queryset = Account.all_objects.filter(
                business=business, is_active=True
            ).exclude(cash_bank_kind="")


class TransferForm(TenantForm):
    from_account = forms.ModelChoiceField(queryset=Account.objects.none())
    to_account = forms.ModelChoiceField(queryset=Account.objects.none())
    amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    date = forms.DateField(widget=DateInput())
    notes = forms.CharField(max_length=255, required=False)

    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, business=business, **kwargs)
        if business is not None:
            qs = Account.all_objects.filter(business=business, is_active=True).exclude(cash_bank_kind="")
            self.fields["from_account"].queryset = qs
            self.fields["to_account"].queryset = qs
