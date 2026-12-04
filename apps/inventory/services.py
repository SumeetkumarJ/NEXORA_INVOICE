"""Stock engine. All quantity changes go through :func:`record_movement`.

Concurrency: the Item row is locked with ``SELECT ... FOR UPDATE`` for the whole
transaction, so movements for one item are serialised. Callers that touch several
items must lock them in ascending id order (see :func:`lock_items`).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date as date_cls
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from apps.core.costing import cost4, weighted_average, weighted_average_after_removal
from apps.core.exceptions import InsufficientStock, InvalidStateTransition, NexoraError
from apps.core.money import ZERO, money, qty
from apps.ledger.services import Line, get_account, post_journal
from apps.tenants.services import next_document_number

from .models import (
    ADJUSTMENT,
    OPENING,
    TRANSFER_IN,
    TRANSFER_OUT,
    VOID,
    Item,
    StockAdjustment,
    StockLedger,
    StockLevel,
    StockTransfer,
    Warehouse,
)


def get_default_warehouse(business) -> Warehouse:
    wh = Warehouse.all_objects.filter(business=business, is_active=True).order_by("-is_default", "id").first()
    if wh is None:
        wh = Warehouse.all_objects.create(business=business, name="Main Warehouse", is_default=True)
    return wh


def lock_items(business, item_ids) -> dict[int, Item]:
    """Lock items in ascending id order (deadlock-safe) and return them by id."""
    ids = sorted({int(i) for i in item_ids})
    items = Item.all_objects.select_for_update().filter(business=business, pk__in=ids).order_by("pk")
    found = {i.pk: i for i in items}
    missing = set(ids) - set(found)
    if missing:
        raise NexoraError("One or more items no longer exist.")
    return found


def check_availability(business, requirements: dict[int, Decimal], warehouse: Warehouse | None = None) -> None:
    """Raise InsufficientStock if any tracked item lacks the required quantity."""
    if business.allow_negative_stock or not requirements:
        return
    warehouse = warehouse or get_default_warehouse(business)
    items = lock_items(business, requirements.keys())
    levels = {
        lv.item_id: lv.quantity
        for lv in StockLevel.all_objects.filter(business=business, warehouse=warehouse, item_id__in=items.keys())
    }
    for item_id, needed in sorted(requirements.items()):
        item = items[item_id]
        if not item.track_inventory:
            continue
        available = levels.get(item_id, ZERO)
        if available < qty(needed):
            raise InsufficientStock(item.name, available, qty(needed))


@transaction.atomic
def record_movement(
    *,
    business,
    item_id: int,
    warehouse: Warehouse,
    quantity,
    movement_type: str,
    date: date_cls,
    unit_cost=None,
    source_type: str = "",
    source_id: int | None = None,
    note: str = "",
    user=None,
    allow_negative: bool | None = None,
) -> StockLedger | None:
    """Apply a signed quantity movement and append it to the stock ledger.

    Returns ``None`` for items that do not track inventory (services).
    """
    item = Item.all_objects.select_for_update().get(business=business, pk=item_id)
    if not item.track_inventory:
        return None
    change = qty(quantity)
    if change == ZERO:
        raise NexoraError("Stock movement quantity cannot be zero.")
    if allow_negative is None:
        allow_negative = business.allow_negative_stock

    level, _ = StockLevel.all_objects.select_for_update().get_or_create(
        business=business, item=item, warehouse=warehouse
    )
    if change < ZERO and not allow_negative and level.quantity + change < ZERO:
        raise InsufficientStock(item.name, level.quantity, -change)

    avg = item.avg_cost
    if change > ZERO:
        cost = cost4(unit_cost if unit_cost is not None else (avg or item.purchase_price))
        new_avg = weighted_average(item.current_stock, avg, change, cost)
    elif unit_cost is not None:
        cost = cost4(unit_cost)
        new_avg = weighted_average_after_removal(item.current_stock, avg, -change, cost)
    else:
        cost = cost4(avg or item.purchase_price)
        new_avg = avg

    balance_after = item.current_stock + change
    StockLevel.all_objects.filter(pk=level.pk).update(quantity=F("quantity") + change)
    Item.all_objects.filter(pk=item.pk).update(current_stock=F("current_stock") + change, avg_cost=new_avg)

    return StockLedger.all_objects.create(
        business=business,
        item=item,
        warehouse=warehouse,
        date=date,
        movement_type=movement_type,
        quantity=change,
        unit_cost=cost,
        value=money(change * cost),
        balance_after=balance_after,
        source_type=source_type,
        source_id=source_id,
        note=note[:255],
        created_by=user,
    )


@transaction.atomic
def reverse_source_movements(
    *,
    business,
    source_type: str,
    source_id: int,
    date: date_cls,
    user=None,
    note: str = "",
    movement_type: str = VOID,
):
    """Undo net movements created by a document (used when voiding or editing).

    Aggregates net quantity and value per (item, warehouse) so repeated edits
    followed by a void always reverse only the active net quantities. Raises if
    ``movement_type=VOID`` is called after a void reversal already exists.
    """
    if movement_type == VOID and StockLedger.all_objects.filter(
        business=business, source_type=source_type, source_id=source_id, movement_type=VOID
    ).exists():
        raise InvalidStateTransition("Stock for this document has already been reversed.")
    originals = list(
        StockLedger.all_objects.filter(business=business, source_type=source_type, source_id=source_id)
        .select_related("warehouse")
        .order_by("item_id", "warehouse_id", "id")
    )
    grouped: dict[tuple[int, int], dict] = {}
    for row in originals:
        key = (row.item_id, row.warehouse_id)
        slot = grouped.setdefault(
            key, {"warehouse": row.warehouse, "qty": ZERO, "value": ZERO, "last_cost": row.unit_cost}
        )
        slot["qty"] += row.quantity
        slot["value"] += row.value
        slot["last_cost"] = row.unit_cost

    out = []
    # Lock in item order to stay deadlock-safe.
    for (item_id, _), slot in sorted(grouped.items()):
        net_qty = qty(slot["qty"])
        if net_qty == ZERO:
            continue
        unit_cost = cost4(abs(slot["value"]) / abs(net_qty)) if slot["value"] else slot["last_cost"]
        out.append(
            record_movement(
                business=business,
                item_id=item_id,
                warehouse=slot["warehouse"],
                quantity=-net_qty,
                movement_type=movement_type,
                date=date,
                unit_cost=unit_cost,
                source_type=source_type,
                source_id=source_id,
                note=note or "Reversal",
                user=user,
                allow_negative=True,  # voiding/editing must not be blocked by later sales
            )
        )
    return out


# ------------------------------------------------------------- adjustments
@transaction.atomic
def adjust_stock(*, business, item: Item, warehouse: Warehouse, quantity_change, date: date_cls, reason: str = "", user=None):
    change = qty(quantity_change)
    if change == ZERO:
        raise NexoraError("Adjustment quantity cannot be zero.")
    number = next_document_number(business, "adjustment", date)
    adj = StockAdjustment.all_objects.create(
        business=business, number=number, date=date, item=item, warehouse=warehouse,
        quantity_change=change, reason=reason, created_by=user,
    )
    row = record_movement(
        business=business, item_id=item.pk, warehouse=warehouse, quantity=change, movement_type=ADJUSTMENT,
        date=date, source_type="stock_adjustment", source_id=adj.pk, note=reason or "Stock adjustment", user=user,
    )
    if row is None:
        raise NexoraError("Service items do not hold stock.")
    value = abs(row.value)
    inventory, shrink = get_account(business, "INVENTORY"), get_account(business, "STOCK_ADJUSTMENT")
    lines = [Line(inventory, debit=value), Line(shrink, credit=value)] if change > 0 else [
        Line(shrink, debit=value), Line(inventory, credit=value)
    ]
    if value:
        post_journal(
            business=business, date=date, lines=lines, narration=f"Stock adjustment {number}: {item.name}",
            reference=number, source_type="stock_adjustment", source_id=adj.pk, user=user,
        )
    return adj


@transaction.atomic
def transfer_stock(*, business, item: Item, from_warehouse: Warehouse, to_warehouse: Warehouse, quantity, date: date_cls, note: str = "", user=None):
    amount = qty(quantity)
    if amount <= ZERO:
        raise NexoraError("Transfer quantity must be positive.")
    if from_warehouse.pk == to_warehouse.pk:
        raise NexoraError("Source and destination warehouse must differ.")
    number = next_document_number(business, "stock_transfer", date)
    transfer = StockTransfer.all_objects.create(
        business=business, number=number, date=date, item=item, from_warehouse=from_warehouse,
        to_warehouse=to_warehouse, quantity=amount, note=note, created_by=user,
    )
    out_row = record_movement(
        business=business, item_id=item.pk, warehouse=from_warehouse, quantity=-amount, movement_type=TRANSFER_OUT,
        date=date, source_type="stock_transfer", source_id=transfer.pk, note=note or "Transfer out", user=user,
    )
    if out_row is not None:
        record_movement(
            business=business, item_id=item.pk, warehouse=to_warehouse, quantity=amount, movement_type=TRANSFER_IN,
            date=date, unit_cost=out_row.unit_cost, source_type="stock_transfer", source_id=transfer.pk,
            note=note or "Transfer in", user=user,
        )
    return transfer


# ------------------------------------------------------------- opening stock
@transaction.atomic
def sync_opening_stock(item: Item, user=None):
    """Bring the ledger in line with ``item.opening_stock`` (only before other activity)."""
    business = item.business
    if not item.track_inventory:
        return None
    applied = StockLedger.all_objects.filter(business=business, item=item, movement_type=OPENING).aggregate(
        q=Sum("quantity")
    )["q"] or ZERO
    delta = qty(item.opening_stock) - applied
    if delta == ZERO:
        return None
    if StockLedger.all_objects.filter(business=business, item=item).exclude(movement_type=OPENING).exists():
        raise NexoraError("Opening stock cannot be changed after the item has transactions. Use a stock adjustment.")
    warehouse = get_default_warehouse(business)
    today = timezone.localdate()
    row = record_movement(
        business=business, item_id=item.pk, warehouse=warehouse, quantity=delta, movement_type=OPENING, date=today,
        unit_cost=item.purchase_price if delta > 0 else None, source_type="item_opening", source_id=item.pk,
        note="Opening stock", user=user, allow_negative=True,
    )
    value = abs(row.value)
    if value:
        inventory, equity = get_account(business, "INVENTORY"), get_account(business, "OPENING_EQUITY")
        lines = [Line(inventory, debit=value), Line(equity, credit=value)] if delta > 0 else [
            Line(equity, debit=value), Line(inventory, credit=value)
        ]
        post_journal(
            business=business, date=today, lines=lines, narration=f"Opening stock - {item.name}",
            reference=f"OS-{item.pk}", source_type="item_opening", source_id=item.pk, user=user,
        )
    return row


# ------------------------------------------------------------- reconciliation
def reconcile_stock(business) -> list[dict]:
    """Return a list of mismatches between the stock ledger and cached quantities."""
    ledger = {
        r["item_id"]: r["q"] or ZERO
        for r in StockLedger.all_objects.filter(business=business).values("item_id").annotate(q=Sum("quantity"))
    }
    levels = defaultdict(lambda: ZERO)
    for r in StockLevel.all_objects.filter(business=business).values("item_id").annotate(q=Sum("quantity")):
        levels[r["item_id"]] = r["q"] or ZERO
    problems = []
    for item in Item.all_objects.filter(business=business, track_inventory=True):
        expected = ledger.get(item.pk, ZERO)
        if item.current_stock != expected or levels[item.pk] != expected:
            problems.append(
                {"item": item, "ledger": expected, "current_stock": item.current_stock, "levels": levels[item.pk]}
            )
    return problems


__all__ = [
    "check_availability", "record_movement", "reverse_source_movements", "adjust_stock",
    "transfer_stock", "sync_opening_stock", "reconcile_stock", "lock_items", "get_default_warehouse",
]
