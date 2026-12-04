from django import forms

from apps.core.forms import DateInput, TenantModelForm
from apps.core.gst import validate_gstin

from .models import Party


class PartyForm(TenantModelForm):
    class Meta:
        model = Party
        fields = [
            "name", "party_type", "category", "contact_person", "phone", "email", "gstin", "pan",
            "billing_address", "shipping_address", "city", "state", "pincode",
            "credit_limit", "credit_days", "opening_balance", "opening_balance_type",
            "opening_balance_date", "notes", "is_active",
        ]
        widgets = {
            "billing_address": forms.Textarea(attrs={"rows": 2}),
            "shipping_address": forms.Textarea(attrs={"rows": 2}),
            "notes": forms.Textarea(attrs={"rows": 2}),
            "opening_balance_date": DateInput(),
        }

    def clean_gstin(self):
        gstin = self.cleaned_data.get("gstin", "").strip().upper()
        if gstin and not validate_gstin(gstin):
            raise forms.ValidationError("Enter a valid 15-character GSTIN.")
        return gstin

    def clean_pan(self):
        return self.cleaned_data.get("pan", "").strip().upper()

    def clean(self):
        cleaned = super().clean()
        gstin = cleaned.get("gstin")
        if gstin and not cleaned.get("state"):
            cleaned["state"] = gstin[:2]
        return cleaned
