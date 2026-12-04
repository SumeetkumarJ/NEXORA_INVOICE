from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from apps.core.crud import Column, CrudConfig, build_crud
from apps.core.exceptions import NexoraError
from apps.core.permissions import require_perm

from .forms import AdjustmentForm, CategoryForm, ItemForm, TransferForm, UnitForm, WarehouseForm
from .models import Category, Item, StockAdjustment, StockLedger, StockTransfer, Unit, Warehouse
from .services import adjust_stock, sync_opening_stock, transfer_stock


def _item_after_save(obj, form, request, created):
    if created or "opening_stock" in form.changed_data or "track_inventory" in form.changed_data:
        sync_opening_stock(obj, request.user)


item_config = CrudConfig(
    model=Item,
    form_class=ItemForm,
    title="Item",
    plural_title="Items",
    url_ns="inventory:items",
    view_perm="items.view",
    manage_perm="items.manage",
    columns=[
        Column("Name", "name", "link"),
        Column("SKU", "sku"),
        Column("HSN/SAC", "hsn_sac"),
        Column("Unit", "unit"),
        Column("Stock", "current_stock", "qty", "right"),
        Column("Sale price", "selling_price", "money", "right"),
        Column("GST %", "gst_rate", "text", "right"),
        Column("Active", "is_active", "bool"),
    ],
    search_fields=["name", "sku", "barcode", "hsn_sac"],
    filters={"type": "item_type", "active": "is_active"},
    select_related=("unit", "category"),
    ordering=("name",),
    after_save=_item_after_save,
)
item_views = build_crud(item_config)

unit_views = build_crud(
    CrudConfig(
        model=Unit, form_class=UnitForm, title="Unit", plural_title="Units", url_ns="inventory:units",
        view_perm="items.view", manage_perm="items.manage",
        columns=[Column("Name", "name", "link"), Column("Symbol", "symbol")],
        search_fields=["name", "symbol"], ordering=("name",),
    )
)
category_views = build_crud(
    CrudConfig(
        model=Category, form_class=CategoryForm, title="Category", plural_title="Categories",
        url_ns="inventory:categories", view_perm="items.view", manage_perm="items.manage",
        columns=[Column("Name", "name", "link")], search_fields=["name"], ordering=("name",),
    )
)
warehouse_views = build_crud(
    CrudConfig(
        model=Warehouse, form_class=WarehouseForm, title="Warehouse", plural_title="Warehouses",
        url_ns="inventory:warehouses", view_perm="items.view", manage_perm="items.manage",
        columns=[
            Column("Name", "name", "link"), Column("Address", "address"),
            Column("Default", "is_default", "bool"), Column("Active", "is_active", "bool"),
        ],
        search_fields=["name"], ordering=("-is_default", "name"),
    )
)


@require_GET
@require_perm("items.view")
def item_search(request):
    """HTMX autocomplete used by invoice / bill rows."""
    query = request.GET.get("q", "").strip()
    mode = request.GET.get("mode", "sale")
    index = request.GET.get("index", "0")
    items = Item.all_objects.filter(business=request.business, is_active=True).select_related("unit")
    if query:
        items = items.filter(Q(name__icontains=query) | Q(sku__icontains=query) | Q(barcode=query) | Q(hsn_sac__startswith=query))
    return render(
        request, "inventory/_item_results.html", {"items": items.order_by("name")[:15], "mode": mode, "index": index}
    )


@require_perm("items.view")
def stock_ledger(request, pk):
    item = get_object_or_404(Item.all_objects.filter(business=request.business), pk=pk)
    rows = StockLedger.all_objects.filter(business=request.business, item=item).select_related("warehouse").order_by("-date", "-id")
    page = Paginator(rows, 50).get_page(request.GET.get("page"))
    return render(request, "inventory/stock_ledger.html", {"item": item, "page": page})


@require_perm("items.view")
def low_stock(request):
    items = (
        Item.all_objects.filter(business=request.business, track_inventory=True, is_active=True, reorder_level__gt=0)
        .filter(current_stock__lte=F("reorder_level"))
        .select_related("unit")
        .order_by("name")
    )
    return render(request, "inventory/low_stock.html", {"items": items})


@require_perm("items.view")
def adjustments(request):
    rows = StockAdjustment.all_objects.filter(business=request.business).select_related("item", "warehouse")[:100]
    transfers = StockTransfer.all_objects.filter(business=request.business).select_related(
        "item", "from_warehouse", "to_warehouse"
    )[:100]
    return render(request, "inventory/adjustments.html", {"rows": rows, "transfers": transfers})


@require_perm("stock.manage")
@require_http_methods(["GET", "POST"])
def adjustment_create(request):
    form = AdjustmentForm(
        request.POST or None, business=request.business, initial={"date": timezone.localdate()}
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            with transaction.atomic():
                adjust_stock(
                    business=request.business, item=data["item"], warehouse=data["warehouse"],
                    quantity_change=data["quantity_change"], date=data["date"], reason=data["reason"], user=request.user,
                )
        except NexoraError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Stock adjusted.")
            return redirect("inventory:adjustments")
    return render(request, "inventory/stock_form.html", {"form": form, "title": "Stock Adjustment"})


@require_perm("stock.manage")
@require_http_methods(["GET", "POST"])
def transfer_create(request):
    form = TransferForm(request.POST or None, business=request.business, initial={"date": timezone.localdate()})
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            with transaction.atomic():
                transfer_stock(
                    business=request.business, item=data["item"], from_warehouse=data["from_warehouse"],
                    to_warehouse=data["to_warehouse"], quantity=data["quantity"], date=data["date"],
                    note=data["note"], user=request.user,
                )
        except NexoraError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Stock transferred.")
            return redirect("inventory:adjustments")
    return render(request, "inventory/stock_form.html", {"form": form, "title": "Stock Transfer"})
