"""Real row-level locking can only be proven on PostgreSQL.

Run with:  DATABASE_URL=postgres://... pytest tests/integration/test_concurrency_postgres.py
(SQLite serialises writers, so these are skipped there.)
"""
import threading
from decimal import Decimal as D

import pytest
from django.db import connection, connections

from apps.billing.models import Invoice
from apps.billing.services import finalize_invoice, save_draft
from apps.inventory.models import Item
from apps.inventory.services import reconcile_stock
from apps.ledger.services import trial_balance
from apps.tenants.models import Business
from tests.factories import TODAY, line, make_item, make_party

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL row locks"),
]


def test_parallel_finalization_gives_unique_gap_free_numbers_and_correct_stock(owner, business):
    item = make_item(business, "Pen", sell="100", buy="60", gst="18", stock="100", user=owner)
    customer = make_party(business, "Buyer", user=owner)
    drafts = [
        save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")]).pk
        for _ in range(50)
    ]
    errors: list[Exception] = []

    def worker(invoice_id):
        try:
            finalize_invoice(business=Business.objects.get(pk=business.pk), invoice_id=invoice_id, user=owner)
        except Exception as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker, args=(pk,)) for pk in drafts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    numbers = sorted(Invoice.all_objects.filter(business=business).values_list("number", flat=True))
    assert numbers == [f"INV-2026-27-{n:04d}" for n in range(1, 51)]
    assert Item.all_objects.get(pk=item.pk).current_stock == D("50.000")
    assert reconcile_stock(business) == []
    assert trial_balance(business)["balanced"]


def test_parallel_sales_cannot_oversell(owner, business):
    item = make_item(business, "Last One", sell="100", buy="60", gst="0", stock="5", user=owner)
    customer = make_party(business, "Buyer", user=owner)
    drafts = [
        save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")]).pk
        for _ in range(12)
    ]
    outcomes: list[str] = []

    def worker(invoice_id):
        try:
            finalize_invoice(business=Business.objects.get(pk=business.pk), invoice_id=invoice_id, user=owner)
            outcomes.append("ok")
        except Exception as exc:  # noqa: BLE001
            outcomes.append(type(exc).__name__)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker, args=(pk,)) for pk in drafts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert outcomes.count("ok") == 5 and outcomes.count("InsufficientStock") == 7
    assert Item.all_objects.get(pk=item.pk).current_stock == D("0.000")
