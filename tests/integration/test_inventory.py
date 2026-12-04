from decimal import Decimal as D

import pytest

from apps.core.exceptions import InsufficientStock, NexoraError
from apps.inventory.models import Item, StockLedger, StockLevel, Warehouse
from apps.inventory.services import (
    adjust_stock,
    get_default_warehouse,
    reconcile_stock,
    record_movement,
    sync_opening_stock,
    transfer_stock,
)
from apps.ledger.services import account_ledger, get_account, trial_balance
from tests.factories import TODAY, make_item

pytestmark = pytest.mark.django_db


def test_opening_stock_creates_ledger_level_and_journal(business, owner):
    item = make_item(business, "Widget", buy="25", stock="40", user=owner)
    assert item.current_stock == D("40.000") and item.avg_cost == D("25.0000")
    assert StockLedger.all_objects.filter(item=item, movement_type="opening").count() == 1
    assert StockLevel.all_objects.get(item=item).quantity == D("40.000")
    assert account_ledger(business, get_account(business, "INVENTORY"))["closing"] == D("1000.00")
    assert trial_balance(business)["balanced"]


def test_opening_stock_edit_adjusts_by_delta_only_before_activity(business, owner):
    item = make_item(business, "Widget", buy="10", stock="5", user=owner)
    item.opening_stock = D("8")
    item.save()
    sync_opening_stock(item, owner)
    item.refresh_from_db()
    assert item.current_stock == D("8.000")
    record_movement(business=business, item_id=item.pk, warehouse=get_default_warehouse(business), quantity=D("-1"),
                    movement_type="sale", date=TODAY)
    item.opening_stock = D("20")
    item.save()
    with pytest.raises(NexoraError):
        sync_opening_stock(item, owner)


def test_movements_never_allow_zero_or_overdraw(business, owner):
    item = make_item(business, "Widget", stock="3", user=owner)
    wh = get_default_warehouse(business)
    with pytest.raises(NexoraError):
        record_movement(business=business, item_id=item.pk, warehouse=wh, quantity=D("0"), movement_type="adjustment", date=TODAY)
    with pytest.raises(InsufficientStock):
        record_movement(business=business, item_id=item.pk, warehouse=wh, quantity=D("-4"), movement_type="sale", date=TODAY)


def test_stock_ledger_rows_are_append_only(business, owner):
    item = make_item(business, "Widget", stock="3", user=owner)
    row = StockLedger.all_objects.filter(item=item).first()
    row.quantity = D("99")
    from apps.core.exceptions import ImmutableRecord

    with pytest.raises(ImmutableRecord):
        row.save()
    with pytest.raises(ImmutableRecord):
        StockLedger.all_objects.filter(item=item).update(quantity=D("1"))


def test_adjustment_posts_inventory_and_shrinkage(business, owner):
    item = make_item(business, "Widget", buy="10", stock="10", user=owner)
    wh = get_default_warehouse(business)
    adjust_stock(business=business, item=item, warehouse=wh, quantity_change=D("-2"), date=TODAY, reason="Damaged", user=owner)
    item.refresh_from_db()
    assert item.current_stock == D("8.000")
    assert account_ledger(business, get_account(business, "STOCK_ADJUSTMENT"))["closing"] == D("20.00")
    assert account_ledger(business, get_account(business, "INVENTORY"))["closing"] == D("80.00")
    adjust_stock(business=business, item=item, warehouse=wh, quantity_change=D("1"), date=TODAY, user=owner)
    assert account_ledger(business, get_account(business, "STOCK_ADJUSTMENT"))["closing"] == D("10.00")
    assert trial_balance(business)["balanced"] and reconcile_stock(business) == []


def test_transfer_moves_quantity_between_warehouses_without_journal(business, owner):
    item = make_item(business, "Widget", stock="10", user=owner)
    main = get_default_warehouse(business)
    branch = Warehouse.all_objects.create(business=business, name="Branch")
    before = account_ledger(business, get_account(business, "INVENTORY"))["closing"]
    transfer_stock(business=business, item=item, from_warehouse=main, to_warehouse=branch, quantity=D("4"), date=TODAY, user=owner)
    assert StockLevel.all_objects.get(item=item, warehouse=main).quantity == D("6.000")
    assert StockLevel.all_objects.get(item=item, warehouse=branch).quantity == D("4.000")
    item.refresh_from_db()
    assert item.current_stock == D("10.000")
    assert account_ledger(business, get_account(business, "INVENTORY"))["closing"] == before
    with pytest.raises(InsufficientStock):
        transfer_stock(business=business, item=item, from_warehouse=branch, to_warehouse=main, quantity=D("5"), date=TODAY)
    with pytest.raises(NexoraError):
        transfer_stock(business=business, item=item, from_warehouse=main, to_warehouse=main, quantity=D("1"), date=TODAY)
    assert reconcile_stock(business) == []


def test_reconcile_detects_tampering(business, owner):
    item = make_item(business, "Widget", stock="10", user=owner)
    Item.all_objects.filter(pk=item.pk).update(current_stock=D("11"))
    problems = reconcile_stock(business)
    assert len(problems) == 1 and problems[0]["ledger"] == D("10.000")


def test_low_stock_flag(business, owner):
    item = make_item(business, "Widget", stock="3", reorder="5", user=owner)
    assert item.is_low_stock
    item2 = make_item(business, "Gadget", stock="30", reorder="5", user=owner)
    assert not item2.is_low_stock
