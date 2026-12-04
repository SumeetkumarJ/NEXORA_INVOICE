from decimal import Decimal as D

import pytest

from apps.billing.services import finalize_invoice, save_draft
from apps.core.exceptions import InsufficientStock, InvalidStateTransition, NexoraError, ValidationFailed
from apps.inventory.services import reconcile_stock
from apps.ledger.models import JournalLine
from apps.ledger.services import account_ledger, get_account, party_balance, trial_balance
from apps.payments.models import PaymentAllocation
from apps.payments.services import (
    allocate_payment,
    auto_allocations,
    record_payment,
    transfer_funds,
    void_payment,
)
from apps.purchases.models import BILL, DEBIT_NOTE, ORDER, PurchaseBill
from apps.purchases.services import convert_order, finalize_bill, void_document
from apps.purchases.services import save_draft as save_bill
from tests.factories import TODAY, line, make_item, make_party, make_supplier

pytestmark = pytest.mark.django_db


def journal_for(doc):
    rows = JournalLine.all_objects.filter(entry=doc.journal_entry).select_related("account")
    return {(r.account.system_code, "Dr" if r.debit else "Cr"): (r.debit or r.credit) for r in rows}


def buy(business, owner, supplier, lines, **kw):
    bill = save_bill(business=business, user=owner, party=supplier, date=kw.pop("date", TODAY), lines=lines, **kw)
    return finalize_bill(business=business, bill_id=bill.pk, user=owner)


@pytest.fixture
def setup(business, owner):
    item = make_item(business, "Pen", sell="100", buy="60", gst="18", stock="50", user=owner)
    supplier = make_supplier(business, "Paper Mart", state="27", user=owner)
    customer = make_party(business, "Customer", state="27", user=owner)
    return item, supplier, customer


# ---------------------------------------------------------------- bills
def test_itc_bill_posts_inventory_input_tax_and_payable(business, owner, setup):
    item, supplier, _ = setup
    bill = buy(business, owner, supplier, [line(item, "10", rate="50")], additional_charges=D("100"))
    assert bill.number == "PB-2026-27-0001"
    assert (bill.subtotal, bill.cgst, bill.sgst, bill.grand_total) == (D("500.00"), D("45.00"), D("45.00"), D("690"))
    assert journal_for(bill) == {
        ("INVENTORY", "Dr"): D("600.00"),  # taxable 500 + freight 100 (landed cost)
        ("INPUT_CGST", "Dr"): D("45.00"), ("INPUT_SGST", "Dr"): D("45.00"), ("AP", "Cr"): D("690.00"),
    }
    assert party_balance(business, supplier) == D("-690.00")
    assert trial_balance(business)["balanced"]


def test_stock_cost_is_weighted_average(business, owner, setup):
    item, supplier, _ = setup
    buy(business, owner, supplier, [line(item, "10", rate="80")])
    item.refresh_from_db()
    assert item.current_stock == D("60.000")
    assert item.avg_cost == D("63.3333")  # (50*60 + 10*80) / 60


def test_non_itc_bill_capitalises_tax_into_cost(business, owner, setup):
    item, supplier, _ = setup
    bill = buy(business, owner, supplier, [line(item, "10", rate="80")], itc_eligible=False)
    assert journal_for(bill) == {("INVENTORY", "Dr"): D("944.00"), ("AP", "Cr"): D("944.00")}
    item.refresh_from_db()
    assert item.avg_cost == D("65.7333")  # (3000 + 944) / 60


def test_service_purchase_goes_to_purchases_account(business, owner, setup):
    _, supplier, _ = setup
    service = make_item(business, "Courier", sell="0", buy="200", gst="18", track=False)
    bill = buy(business, owner, supplier, [line(service, "1", rate="200")])
    assert journal_for(bill)[("PURCHASES", "Dr")] == D("200.00")
    assert ("INVENTORY", "Dr") not in journal_for(bill)


def test_inter_state_purchase_uses_input_igst(business, owner, setup):
    item, _, _ = setup
    far = make_supplier(business, "Far Away", state="29")
    bill = buy(business, owner, far, [line(item, "1", rate="100")])
    assert journal_for(bill)[("INPUT_IGST", "Dr")] == D("18.00")


def test_duplicate_supplier_invoice_number_is_rejected(business, owner, setup):
    item, supplier, _ = setup
    buy(business, owner, supplier, [line(item, "1")], supplier_invoice_no="S-77")
    dup = save_bill(business=business, user=owner, party=supplier, date=TODAY, lines=[line(item, "1")], supplier_invoice_no="s-77")
    with pytest.raises(ValidationFailed):
        finalize_bill(business=business, bill_id=dup.pk, user=owner)


