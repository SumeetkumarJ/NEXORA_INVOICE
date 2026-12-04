from django import forms

BASE_INPUT = (
    "w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm "
    "focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500"
)
CHECKBOX = "h-4 w-4 rounded border-slate-300 text-indigo-600"


def style_widget(field: forms.Field) -> None:
    widget = field.widget
    if isinstance(widget, forms.HiddenInput):
        return
    if isinstance(widget, forms.CheckboxInput):
        widget.attrs.setdefault("class", CHECKBOX)
        return
    widget.attrs.setdefault("class", BASE_INPUT)
    if isinstance(widget, forms.Textarea):
        widget.attrs.setdefault("rows", 3)


def _field_names(model) -> set[str]:
    return {f.name for f in model._meta.get_fields()}


def scoped_queryset(model, business, *, active_only=True, include_pk=None):
    """Unfiltered-manager queryset restricted to ``business`` (and active rows)."""
    if business is None:
        return model.all_objects.none()
    qs = model.all_objects.filter(business=business)
    if active_only and "is_active" in _field_names(model):
        from django.db.models import Q

        cond = Q(is_active=True)
        if include_pk:
            cond |= Q(pk=include_pk)
        qs = qs.filter(cond)
    return qs


class TenantFormMixin:
    """Styles widgets and re-scopes every ModelChoiceField to ``business``.

    Re-scoping is required, not cosmetic: querysets created at import time were
    built by the fail-closed tenant manager and would be permanently empty.
    """

    def _init_tenant_form(self, business):
        self.business = business
        instance = getattr(self, "instance", None)
        for name, field in self.fields.items():
            style_widget(field)
            if isinstance(field, forms.ModelChoiceField):
                model = field.queryset.model
                if "business" in _field_names(model):
                    current = getattr(instance, f"{name}_id", None) if instance is not None else None
                    field.queryset = scoped_queryset(model, business, include_pk=current)


class TenantModelForm(TenantFormMixin, forms.ModelForm):
    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._init_tenant_form(business)


class TenantForm(TenantFormMixin, forms.Form):
    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._init_tenant_form(business)


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        kwargs.setdefault("format", "%Y-%m-%d")
        super().__init__(**kwargs)
