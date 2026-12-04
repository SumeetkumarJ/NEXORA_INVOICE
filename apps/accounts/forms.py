from django import forms
from django.contrib.auth import authenticate, get_user_model, password_validation

from apps.core.gst import STATE_CHOICES, validate_gstin

User = get_user_model()

INPUT = "w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"


class LoginForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"class": INPUT, "autofocus": True}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={"class": INPUT}))

    def __init__(self, *args, request=None, **kwargs):
        self.request = request
        self.user = None
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        email, password = cleaned.get("email"), cleaned.get("password")
        if email and password:
            self.user = authenticate(self.request, username=email.lower(), password=password)
            if self.user is None:
                raise forms.ValidationError("Invalid email or password.")
            if not self.user.is_active:
                raise forms.ValidationError("This account is disabled.")
        return cleaned


class SignupForm(forms.Form):
    """Creates the owner account and their first business in one step."""

    full_name = forms.CharField(max_length=150, widget=forms.TextInput(attrs={"class": INPUT}))
    email = forms.EmailField(widget=forms.EmailInput(attrs={"class": INPUT}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={"class": INPUT}))
    business_name = forms.CharField(max_length=200, widget=forms.TextInput(attrs={"class": INPUT}))
    state = forms.ChoiceField(choices=STATE_CHOICES, initial="27", widget=forms.Select(attrs={"class": INPUT}))
    gstin = forms.CharField(
        max_length=15, required=False, label="GSTIN (optional)", widget=forms.TextInput(attrs={"class": INPUT})
    )
    load_sample_data = forms.BooleanField(required=False, label="Load sample items and parties")

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def clean_gstin(self):
        gstin = self.cleaned_data.get("gstin", "").strip().upper()
        if gstin and not validate_gstin(gstin):
            raise forms.ValidationError("Enter a valid 15-character GSTIN.")
        return gstin

    def clean_password(self):
        password = self.cleaned_data["password"]
        password_validation.validate_password(password)
        return password