def test_debit_note_returns_stock_at_original_cost(business, owner, setup):
    item, supplier, _ = setup
    bill = buy(business, owner, supplier, [line(item, "10", rate="80")])
    dn = save_bill(business=business, user=owner, party=supplier, date=TODAY, lines=[line(item, "4", rate="80")],
                   doc_type=DEBIT_NOTE, original_bill=bill)
    dn = finalize_bill(business=business, bill_id=dn.pk, user=owner)
    assert dn.number == "DN-2026-27-0001"
    assert journal_for(dn)[("INVENTORY", "Cr")] == D("320.00")
    # 4 x 80 = 320 taxable + 57.60 GST = 377.60, rounded to 378 (round-off 0.40 credited back)
    assert journal_for(dn)[("AP", "Dr")] == D("378.00")
    assert journal_for(dn)[("ROUND_OFF", "Cr")] == D("0.40")
    item.refresh_from_db()
    assert item.current_stock == D("56.000")
    assert trial_balance(business)["balanced"] and reconcile_stock(business) == []
    over = save_bill(business=business, user=owner, party=supplier, date=TODAY, lines=[line(item, "7", rate="80")],
                     doc_type=DEBIT_NOTE, original_bill=bill)
    with pytest.raises(ValidationFailed):
        finalize_bill(business=business, bill_id=over.pk, user=owner)


def test_cannot_return_stock_that_has_been_sold(business, owner, setup):
    item, supplier, customer = setup
    bill = buy(business, owner, supplier, [line(item, "10", rate="80")])
    inv = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "55")])
    finalize_invoice(business=business, invoice_id=inv.pk, user=owner)  # 60 - 55 = 5 left
    dn = save_bill(business=business, user=owner, party=supplier, date=TODAY, lines=[line(item, "8", rate="80")],
                   doc_type=DEBIT_NOTE, original_bill=bill)
    with pytest.raises(InsufficientStock):
        finalize_bill(business=business, bill_id=dn.pk, user=owner)


def test_void_bill_restores_stock_cost_and_books(business, owner, setup):
    item, supplier, _ = setup
    bill = buy(business, owner, supplier, [line(item, "10", rate="80")])
    void_document(business=business, bill_id=bill.pk, user=owner)
    item.refresh_from_db()
    assert item.current_stock == D("50.000") and item.avg_cost == D("60.0000")
    assert party_balance(business, supplier) == 0
    assert trial_balance(business)["balanced"] and reconcile_stock(business) == []


def test_void_bill_with_payment_is_refused(business, owner, setup):
    item, supplier, _ = setup
    draft = save_bill(business=business, user=owner, party=supplier, date=TODAY, lines=[line(item, "1", rate="10")])
    bill = finalize_bill(business=business, bill_id=draft.pk, user=owner, paid_amount=D("5"))
    assert bill.amount_paid == D("5.00")
    with pytest.raises(NexoraError):
        void_document(business=business, bill_id=bill.pk, user=owner)


def test_purchase_order_has_no_accounting_and_converts(business, owner, setup):
    item, supplier, _ = setup
    po = buy(business, owner, supplier, [line(item, "5", rate="60")], doc_type=ORDER)
    assert po.number == "PO-2026-27-0001" and po.journal_entry_id is None
    item.refresh_from_db()
    assert item.current_stock == D("50.000")
    bill = convert_order(business=business, order_id=po.pk, user=owner)
    assert bill.doc_type == BILL and PurchaseBill.all_objects.get(pk=po.pk).status == "converted"


# ------------------------------------------------------------- payments
def test_payment_in_allocates_fifo_and_keeps_advance(business, owner, setup):
    item, _, customer = setup
    invoices = []
    for _ in range(2):
        d = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")])
        invoices.append(finalize_invoice(business=business, invoice_id=d.pk, user=owner))  # 118 each
    allocations = auto_allocations(business, customer, "in", D("200"))
    payment = record_payment(business=business, party=customer, direction="in", amount=D("200"), allocations=allocations,
                             mode="upi", user=owner)
    for inv in invoices:
        inv.refresh_from_db()
    assert (invoices[0].amount_paid, invoices[1].amount_paid) == (D("118.00"), D("82.00"))
    assert party_balance(business, customer) == D("36.00")
    assert payment.number == "RCT-2026-27-0001"
    assert account_ledger(business, get_account(business, "BANK"))["closing"] == D("200.00")

    advance = record_payment(business=business, party=customer, direction="in", amount=D("100"), user=owner)
    assert party_balance(business, customer) == D("-64.00")  # customer is in credit
    assert advance.unallocated == D("100.00")
    allocate_payment(business=business, payment=advance, allocations=[(invoices[1], D("36"))], user=owner)
    invoices[1].refresh_from_db()
    assert invoices[1].amount_paid == D("118.00")
    with pytest.raises(ValidationFailed):
        allocate_payment(business=business, payment=advance, allocations=[(invoices[0], D("1"))], user=owner)
    assert trial_balance(business)["balanced"]


