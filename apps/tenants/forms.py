from django import forms

from apps.core.forms import DateInput, style_widget
from apps.core.gst import STATE_CHOICES, validate_gstin
from apps.core.numbering import format_document_number
from apps.core.permissions import ROLE_CHOICES

from .models import DOC_TYPES, Business


class BusinessForm(forms.ModelForm):
    class Meta:
        model = Business
        fields = [
            "name", "legal_name", "gstin", "pan", "address", "city", "state", "pincode", "phone", "email",
            "logo", "signature", "currency", "currency_symbol", "financial_year_start_month", "number_system",
            "allow_negative_stock", "round_off_enabled", "prices_tax_inclusive", "books_locked_until",
            "number_format", "invoice_terms", "bank_details", "upi_id",
        ]
        widgets = {
            "address": forms.Textarea(attrs={"rows": 2}),
            "invoice_terms": forms.Textarea(attrs={"rows": 3}),
            "bank_details": forms.Textarea(attrs={"rows": 3}),
            "books_locked_until": DateInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, prefix in ((d, DOC_TYPES[d][1]) for d in DOC_TYPES):
            current = (self.instance.number_prefixes or {}).get(name, prefix) if self.instance.pk else prefix
            self.fields[f"prefix_{name}"] = forms.CharField(
                max_length=8, required=False, initial=current, label=f"{DOC_TYPES[name][0]} prefix"
            )
        for field in self.fields.values():
            style_widget(field)

    def clean_gstin(self):
        gstin = self.cleaned_data.get("gstin", "").strip().upper()
        if gstin and not validate_gstin(gstin):
            raise forms.ValidationError("Enter a valid 15-character GSTIN.")
        return gstin

    def clean_financial_year_start_month(self):
        month = self.cleaned_data["financial_year_start_month"]
        if not 1 <= month <= 12:
            raise forms.ValidationError("Month must be between 1 and 12.")
        return month

    def clean_number_format(self):
        fmt = self.cleaned_data["number_format"]
        try:
            sample = format_document_number(fmt, "INV", "2026-27", 1)
        except (KeyError, IndexError, ValueError) as exc:
            raise forms.ValidationError("Use only {prefix}, {fy} and {seq} (e.g. {prefix}-{fy}-{seq:04d}).") from exc
        if "{seq" not in fmt:
            raise forms.ValidationError("The number format must contain {seq}.")
        if len(sample) > 40:
            raise forms.ValidationError("Format is too long.")
        return fmt

    def save(self, commit=True):
        obj = super().save(commit=False)
        prefixes = dict(obj.number_prefixes or {})
        for name in DOC_TYPES:
            value = self.cleaned_data.get(f"prefix_{name}", "").strip().upper()
            if value and value != DOC_TYPES[name][1]:
                prefixes[name] = value
            else:
                prefixes.pop(name, None)
        obj.number_prefixes = prefixes
        if commit:
            obj.save()
        return obj


class NewBusinessForm(forms.Form):
    name = forms.CharField(max_length=200)
    state = forms.ChoiceField(choices=STATE_CHOICES, initial="27")
    gstin = forms.CharField(max_length=15, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            style_widget(field)

    def clean_gstin(self):
        gstin = self.cleaned_data.get("gstin", "").strip().upper()
        if gstin and not validate_gstin(gstin):
            raise forms.ValidationError("Enter a valid 15-character GSTIN.")
        return gstin


class AddMemberForm(forms.Form):
    email = forms.EmailField()
    role = forms.ChoiceField(choices=[c for c in ROLE_CHOICES if c[0] != "owner"])

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            style_widget(field)
