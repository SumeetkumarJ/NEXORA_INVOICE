"""The whole product story in one go, plus the audit commands."""
from decimal import Decimal as D

import pytest
from django.core.management import call_command

from apps.billing.services import finalize_invoice, save_draft, void_document
from apps.inventory.services import reconcile_stock
from apps.ledger.models import JournalLine
from apps.ledger.services import party_balance, trial_balance
from apps.payments.services import auto_allocations, record_payment
from apps.purchases.services import finalize_bill
from apps.purchases.services import save_draft as save_bill
from tests.factories import TODAY, line, make_item, make_party, make_supplier

pytestmark = pytest.mark.django_db


def test_signup_to_reports_flow_keeps_books_balanced(business, owner):
    item = make_item(business, "Chair", sell="1500", buy="900", gst="18", stock="0", user=owner)
    supplier = make_supplier(business, "Furniture Mart", user=owner)
    customer = make_party(business, "Office Co", state="29", user=owner)

    bill = save_bill(business=business, user=owner, party=supplier, date=TODAY, lines=[line(item, "20", rate="900")])
    finalize_bill(business=business, bill_id=bill.pk, user=owner, paid_amount=D("5000"))
    assert trial_balance(business)["balanced"]

    invoices = []
    for qty in ("3", "4", "5"):
        d = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, qty)])
        invoices.append(finalize_invoice(business=business, invoice_id=d.pk, user=owner))
    record_payment(
        business=business, party=customer, direction="in", amount=D("10000"),
        allocations=auto_allocations(business, customer, "in", D("10000")), mode="bank", user=owner,
    )
    void_document(business=business, invoice_id=invoices[2].pk, user=owner, reason="Order cancelled")

    assert trial_balance(business)["balanced"]
    assert reconcile_stock(business) == []
    # every journal entry balances on its own, not just in aggregate
    from django.db.models import F, Sum

    unbalanced = (
        JournalLine.all_objects.filter(business=business).values("entry_id")
        .annotate(d=Sum("debit"), c=Sum("credit")).exclude(d=F("c"))
    )
    assert list(unbalanced) == []
    # stock: 20 bought, 7 sold (the 5-unit sale was voided) -> 13 left
    item.refresh_from_db()
    assert item.current_stock == D("13.000")
    # customer owes: (3 + 4) x 1500 x 1.18 = 12,390 less 10,000 received
    assert party_balance(business, customer) == D("2390.00")


def test_reconcile_command_passes_on_healthy_books_and_fails_on_corruption(business, owner, capsys):
    item = make_item(business, "Pen", stock="10", user=owner)
    customer = make_party(business, "C", user=owner)
    d = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")])
    finalize_invoice(business=business, invoice_id=d.pk, user=owner)
    call_command("reconcile_balances", business=business.pk)
    assert "OK" in capsys.readouterr().out

    from apps.inventory.models import Item

    Item.all_objects.filter(pk=item.pk).update(current_stock=D("999"))
    with pytest.raises(SystemExit) as exc:
        call_command("reconcile_balances", business=business.pk)
    assert exc.value.code == 1


def test_seed_demo_command_builds_a_balanced_business(db, capsys):
    call_command("seed_demo", "--email=seed@example.com")
    out = capsys.readouterr().out
    assert "Demo business" in out and "Trial balance" in out
    call_command("reconcile_balances")