def test_cannot_over_allocate_or_misallocate(business, owner, setup):
    item, _, customer = setup
    d = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")])
    inv = finalize_invoice(business=business, invoice_id=d.pk, user=owner)
    with pytest.raises(ValidationFailed):
        record_payment(business=business, party=customer, direction="in", amount=D("500"), allocations=[(inv, D("500"))])
    with pytest.raises(ValidationFailed):
        record_payment(business=business, party=customer, direction="in", amount=D("10"), allocations=[(inv, D("20"))])
    other = make_party(business, "Someone Else")
    with pytest.raises(ValidationFailed):
        record_payment(business=business, party=other, direction="in", amount=D("10"), allocations=[(inv, D("10"))])
    with pytest.raises(ValidationFailed):
        record_payment(business=business, party=customer, direction="in", amount=D("0"))
    assert PaymentAllocation.all_objects.count() == 0


def test_payment_needs_a_cash_or_bank_account(business, setup):
    _, _, customer = setup
    with pytest.raises(ValidationFailed):
        record_payment(business=business, party=customer, direction="in", amount=D("10"), account=get_account(business, "SALES"))


def test_void_payment_releases_allocations_and_reverses_journal(business, owner, setup):
    item, _, customer = setup
    d = save_draft(business=business, user=owner, party=customer, date=TODAY, lines=[line(item, "1")])
    inv = finalize_invoice(business=business, invoice_id=d.pk, user=owner)
    pay = record_payment(business=business, party=customer, direction="in", amount=D("118"), allocations=[(inv, D("118"))], user=owner)
    void_payment(business=business, payment=pay, user=owner)
    inv.refresh_from_db()
    assert inv.amount_paid == 0 and party_balance(business, customer) == D("118.00")
    assert account_ledger(business, get_account(business, "CASH"))["closing"] == 0
    with pytest.raises(InvalidStateTransition):
        void_payment(business=business, payment=pay, user=owner)
    assert trial_balance(business)["balanced"]


def test_payment_out_settles_supplier_bill(business, owner, setup):
    item, supplier, _ = setup
    bill = buy(business, owner, supplier, [line(item, "10", rate="50")])
    record_payment(business=business, party=supplier, direction="out", amount=bill.grand_total,
                   allocations=[(bill, bill.grand_total)], user=owner)
    bill.refresh_from_db()
    assert bill.balance_due == 0 and party_balance(business, supplier) == 0


def test_fund_transfer_between_cash_and_bank(business, owner):
    cash, bank = get_account(business, "CASH"), get_account(business, "BANK")
    from apps.ledger.services import Line, post_journal

    post_journal(business=business, date=TODAY, lines=[Line(cash, debit=D("1000")), Line(get_account(business, "CAPITAL"), credit=D("1000"))])
    transfer_funds(business=business, from_account=cash, to_account=bank, amount=D("400"), date=TODAY, user=owner)
    assert account_ledger(business, cash)["closing"] == D("600.00")
    assert account_ledger(business, bank)["closing"] == D("400.00")
    with pytest.raises(ValidationFailed):
        transfer_funds(business=business, from_account=cash, to_account=cash, amount=D("1"), date=TODAY)
    with pytest.raises(ValidationFailed):
        transfer_funds(business=business, from_account=cash, to_account=get_account(business, "SALES"), amount=D("1"), date=TODAY)


def test_expense_posts_and_voids(business, owner):
    from apps.expenses.services import record_expense, void_expense
    from apps.ledger.models import Account

    rent = Account.all_objects.get(business=business, code="6100")
    cash = get_account(business, "CASH")
    exp = record_expense(business=business, category=rent, paid_from=cash, amount=D("5000"), date=TODAY, payee="Landlord", user=owner)
    assert exp.number == "EXP-2026-27-0001"
    assert account_ledger(business, rent)["closing"] == D("5000.00")
    void_expense(business=business, expense=exp, user=owner)
    assert account_ledger(business, rent)["closing"] == 0
    with pytest.raises(InvalidStateTransition):
        void_expense(business=business, expense=exp, user=owner)
    with pytest.raises(ValidationFailed):
        record_expense(business=business, category=get_account(business, "SALES"), paid_from=cash, amount=D("1"), date=TODAY)
