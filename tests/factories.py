"""Tiny helpers for building test data through the real models and services."""
from datetime import date
from decimal import Decimal as D

from apps.core.doc_pricing import LineData
from apps.inventory.models import Item, Unit
from apps.inventory.services import sync_opening_stock
from apps.parties.models import CUSTOMER, SUPPLIER, Party
from apps.parties.services import sync_opening_balance

PASSWORD = "S3cure-test-pass!"
TODAY = date(2026, 6, 15)  # inside FY 2026-27 for an April financial-year start


def make_item(business, name="Pen", sku="", sell="100", buy="60", gst="18", stock="50", track=True, reorder="0", user=None):
    unit = Unit.all_objects.filter(business=business, symbol="PCS").first()
    item = Item.all_objects.create(
        business=business, name=name, sku=sku or name.upper()[:6], unit=unit, selling_price=D(sell), mrp=D(sell),
        purchase_price=D(buy), gst_rate=D(gst), opening_stock=D(stock) if track else D("0"),
        track_inventory=track, item_type="product" if track else "service", reorder_level=D(reorder), created_by=user,
    )
    if track and D(stock):
        sync_opening_stock(item, user)
        item.refresh_from_db()
    return item


def make_party(business, name="Customer One", kind=CUSTOMER, state="27", gstin="", opening="0", opening_type="DR", user=None):
    party = Party.all_objects.create(
        business=business, name=name, party_type=kind, state=state, gstin=gstin, opening_balance=D(opening),
        opening_balance_type=opening_type, created_by=user,
    )
    sync_opening_balance(party, user)
    return party


def make_supplier(business, name="Supplier One", state="27", **kw):
    return make_party(business, name=name, kind=SUPPLIER, state=state, **kw)


def line(item, qty="1", rate=None, **kw):
    return LineData(
        item_id=item.pk, description=item.name, quantity=D(qty), rate=D(rate) if rate is not None else item.selling_price,
        unit=item.unit.symbol, hsn_sac=item.hsn_sac, tax_rate=item.gst_rate, **kw,
    )
