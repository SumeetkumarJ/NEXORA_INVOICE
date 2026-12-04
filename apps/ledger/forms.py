from decimal import Decimal

from django import forms

from apps.core.forms import DateInput, TenantForm, TenantModelForm
from apps.parties.models import Party

from .models import Account


class AccountForm(TenantModelForm):
    class Meta:
        model = Account
        fields = ["code", "name", "account_type", "parent", "is_group", "cash_bank_kind", "description", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["parent"].queryset = Account.all_objects.filter(business=self.business, is_group=True)
        if self.instance.pk and self.instance.is_system:
            self.fields["account_type"].disabled = True
            self.fields["is_group"].disabled = True
            self.fields["cash_bank_kind"].disabled = True

    def clean_code(self):
        code = self.cleaned_data["code"].strip()
        qs = Account.all_objects.filter(business=self.business, code=code)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("This account code is already in use.")
        return code


class JournalHeaderForm(TenantForm):
    date = forms.DateField(widget=DateInput())
    narration = forms.CharField(max_length=255, required=False)


class JournalLineForm(TenantForm):
    account = forms.ModelChoiceField(queryset=Account.objects.none())
    party = forms.ModelChoiceField(queryset=Party.objects.none(), required=False)
    debit = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False)
    credit = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False)
    narration = forms.CharField(max_length=255, required=False)

    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, business=business, **kwargs)
        if business is not None:
            self.fields["account"].queryset = Account.all_objects.filter(
                business=business, is_group=False, is_active=True
            ).order_by("code")

    def clean(self):
        cleaned = super().clean()
        debit, credit = cleaned.get("debit") or Decimal("0"), cleaned.get("credit") or Decimal("0")
        if debit and credit:
            raise forms.ValidationError("Enter either a debit or a credit, not both.")
        if not debit and not credit:
            raise forms.ValidationError("Enter a debit or a credit amount.")
        account = cleaned.get("account")
        if account is not None and account.system_code in ("AR", "AP") and not cleaned.get("party"):
            self.add_error("party", "A party is required for receivable/payable accounts.")
        cleaned["debit"], cleaned["credit"] = debit, credit
        return cleaned
