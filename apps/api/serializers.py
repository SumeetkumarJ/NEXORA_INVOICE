from decimal import Decimal

from django.core.exceptions import ValidationError as ModelValidationError
from django.core.validators import DecimalValidator
from rest_framework import serializers

from apps.billing.models import Invoice, InvoiceItem
from apps.core.doc_pricing import LineData, price_document
from apps.core.gst import STATE_CHOICES
from apps.inventory.models import Item, Warehouse
from apps.parties.models import Party


class CustomerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Party
        fields = ("id", "name", "party_type", "email", "phone", "billing_address", "state", "gstin", "is_active")


class ItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = Item
        fields = ("id", "name", "sku", "hsn_sac", "selling_price", "gst_rate", "cess_rate",
                  "tax_inclusive", "track_inventory", "current_stock", "is_active")


class LineResult(serializers.ModelSerializer):
    class Meta:
        model = InvoiceItem
        fields = ("item_id", "description", "hsn_sac", "unit", "quantity", "rate", "discount_percent",
                  "discount_amount", "tax_rate", "cess_rate", "taxable_value", "line_total")


class InvoiceSummary(serializers.ModelSerializer):
    customer_id = serializers.IntegerField(source="party_id")
    customer_name = serializers.CharField(source="party.name")
    balance_due = serializers.DecimalField(14, 2, read_only=True)

    class Meta:
        model = Invoice
        fields = ("id", "number", "status", "customer_id", "customer_name", "date", "due_date",
                  "subtotal", "cgst", "sgst", "igst", "cess", "total_tax", "grand_total", "amount_paid", "balance_due")


class InvoiceDetail(InvoiceSummary):
    lines = LineResult(source="items", many=True, read_only=True)

    class Meta(InvoiceSummary.Meta):
        fields = InvoiceSummary.Meta.fields + ("notes", "terms", "place_of_supply", "tax_inclusive",
                    "additional_charges", "warehouse_id", "round_off", "lines")


class StrictInput(serializers.Serializer):
    def to_internal_value(self, data):
        if hasattr(data, "keys"):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError({key: "Unknown or read-only field." for key in unknown})
        return super().to_internal_value(data)


class LineInput(StrictInput):
    item_id = serializers.IntegerField(min_value=1, max_value=9223372036854775807, required=False, allow_null=True)
    description = serializers.CharField(max_length=255, required=False)
    quantity = serializers.DecimalField(14, 3, min_value=Decimal("0.001"))
    rate = serializers.DecimalField(14, 2, min_value=Decimal(0), required=False)
    tax_rate = serializers.DecimalField(5, 2, min_value=Decimal(0), max_value=Decimal(100), required=False)
    cess_rate = serializers.DecimalField(5, 2, min_value=Decimal(0), max_value=Decimal(100), required=False)
    discount_percent = serializers.DecimalField(5, 2, min_value=Decimal(0), max_value=Decimal(100), required=False)
    discount_amount = serializers.DecimalField(14, 2, min_value=Decimal(0), required=False)
    unit = serializers.CharField(max_length=10, allow_blank=True, required=False)
    hsn_sac = serializers.CharField(max_length=10, allow_blank=True, required=False)


class DraftInput(StrictInput):
    customer_id = serializers.IntegerField(min_value=1, max_value=9223372036854775807)
    date = serializers.DateField()
    due_date = serializers.DateField(required=False, allow_null=True)
    place_of_supply = serializers.ChoiceField(choices=STATE_CHOICES, required=False, allow_blank=True)
    warehouse_id = serializers.IntegerField(min_value=1, max_value=9223372036854775807, allow_null=True, required=False)
    tax_inclusive = serializers.BooleanField(required=False)
    additional_charges = serializers.DecimalField(14, 2, min_value=Decimal(0), required=False)
    notes = serializers.CharField(max_length=10000, allow_blank=True, required=False)
    terms = serializers.CharField(max_length=10000, allow_blank=True, required=False)
    lines = LineInput(many=True, allow_empty=False, max_length=200)

    def validate(self, data):
        business = self.context["business"]
        party = Party.all_objects.filter(business=business, pk=data.pop("customer_id")).exclude(party_type="supplier").first()
        if not party:
            raise serializers.ValidationError({"customer_id": "Choose a customer from this business."})
        data["party"] = party
        warehouse_id = data.pop("warehouse_id", None)
        if warehouse_id:
            warehouse = Warehouse.all_objects.filter(business=business, pk=warehouse_id).first()
            if not warehouse:
                raise serializers.ValidationError({"warehouse_id": "Choose a warehouse from this business."})
            data["warehouse"] = warehouse
        if data.get("due_date") and data["due_date"] < data["date"]:
            raise serializers.ValidationError({"due_date": "Choose the invoice date or a later date."})
        raw = data["lines"]
        ids = {row.get("item_id") for row in raw} - {None}
        items = Item.all_objects.filter(business=business, pk__in=ids).select_related("unit").in_bulk()
        lines = []
        for index, row in enumerate(raw, 1):
            item_id = row.pop("item_id", None)
            if item_id is not None:
                if item_id not in items:
                    raise serializers.ValidationError({"lines": f"Line {index}: choose an item from this business."})
                item = items[item_id]
                for key, value in (("description", item.name), ("rate", item.selling_price), ("tax_rate", item.gst_rate),
                                   ("cess_rate", item.cess_rate), ("hsn_sac", item.hsn_sac), ("unit", item.unit.symbol if item.unit else "")):
                    row.setdefault(key, value)
            elif "description" not in row or "rate" not in row:
                raise serializers.ValidationError({"lines": f"Line {index}: enter a description and rate, or select an item."})
            lines.append(LineData(item_id=item_id, **row))
        if "tax_inclusive" not in data and lines[0].item_id:
            data["tax_inclusive"] = items[lines[0].item_id].tax_inclusive
        data["lines"] = lines
        rows, totals = price_document(lines, business_state=business.state, place_of_supply=data.get("place_of_supply") or party.state or business.state,
            tax_inclusive=data.get("tax_inclusive", business.prices_tax_inclusive), additional_charges=data.get("additional_charges", 0),
            round_total=business.round_off_enabled)
        try:
            check_money = DecimalValidator(14, 2)
            for total in totals.values():
                check_money(total)
            for row in rows:
                check_money(row["line_total"])
        except ModelValidationError as exc:
            raise serializers.ValidationError({"lines": "Invoice amount exceeds the supported range."}) from exc
        return data
