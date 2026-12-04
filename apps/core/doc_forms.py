"""Form helpers shared by the sales and purchase document screens."""
from __future__ import annotations

import re
from decimal import Decimal

from django import forms

from apps.inventory.models import Item

from .doc_pricing import LineData
from .forms import TenantForm
from .money import ZERO

ROW_RE = re.compile(r"^items-(\d+)-")
ROW_FIELDS = (
    "item", "description", "hsn_sac", "quantity", "unit", "rate",
    "discount_percent", "discount_amount", "tax_rate", "cess_rate",
)
PERCENT = dict(max_digits=5, decimal_places=2, min_value=Decimal("0"), max_value=Decimal("100"), required=False)


class LineRowForm(TenantForm):
    item = forms.ModelChoiceField(queryset=Item.objects.none(), required=False)
    description = forms.CharField(max_length=255, required=False)
    hsn_sac = forms.CharField(max_length=10, required=False)
    quantity = forms.DecimalField(max_digits=14, decimal_places=3, min_value=Decimal("0.001"))
    unit = forms.CharField(max_length=10, required=False)
    rate = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"))
    discount_percent = forms.DecimalField(**PERCENT)
    discount_amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False)
    tax_rate = forms.DecimalField(**PERCENT)
    cess_rate = forms.DecimalField(**PERCENT)

    def clean(self):
        cleaned = super().clean()
        item = cleaned.get("item")
        if item is not None:
            cleaned["description"] = cleaned.get("description") or item.name
            cleaned["unit"] = cleaned.get("unit") or item.unit.symbol
            cleaned["hsn_sac"] = cleaned.get("hsn_sac") or item.hsn_sac
        elif not cleaned.get("description"):
            self.add_error("description", "Choose an item or type a description.")
        return cleaned

    def to_line_data(self) -> LineData:
        c = self.cleaned_data
        item = c.get("item")
        return LineData(
            item_id=item.pk if item else None,
            description=c["description"],
            quantity=c["quantity"],
            rate=c["rate"],
            unit=c.get("unit", ""),
            hsn_sac=c.get("hsn_sac", ""),
            discount_percent=c.get("discount_percent") or ZERO,
            discount_amount=c.get("discount_amount") or ZERO,
            tax_rate=c.get("tax_rate") or ZERO,
            cess_rate=c.get("cess_rate") or ZERO,
        )


def row_indices(data) -> list[int]:
    found: set[int] = set()
    for key in data:
        match = ROW_RE.match(key)
        if match:
            found.add(int(match.group(1)))
    return sorted(found)


def plain_number(value) -> str:
    """Decimal -> '12.5' (never scientific notation, no trailing zeros)."""
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _is_blank(data, prefix: str) -> bool:
    """A row the user never touched (no item, description, or quantity)."""
    return not any(str(data.get(f"{prefix}-{f}", "")).strip() for f in ("item", "description", "quantity"))


def parse_line_rows(data, business):
    """Parse ``items-<i>-<field>`` POST keys (gaps in <i> are fine).

    Returns ``(lines, rows, ok)`` where ``rows`` is a list of dicts ready to render
    (values + per-field errors) and ``ok`` says whether every non-blank row is valid.
    """
    lines: list[LineData] = []
    rows: list[dict] = []
    ok = True
    for idx in row_indices(data):
        prefix = f"items-{idx}"
        if _is_blank(data, prefix):
            continue
        form = LineRowForm(data, prefix=prefix, business=business)
        row = {f: data.get(f"{prefix}-{f}", "") for f in ROW_FIELDS}
        row["index"] = idx
        if form.is_valid():
            lines.append(form.to_line_data())
        else:
            ok = False
            row["errors"] = {k: " ".join(v) for k, v in form.errors.items()}
        rows.append(row)
    return lines, rows, ok


def rows_from_items(items) -> list[dict]:
    """Saved document items -> render dicts (for the edit screen)."""
    out = []
    for idx, it in enumerate(items):
        out.append(
            {
                "index": idx,
                "item": it.item_id or "",
                "description": it.description,
                "hsn_sac": it.hsn_sac,
                "quantity": plain_number(it.quantity),
                "unit": it.unit,
                "rate": it.rate,
                "discount_percent": it.discount_percent,
                "discount_amount": it.discount_amount,
                "tax_rate": it.tax_rate,
                "cess_rate": it.cess_rate,
            }
        )
    return out


def build_doc_cfg(form, business, parties, received_field: str = "received_amount") -> dict:
    """Initial state for the Alpine ``docForm`` component (JSON-serialised in the template)."""

    def truthy(value) -> bool:
        return str(value).lower() in {"true", "on", "1", "yes"}

    party_value = str(form["party"].value() or "")
    party_state = next((p.state for p in parties if str(p.pk) == party_value), "")
    return {
        "inclusive": truthy(form["tax_inclusive"].value()),
        "partyState": party_state,
        "pos": form["place_of_supply"].value() or "",
        "businessState": business.state,
        "charges": str(form["additional_charges"].value() or "0"),
        "roundTotal": business.round_off_enabled,
        "system": business.number_system,
        "received": str(form[received_field].value() or "0"),
    }
