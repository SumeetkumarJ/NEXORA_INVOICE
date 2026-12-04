from decimal import Decimal

from django import forms

from apps.core.forms import DateInput, TenantForm
from apps.ledger.models import EXPENSE, Account


class ExpenseForm(TenantForm):
    date = forms.DateField(widget=DateInput())
    category = forms.ModelChoiceField(queryset=Account.objects.none())
    amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    paid_from = forms.ModelChoiceField(queryset=Account.objects.none(), label="Paid from")
    payee = forms.CharField(max_length=150, required=False)
    reference = forms.CharField(max_length=60, required=False)
    notes = forms.CharField(max_length=255, required=False)
    attachment = forms.FileField(required=False)

    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, business=business, **kwargs)
        if business is not None:
            self.fields["category"].queryset = Account.all_objects.filter(
                business=business, account_type=EXPENSE, is_group=False, is_active=True
            ).order_by("code")
            self.fields["paid_from"].queryset = Account.all_objects.filter(
                business=business, is_active=True
            ).exclude(cash_bank_kind="")
