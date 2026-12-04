from decimal import Decimal

from django import forms

from apps.core.forms import DateInput, TenantForm, TenantModelForm

from .models import Category, Item, Unit, Warehouse


class ItemForm(TenantModelForm):
    class Meta:
        model = Item
        fields = [
            "name", "item_type", "sku", "barcode", "hsn_sac", "category", "unit", "description",
            "purchase_price", "selling_price", "mrp", "gst_rate", "cess_rate", "tax_inclusive",
            "track_inventory", "opening_stock", "reorder_level", "image", "is_active",
        ]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}

    def _unique_check(self, field):
        value = self.cleaned_data.get(field, "").strip()
        if value:
            qs = Item.all_objects.filter(business=self.business, **{field: value})
            if self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise forms.ValidationError(f"Another item already uses this {field}.")
        return value

    def clean_sku(self):
        return self._unique_check("sku")

    def clean_barcode(self):
        return self._unique_check("barcode")

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("item_type") == "service":
            cleaned["track_inventory"] = False
            cleaned["opening_stock"] = 0
        return cleaned


class UnitForm(TenantModelForm):
    class Meta:
        model = Unit
        fields = ["name", "symbol"]


class CategoryForm(TenantModelForm):
    class Meta:
        model = Category
        fields = ["name"]


class WarehouseForm(TenantModelForm):
    class Meta:
        model = Warehouse
        fields = ["name", "address", "is_default", "is_active"]


class AdjustmentForm(TenantForm):
    item = forms.ModelChoiceField(queryset=Item.objects.none())
    warehouse = forms.ModelChoiceField(queryset=Warehouse.objects.none())
    quantity_change = forms.DecimalField(max_digits=14, decimal_places=3, help_text="+ to add, - to remove")
    date = forms.DateField(widget=DateInput())
    reason = forms.CharField(max_length=255, required=False)

    def clean_quantity_change(self):
        value = self.cleaned_data["quantity_change"]
        if value == 0:
            raise forms.ValidationError("Quantity cannot be zero.")
        return value

    def clean_item(self):
        item = self.cleaned_data["item"]
        if not item.track_inventory:
            raise forms.ValidationError("This item does not track inventory.")
        return item


class TransferForm(TenantForm):
    item = forms.ModelChoiceField(queryset=Item.objects.none())
    from_warehouse = forms.ModelChoiceField(queryset=Warehouse.objects.none())
    to_warehouse = forms.ModelChoiceField(queryset=Warehouse.objects.none())
    quantity = forms.DecimalField(max_digits=14, decimal_places=3, min_value=Decimal("0.001"))
    date = forms.DateField(widget=DateInput())
    note = forms.CharField(max_length=255, required=False)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("from_warehouse") and cleaned.get("from_warehouse") == cleaned.get("to_warehouse"):
            raise forms.ValidationError("Source and destination warehouse must differ.")
        return cleaned
