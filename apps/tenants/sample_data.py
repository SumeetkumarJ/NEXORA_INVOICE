"""Optional starter data so a new business has something to play with."""
from __future__ import annotations

from decimal import Decimal as D

from apps.core.gst import gstin_checksum


def _gstin(state: str, pan: str, entity: str = "1") -> str:
    base = f"{state}{pan}{entity}Z"
    return base + gstin_checksum(base)


def load_sample_data(business, owner) -> None:
    from apps.inventory.models import Category, Item, Unit
    from apps.inventory.services import sync_opening_stock
    from apps.parties.models import CUSTOMER, SUPPLIER, Party
    from apps.parties.services import sync_opening_balance

    units = {u.symbol: u for u in Unit.all_objects.filter(business=business)}
    cat_general = Category.all_objects.create(business=business, name="General", created_by=owner)
    cat_services = Category.all_objects.create(business=business, name="Services", created_by=owner)

    catalogue = [
        # name, sku, hsn, unit, buy, sell, gst, opening, reorder, type
        ("Notebook A4 (200 pages)", "NB-A4", "4820", "PCS", D("45"), D("70"), D("12.00"), D("100"), D("20"), "product"),
        ("Ball Pen (Blue)", "PEN-BL", "9608", "PCS", D("4"), D("10"), D("12.00"), D("500"), D("100"), "product"),
        ("Copier Paper A4 (500 sheets)", "PAP-A4", "4802", "PKT", D("210"), D("260"), D("12.00"), D("40"), D("10"), "product"),
        ("Stapler Heavy Duty", "STP-HD", "8472", "NOS", D("180"), D("250"), D("18.00"), D("15"), D("5"), "product"),
        ("Printer Ink Cartridge", "INK-01", "3215", "NOS", D("650"), D("900"), D("18.00"), D("8"), D("3"), "product"),
        ("Installation Service", "SRV-INST", "9987", "HRS", D("0"), D("500"), D("18.00"), D("0"), D("0"), "service"),
    ]
    for name, sku, hsn, unit, buy, sell, gst, opening, reorder, kind in catalogue:
        item = Item.all_objects.create(
            business=business, name=name, sku=sku, hsn_sac=hsn, unit=units[unit], purchase_price=buy,
            selling_price=sell, mrp=sell, gst_rate=gst, opening_stock=opening, reorder_level=reorder,
            item_type=kind, track_inventory=kind == "product",
            category=cat_services if kind == "service" else cat_general, created_by=owner,
        )
        if item.track_inventory and opening:
            sync_opening_stock(item, owner)

    parties = [
        ("Walk-in Customer", CUSTOMER, "", business.state, D("0")),
        ("Sharma Traders", CUSTOMER, _gstin("27", "AABCS1234C"), "27", D("0")),
        ("Delta Enterprises (Karnataka)", CUSTOMER, _gstin("29", "AADCD5678F"), "29", D("0")),
        ("Prime Stationers (Supplier)", SUPPLIER, _gstin("27", "AAFCP4321K"), "27", D("0")),
    ]
    for name, kind, gstin, state, opening in parties:
        party = Party.all_objects.create(
            business=business, name=name, party_type=kind, gstin=gstin, state=state, opening_balance=opening,
            created_by=owner,
        )
        sync_opening_balance(party, owner)
